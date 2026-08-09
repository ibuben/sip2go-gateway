import asyncio
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

_DIAL_NUMBER = re.compile(r"^[\d+#*]{1,32}$")
_DTMF_DIGIT = re.compile(r"^[0-9*#]$")


@dataclass
class CallSession:
    call_id: str
    caller: str
    called: str
    device_id: str = ""
    outgoing: bool = False
    held: bool = False
    sip_call: object = field(repr=False, default=None)


# Backward-compatible alias
IncomingCall = CallSession


def extract_sip_user(uri: str) -> str:
    match = re.search(r"sip:([^@>;\s]+)", uri)
    return match.group(1) if match else uri


def extract_called_number(local_uri: str, remote_uri: str = "") -> str:
    """Extract dialed extension from SIP URI (Request-URI / To header)."""
    called = extract_sip_user(local_uri)
    generic = {"sip2go", "siptg", "bridge", "gateway", "mbridge"}
    if called.lower() not in generic:
        return called
    if remote_uri:
        alt = extract_sip_user(remote_uri)
        if alt.lower() not in generic:
            return alt
    return called


def normalize_dial_number(raw: str) -> str:
    number = re.sub(r"[^\d+#*]", "", raw.strip())
    if not _DIAL_NUMBER.match(number):
        raise ValueError("invalid number")
    return number


class CallManager:
    def __init__(self) -> None:
        self._calls: dict[str, CallSession] = {}
        self._on_incoming: Callable[[CallSession], Awaitable[None]] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def on_incoming(self, handler: Callable[[CallSession], Awaitable[None]]) -> None:
        self._on_incoming = handler

    def register_call(self, call: CallSession) -> None:
        self._calls[call.call_id] = call

    def get_call(self, call_id: str) -> CallSession | None:
        return self._calls.get(call_id)

    def get_call_for_device(self, device_id: str) -> CallSession | None:
        for call in self._calls.values():
            if call.device_id == device_id:
                return call
        return None

    def remove_call(self, call_id: str) -> None:
        self._calls.pop(call_id, None)

    def emit_incoming(self, call: CallSession) -> None:
        if not self._loop or not self._on_incoming:
            logger.warning("Incoming call handler is not registered")
            return
        asyncio.run_coroutine_threadsafe(self._on_incoming(call), self._loop)

    async def dial(self, device_id: str, number: str) -> tuple[bool, str, str]:
        from app.device_manager import device_manager

        try:
            dest = normalize_dial_number(number)
        except ValueError:
            return False, "", "invalid number"

        session = device_manager.get(device_id)
        if session and session.active_call_id:
            return False, "", "already in call"

        from app.database import SessionLocal
        from app.models import EndpointMapping
        from sqlalchemy import select

        async with SessionLocal() as db:
            result = await db.execute(
                select(EndpointMapping).where(
                    EndpointMapping.device_id == device_id,
                    EndpointMapping.enabled.is_(True),
                )
            )
            mapping = result.scalar_one_or_none()
        if not mapping:
            return False, "", "device not mapped"

        call_id = str(uuid.uuid4())
        try:
            await self._run_on_sip_thread(
                lambda: _make_outgoing_call(
                    call_id, device_id, mapping.endpoint_number, dest
                )
            )
        except Exception as exc:
            logger.exception("Failed to dial %s", dest)
            return False, "", str(exc)

        if not self.get_call(call_id):
            return False, "", "SIP call failed"

        return True, call_id, ""

    async def send_ringing(self, call_id: str) -> bool:
        call = self.get_call(call_id)
        if not call or not call.sip_call:
            return False
        try:
            await self._run_on_sip_thread(call.sip_call.send_ringing)
            return True
        except Exception:
            logger.exception("Failed to send ringing for call %s", call_id)
            return False

    async def accept(self, call_id: str, device_id: str) -> bool:
        call = self.get_call(call_id)
        if not call or not call.sip_call:
            return False
        if call.device_id and call.device_id != device_id:
            return False
        try:
            call.sip_call.set_device_id(device_id)
            await self._run_on_sip_thread(call.sip_call.accept_call)
            return True
        except Exception:
            logger.exception("Failed to accept SIP call %s", call_id)
            return False

    async def reject(self, call_id: str, device_id: str) -> bool:
        call = self.get_call(call_id)
        if not call or not call.sip_call:
            return False
        if call.device_id and call.device_id != device_id:
            return False
        try:
            await self._run_on_sip_thread(call.sip_call.reject_call)
            self.remove_call(call_id)
            return True
        except Exception:
            logger.exception("Failed to reject SIP call %s", call_id)
            return False

    async def hangup(self, call_id: str, device_id: str) -> bool:
        call = self.get_call(call_id)
        if not call or not call.sip_call:
            return False
        if call.device_id and call.device_id != device_id:
            return False
        try:
            await self._run_on_sip_thread(call.sip_call.hangup_call)
            self.remove_call(call_id)
            return True
        except Exception:
            logger.exception("Failed to hangup SIP call %s", call_id)
            return False

    async def send_dtmf(self, call_id: str, device_id: str, digit: str) -> bool:
        if not _DTMF_DIGIT.match(digit):
            return False
        call = self.get_call(call_id)
        if not call or not call.sip_call:
            return False
        if call.device_id and call.device_id != device_id:
            return False
        try:
            await self._run_on_sip_thread(lambda: call.sip_call.send_dtmf(digit))
            return True
        except Exception:
            logger.exception("Failed to send DTMF %s for call %s", digit, call_id)
            return False

    async def set_hold(self, call_id: str, device_id: str, held: bool) -> bool:
        from app.audio_bridge import set_bridge_hold
        from app.device_manager import device_manager

        call = self.get_call(call_id)
        if not call or not call.sip_call:
            return False
        if call.device_id and call.device_id != device_id:
            return False
        try:
            await self._run_on_sip_thread(lambda: call.sip_call.set_call_hold(held))
            call.held = held
            set_bridge_hold(call_id, held)
            device_manager.notify_call_hold_changed(device_id, call_id, held)
            return True
        except Exception:
            logger.exception("Failed to set hold=%s for call %s", held, call_id)
            return False

    async def blind_transfer(
        self, call_id: str, device_id: str, target: str
    ) -> tuple[bool, str]:
        from app import sip_service as sip_mod

        try:
            dest = normalize_dial_number(target)
        except ValueError:
            return False, "invalid number"

        call = self.get_call(call_id)
        if not call or not call.sip_call:
            return False, "call not found"
        if call.device_id and call.device_id != device_id:
            return False, "call not found"

        service = sip_mod.sip_service
        if not service:
            return False, "SIP service unavailable"

        domain = service._cfg["domain"]
        port = service._cfg["port"]

        try:
            await self._run_on_sip_thread(
                lambda: call.sip_call.blind_transfer(dest, domain, port)
            )
            return True, ""
        except Exception as exc:
            logger.exception("Failed to transfer call %s to %s", call_id, dest)
            return False, str(exc)

    async def _run_on_sip_thread(self, fn) -> None:
        from app import sip_service as sip_mod

        service = sip_mod.sip_service
        if not service:
            fn()
            return
        await asyncio.to_thread(service.run_sync, fn)


def _make_outgoing_call(
    call_id: str, device_id: str, caller_ext: str, dest: str
) -> None:
    from app import sip_service as sip_mod

    service = sip_mod.sip_service
    if not service:
        raise RuntimeError("SIP service is not running")
    service.make_outgoing_call(call_id, device_id, caller_ext, dest)


call_manager = CallManager()
