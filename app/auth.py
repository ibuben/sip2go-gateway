import secrets
from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.status import HTTP_401_UNAUTHORIZED

from app.config import settings


def is_public_path(path: str) -> bool:
    """Paths that use device credentials or WebSocket auth — no HTTP Basic Auth."""
    normalized = path.rstrip("/") or "/"
    ws_path = settings.ws_device_path.rstrip("/") or "/ws/device"
    if normalized == ws_path:
        return True
    if normalized == "/api/device/push-token":
        return True
    if normalized == "/api/provision/claim":
        return True
    if normalized == "/sip2go/setup":
        return True
    if normalized == "/api/branding":
        return True
    return False


def check_basic_auth(auth_header: str | None) -> bool:
    if not settings.admin_password:
        return True
    if not auth_header or not auth_header.lower().startswith("basic "):
        return False

    import base64

    try:
        decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
    except Exception:
        return False

    username, _, password = decoded.partition(":")
    return secrets.compare_digest(username, settings.admin_username) and secrets.compare_digest(
        password, settings.admin_password
    )


def unauthorized_response() -> Response:
    return Response(
        status_code=HTTP_401_UNAUTHORIZED,
        headers={"WWW-Authenticate": 'Basic realm="SIP2GO"'},
        content="Authentication required",
    )


async def auth_middleware(request: Request, call_next: Callable) -> Response:
    if is_public_path(request.url.path):
        return await call_next(request)

    if not settings.admin_password:
        return await call_next(request)

    if check_basic_auth(request.headers.get("Authorization")):
        return await call_next(request)

    if request.url.path.startswith("/api/"):
        return JSONResponse(
            status_code=HTTP_401_UNAUTHORIZED,
            content={"detail": "Authentication required"},
            headers={"WWW-Authenticate": 'Basic realm="SIP2GO"'},
        )

    return unauthorized_response()
