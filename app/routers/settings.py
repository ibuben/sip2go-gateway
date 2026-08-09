from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as env
from app.database import get_db
from app.gateway_settings import load as load_gateway
from app.gateway_settings import save as save_gateway
from app.models import SipConfig
from app.push_config import configure_push_service
from app.push_service import push_service
from app.schemas import (
    GatewaySettingsOut,
    GatewaySettingsUpdate,
    SipConfigOut,
    SipConfigUpdate,
    SystemInfoOut,
)

router = APIRouter()


async def _sip_row(db: AsyncSession) -> SipConfig | None:
    result = await db.execute(select(SipConfig).limit(1))
    return result.scalar_one_or_none()


def _sip_out(cfg: SipConfig | None, source: str) -> SipConfigOut:
    if cfg:
        return SipConfigOut(
            domain=cfg.domain,
            username=cfg.username,
            password=cfg.password,
            registrar=cfg.registrar,
            port=cfg.port,
            auth_mode=getattr(cfg, "auth_mode", None) or env.sip_auth_mode,
            sip_register=bool(getattr(cfg, "register", False)),
            source=source,
        )
    return SipConfigOut(
        domain=env.sip_domain,
        username=env.sip_username,
        password=env.sip_password,
        registrar=env.sip_registrar,
        port=env.sip_port,
        auth_mode=env.sip_auth_mode,
        sip_register=env.sip_register,
        source="env",
    )


def _gateway_out(runtime) -> GatewaySettingsOut:
    creds = env.firebase_credentials_file
    return GatewaySettingsOut(
        public_url=runtime.public_url,
        call_hold_seconds=runtime.call_hold_seconds,
        call_reconnect_seconds=runtime.call_reconnect_seconds,
        firebase_project_id=runtime.firebase_project_id,
        ws_device_path=runtime.ws_device_path,
        ws_url=runtime.public_ws_url(),
        push_enabled=push_service.enabled,
        push_mode=push_service.mode,
        push_relay_url=runtime.push_relay_url,
        push_relay_api_key=runtime.push_relay_api_key,
        firebase_credentials_file=creds,
    )


@router.get("/sip", response_model=SipConfigOut)
async def get_sip_config(db: AsyncSession = Depends(get_db)) -> SipConfigOut:
    cfg = await _sip_row(db)
    return _sip_out(cfg, "db" if cfg else "env")


@router.put("/sip")
async def update_sip_config(data: SipConfigUpdate, db: AsyncSession = Depends(get_db)):
    cfg = await _sip_row(db)
    payload = data.model_dump()
    payload["register"] = payload.pop("sip_register")
    if not cfg:
        cfg = SipConfig(**payload)
        db.add(cfg)
    else:
        for key, value in payload.items():
            setattr(cfg, key, value)
    await db.commit()
    await db.refresh(cfg)

    from app import sip_service as sip_mod

    if sip_mod.sip_service:
        sip_mod.sip_service.reload(**payload)

    return {"ok": True}


@router.get("/gateway", response_model=GatewaySettingsOut)
async def get_gateway_settings(db: AsyncSession = Depends(get_db)) -> GatewaySettingsOut:
    runtime = await load_gateway(db)
    configure_push_service()
    return _gateway_out(runtime)


@router.put("/gateway", response_model=GatewaySettingsOut)
async def update_gateway_settings(
    data: GatewaySettingsUpdate,
    db: AsyncSession = Depends(get_db),
) -> GatewaySettingsOut:
    payload = data.model_dump()
    if payload.get("push_relay_api_key") is None:
        payload.pop("push_relay_api_key", None)
    else:
        payload["push_relay_api_key"] = str(payload.get("push_relay_api_key") or "").strip()
    runtime = await save_gateway(db, payload)
    configure_push_service()
    return _gateway_out(runtime)


@router.get("/system", response_model=SystemInfoOut)
async def get_system_info() -> SystemInfoOut:
    creds = env.firebase_credentials_file
    configure_push_service()
    return SystemInfoOut(
        web_host=env.web_host,
        web_port=env.web_port,
        database_url=env.database_url,
        firebase_credentials_file=creds,
        admin_username=env.admin_username,
        push_enabled=push_service.enabled,
        push_mode=push_service.mode,
    )
