import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.database import SessionLocal
from app.models import EndpointMapping

logger = logging.getLogger(__name__)
router = APIRouter()


class PushTokenUpdate(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=36)
    token: str = Field(..., min_length=1, max_length=64)
    fcm_token: str = Field(..., min_length=1, max_length=512)


@router.post("/push-token")
async def update_push_token(body: PushTokenUpdate) -> dict:
    import secrets

    async with SessionLocal() as session:
        result = await session.execute(
            select(EndpointMapping).where(
                EndpointMapping.device_id == body.device_id,
                EndpointMapping.enabled.is_(True),
            )
        )
        mapping = result.scalar_one_or_none()
        if not mapping or not secrets.compare_digest(mapping.device_token, body.token):
            raise HTTPException(status_code=403, detail="invalid credentials")
        mapping.fcm_token = body.fcm_token.strip()
        await session.commit()
    logger.info("FCM token updated for device %s", body.device_id)
    return {"ok": True}
