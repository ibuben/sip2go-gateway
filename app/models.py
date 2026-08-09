import logging
import secrets
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class EndpointMapping(Base):
    __tablename__ = "endpoint_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    endpoint_number: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    device_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    device_token: Mapped[str] = mapped_column(String(64))
    fcm_token: Mapped[str] = mapped_column(String(512), default="")
    name: Mapped[str] = mapped_column(String(128), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class ProvisionCode(Base):
    __tablename__ = "provision_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mapping_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("endpoint_mappings.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    mapping: Mapped["EndpointMapping"] = relationship("EndpointMapping")


class SipConfig(Base):
    __tablename__ = "sip_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    domain: Mapped[str] = mapped_column(String(128))
    username: Mapped[str] = mapped_column(String(64), default="sip2go")
    password: Mapped[str] = mapped_column(String(128), default="")
    registrar: Mapped[str] = mapped_column(String(256), default="")
    port: Mapped[int] = mapped_column(Integer, default=5060)
    auth_mode: Mapped[str] = mapped_column(String(16), default="ip")
    register: Mapped[bool] = mapped_column(Boolean, default=False)


class GatewayBranding(Base):
    __tablename__ = "gateway_branding"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_name: Mapped[str] = mapped_column(String(16), default="sip2go")


class GatewaySettings(Base):
    __tablename__ = "gateway_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_url: Mapped[str] = mapped_column(String(256), default="")
    call_hold_seconds: Mapped[int] = mapped_column(Integer, default=30)
    call_reconnect_seconds: Mapped[int] = mapped_column(Integer, default=10)
    provision_ttl_seconds: Mapped[int] = mapped_column(Integer, default=600)
    firebase_project_id: Mapped[str] = mapped_column(String(128), default="")
    ws_device_path: Mapped[str] = mapped_column(String(64), default="/ws/device")
    push_relay_url: Mapped[str] = mapped_column(String(256), default="https://my.s2g.uz")
    push_relay_api_key: Mapped[str] = mapped_column(String(128), default="")


async def get_organization_name(session) -> str:
    from app.branding import DEFAULT_ORGANIZATION_NAME, normalize_organization_name

    result = await session.execute(select(GatewayBranding).limit(1))
    row = result.scalar_one_or_none()
    if not row:
        return DEFAULT_ORGANIZATION_NAME
    return normalize_organization_name(row.organization_name)


async def ensure_gateway_branding(session) -> GatewayBranding:
    from app.branding import DEFAULT_ORGANIZATION_NAME

    result = await session.execute(select(GatewayBranding).limit(1))
    row = result.scalar_one_or_none()
    if row:
        return row
    row = GatewayBranding(organization_name=DEFAULT_ORGANIZATION_NAME)
    session.add(row)
    await session.flush()
    return row


def new_device_credentials() -> tuple[str, str]:
    return str(uuid.uuid4()), secrets.token_urlsafe(24)


async def migrate_schema(conn) -> None:
    """Apply lightweight SQLite schema upgrades."""
    result = await conn.execute(text("PRAGMA table_info(endpoint_mappings)"))
    columns = {row[1] for row in result.fetchall()}
    if columns and "device_id" not in columns and "chat_id" in columns:
        logger.info("Migrating endpoint_mappings: chat_id -> device_id")
        await conn.execute(
            text("ALTER TABLE endpoint_mappings RENAME COLUMN chat_id TO device_id")
        )
        await conn.execute(
            text(
                "ALTER TABLE endpoint_mappings ADD COLUMN device_token VARCHAR(64) DEFAULT ''"
            )
        )
        await conn.execute(
            text("UPDATE endpoint_mappings SET device_token = device_id WHERE device_token = ''")
        )

    sip_cols = await conn.execute(text("PRAGMA table_info(sip_config)"))
    sip_columns = {row[1] for row in sip_cols.fetchall()}
    if sip_columns and "auth_mode" not in sip_columns:
        logger.info("Migrating sip_config: add auth_mode, register")
        await conn.execute(
            text("ALTER TABLE sip_config ADD COLUMN auth_mode VARCHAR(16) DEFAULT 'ip'")
        )
    if sip_columns and "register" not in sip_columns:
        await conn.execute(
            text("ALTER TABLE sip_config ADD COLUMN register BOOLEAN DEFAULT 0")
        )

    mapping_cols = await conn.execute(text("PRAGMA table_info(endpoint_mappings)"))
    mapping_columns = {row[1] for row in mapping_cols.fetchall()}
    if mapping_columns and "fcm_token" not in mapping_columns:
        logger.info("Migrating endpoint_mappings: add fcm_token")
        await conn.execute(
            text("ALTER TABLE endpoint_mappings ADD COLUMN fcm_token VARCHAR(512) DEFAULT ''")
        )

    branding_cols = await conn.execute(text("PRAGMA table_info(gateway_branding)"))
    branding_columns = {row[1] for row in branding_cols.fetchall()}
    if not branding_columns:
        logger.info("Creating gateway_branding table via metadata if needed")

    gateway_cols = await conn.execute(text("PRAGMA table_info(gateway_settings)"))
    gateway_columns = {row[1] for row in gateway_cols.fetchall()}
    if gateway_columns and "push_relay_url" not in gateway_columns:
        logger.info("Migrating gateway_settings: add push_relay_url")
        await conn.execute(
            text("ALTER TABLE gateway_settings ADD COLUMN push_relay_url VARCHAR(256) DEFAULT ''")
        )
    if gateway_columns and "push_relay_api_key" not in gateway_columns:
        logger.info("Migrating gateway_settings: add push_relay_api_key")
        await conn.execute(
            text("ALTER TABLE gateway_settings ADD COLUMN push_relay_api_key VARCHAR(128) DEFAULT ''")
        )
