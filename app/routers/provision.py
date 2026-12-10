import base64
import io
import json
import logging
import secrets
from datetime import datetime, timezone
from urllib.parse import quote

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.gateway_settings import get as gateway_get
from app.database import SessionLocal, get_db
from app.models import EndpointMapping, get_organization_name, ProvisionCode
from app.schemas import ProvisionClaimIn, ProvisionClaimOut, ProvisionQrOut
from app.version import version_string

logger = logging.getLogger(__name__)

router = APIRouter()
web_router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["app_version"] = version_string()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _build_qr_payload(server: str, code: str) -> str:
    return json.dumps({"v": 1, "s": server, "c": code}, separators=(",", ":"))


def _build_provision_app_link(server: str, code: str) -> str:
    return f"sip2go://setup?s={quote(server, safe='')}&c={quote(code, safe='')}"


def _build_setup_url(server: str, code: str) -> str:
    return f"{server.rstrip('/')}/sip2go/setup?c={quote(code, safe='')}"


def _render_qr_png_base64(payload: str) -> str:
    image = qrcode.make(payload, box_size=8, border=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


async def create_provision_code(
    mapping_id: int,
    db: AsyncSession,
) -> ProvisionQrOut:
    mapping = await db.get(EndpointMapping, mapping_id)
    if not mapping:
        raise HTTPException(status_code=404, detail="Mapping not found")
    if not mapping.enabled:
        raise HTTPException(status_code=400, detail="Device is disabled")

    now = _utcnow()
    code = secrets.token_urlsafe(32)

    await db.execute(
        delete(ProvisionCode).where(
            ProvisionCode.mapping_id == mapping_id,
            ProvisionCode.claimed_at.is_(None),
        )
    )

    item = ProvisionCode(
        mapping_id=mapping_id,
        code=code,
        expires_at=now,
        created_at=now,
    )
    db.add(item)
    await db.commit()

    server = gateway_get().public_http_base()
    ws_url = gateway_get().public_ws_url()
    payload = _build_qr_payload(server, code)
    setup_url = _build_setup_url(server, code)
    provision_link = _build_provision_app_link(server, code)
    logger.info("Provision code created for endpoint %s", mapping.endpoint_number)
    return ProvisionQrOut(
        code=code,
        server=server,
        ws_url=ws_url,
        qr_payload=payload,
        qr_png_base64=_render_qr_png_base64(payload),
        setup_url=setup_url,
        provision_link=provision_link,
        endpoint_number=mapping.endpoint_number,
        name=mapping.name,
    )


@router.post("/claim", response_model=ProvisionClaimOut)
async def claim_provision_code(
    body: ProvisionClaimIn,
    db: AsyncSession = Depends(get_db),
) -> ProvisionClaimOut:
    code = body.code.strip()
    if not code:
        raise HTTPException(status_code=400, detail="Code required")

    now = _utcnow()
    result = await db.execute(
        update(ProvisionCode)
        .where(
            ProvisionCode.code == code,
            ProvisionCode.claimed_at.is_(None),
        )
        .values(claimed_at=now)
    )
    if result.rowcount != 1:
        raise HTTPException(
            status_code=410,
            detail="QR code already used",
        )
    await db.commit()

    provision = (
        await db.execute(
            select(ProvisionCode)
            .options(selectinload(ProvisionCode.mapping))
            .where(ProvisionCode.code == code)
        )
    ).scalar_one()

    mapping = provision.mapping
    if not mapping or not mapping.enabled:
        raise HTTPException(status_code=410, detail="Device is no longer available")

    logger.info("Provision code claimed for endpoint %s", mapping.endpoint_number)
    async with SessionLocal() as db_session:
        organization_name = await get_organization_name(db_session)
    return ProvisionClaimOut(
        ws_url=gateway_get().public_ws_url(),
        device_id=mapping.device_id,
        device_token=mapping.device_token,
        endpoint_number=mapping.endpoint_number,
        name=mapping.name,
        organization_name=organization_name,
    )


@web_router.get("/sip2go/setup", response_class=HTMLResponse)
async def provision_setup_page(request: Request, c: str = "") -> HTMLResponse:
    code = c.strip()
    server = gateway_get().public_http_base()
    provision_link = _build_provision_app_link(server, code) if code else ""
    return templates.TemplateResponse(
        request,
        "provision_setup.html",
        {
            "request": request,
            "provision_link": provision_link,
            "has_code": bool(code),
        },
    )
