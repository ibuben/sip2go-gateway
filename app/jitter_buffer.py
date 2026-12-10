"""Adaptive jitter buffer for Opus-over-WebSocket voice.

Audio travels over TCP, so packets are never lost or reordered, but they
arrive in bursts after every network stall.  A plain FIFO keeps the delay of
the worst burst forever (the producer and consumer run at the same nominal
rate, and clock drift between the phone and the server makes it grow
further).  This buffer:

* estimates network jitter from packet inter-arrival times and derives a
  target depth from it (grows quickly, shrinks slowly);
* drains any excess above the target by skipping frames, preferring quiet
  frames and crossfading over the cut so no click is heard;
* on underrun plays Opus packet-loss concealment and re-buffers to the target.

The buffer is codec-agnostic: ``decode(packet) -> pcm`` and
``conceal() -> pcm`` are injected; PCM is 16-bit little-endian mono bytes.
"""

from __future__ import annotations

import logging
import math
import sys
import threading
import time
from array import array
from collections import deque
from collections.abc import Callable

logger = logging.getLogger(__name__)

_BIG_ENDIAN = sys.byteorder == "big"


def _samples(pcm: bytes) -> array:
    a = array("h")
    a.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if _BIG_ENDIAN:
        a.byteswap()
    return a


def _to_bytes(samples: array) -> bytes:
    if _BIG_ENDIAN:
        samples = array("h", samples)
        samples.byteswap()
    return samples.tobytes()


def frame_rms(pcm: bytes) -> float:
    s = _samples(pcm)
    if not s:
        return 0.0
    return math.sqrt(sum(x * x for x in s) / len(s))


def crossfade(tail_src: bytes, head_dst: bytes, fade_samples: int) -> bytes:
    """Return ``head_dst`` whose first samples fade in from ``tail_src``.

    ``tail_src`` is the frame that naturally continues what was already
    played (the one being skipped), so the output stays continuous.
    """
    a = _samples(tail_src)
    b = _samples(head_dst)
    n = min(fade_samples, len(a), len(b))
    for i in range(n):
        w = (i + 1) / (n + 1)
        v = int(a[i] * (1.0 - w) + b[i] * w)
        b[i] = max(-32768, min(32767, v))
    return _to_bytes(b)


class AdaptiveJitterBuffer:
    def __init__(
        self,
        decode: Callable[[bytes], bytes],
        conceal: Callable[[], bytes],
        frame_ms: int = 20,
        sample_rate: int = 8000,
        min_frames: int = 2,
        max_frames: int = 10,
        hard_limit_frames: int = 20,
        silence_rms: float = 250.0,
        speech_drop_interval: int = 5,
        max_conceal_frames: int = 5,
        clock: Callable[[], float] = time.monotonic,
        name: str = "",
    ) -> None:
        self._decode = decode
        self._conceal = conceal
        self.frame_ms = frame_ms
        self.frame_bytes = sample_rate * frame_ms // 1000 * 2
        self.min_frames = min_frames
        self.max_frames = max_frames
        self.hard_limit_frames = hard_limit_frames
        self.silence_rms = silence_rms
        self.speech_drop_interval = speech_drop_interval
        self.max_conceal_frames = max_conceal_frames
        self._fade_samples = max(1, sample_rate // 1000 * 5)  # 5 ms
        self._clock = clock
        self.name = name

        self._lock = threading.Lock()
        self._packets: deque[bytes] = deque()
        self._last_arrival: float | None = None
        self._jitter_ms = 0.0  # RFC 3550 style smoothed jitter
        self._peak_ms = 0.0  # fast-attack / slow-release burst estimate
        self._target = min_frames
        self._wanted = min_frames
        self._buffering = True  # waiting to reach target before playing
        self._window_min = 1 << 30  # smallest depth seen in this window
        self._window_pops = 0
        self._excess = 0  # frames we may still drop from the last window
        self._since_drop = 0
        self._conceal_run = 0

        # Statistics
        self.dropped = 0
        self.concealed = 0
        self.underruns = 0
        self.received = 0
        self.played = 0
        self._last_report = clock()

    # ------------------------------------------------------------------ input

    def push(self, packet: bytes) -> None:
        if not packet:
            return
        now = self._clock()
        with self._lock:
            self.received += 1
            if self._last_arrival is not None:
                gap_ms = (now - self._last_arrival) * 1000.0
                dev = abs(gap_ms - self.frame_ms)
                self._jitter_ms += (dev - self._jitter_ms) / 16.0
                if dev > self._peak_ms:
                    self._peak_ms = dev
            self._last_arrival = now
            self._packets.append(packet)
            # Absolute safety net: never hold more than hard_limit_frames.
            while len(self._packets) > self.hard_limit_frames:
                self._packets.popleft()
                self.dropped += 1

    def clear(self) -> None:
        with self._lock:
            self._packets.clear()
            self._buffering = True
            self._last_arrival = None
            self._reset_window()

    # ----------------------------------------------------------------- output

    def pop(self) -> bytes:
        """Return exactly one frame of PCM; called on the playout clock."""
        with self._lock:
            pcm = self._pop_locked()
        self._maybe_report()
        if len(pcm) < self.frame_bytes:
            pcm += b"\x00" * (self.frame_bytes - len(pcm))
        return pcm[: self.frame_bytes]

    def _pop_locked(self) -> bytes:
        # Release the peak estimate (~2 s half-life at 50 pops/s).
        self._peak_ms *= 0.993
        self._update_target()

        depth = len(self._packets)
        if self._buffering:
            if depth >= self._target:
                self._buffering = False
                self._reset_window()
            else:
                return self._concealment()

        if depth == 0:
            self.underruns += 1
            self._buffering = True
            # Network proved burstier than the estimate: grow the target now.
            self._target = min(self.max_frames, self._target + 1)
            return self._concealment()

        self._track_window(depth)

        pcm = self._decode_next()
        self._conceal_run = 0
        self._since_drop += 1

        # Drain excess delay: skip a frame if the buffer has stayed above the
        # target for a whole window (true excess, not a momentary burst) or if
        # it is far above the maximum.
        depth = len(self._packets)
        forced = depth > self.max_frames
        if depth > 0 and (self._excess > 0 or forced):
            quiet = frame_rms(pcm) < self.silence_rms
            if quiet or forced or self._since_drop >= self.speech_drop_interval:
                nxt = self._decode_next()
                pcm = crossfade(pcm, nxt, self._fade_samples)
                self.dropped += 1
                self._since_drop = 0
                if self._excess > 0:
                    self._excess -= 1

        self.played += 1
        return pcm

    # ---------------------------------------------------------------- helpers

    def _decode_next(self) -> bytes:
        packet = self._packets.popleft()
        try:
            return self._decode(packet)
        except Exception:
            logger.debug("jitter buffer %s: decode failed", self.name, exc_info=True)
            return b"\x00" * self.frame_bytes

    def _concealment(self) -> bytes:
        self.concealed += 1
        self._conceal_run += 1
        if self._conceal_run > self.max_conceal_frames:
            return b"\x00" * self.frame_bytes
        try:
            return self._conceal()
        except Exception:
            return b"\x00" * self.frame_bytes

    def _update_target(self) -> None:
        # Cover the larger of the smoothed and peak jitter plus one frame of
        # headroom; frames are frame_ms long.
        need_ms = max(self._jitter_ms * 3.0, self._peak_ms)
        wanted = 1 + math.ceil(need_ms / self.frame_ms)
        wanted = max(self.min_frames, min(self.max_frames, wanted))
        if wanted > self._target:
            self._target = wanted
        self._wanted = wanted

    def _reset_window(self) -> None:
        self._window_min = 1 << 30
        self._window_pops = 0

    def _track_window(self, depth: int) -> None:
        self._window_min = min(self._window_min, depth)
        self._window_pops += 1
        if self._window_pops >= 50:  # ~1 s
            # Frames that were never needed during the whole window are pure
            # added latency.
            self._excess = max(0, self._window_min - self._target)
            # Let the target come down one frame per window once the network
            # has calmed down.
            if self._wanted < self._target:
                self._target -= 1
            self._reset_window()

    def _maybe_report(self) -> None:
        now = self._clock()
        if now - self._last_report < 30.0:
            return
        self._last_report = now
        logger.info(
            "jitter %s: depth=%d target=%d jitter=%.1fms peak=%.1fms "
            "recv=%d played=%d dropped=%d concealed=%d underruns=%d",
            self.name,
            len(self._packets),
            self._target,
            self._jitter_ms,
            self._peak_ms,
            self.received,
            self.played,
            self.dropped,
            self.concealed,
            self.underruns,
        )

    # ------------------------------------------------------------- inspection

    @property
    def depth(self) -> int:
        return len(self._packets)

    @property
    def target(self) -> int:
        return self._target
