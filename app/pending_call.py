import asyncio
import logging
import time

logger = logging.getLogger(__name__)


class PendingCallManager:
    """Track incoming calls waiting for device WebSocket (push wake window)."""

    def __init__(self) -> None:
        self._cancelled: dict[str, str] = {}
        self._cancel_events: dict[str, asyncio.Event] = {}

    def track(self, call_id: str) -> None:
        self._cancel_events[call_id] = asyncio.Event()

    def cancel(self, call_id: str, reason: str = "remote_hangup") -> None:
        if call_id in self._cancelled:
            return
        self._cancelled[call_id] = reason
        event = self._cancel_events.get(call_id)
        if event:
            event.set()
        logger.info("Pending call %s cancelled (%s)", call_id[:8], reason)

    def cancel_reason(self, call_id: str) -> str | None:
        return self._cancelled.get(call_id)

    def cleanup(self, call_id: str) -> None:
        self._cancelled.pop(call_id, None)
        self._cancel_events.pop(call_id, None)

    async def wait_for_device(
        self,
        device_id: str,
        call_id: str,
        timeout: float,
        is_online,
        wait_for_online,
    ) -> str:
        """Return 'online', 'timeout', or 'cancelled'."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            reason = self.cancel_reason(call_id)
            if reason:
                return "cancelled"
            if is_online(device_id):
                return "online"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                await wait_for_online(device_id, min(0.25, remaining))
            except asyncio.TimeoutError:
                pass

        if self.cancel_reason(call_id):
            return "cancelled"
        if is_online(device_id):
            return "online"
        return "timeout"


pending_call_manager = PendingCallManager()
