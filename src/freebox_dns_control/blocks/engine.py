import time
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from freebox_dns_control.db import connection
from freebox_dns_control.models.block import Block

PARIS_TZ = ZoneInfo("Europe/Paris")


def get_db():
    db = connection.db
    if db is None:
        raise RuntimeError("Database not initialized")
    return db


class BlockEngine:
    def __init__(self, cache_ttl: float = 2.0):
        self._cache: dict[str, tuple[bool, float]] = {}
        self._cache_ttl = cache_ttl

    def _cache_key(self, source_mac: Optional[str], source_ip: Optional[str], domain: str, service_key: Optional[str]) -> str:
        return f"{source_mac or ''}|{source_ip or ''}|{domain}|{service_key or ''}"

    def add_block(
        self,
        target_type: str,
        target_id: str,
        duration_minutes: int,
        reason: str = "",
        external_id: Optional[str] = None,
    ) -> int:
        now = datetime.now(timezone.utc)
        expires = now + timedelta(minutes=duration_minutes)
        conn_db = get_db()
        with conn_db.connect() as conn:
            cur = conn.execute(
                """INSERT INTO blocks (target_type, target_id, started_at, expires_at, reason, external_id)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (target_type, target_id.lower(), now.isoformat(), expires.isoformat(), reason, external_id),
            )
            return cur.lastrowid

    def is_blocked(
        self,
        source_mac: Optional[str],
        source_ip: Optional[str],
        domain: str,
        service_key: Optional[str],
    ) -> bool:
        key = self._cache_key(source_mac, source_ip, domain, service_key)
        now_mono = time.monotonic()
        cached = self._cache.get(key)
        if cached and (now_mono - cached[1]) < self._cache_ttl:
            return cached[0]

        now = datetime.now(timezone.utc).isoformat()
        conn_db = get_db()
        blocked = False
        with conn_db.connect() as conn:
            # Canonisation de la MAC (appareils à MAC aléatoire : la MAC vue
            # en requête est une alias, le canonical_mac porte les blocs).
            if source_mac:
                row = conn.execute(
                    "SELECT canonical_mac FROM merged_macs WHERE mac = ?", (source_mac.lower(),)
                ).fetchone()
                if row:
                    source_mac = row[0]
                    key_mac = row[0]
                else:
                    key_mac = source_mac.lower()
            else:
                key_mac = None
            if service_key:
                row = conn.execute(
                    """SELECT 1 FROM blocks
                       WHERE target_type='service' AND target_id=?
                       AND active=1 AND expires_at > ?""",
                    (service_key.lower(), now),
                ).fetchone()
                if row:
                    blocked = True
            if not blocked and (source_mac or source_ip):
                row = conn.execute(
                    """SELECT 1 FROM blocks
                       WHERE target_type='device'
                         AND (target_id = COALESCE(?,'') OR target_id = COALESCE(?,''))
                         AND active=1 AND expires_at > ?""",
                    (key_mac, source_ip or "", now),
                ).fetchone()
                if row:
                    blocked = True
            if not blocked and service_key and (source_mac or source_ip):
                row = conn.execute(
                    """SELECT 1 FROM block_rules br
                       JOIN devices d ON d.profile_id = br.profile_id
                       WHERE br.active=1 AND (br.expires_at IS NULL OR br.expires_at > ?)
                       AND (d.mac = ? OR d.ip = ?) AND br.service = ?
                       UNION ALL
                       SELECT 1 FROM block_rules br
                       WHERE br.active=1 AND (br.expires_at IS NULL OR br.expires_at > ?)
                       AND br.profile_id IS NULL AND br.service = ?""",
                    (now, source_mac or "", source_ip or "", service_key.lower(), now, service_key.lower()),
                ).fetchone()
                if row:
                    blocked = True
            # Pseudo-service « web » (quota) : règle valable UNIQUEMENT pour les
            # requêtes non classées (service_key NULL) — les apps connues restent
            # soumises à leur propre quota.
            if not blocked and service_key is None and (source_mac or source_ip):
                row = conn.execute(
                    """SELECT 1 FROM block_rules br
                       JOIN devices d ON d.profile_id = br.profile_id
                       WHERE br.active=1 AND (br.expires_at IS NULL OR br.expires_at > ?)
                       AND (d.mac = ? OR d.ip = ?) AND br.service = 'web'
                       UNION ALL
                       SELECT 1 FROM block_rules br
                       WHERE br.active=1 AND (br.expires_at IS NULL OR br.expires_at > ?)
                       AND br.profile_id IS NULL AND br.service = 'web'""",
                    (now, source_mac or "", source_ip or "", now),
                ).fetchone()
                if row:
                    blocked = True
            # Plages hebdomadaires par service (service_schedules) : un service
            # peut être proscrit certains jours de la semaine, en Europe/Paris.
            if not blocked and service_key and (source_mac or source_ip):
                row = conn.execute(
                    """SELECT ss.days FROM service_schedules ss
                       JOIN devices d ON d.profile_id = ss.profile_id
                       WHERE ss.enabled = 1 AND (d.mac = ? OR d.ip = ?) AND ss.service = ?""",
                    (source_mac or "", source_ip or "", service_key.lower()),
                ).fetchone()
                if row and len(row[0]) == 7 and row[0][datetime.now(PARIS_TZ).weekday()] == "1":
                    blocked = True
        self._cache[key] = (blocked, now_mono)
        return blocked

    def list_active(self) -> List[Block]:
        now = datetime.now(timezone.utc).isoformat()
        conn_db = get_db()
        with conn_db.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM blocks
                   WHERE active=1 AND expires_at > ?
                   ORDER BY expires_at""",
                (now,),
            ).fetchall()
        return [Block(**dict(r)) for r in rows]

    def remove_block(self, block_id: int):
        conn_db = get_db()
        with conn_db.connect() as conn:
            conn.execute("UPDATE blocks SET active=0 WHERE id=?", (block_id,))
        self._cache.clear()

    def cleanup_expired(self):
        now = datetime.now(timezone.utc).isoformat()
        conn_db = get_db()
        with conn_db.connect() as conn:
            conn.execute("UPDATE blocks SET active=0 WHERE expires_at <= ? AND active=1", (now,))
        self._cache.clear()

    def invalidate_cache(self):
        self._cache.clear()
