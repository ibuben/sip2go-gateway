import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as env
from app.models import GatewaySettings

logger = logging.getLogger(__name__)


@dataclass
class GatewayRuntime:
    public_url: str
    call_hold_seconds: int
    call_reconnect_seconds: int
    firebase_project_id: str
    ws_device_path: str
    push_relay_url: str = "https://my.s2g.uz"
    push_relay_api_key: str = ""

    def public_http_base(self) -> str:
        base = (self.public_url or "").strip().rstrip("/")
        if base:
            return base
        return f"http://{env.web_host}:{env.web_port}"

    def public_ws_url(self) -> str:
        http = self.public_http_base()
        path = (
            self.ws_device_path
            if self.ws_device_path.startswith("/")
            else f"/{self.ws_device_path}"
        )
        if http.startswith("https://"):
            return "wss://" + http[len("https://") :] + path
        if http.startswith("http://"):
            return "ws://" + http[len("http://") :] + path
        return f"wss://{http}{path}"


_runtime: GatewayRuntime | None = None


def from_env() -> GatewayRuntime:
    return GatewayRuntime(
        public_url=env.public_url,
        call_hold_seconds=env.call_hold_seconds,
        call_reconnect_seconds=env.call_reconnect_seconds,
        firebase_project_id=env.firebase_project_id,
        ws_device_path=env.ws_device_path,
        push_relay_url=env.push_relay_url,
        push_relay_api_key=env.push_relay_api_key,
    )


def get() -> GatewayRuntime:
    global _runtime
    if _runtime is None:
        _runtime = from_env()
    return _runtime


def set_runtime(value: GatewayRuntime) -> None:
    global _runtime
    _runtime = value


async def ensure_row(session: AsyncSession) -> GatewaySettings:
    result = await session.execute(select(GatewaySettings).limit(1))
    row = result.scalar_one_or_none()
    if row:
        return row
    row = GatewaySettings(
        public_url=env.public_url,
        call_hold_seconds=env.call_hold_seconds,
        call_reconnect_seconds=env.call_reconnect_seconds,
        firebase_project_id=env.firebase_project_id,
        ws_device_path=env.ws_device_path,
        push_relay_url=env.push_relay_url,
        push_relay_api_key=env.push_relay_api_key,
    )
    session.add(row)
    await session.flush()
    return row


def row_to_runtime(row: GatewaySettings) -> GatewayRuntime:
    return GatewayRuntime(
        public_url=row.public_url or env.public_url,
        call_hold_seconds=row.call_hold_seconds or env.call_hold_seconds,
        call_reconnect_seconds=row.call_reconnect_seconds or env.call_reconnect_seconds,
        firebase_project_id=row.firebase_project_id or env.firebase_project_id,
        ws_device_path=row.ws_device_path or env.ws_device_path,
        push_relay_url=row.push_relay_url or env.push_relay_url,
        push_relay_api_key=row.push_relay_api_key or env.push_relay_api_key,
    )


async def load(session: AsyncSession) -> GatewayRuntime:
    row = await ensure_row(session)
    runtime = row_to_runtime(row)
    set_runtime(runtime)
    return runtime


async def save(session: AsyncSession, data: dict) -> GatewayRuntime:
    row = await ensure_row(session)
    for key, value in data.items():
        setattr(row, key, value)
    await session.commit()
    await session.refresh(row)
    runtime = row_to_runtime(row)
    set_runtime(runtime)
    logger.info("Gateway settings updated from web UI")
    return runtime
