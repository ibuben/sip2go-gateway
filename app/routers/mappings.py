import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.i18n import template_context
from app.database import get_db
from app.gateway_settings import get as gateway_get
from app.models import EndpointMapping, get_organization_name, new_device_credentials
from app.schemas import MappingCreate, MappingOut, MappingUpdate, ProvisionQrOut
from app.routers.provision import create_provision_code
from app.version import version_string

router = APIRouter()
web_router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
templates.env.globals["app_version"] = version_string()


@web_router.get("/", response_class=HTMLResponse)
async def index(request: Request, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(EndpointMapping).order_by(EndpointMapping.endpoint_number)
    )
    mappings = result.scalars().all()
    organization_name = await get_organization_name(db)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "request": request,
            "mappings": mappings,
            "ws_url": gateway_get().public_ws_url(),
            "public_url": gateway_get().public_http_base(),
            "organization_name": organization_name,
            **template_context(request),
        },
    )


@router.get("", response_model=list[MappingOut])
async def list_mappings(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(EndpointMapping).order_by(EndpointMapping.endpoint_number))
    return result.scalars().all()


@router.post("", response_model=MappingOut, status_code=201)
async def create_mapping(data: MappingCreate, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(
        select(EndpointMapping).where(EndpointMapping.endpoint_number == data.endpoint_number)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Mapping for this endpoint already exists")

    device_id, device_token = new_device_credentials()
    item = EndpointMapping(
        endpoint_number=data.endpoint_number,
        device_id=device_id,
        device_token=device_token,
        name=data.name,
        enabled=data.enabled,
    )
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.put("/{mapping_id}", response_model=MappingOut)
async def update_mapping(
    mapping_id: int,
    data: MappingUpdate,
    db: AsyncSession = Depends(get_db),
):
    item = await db.get(EndpointMapping, mapping_id)
    if not item:
        raise HTTPException(status_code=404, detail="Mapping not found")

    payload = data.model_dump(exclude_unset=True)
    if "endpoint_number" in payload and payload["endpoint_number"] != item.endpoint_number:
        existing = await db.execute(
            select(EndpointMapping).where(
                EndpointMapping.endpoint_number == payload["endpoint_number"],
                EndpointMapping.id != mapping_id,
            )
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Mapping for this endpoint already exists")

    for key, value in payload.items():
        setattr(item, key, value)
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/{mapping_id}/rotate-token", response_model=MappingOut)
async def rotate_token(mapping_id: int, db: AsyncSession = Depends(get_db)):
    item = await db.get(EndpointMapping, mapping_id)
    if not item:
        raise HTTPException(status_code=404, detail="Mapping not found")
    item.device_token = secrets.token_urlsafe(24)
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/{mapping_id}/provision-qr", response_model=ProvisionQrOut)
async def create_mapping_provision_qr(
    mapping_id: int,
    db: AsyncSession = Depends(get_db),
):
    return await create_provision_code(mapping_id, db)


@router.delete("/{mapping_id}", status_code=204)
async def delete_mapping(mapping_id: int, db: AsyncSession = Depends(get_db)):
    item = await db.get(EndpointMapping, mapping_id)
    if not item:
        raise HTTPException(status_code=404, detail="Mapping not found")
    await db.delete(item)
    await db.commit()
