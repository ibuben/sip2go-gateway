from urllib.parse import urlparse

from app.config import settings as env
from app.gateway_settings import get as gateway_get
from app.push_service import push_service


def _resolve_relay_gateway_hostname(public_url: str) -> str:
    explicit = (env.push_relay_gateway_hostname or "").strip().lower().rstrip(".")
    if explicit:
        return explicit
    raw = (public_url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"https://{raw}"
    return (urlparse(raw).hostname or "").lower().rstrip(".")


def configure_push_service() -> None:
    runtime = gateway_get()
    relay_url = (runtime.push_relay_url or env.push_relay_url).strip()
    relay_api_key = (runtime.push_relay_api_key or env.push_relay_api_key).strip()
    relay_hostname = _resolve_relay_gateway_hostname(runtime.public_url)
    push_service.configure(
        credentials_file=env.firebase_credentials_file,
        project_id=runtime.firebase_project_id or env.firebase_project_id,
        relay_url=relay_url,
        relay_api_key=relay_api_key,
        relay_gateway_hostname=relay_hostname,
    )
