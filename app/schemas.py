from pydantic import BaseModel, Field, field_validator
import re


class MappingCreate(BaseModel):
    endpoint_number: str = Field(..., min_length=1, max_length=64)
    name: str = ""
    enabled: bool = True

    @field_validator("endpoint_number")
    @classmethod
    def endpoint_digits_only(cls, v: str) -> str:
        v = v.strip()
        if not v.isdigit():
            raise ValueError("endpoint_digits_only")
        return v


class MappingUpdate(BaseModel):
    endpoint_number: str | None = None
    name: str | None = None
    enabled: bool | None = None

    @field_validator("endpoint_number")
    @classmethod
    def endpoint_digits_only(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v.isdigit():
            raise ValueError("endpoint_digits_only")
        return v


class MappingOut(BaseModel):
    id: int
    endpoint_number: str
    device_id: str
    device_token: str
    name: str
    enabled: bool

    model_config = {"from_attributes": True}


class ProvisionQrOut(BaseModel):
    code: str
    server: str
    ws_url: str
    qr_payload: str
    qr_png_base64: str
    setup_url: str
    provision_link: str
    endpoint_number: str
    name: str


class ProvisionClaimIn(BaseModel):
    code: str = Field(..., min_length=8, max_length=128)


class ProvisionClaimOut(BaseModel):
    ws_url: str
    device_id: str
    device_token: str
    endpoint_number: str
    name: str
    organization_name: str


class BrandingOut(BaseModel):
    organization_name: str = Field(..., max_length=16)


class BrandingUpdate(BaseModel):
    organization_name: str = Field(..., min_length=1, max_length=16)


class SipConfigUpdate(BaseModel):
    domain: str
    username: str
    password: str
    registrar: str
    port: int = Field(default=5060, ge=1, le=65535)
    auth_mode: str = Field(default="ip", pattern="^(ip|password)$")
    sip_register: bool = False


class SipConfigOut(BaseModel):
    domain: str
    username: str
    password: str
    registrar: str
    port: int
    auth_mode: str
    sip_register: bool
    source: str


class GatewaySettingsOut(BaseModel):
    public_url: str
    call_hold_seconds: int = Field(ge=5, le=120)
    call_reconnect_seconds: int = Field(ge=5, le=120)
    firebase_project_id: str = ""
    ws_device_path: str = "/ws/device"
    ws_url: str = ""
    push_enabled: bool = False
    push_mode: str = "off"
    push_relay_url: str = "https://my.s2g.uz"
    push_relay_api_key: str = ""
    firebase_credentials_file: str = ""


class GatewaySettingsUpdate(BaseModel):
    public_url: str = ""
    call_hold_seconds: int = Field(ge=5, le=120)
    call_reconnect_seconds: int = Field(ge=5, le=120)
    ws_device_path: str = Field(default="/ws/device", min_length=1, max_length=64)
    push_relay_url: str = "https://my.s2g.uz"
    push_relay_api_key: str | None = None

    @field_validator("push_relay_api_key")
    @classmethod
    def relay_api_key_format(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            return ""
        if len(v) > 64:
            raise ValueError("push_relay_api_key_invalid")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", v):
            raise ValueError("push_relay_api_key_invalid")
        return v


class SystemInfoOut(BaseModel):
    web_host: str
    web_port: int
    database_url: str
    firebase_credentials_file: str
    admin_username: str
    push_enabled: bool
    push_mode: str = "off"
