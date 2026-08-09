from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.branding import normalize_organization_name
from app.database import get_db
from app.models import ensure_gateway_branding, get_organization_name
from app.schemas import BrandingOut, BrandingUpdate

public_router = APIRouter()
admin_router = APIRouter()


@public_router.get("", response_model=BrandingOut)
async def get_public_branding(db: AsyncSession = Depends(get_db)) -> BrandingOut:
    return BrandingOut(organization_name=await get_organization_name(db))


@admin_router.get("", response_model=BrandingOut)
async def get_admin_branding(db: AsyncSession = Depends(get_db)) -> BrandingOut:
    return BrandingOut(organization_name=await get_organization_name(db))


@admin_router.put("", response_model=BrandingOut)
async def update_branding(
    data: BrandingUpdate,
    db: AsyncSession = Depends(get_db),
) -> BrandingOut:
    row = await ensure_gateway_branding(db)
    row.organization_name = normalize_organization_name(data.organization_name)
    await db.commit()
    await db.refresh(row)
    return BrandingOut(organization_name=row.organization_name)
