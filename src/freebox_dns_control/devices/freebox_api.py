import hashlib
import hmac
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import aiohttp

logger = logging.getLogger(__name__)


class FreeboxAPIError(Exception):
    """Raised when a Freebox API call fails or returns success=false."""

    def __init__(self, message: str, response: Optional[dict] = None):
        super().__init__(message)
        self.response = response


class FreeboxAPI:
    """Async Freebox OS API client with session-token caching."""

    SESSION_TOKEN_TTL = 600  # seconds

    def __init__(
        self,
        host: str,
        port: int,
        app_id: str,
        app_token: Optional[str] = None,
        token_path: Optional[Path] = None,
        verify_ssl: bool = False,
    ):
        self.base_url = f"https://{host}:{port}/api/v6"
        self.app_id = app_id
        self.app_token = app_token
        self.token_path = token_path
        self.verify_ssl = verify_ssl
        if self.token_path and not self.app_token:
            self.app_token = self._load_token_from_file()
        self._session_token: Optional[str] = None
        self._session_token_expires: float = 0.0

    def _load_token_from_file(self) -> Optional[str]:
        if not self.token_path or not self.token_path.exists():
            return None
        try:
            return self.token_path.read_text().strip()
        except OSError:
            logger.warning("Could not read token file %s", self.token_path)
            return None

    def _token_is_configured(self) -> bool:
        return bool(self.app_token)

    @asynccontextmanager
    async def session(self):
        connector = aiohttp.TCPConnector(verify_ssl=self.verify_ssl)
        async with aiohttp.ClientSession(connector=connector) as session:
            yield session

    async def _call(
        self,
        session: aiohttp.ClientSession,
        method: str,
        endpoint: str,
        headers: Optional[dict] = None,
        **kwargs,
    ) -> dict:
        url = f"{self.base_url}{endpoint}"
        async with session.request(method, url, headers=headers or {}, **kwargs) as resp:
            if resp.status >= 400:
                text = await resp.text()
                raise FreeboxAPIError(f"HTTP {resp.status}: {text}")
            data = await resp.json()
        if not data.get("success"):
            msg = data.get("msg", "Unknown Freebox API error")
            error_code = data.get("error_code", "unknown")
            raise FreeboxAPIError(f"Freebox API error {error_code}: {msg}", response=data)
        return data

    async def authorize(self, session: aiohttp.ClientSession) -> dict:
        payload = {
            "app_id": self.app_id,
            "app_name": "Freebox DNS Control",
            "app_version": "1.0.0",
            "device_name": "freebox-dns-control",
            "app_rights": {
                "settings": True,
                "downloader": False,
                "calls": False,
                "contacts": False,
                "explorer": False,
                "parental": False,
                "pvr": False,
                "tv": False,
            },
        }
        return await self._call(session, "POST", "/login/authorize/", json=payload)

    async def track_authorization(self, session: aiohttp.ClientSession, track_id: int) -> dict:
        return await self._call(session, "GET", f"/login/authorize/{track_id}")

    async def login(self, session: aiohttp.ClientSession) -> str:
        if not self._token_is_configured():
            raise FreeboxAPIError("Freebox app_token not configured")
        now = time.monotonic()
        if self._session_token and now < self._session_token_expires:
            return self._session_token
        challenge_data = await self._call(session, "GET", "/login/")
        challenge = challenge_data["result"]["challenge"]
        assert self.app_token is not None
        password = hmac.new(self.app_token.encode(), challenge.encode(), hashlib.sha1).hexdigest()
        session_data = await self._call(
            session,
            "POST",
            "/login/session/",
            json={"app_id": self.app_id, "password": password},
        )
        self._session_token = session_data["result"]["session_token"]
        self._session_token_expires = now + self.SESSION_TOKEN_TTL
        assert self._session_token is not None
        return self._session_token

    async def get_lan_browser_pub(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/lan/browser/pub/", headers=headers)

    async def get_lan_interfaces(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/lan/browser/interfaces/", headers=headers)

    async def get_lan_hosts(self, session: aiohttp.ClientSession, session_token: str, interface: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", f"/lan/browser/{interface}/", headers=headers)

    async def get_dhcp_dynamic_leases(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/dhcp/dynamic_lease/", headers=headers)

    async def get_dhcp_static_leases(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/dhcp/static_lease/", headers=headers)

    async def get_dns_config(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/dhcp/config/", headers=headers)

    async def set_dns_config(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        primary: Optional[str],
        secondary: Optional[str],
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        r = await self._call(session, "GET", "/dhcp/config/", headers=headers)
        payload = r.get("result", {})
        dns_ips = [ip for ip in [primary, secondary] if ip]
        # Preserve Freebox API shape: 6-slot dns list
        dns_list = dns_ips + [""] * (6 - len(dns_ips))
        payload["dns"] = dns_list[:6]
        return await self._call(session, "PUT", "/dhcp/config/", headers=headers, json=payload)

    async def get_connection_status(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/connection/", headers=headers)

    async def get_system_status(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/system/", headers=headers)

    async def get_rrd(self, session: aiohttp.ClientSession, session_token: str, db: str, fields: list[str], precision: int = 5) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "POST", "/rrd/", headers=headers, json={"db": db, "fields": fields, "precision": precision})

    async def add_wifi_mac_filter(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        mac: str,
        filter_type: str = "blacklist",
        comment: str = "",
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        payload = {
            "mac": mac.upper(),
            "type": filter_type,
            "comment": comment,
        }
        return await self._call(session, "POST", "/wifi/mac_filter/", headers=headers, json=payload)

    async def delete_wifi_mac_filter(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        mac: str,
        filter_type: str = "blacklist",
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        filter_id = f"{mac.upper()}-{filter_type}"
        return await self._call(session, "DELETE", f"/wifi/mac_filter/{filter_id}/", headers=headers)

    async def get_wifi_mac_filters(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        filter_type: str = "blacklist",
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", f"/wifi/mac_filter/?type={filter_type}", headers=headers)

    async def set_mac_filter_state(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        state: str,
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "PUT", "/wifi/config/", headers=headers,
                                json={"mac_filter_state": state})

    async def get_wifi_ap_list(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/wifi/ap/", headers=headers)

    async def get_wifi_neighbors(self, session: aiohttp.ClientSession, session_token: str, ap_id: int) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", f"/wifi/ap/{ap_id}/neighbors/", headers=headers)

    async def get_parental_filters(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/parental/filter/", headers=headers)

    async def create_parental_filter(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        macs: list[str],
        desc: str = "",
        forced_mode: str = "denied",
        scheduling_mode: str = "forced",
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        payload = {
            "macs": macs,
            "desc": desc,
            "forced_mode": forced_mode,
            "scheduling_mode": scheduling_mode,
        }
        return await self._call(session, "POST", "/parental/filter/", headers=headers, json=payload)

    async def delete_parental_filter(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        filter_id: int,
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "DELETE", f"/parental/filter/{filter_id}", headers=headers)

    async def set_parental_filter_tmp_mode(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        filter_id: int,
        tmp_mode: str,
        tmp_mode_expire: int,
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        payload = {
            "tmp_mode": tmp_mode,
            "tmp_mode_expire": tmp_mode_expire,
        }
        return await self._call(session, "PUT", f"/parental/filter/{filter_id}", headers=headers, json=payload)

    async def get_static_leases(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/dhcp/static_lease/", headers=headers)

    async def get_switch_status(self, session: aiohttp.ClientSession, session_token: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "GET", "/switch/status/", headers=headers)

    async def add_static_lease(
        self,
        session: aiohttp.ClientSession,
        session_token: str,
        mac: str,
        ip: str,
        hostname: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        payload: dict = {"mac": mac, "ip": ip}
        if hostname:
            payload["hostname"] = hostname
        if comment:
            payload["comment"] = comment
        return await self._call(session, "POST", "/dhcp/static_lease/", headers=headers, json=payload)

    async def delete_static_lease(self, session: aiohttp.ClientSession, session_token: str, lease_id: str) -> dict:
        headers = {"X-Fbx-App-Auth": session_token}
        return await self._call(session, "DELETE", f"/dhcp/static_lease/{lease_id}/", headers=headers)
