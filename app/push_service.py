import json
import logging
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)


class PushService:
    def __init__(self) -> None:
        self._credentials_file = ""
        self._project_id = ""
        self._relay_url = ""
        self._relay_api_key = ""
        self._relay_gateway_hostname = ""
        self._access_token = ""
        self._token_expiry = 0.0

    def configure(
        self,
        credentials_file: str,
        project_id: str = "",
        relay_url: str = "",
        relay_api_key: str = "",
        relay_gateway_hostname: str = "",
    ) -> None:
        self._credentials_file = credentials_file.strip()
        self._project_id = project_id.strip()
        self._relay_url = relay_url.strip().rstrip("/")
        self._relay_api_key = relay_api_key.strip()
        self._relay_gateway_hostname = relay_gateway_hostname.strip().lower().rstrip(".")
        self._access_token = ""
        self._token_expiry = 0.0
        if self.direct_enabled:
            if not self._project_id:
                self._project_id = self._read_project_id(self._credentials_file)
            logger.info("FCM push enabled (direct, project %s)", self._project_id or "?")
        elif self.relay_enabled:
            logger.info("FCM push enabled (relay %s)", self._relay_url)
        else:
            logger.info("FCM push disabled")

    @property
    def direct_enabled(self) -> bool:
        return bool(self._credentials_file and Path(self._credentials_file).is_file())

    @property
    def relay_enabled(self) -> bool:
        return bool(self._relay_url and self._relay_api_key)

    @property
    def enabled(self) -> bool:
        return self.direct_enabled or self.relay_enabled

    @property
    def mode(self) -> str:
        if self.direct_enabled:
            return "direct"
        if self.relay_enabled:
            return "relay"
        return "off"

    async def send_incoming_wake(
        self,
        fcm_token: str,
        call_id: str,
        caller: str,
        called: str,
    ) -> bool:
        if not fcm_token:
            logger.warning("No FCM token for device, push skipped")
            return False
        if not self.enabled:
            logger.warning("FCM is not configured, push skipped")
            return False
        if self.direct_enabled:
            return await self._send_fcm_direct(fcm_token, call_id, caller, called)
        return await self._send_via_relay(fcm_token, call_id, caller, called)

    async def _send_fcm_direct(
        self,
        fcm_token: str,
        call_id: str,
        caller: str,
        called: str,
    ) -> bool:
        if not self.direct_enabled:
            logger.warning("Direct FCM is not configured")
            return False
        payload = {
            "message": {
                "token": fcm_token,
                "data": {
                    "type": "incoming_call",
                    "call_id": call_id,
                    "caller": caller,
                    "called": called,
                },
                "android": {
                    "priority": "HIGH",
                    "ttl": "30s",
                    "direct_boot_ok": True,
                },
            }
        }
        try:
            token = await self._get_access_token()
            url = (
                f"https://fcm.googleapis.com/v1/projects/{self._project_id}/messages:send"
            )
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if response.status_code >= 400:
                logger.error("FCM send failed (%s): %s", response.status_code, response.text)
                return False
            logger.info("FCM wake sent for call %s", call_id[:8])
            return True
        except Exception:
            logger.exception("FCM send failed for call %s", call_id[:8])
            return False

    async def _send_via_relay(
        self,
        fcm_token: str,
        call_id: str,
        caller: str,
        called: str,
    ) -> bool:
        wake_url = self._relay_url.rstrip("/")
        if not wake_url.endswith("/wake"):
            wake_url = f"{wake_url}/wake"
        hostname = self._relay_gateway_hostname
        payload = {
            "fcm_token": fcm_token,
            "call_id": call_id,
            "caller": caller,
            "called": called,
        }
        if hostname:
            payload["hostname"] = hostname
        headers = {
            "Authorization": f"Bearer {self._relay_api_key}",
            "Content-Type": "application/json",
        }
        if hostname:
            headers["X-Gateway-Hostname"] = hostname
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(
                    wake_url,
                    headers=headers,
                    json=payload,
                )
            if response.status_code >= 400:
                logger.error(
                    "Push relay failed (%s): %s",
                    response.status_code,
                    response.text,
                )
                return False
            logger.info("Push relay wake sent for call %s", call_id[:8])
            return True
        except Exception:
            logger.exception("Push relay failed for call %s", call_id[:8])
            return False

    async def _get_access_token(self) -> str:
        import time

        if self._access_token and time.time() < self._token_expiry - 60:
            return self._access_token

        from google.auth.transport.requests import Request
        from google.oauth2 import service_account

        credentials = service_account.Credentials.from_service_account_file(
            self._credentials_file,
            scopes=["https://www.googleapis.com/auth/firebase.messaging"],
        )
        credentials.refresh(Request())
        self._access_token = credentials.token
        self._token_expiry = (
            credentials.expiry.timestamp() if credentials.expiry else time.time() + 3300
        )
        return self._access_token

    @staticmethod
    def _read_project_id(credentials_file: str) -> str:
        try:
            data = json.loads(Path(credentials_file).read_text(encoding="utf-8"))
            return str(data.get("project_id", ""))
        except Exception:
            return ""


push_service = PushService()
