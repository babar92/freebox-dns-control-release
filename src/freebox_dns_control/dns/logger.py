import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from freebox_dns_control.services.matcher import ServiceMatcher

from freebox_dns_control.db.connection import get_db

logger = logging.getLogger(__name__)


class QueryLogger:
    MERGE_TTL = 60  # seconds — rafraîchit la table merged_macs (dédup MACs)

    def __init__(self, matcher: "ServiceMatcher", log_dir: str | None = None):
        self.matcher = matcher
        self.log_dir = Path(log_dir) if log_dir else None
        self._merge_map: dict[str, str] = {}
        self._merge_loaded_at: float = 0.0
        if self.log_dir:
            self.log_dir.mkdir(parents=True, exist_ok=True)

    def _canonical_mac(self, mac: str | None) -> str | None:
        """Résout une MAC randomisée/doublon vers sa MAC canonique (cache TTL)."""
        if not mac:
            return mac
        now = time.monotonic()
        if now - self._merge_loaded_at >= self.MERGE_TTL:
            try:
                conn_db = get_db()
                with conn_db.connect() as conn:
                    self._merge_map = dict(
                        conn.execute("SELECT mac, canonical_mac FROM merged_macs").fetchall()
                    )
                self._merge_loaded_at = now
            except Exception:
                # Table absente ou DB indisponible : garder le cache courant
                pass
        return self._merge_map.get(mac.lower(), mac)

    def _jsonl_path(self) -> Path:
        assert self.log_dir is not None
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return self.log_dir / f"dns_queries_{today}.jsonl"

    def log(self, source_ip: str, source_mac: str | None, domain: str, qtype: str, blocked: bool):
        service = self.matcher.match(domain)
        ts = datetime.now(timezone.utc).isoformat()
        source_mac = self._canonical_mac(source_mac)
        try:
            conn_db = get_db()
            with conn_db.connect() as conn:
                conn.execute(
                    """INSERT INTO dns_queries
                       (timestamp, source_ip, source_mac, domain, query_type, blocked, service_key)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (ts, source_ip, source_mac, domain, qtype, int(blocked), service),
                )
        except Exception:
            logger.exception("Failed to log DNS query for %s", domain)
        else:
            logger.info("Logged: %s from %s mac=%s (blocked=%s)", domain, source_ip, source_mac, blocked)

        if self.log_dir:
            try:
                record = {
                    "timestamp": ts,
                    "source_ip": source_ip,
                    "source_mac": source_mac,
                    "domain": domain,
                    "query_type": qtype,
                    "blocked": blocked,
                    "service_key": service,
                }
                with open(self._jsonl_path(), "a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            except Exception:
                logger.exception("Failed to write JSONL log for %s", domain)