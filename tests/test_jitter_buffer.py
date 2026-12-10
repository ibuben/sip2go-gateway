"""Simulated network scenarios for the adaptive jitter buffer.

Run: python -m pytest tests/  (or python -m unittest discover tests)
"""

import struct
import unittest

from app.jitter_buffer import AdaptiveJitterBuffer

FRAME_MS = 20
FRAME_SAMPLES = 160


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def tone(level: int) -> bytes:
    return struct.pack("<%dh" % FRAME_SAMPLES, *([level, -level] * (FRAME_SAMPLES // 2)))


def make_buffer(clock: FakeClock) -> AdaptiveJitterBuffer:
    # The "packet" already is PCM: decode is identity, PLC is silence.
    return AdaptiveJitterBuffer(
        decode=lambda p: p,
        conceal=lambda: b"\x00" * (FRAME_SAMPLES * 2),
        frame_ms=FRAME_MS,
        clock=clock,
    )


def run(buffer, clock, seconds, arrivals, speech=lambda i: 1000):
    """Drive consumer every 20 ms; ``arrivals`` gives packet send times (s)."""
    arrivals = list(arrivals)
    depths = []
    i = 0
    tick = 0.0
    while tick < seconds:
        while i < len(arrivals) and arrivals[i] <= tick:
            clock.t = arrivals[i]
            buffer.push(tone(speech(i)))
            i += 1
        clock.t = tick
        buffer.pop()
        depths.append(buffer.depth)
        tick += FRAME_MS / 1000
    return depths


def stalled(seconds, stall_at, stall_len, rate=1.0):
    t, out = 0.0, []
    while t < seconds:
        if stall_at <= t < stall_at + stall_len:
            out.append(stall_at + stall_len)  # held back, then a burst
        else:
            out.append(t)
        t += FRAME_MS / 1000 / rate
    return out


class JitterBufferTest(unittest.TestCase):
    def test_burst_after_stall_is_drained_during_speech(self):
        clock = FakeClock()
        jb = make_buffer(clock)
        depths = run(jb, clock, 30, stalled(30, 5, 1.0))
        # Right after the 1 s stall the buffer holds about a second of audio...
        self.assertGreater(max(depths), 30 // 2)
        # ...but it does not keep it: 10 s later it is back near the target.
        self.assertLessEqual(max(depths[-250:]), jb.max_frames)
        self.assertLessEqual(depths[-1], jb.target + 1)
        self.assertGreater(jb.dropped, 20)

    def test_burst_drained_fast_in_silence(self):
        clock = FakeClock()
        jb = make_buffer(clock)
        depths = run(jb, clock, 12, stalled(12, 5, 1.0), speech=lambda i: 0)
        after = depths[int(7.5 / 0.02):]  # 1.5 s after the stall ended
        self.assertLessEqual(max(after), jb.target + 1)

    def test_clock_drift_does_not_accumulate(self):
        clock = FakeClock()
        jb = make_buffer(clock)
        # Sender clock 1 % fast: 6 s of extra audio over 10 minutes.
        arrivals = stalled(600, -1, 0, rate=1.01)
        depths = run(jb, clock, 600, arrivals)
        self.assertLessEqual(max(depths[-1000:]), jb.max_frames)

    def test_slow_sender_conceals_instead_of_failing(self):
        clock = FakeClock()
        jb = make_buffer(clock)
        run(jb, clock, 120, stalled(120, -1, 0, rate=0.99))
        self.assertGreater(jb.concealed, 0)
        self.assertGreater(jb.played, 5000)

    def test_steady_network_keeps_small_delay(self):
        clock = FakeClock()
        jb = make_buffer(clock)
        depths = run(jb, clock, 20, stalled(20, -1, 0))
        self.assertLessEqual(max(depths[100:]), jb.min_frames + 1)
        self.assertEqual(jb.underruns, 0)

    def test_output_frame_size_is_constant(self):
        clock = FakeClock()
        jb = make_buffer(clock)
        self.assertEqual(len(jb.pop()), FRAME_SAMPLES * 2)
        jb.push(b"\x01\x00" * 10)
        jb.push(b"\x01\x00" * 10)
        self.assertEqual(len(jb.pop()), FRAME_SAMPLES * 2)


if __name__ == "__main__":
    unittest.main()
