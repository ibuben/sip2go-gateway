"""Wire protocol: JSON control + binary Opus over WebSocket/TLS."""

import struct
import uuid
from enum import StrEnum
from typing import Any

# Binary frame: 0x01 | call_id (16 bytes UUID) | opus_payload
AUDIO_FRAME_TYPE = 0x01
AUDIO_HEADER = struct.Struct("!B16s")


class MsgType(StrEnum):
    REGISTER = "register"
    REGISTERED = "registered"
    ERROR = "error"
    INCOMING_CALL = "incoming_call"
    ACCEPT = "accept"
    REJECT = "reject"
    HANGUP = "hangup"
    DIAL = "dial"
    DIALING = "dialing"
    CALL_RINGING = "call_ringing"
    CALL_ACCEPTED = "call_accepted"
    CALL_ENDED = "call_ended"
    CALL_RESYNC = "call_resync"
    CALL_HOLD_CHANGED = "call_hold_changed"
    HOLD = "hold"
    TRANSFER = "transfer"
    DTMF = "dtmf"
    PING = "ping"
    PONG = "pong"


def pack_audio(call_id: str, opus_payload: bytes) -> bytes:
    uid = uuid.UUID(call_id)
    return AUDIO_HEADER.pack(AUDIO_FRAME_TYPE, uid.bytes) + opus_payload


def unpack_audio(data: bytes) -> tuple[str, bytes]:
    if len(data) < AUDIO_HEADER.size:
        raise ValueError("audio frame too short")
    frame_type, call_bytes = AUDIO_HEADER.unpack_from(data)
    if frame_type != AUDIO_FRAME_TYPE:
        raise ValueError(f"unknown frame type {frame_type}")
    call_id = str(uuid.UUID(bytes=call_bytes))
    return call_id, data[AUDIO_HEADER.size :]


def ctrl(msg_type: MsgType | str, **fields: Any) -> dict[str, Any]:
    return {"type": str(msg_type), **fields}
