import logging
from pathlib import Path
from typing import Optional

from freebox_dns_control.config import Config
from freebox_dns_control.devices.freebox_api import FreeboxAPI
from freebox_dns_control.db import connection

logger = logging.getLogger(__name__)


def get_db():
    db = connection.db
    if db is None:
        raise RuntimeError("Database not initialized")
    return db


class ToggleManager:
    def __init__(self, cfg: Config, freebox_api: Optional[FreeboxAPI] = None):
        self.cfg = cfg
        self.freebox_cfg = cfg.freebox
        self.api: Optional[FreeboxAPI] = freebox_api
        if self.api is None and self.freebox_cfg.enabled:
            self.api = FreeboxAPI(
                host=self.freebox_cfg.host,
                port=self.freebox_cfg.port,
                app_id=self.freebox_cfg.app_id,
                app_token=self.freebox_cfg.app_token,
                token_path=Path(self.freebox_cfg.token_path) if self.freebox_cfg.token_path else None,
            )

    def is_ready(self) -> bool:
        return self.api is not None and bool(self.api.app_token)

    async def get_state(self) -> dict:
        desired = self._get_desired_state()
        actual = await self._get_freebox_dns()
        return {
            "desired": desired,
            "actual": actual,
            "ready": self.is_ready(),
        }

    async def set_proxy(self):
        if not self.is_ready():
            raise RuntimeError("Freebox API not configured")
        primary = self.cfg.toggle.proxy_dns
        secondary = self.cfg.toggle.proxy_secondary_dns
        await self._set_freebox_dns(primary, secondary)
        self._set_desired_state("proxy")
        return {"state": "proxy", "dns": [primary, secondary]}

    async def set_classic(self):
        if not self.is_ready():
            raise RuntimeError("Freebox API not configured")
        classic = self.cfg.toggle.classic_dns
        # Use classic DNS as primary; keep secondary empty so Freebox fills fallback
        await self._set_freebox_dns(classic, None)
        self._set_desired_state("classic")
        return {"state": "classic", "dns": [classic] if classic else []}

    async def _get_freebox_dns(self) -> dict:
        if not self.is_ready():
            return {"enabled": False, "dns": []}
        try:
            assert self.api is not None
            async with self.api.session() as session:
                token = await self.api.login(session)
                result = await self.api.get_dns_config(session, token)
                data = result.get("result", {})
                dns = data.get("dns", [])
                return {
                    "enabled": bool(dns and dns[0] == self.cfg.toggle.proxy_dns),
                    "dns": [ip for ip in dns if ip],
                }
        except Exception as exc:
            logger.warning("Failed to read Freebox DNS config: %s", exc)
            return {"enabled": False, "dns": [], "error": str(exc)}

    async def _set_freebox_dns(self, primary: Optional[str], secondary: Optional[str]):
        if not self.is_ready():
            raise RuntimeError("Freebox API not configured")
        assert self.api is not None
        async with self.api.session() as session:
            token = await self.api.login(session)
            await self.api.set_dns_config(session, token, primary, secondary)

    def _get_desired_state(self) -> str:
        conn_db = get_db()
        with conn_db.connect() as conn:
            row = conn.execute("SELECT value FROM modes WHERE key='toggle_state'").fetchone()
            return row["value"] if row else self.cfg.toggle.default_state

    def _set_desired_state(self, state: str):
        conn_db = get_db()
        with conn_db.connect() as conn:
            conn.execute(
                "INSERT INTO modes (key, value, updated_at) VALUES ('toggle_state', ?, datetime('now')) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (state,),
            )
