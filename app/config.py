from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    web_host: str = "0.0.0.0"
    web_port: int = 8080
    secret_key: str = "change-me"
    database_url: str = "sqlite+aiosqlite:///./data/sip2go.db"

    ws_device_path: str = "/ws/device"

    admin_username: str = "admin"
    admin_password: str = ""

    sip_domain: str = "sip.example.com"
    sip_username: str = "sip2go"
    sip_password: str = ""
    sip_registrar: str = ""
    sip_port: int = 5060
    sip_auth_mode: str = "ip"  # ip | password
    sip_register: bool = False

    public_url: str = ""

    firebase_credentials_file: str = ""
    firebase_project_id: str = ""
    call_hold_seconds: int = 30
    call_reconnect_seconds: int = 10

    push_relay_url: str = "https://my.s2g.uz"
    push_relay_api_key: str = ""
    push_relay_gateway_hostname: str = ""

    def public_http_base(self) -> str:
        base = (self.public_url or "").strip().rstrip("/")
        if base:
            return base
        return "http://localhost:8080"

    def public_ws_url(self) -> str:
        http = self.public_http_base()
        path = self.ws_device_path if self.ws_device_path.startswith("/") else f"/{self.ws_device_path}"
        if http.startswith("https://"):
            return "wss://" + http[len("https://") :] + path
        if http.startswith("http://"):
            return "ws://" + http[len("http://") :] + path
        return f"wss://{http}{path}"


settings = Settings()
