import logging
import struct

logger = logging.getLogger(__name__)

try:
    import opuslib

    OPUS_AVAILABLE = True
except ImportError:
    opuslib = None
    OPUS_AVAILABLE = False
    logger.warning("opuslib is not installed — audio bridge disabled")


class OpusCodec:
    """PCM 16-bit mono ↔ Opus packets."""

    def __init__(self, sample_rate: int = 16000, frame_ms: int = 20):
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_samples = sample_rate * frame_ms // 1000
        self.frame_bytes = self.frame_samples * 2
        self._encoder = None
        self._decoder = None

        if OPUS_AVAILABLE:
            self._encoder = opuslib.Encoder(sample_rate, 1, opuslib.APPLICATION_VOIP)
            self._decoder = opuslib.Decoder(sample_rate, 1)

    @property
    def available(self) -> bool:
        return OPUS_AVAILABLE and self._encoder is not None

    def encode(self, pcm: bytes) -> bytes:
        if not self._encoder:
            raise RuntimeError("Opus encoder is not available")
        if len(pcm) < self.frame_bytes:
            pcm = pcm + b"\x00" * (self.frame_bytes - len(pcm))
        return self._encoder.encode(pcm[: self.frame_bytes], self.frame_samples)

    def decode(self, packet: bytes) -> bytes:
        if not self._decoder:
            raise RuntimeError("Opus decoder is not available")
        return self._decoder.decode(packet, self.frame_samples)

    def conceal(self) -> bytes:
        """One frame of Opus packet-loss concealment (empty packet = PLC)."""
        if not self._decoder:
            raise RuntimeError("Opus decoder is not available")
        return self._decoder.decode(b"", self.frame_samples)

    @staticmethod
    def pcm_from_frame_buf(frame_buf) -> bytes:
        """Extract PCM bytes from PJSIP MediaFrame.buf (ByteVector)."""
        if isinstance(frame_buf, (bytes, bytearray)):
            return bytes(frame_buf)
        try:
            return bytes(int(b) & 0xFF for b in frame_buf)
        except TypeError:
            return b""

    @staticmethod
    def fill_frame_buf(frame, pcm: bytes) -> None:
        """Write PCM into PJSIP MediaFrame (ByteVector, not Python list)."""
        frame.size = len(pcm)
        frame.buf.clear()
        for byte in pcm:
            frame.buf.append(byte)
