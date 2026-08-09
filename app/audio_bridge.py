import logging
import threading
from collections import deque

from app.device_manager import device_manager
from app.opus_codec import OpusCodec

logger = logging.getLogger(__name__)

try:
    import pjsua2 as pj

    PJSUA2_AVAILABLE = True
except ImportError:
    pj = None
    PJSUA2_AVAILABLE = False

SAMPLE_RATE = 8000
FRAME_MS = 20


if PJSUA2_AVAILABLE:

    class CallAudioBridge(pj.AudioMediaPort):
        """Bidirectional PCM bridge: SIP conference ↔ Opus ↔ Android WebSocket."""

        def __init__(self, call_id: str, device_id: str):
            super().__init__()
            self.call_id = call_id
            self.device_id = device_id
            self.codec = OpusCodec(SAMPLE_RATE, FRAME_MS)
            self._playback: deque[bytes] = deque(maxlen=50)
            self._lock = threading.Lock()
            self._call_audio: pj.AudioMedia | None = None
            self._held = False

            fmt = pj.MediaFormatAudio()
            fmt.type = pj.PJMEDIA_TYPE_AUDIO
            fmt.clockRate = SAMPLE_RATE
            fmt.channelCount = 1
            fmt.bitsPerSample = 16
            fmt.frameTimeUsec = FRAME_MS * 1000
            self.createPort(f"bridge-{call_id[:8]}", fmt)

        def push_opus_from_device(self, opus_packet: bytes) -> None:
            if self._held:
                return
            if not self.codec.available:
                return
            if not opus_packet:
                return
            try:
                pcm = self.codec.decode(opus_packet)
            except Exception:
                logger.exception("Opus decode failed for call %s", self.call_id)
                return
            with self._lock:
                self._playback.append(pcm)
            if not getattr(self, "_uplink_logged", False):
                self._uplink_logged = True
                logger.info("Device uplink audio active for call %s", self.call_id)

        def onFrameReceived(self, frame) -> None:
            if self._held:
                return
            if not self.codec.available:
                return
            pcm = OpusCodec.pcm_from_frame_buf(frame.buf)
            if len(pcm) < self.codec.frame_bytes:
                return
            try:
                opus = self.codec.encode(pcm)
                device_manager.send_audio_to_device(self.device_id, self.call_id, opus)
            except Exception:
                logger.exception("Opus encode failed for call %s", self.call_id)

        def onFrameRequested(self, frame) -> None:
            silent = b"\x00" * self.codec.frame_bytes
            with self._lock:
                pcm = self._playback.popleft() if self._playback else silent
            if len(pcm) < self.codec.frame_bytes:
                pcm = pcm + b"\x00" * (self.codec.frame_bytes - len(pcm))
            OpusCodec.fill_frame_buf(frame, pcm[: self.codec.frame_bytes])
            frame.type = pj.PJMEDIA_FRAME_TYPE_AUDIO

        def disconnect_call_audio(self) -> None:
            if not self._call_audio:
                return
            try:
                self._call_audio.stopTransmit(self)
                self.stopTransmit(self._call_audio)
            except Exception:
                logger.debug("Could not disconnect old call audio for %s", self.call_id)
            self._call_audio = None


_active_bridges: dict[str, "CallAudioBridge"] = {}


def attach_bridge(
    sip_call,
    call_id: str,
    device_id: str,
    existing: "CallAudioBridge | None" = None,
) -> "CallAudioBridge | None":
    if not PJSUA2_AVAILABLE:
        return None
    bridge = existing or CallAudioBridge(call_id, device_id)
    if existing:
        bridge.disconnect_call_audio()
    ci = sip_call.getInfo()
    connected = False
    for i, mi in enumerate(ci.media):
        if mi.type == pj.PJMEDIA_TYPE_AUDIO and mi.status == pj.PJSUA_CALL_MEDIA_ACTIVE:
            call_audio = pj.AudioMedia.typecastFromMedia(sip_call.getMedia(i))
            call_audio.startTransmit(bridge)
            bridge.startTransmit(call_audio)
            bridge._call_audio = call_audio
            connected = True
            logger.info("Audio bridge attached for call %s", call_id)
    if not connected:
        logger.warning("No active audio media for call %s", call_id)
        return None
    _active_bridges[call_id] = bridge
    return bridge


def detach_bridge(call_id: str) -> None:
    """Drop bridge from active map; do not stopTransmit — PJSIP tears down on hangup."""
    bridge = _active_bridges.pop(call_id, None)
    if bridge:
        bridge._call_audio = None


def get_bridge(call_id: str) -> "CallAudioBridge | None":
    return _active_bridges.get(call_id)


def push_device_audio(call_id: str, opus_packet: bytes) -> None:
    bridge = _active_bridges.get(call_id)
    if bridge:
        bridge.push_opus_from_device(opus_packet)


def set_bridge_hold(call_id: str, held: bool) -> None:
    bridge = _active_bridges.get(call_id)
    if not bridge:
        return
    bridge._held = held
    if held:
        with bridge._lock:
            bridge._playback.clear()
