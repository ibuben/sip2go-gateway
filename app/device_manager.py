import asyncio
import logging
from dataclasses import dataclass, field

from fastapi import WebSocket

from app.protocol import MsgType, ctrl, pack_audio

logger = logging.getLogger(__name__)


@dataclass
class DeviceSession:
    device_id: str
    websocket: WebSocket
    active_call_id: str | None = None
    outgoing_ringing: bool = False
    _send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send_control(self, payload: dict) -> None:
        async with self._send_lock:
            await self.websocket.send_json(payload)

    async def send_audio(self, call_id: str, opus_payload: bytes) -> None:
        async with self._send_lock:
            await self.websocket.send_bytes(pack_audio(call_id, opus_payload))


class DeviceManager:
    def __init__(self) -> None:
        self._sessions: dict[str, DeviceSession] = {}
        self._online_events: dict[str, asyncio.Event] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _online_event(self, device_id: str) -> asyncio.Event:
        event = self._online_events.get(device_id)
        if event is None:
            event = asyncio.Event()
            self._online_events[device_id] = event
        return event

    def register(self, device_id: str, websocket: WebSocket) -> DeviceSession:
        if device_id in self._sessions:
            logger.info("Replacing existing connection for device %s", device_id)
        session = DeviceSession(device_id=device_id, websocket=websocket)
        self._sessions[device_id] = session
        self._online_event(device_id).set()
        logger.info("Device connected: %s", device_id)
        return session

    def unregister(self, device_id: str) -> None:
        if device_id in self._sessions:
            del self._sessions[device_id]
            self._online_events[device_id] = asyncio.Event()
            logger.info("Device disconnected: %s", device_id)

    def get(self, device_id: str) -> DeviceSession | None:
        return self._sessions.get(device_id)

    def is_online(self, device_id: str) -> bool:
        return device_id in self._sessions

    async def wait_for_online(self, device_id: str, timeout: float) -> None:
        if self.is_online(device_id):
            return
        event = self._online_event(device_id)
        await asyncio.wait_for(event.wait(), timeout=timeout)

    def _schedule(self, coro) -> None:
        if not self._loop:
            logger.error("Event loop is not set on DeviceManager")
            return
        asyncio.run_coroutine_threadsafe(coro, self._loop)

    async def deliver_incoming_call(
        self, device_id: str, call_id: str, caller: str, called: str
    ) -> bool:
        session = self.get(device_id)
        if not session:
            return False
        if session.active_call_id and session.active_call_id != call_id:
            return False
        session.active_call_id = call_id
        try:
            await session.send_control(
                ctrl(
                    MsgType.INCOMING_CALL,
                    call_id=call_id,
                    caller=caller,
                    called=called,
                )
            )
            return True
        except Exception:
            logger.exception("Failed to deliver incoming call %s to %s", call_id, device_id)
            return False

    def notify_incoming_call(
        self, device_id: str, call_id: str, caller: str, called: str
    ) -> bool:
        session = self.get(device_id)
        if not session:
            return False
        session.active_call_id = call_id
        self._schedule(
            self.deliver_incoming_call(device_id, call_id, caller, called)
        )
        return True

    def notify_call_ringing(self, device_id: str, call_id: str) -> None:
        session = self.get(device_id)
        if session:
            session.outgoing_ringing = True
            self._schedule(
                session.send_control(ctrl(MsgType.CALL_RINGING, call_id=call_id))
            )

    def notify_dialing(
        self, device_id: str, call_id: str, number: str, caller: str
    ) -> None:
        session = self.get(device_id)
        if not session:
            return
        session.active_call_id = call_id
        self._schedule(
            session.send_control(
                ctrl(
                    MsgType.DIALING,
                    call_id=call_id,
                    number=number,
                    caller=caller,
                )
            )
        )

    def notify_call_accepted(self, device_id: str, call_id: str) -> None:
        session = self.get(device_id)
        if session:
            session.outgoing_ringing = False
            self._schedule(
                session.send_control(ctrl(MsgType.CALL_ACCEPTED, call_id=call_id))
            )

    def notify_call_hold_changed(
        self, device_id: str, call_id: str, held: bool
    ) -> None:
        session = self.get(device_id)
        if session:
            self._schedule(
                session.send_control(
                    ctrl(
                        MsgType.CALL_HOLD_CHANGED,
                        call_id=call_id,
                        held=held,
                    )
                )
            )

    def notify_call_ended(self, device_id: str, call_id: str, reason: str = "") -> None:
        session = self.get(device_id)
        if session:
            if session.active_call_id == call_id:
                session.active_call_id = None
            session.outgoing_ringing = False
            self._schedule(
                session.send_control(
                    ctrl(MsgType.CALL_ENDED, call_id=call_id, reason=reason)
                )
            )

    async def resync_active_call(self, device_id: str) -> None:
        from app.audio_bridge import get_bridge
        from app.call_manager import call_manager

        call = call_manager.get_call_for_device(device_id)
        session = self.get(device_id)
        if not call or not session:
            return

        session.active_call_id = call.call_id
        if get_bridge(call.call_id):
            state = "active"
        elif call.outgoing:
            state = "ringing" if session.outgoing_ringing else "outgoing"
        else:
            state = "incoming"

        logger.info(
            "Resyncing call %s to device %s (state=%s)",
            call.call_id[:8],
            device_id[:8],
            state,
        )
        await session.send_control(
            ctrl(
                MsgType.CALL_RESYNC,
                call_id=call.call_id,
                caller=call.caller,
                called=call.called,
                outgoing=call.outgoing,
                state=state,
                held=call.held,
            )
        )

    def send_audio_to_device(self, device_id: str, call_id: str, opus: bytes) -> None:
        session = self.get(device_id)
        if not session or session.active_call_id != call_id:
            return
        self._schedule(session.send_audio(call_id, opus))


device_manager = DeviceManager()
