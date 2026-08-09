import asyncio
import logging

from app.call_manager import call_manager
from app.gateway_settings import get as gateway_get
from app.device_manager import device_manager
from app.protocol import MsgType, ctrl

logger = logging.getLogger(__name__)


class ReconnectGraceManager:
    """Hang up SIP if the device WebSocket stays offline during an active call."""

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}
        self._pending_ended: dict[str, tuple[str, str]] = {}

    def cancel(self, device_id: str) -> None:
        task = self._tasks.pop(device_id, None)
        if task and not task.done():
            task.cancel()

    async def on_device_offline(self, device_id: str) -> None:
        call = call_manager.get_call_for_device(device_id)
        if not call:
            return
        self.cancel(device_id)
        logger.info(
            "Device %s offline during call %s — reconnect grace %ss",
            device_id[:8],
            call.call_id[:8],
            gateway_get().call_reconnect_seconds,
        )
        self._tasks[device_id] = asyncio.create_task(
            self._expire(device_id, call.call_id)
        )

    async def on_device_online(self, device_id: str) -> None:
        self.cancel(device_id)

    async def deliver_pending_ended(self, device_id: str) -> None:
        pending = self._pending_ended.pop(device_id, None)
        if not pending:
            return
        call_id, reason = pending
        session = device_manager.get(device_id)
        if not session:
            self._pending_ended[device_id] = (call_id, reason)
            return
        logger.info(
            "Delivering missed call_ended to device %s (call %s, %s)",
            device_id[:8],
            call_id[:8],
            reason,
        )
        await session.send_control(
            ctrl(MsgType.CALL_ENDED, call_id=call_id, reason=reason)
        )

    async def _expire(self, device_id: str, call_id: str) -> None:
        try:
            await asyncio.sleep(float(gateway_get().call_reconnect_seconds))
            call = call_manager.get_call(call_id)
            if not call or call.device_id != device_id:
                return
            logger.warning(
                "Call %s: device %s did not reconnect within %ss — hanging up SIP",
                call_id[:8],
                device_id[:8],
                gateway_get().call_reconnect_seconds,
            )
            await call_manager.hangup(call_id, device_id)
            self._pending_ended[device_id] = (call_id, "reconnect_timeout")
            device_manager.notify_call_ended(
                device_id, call_id, reason="reconnect_timeout"
            )
        except asyncio.CancelledError:
            pass
        finally:
            self._tasks.pop(device_id, None)


reconnect_grace = ReconnectGraceManager()
