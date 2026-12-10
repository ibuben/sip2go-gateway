import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.auth import auth_middleware
from app.call_manager import call_manager
from app.config import settings
from app.gateway_settings import get as gateway_get
from app.gateway_settings import load as load_gateway_settings
from app.database import SessionLocal, init_db
from app.device_manager import device_manager
from app.models import EndpointMapping, SipConfig
from app.pending_call import pending_call_manager
from app.push_config import configure_push_service
from app.push_service import push_service
from app.routers import branding, device, mappings, provision, settings as settings_router
from app.sip_service import SipService
from app import sip_service as sip_mod
from app.ws_handler import router as ws_router
from app.version import version_info, version_string

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def handle_incoming_call(call) -> None:
    async with SessionLocal() as session:
        result = await session.execute(
            select(EndpointMapping).where(
                EndpointMapping.endpoint_number == call.called,
                EndpointMapping.enabled.is_(True),
            )
        )
        mapping = result.scalar_one_or_none()

    if not mapping:
        logger.warning("No mapping for endpoint %s", call.called)
        await call_manager.reject(call.call_id, "")
        return

    call.device_id = mapping.device_id
    if call.sip_call:
        call.sip_call.set_device_id(mapping.device_id)

    dev = device_manager.get(mapping.device_id)
    if dev and dev.active_call_id:
        logger.warning("Device %s is busy, rejecting %s", mapping.device_id, call.called)
        await call_manager.reject(call.call_id, mapping.device_id)
        return

    pending_call_manager.track(call.call_id)
    try:
        if not await call_manager.send_ringing(call.call_id):
            logger.warning("Could not send SIP 180 for call %s", call.call_id)
            await call_manager.reject(call.call_id, mapping.device_id)
            return

        logger.info(
            "Holding call %s for device %s up to %ss",
            call.call_id[:8],
            mapping.device_id[:8],
            gateway_get().call_hold_seconds,
        )

        if not device_manager.is_online(mapping.device_id):
            if not mapping.fcm_token:
                logger.warning(
                    "Push wake skipped for %s: no FCM token on endpoint %s",
                    mapping.device_id[:8],
                    mapping.endpoint_number,
                )
            elif not push_service.enabled:
                logger.warning(
                    "Push wake skipped for %s: push not configured",
                    mapping.device_id[:8],
                )
            else:
                sent = await push_service.send_incoming_wake(
                    mapping.fcm_token,
                    call.call_id,
                    call.caller,
                    call.called,
                )
                if not sent:
                    logger.warning(
                        "Push wake failed for call %s device %s",
                        call.call_id[:8],
                        mapping.device_id[:8],
                    )
        else:
            logger.info(
                "Push wake skipped for call %s: device %s is online",
                call.call_id[:8],
                mapping.device_id[:8],
            )

        outcome = await pending_call_manager.wait_for_device(
            mapping.device_id,
            call.call_id,
            float(gateway_get().call_hold_seconds),
            device_manager.is_online,
            device_manager.wait_for_online,
        )

        if outcome == "cancelled":
            logger.info(
                "Call %s ended while waiting for device (%s)",
                call.call_id[:8],
                pending_call_manager.cancel_reason(call.call_id),
            )
            return

        if outcome == "timeout":
            logger.warning(
                "Device %s did not connect within %ss for call %s",
                mapping.device_id,
                gateway_get().call_hold_seconds,
                call.call_id[:8],
            )
            await call_manager.reject(call.call_id, mapping.device_id)
            return

        delivered = await device_manager.deliver_incoming_call(
            mapping.device_id,
            call.call_id,
            call.caller,
            call.called,
        )
        if not delivered:
            await call_manager.reject(call.call_id, mapping.device_id)
    finally:
        pending_call_manager.cleanup(call.call_id)


async def _load_sip_config() -> dict:
    async with SessionLocal() as session:
        result = await session.execute(select(SipConfig).limit(1))
        cfg = result.scalar_one_or_none()
    if cfg:
        return {
            "domain": cfg.domain,
            "username": cfg.username,
            "password": cfg.password or "",
            "registrar": cfg.registrar or "",
            "port": cfg.port,
            "auth_mode": getattr(cfg, "auth_mode", None) or settings.sip_auth_mode,
            "register": getattr(cfg, "register", False),
        }
    return {
        "domain": settings.sip_domain,
        "username": settings.sip_username,
        "password": settings.sip_password,
        "registrar": settings.sip_registrar,
        "port": settings.sip_port,
        "auth_mode": settings.sip_auth_mode,
        "register": settings.sip_register,
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with SessionLocal() as session:
        await load_gateway_settings(session)

    loop = asyncio.get_running_loop()
    call_manager.set_loop(loop)
    device_manager.set_loop(loop)
    call_manager.on_incoming(handle_incoming_call)
    configure_push_service()

    sip_cfg = await _load_sip_config()
    sip_mod.sip_service = SipService(**sip_cfg)
    sip_mod.sip_service.start()

    ws_url = gateway_get().public_ws_url()
    logger.info("SIP2GO version %s", version_string())
    logger.info("SIP2GO started on http://%s:%s", settings.web_host, settings.web_port)
    logger.info("Device WebSocket: %s (TLS via reverse proxy)", ws_url)
    if push_service.enabled:
        logger.info(
            "Push wake enabled (%s, %ss hold)",
            push_service.mode,
            gateway_get().call_hold_seconds,
        )
    else:
        logger.warning(
            "Push wake disabled — set FIREBASE_CREDENTIALS_FILE or PUSH_RELAY_URL in .env"
        )
    logger.info("Call reconnect grace: %ss", gateway_get().call_reconnect_seconds)

    yield

    if sip_mod.sip_service:
        sip_mod.sip_service.stop()


app = FastAPI(title="SIP2GO", description="SIP to Android gateway (TLS + Opus)", lifespan=lifespan)
app.middleware("http")(auth_middleware)
app.include_router(mappings.router, prefix="/api/mappings", tags=["mappings"])
app.include_router(provision.router, prefix="/api/provision", tags=["provision"])
app.include_router(branding.public_router, prefix="/api/branding", tags=["branding"])
app.include_router(branding.admin_router, prefix="/api/settings/branding", tags=["branding"])
app.include_router(settings_router.router, prefix="/api/settings", tags=["settings"])
app.include_router(device.router, prefix="/api/device", tags=["device"])
app.include_router(mappings.web_router, tags=["web"])
app.include_router(provision.web_router, tags=["web"])
app.include_router(ws_router, tags=["websocket"])


@app.get("/api/version", tags=["system"])
async def get_version() -> dict[str, str]:
    return version_info()
app.mount("/static", StaticFiles(directory="app/static"), name="static")
