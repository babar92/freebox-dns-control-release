import time
from typing import Optional, Dict

from freebox_dns_control.db import connection
from freebox_dns_control.devices.arp import get_arp_table


class DeviceResolver:
    def __init__(self, static_devices: Dict[str, Dict], freebox_api=None, cache_ttl: int = 60):
        self.static = static_devices
        self.freebox_api = freebox_api
        self._cache: Dict[str, tuple[str, float]] = {}
        self._cache_ttl = cache_ttl

    def sync_static_to_db(self):
        db = connection.db
        if db is None:
            raise RuntimeError("Database not initialized. Call init_db() first.")
        with db.connect() as conn:
            for mac, info in self.static.items():
                conn.execute(
                    """INSERT INTO devices (mac, name, type, static)
                       VALUES (?, ?, ?, 1)
                       ON CONFLICT(mac) DO UPDATE SET
                       name=excluded.name, type=excluded.type""",
                    (mac.lower(), info.get("name", ""), info.get("type")),
                )

    def resolve_mac(self, ip: str) -> Optional[str]:
        from freebox_dns_control.devices.arp import get_arp_cache
        now = time.monotonic()
        cached = self._cache.get(ip)
        if cached and (now - cached[1]) < self._cache_ttl:
            return cached[0]
        table = get_arp_table()
        if not table:
            # If cache is empty, refresh directly from kernel
            table = get_arp_cache()._refresh() or {}
        mac = table.get(ip)
        if mac:
            self._cache[ip] = (mac.lower(), now)
            return mac.lower()
        # Don't cache negative lookups so ARP table updates are picked up quickly
        return None

    def get_name(self, mac: str) -> Optional[str]:
        db = connection.db
        if db is None:
            raise RuntimeError("Database not initialized.")
        mac = mac.lower()
        with db.connect() as conn:
            row = conn.execute("SELECT name FROM devices WHERE mac = ?", (mac,)).fetchone()
            if row and row["name"]:
                return row["name"]
            # MAC fusionnée (randomisée) : nom de l'appareil canonique
            row = conn.execute(
                """SELECT d.name FROM merged_macs m JOIN devices d ON d.mac = m.canonical_mac
                   WHERE m.mac = ?""",
                (mac,),
            ).fetchone()
            return row["name"] if row and row["name"] else None
