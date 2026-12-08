import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from freebox_dns_control.db import connection
from freebox_dns_control.devices.arp import parse_arp_table
from freebox_dns_control.devices.freebox_api import FreeboxAPI

logger = logging.getLogger(__name__)


def get_db():
    db = connection.db
    if db is None:
        raise RuntimeError("Database not initialized")
    return db


def _iface_type(host: dict) -> str:
    access_point = host.get("access_point")
    interface = (host.get("interface") or "").lower()
    host_type = (host.get("host_type") or "").lower()
    # WiFi is the strongest signal: a device associated to an access_point is wireless
    if access_point:
        return "wifi"
    if "wifi" in interface or "wlan" in interface:
        return "wifi"
    if "ethernet" in host_type or "eth" in interface:
        return "ethernet"
    return "unknown"


def _is_local_mac(mac: str) -> bool:
    """MAC localement administrée (= randomisée par l'OS) : bit U/L de l'octet 1."""
    try:
        return bool(int(mac[0:2], 16) & 0x02)
    except (ValueError, IndexError):
        return False


def _host_mac(host: dict) -> Optional[str]:
    mac = host.get("mac", "")
    if not mac and host.get("l2ident"):
        l2 = host["l2ident"]
        if isinstance(l2, dict):
            mac = l2.get("id", "")
    if mac:
        return mac.lower().strip()
    return None


def _host_name(host: dict) -> Optional[str]:
    for key in ("primary_name", "names", "hostname", "name"):
        value = host.get(key)
        if isinstance(value, list) and value:
            value = value[0]
        if isinstance(value, dict):
            value = value.get("name") or value.get("primary_name")
        if value:
            return str(value).strip() or None
    return None


def _host_rates(host: dict) -> tuple[Optional[float], Optional[float]]:
    ap = host.get("access_point") or {}
    rx = ap.get("rx_rate")
    tx = ap.get("tx_rate")
    if rx is None:
        rx = host.get("rx_rate")
    if tx is None:
        tx = host.get("tx_rate")
    return rx, tx


def _host_bytes(host: dict) -> tuple[Optional[int], Optional[int]]:
    """Compteurs cumulés rx/tx (disponibles aussi pour l'Ethernet, sans rate)."""
    ap = host.get("access_point") or {}
    rx = ap.get("rx_bytes")
    tx = ap.get("tx_bytes")
    if rx is None:
        rx = host.get("rx_bytes")
    if tx is None:
        tx = host.get("tx_bytes")
    return rx, tx


class DeviceDiscovery:
    def __init__(self, freebox_api: Optional[FreeboxAPI] = None, enable_arp: bool = True, proxy_ip: Optional[str] = None):
        self.freebox_api = freebox_api
        self.enable_arp = enable_arp
        self.proxy_ip = proxy_ip

    async def discover(self) -> None:
        seen: Dict[str, Dict] = {}

        if self.freebox_api:
            try:
                async with self.freebox_api.session() as session:
                    token = await self.freebox_api.login(session)
                    await self._collect_dhcp(session, token, seen)
                    await self._collect_lan_hosts(session, token, seen)
                    await self._collect_switch_status(session, token, seen)
            except Exception:
                logger.exception("Freebox device discovery failed")

        if self.enable_arp:
            for ip, mac in parse_arp_table().items():
                mac = mac.lower()
                if mac not in seen:
                    seen[mac] = {
                        "ip": ip,
                        "name": None,
                        "type": None,
                        "connected": True,
                        "interface_type": "unknown",
                        "rx_rate": None,
                        "tx_rate": None,
                    }
                else:
                    seen[mac]["ip"] = ip
                    seen[mac]["connected"] = True

        # Force ethernet for the DNS proxy host itself
        if self.proxy_ip and self.proxy_ip not in ("0.0.0.0", "127.0.0.1"):
            for mac, info in seen.items():
                if info.get("ip") == self.proxy_ip:
                    info["interface_type"] = "ethernet"

        now = datetime.now(timezone.utc).isoformat()
        conn_db = get_db()
        with conn_db.connect() as conn:
            # Dédup MACs randomisées : un appareil dont le nom correspond à un
            # appareil existant à MAC réelle est fusionné (merged_macs) au lieu
            # d'être recréé à chaque rotation d'adresse MAC.
            existing_macs = {r[0] for r in conn.execute("SELECT mac FROM devices")}
            merged = {r[0] for r in conn.execute("SELECT mac FROM merged_macs")}
            canon_by_name: Dict[str, Optional[str]] = {}
            for r in conn.execute(
                "SELECT mac, COALESCE(custom_name, name) AS nm, static FROM devices"
            ):
                nm = (r["nm"] or "").strip().upper()
                if not nm or r["mac"] in merged:
                    continue
                cur = canon_by_name.get(nm)
                # Priorité au canonique : bail statique d'abord, puis MAC réelle
                is_local = _is_local_mac(r["mac"])
                if cur is None:
                    canon_by_name[nm] = r["mac"]
                else:
                    cur_local = _is_local_mac(cur)
                    if (cur_local and not is_local) or (r["static"] and not cur_local):
                        canon_by_name[nm] = r["mac"]
            for mac, info in list(seen.items()):
                if mac in existing_macs or mac in merged:
                    continue
                nm = (info.get("name") or "").strip().upper()
                canonical = canon_by_name.get(nm) if nm else None
                if canonical and canonical != mac and _is_local_mac(mac):
                    conn.execute(
                        "INSERT OR IGNORE INTO merged_macs (mac, canonical_mac) VALUES (?, ?)",
                        (mac, canonical),
                    )
                    logger.info("Merged random MAC %s into %s (%s)", mac, canonical, nm)
                    continue
                conn.execute(
                    """INSERT INTO devices (mac, ip, name, type, last_seen, static, connected, interface_type, rx_rate, tx_rate)
                       VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                       ON CONFLICT(mac) DO UPDATE SET
                       ip=COALESCE(excluded.ip, devices.ip),
                       name=COALESCE(devices.custom_name, excluded.name, devices.name),
                       type=COALESCE(devices.custom_type, excluded.type, devices.type),
                       last_seen=excluded.last_seen,
                       connected=excluded.connected,
                       interface_type=COALESCE(devices.custom_interface_type, excluded.interface_type, devices.interface_type),
                       rx_rate=excluded.rx_rate,
                       tx_rate=excluded.tx_rate,
                       os_info=COALESCE(devices.os_info, excluded.os_info),
                       open_ports=COALESCE(devices.open_ports, excluded.open_ports)
                       WHERE mac=?""",
                    (
                        mac,
                        info.get("ip"),
                        info.get("name"),
                        info.get("type"),
                        now,
                        info.get("connected", True),
                        info.get("interface_type"),
                        info.get("rx_rate"),
                        info.get("tx_rate"),
                        mac,
                    ),
                )

            # Échantillonnage du trafic par appareil : le temps actif réel ne peut
            # pas se déduire du DNS seul (cache DNS local => session de jeu/vidéo
            # de plusieurs heures = quelques requêtes). rx/tx Freebox > seuil.
            merge_map = {r[0]: r[1] for r in conn.execute("SELECT mac, canonical_mac FROM merged_macs")}
            for mac, info in seen.items():
                canon = merge_map.get(mac, mac)
                if canon != mac and canon not in existing_macs:
                    continue  # canonique disparu : pas d'échantillon orphelin
                conn.execute(
                    "INSERT INTO device_traffic_samples (mac, ts, rx_rate, tx_rate, rx_bytes, tx_bytes, connected) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (canon, now, info.get("rx_rate"), info.get("tx_rate"),
                     info.get("rx_bytes"), info.get("tx_bytes"),
                     1 if info.get("connected", True) else 0),
                )
            # Rétention : 7 jours
            cutoff_sample = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
            conn.execute("DELETE FROM device_traffic_samples WHERE ts < ?", (cutoff_sample,))

    async def _collect_dhcp(
        self,
        session,
        token: str,
        seen: Dict[str, Dict],
    ) -> None:
        if not self.freebox_api:
            return
        leases: list[dict] = []
        try:
            dynamic = await self.freebox_api.get_dhcp_dynamic_leases(session, token)
            leases.extend(dynamic.get("result", []))
        except Exception:
            logger.exception("Failed to fetch DHCP dynamic leases")
        try:
            static = await self.freebox_api.get_dhcp_static_leases(session, token)
            leases.extend(static.get("result", []))
        except Exception:
            logger.exception("Failed to fetch DHCP static leases")

        for lease in leases:
            mac = _host_mac(lease)
            if not mac:
                continue
            hostname = _host_name(lease) or lease.get("hostname")
            vendor = lease.get("vendor_name")
            name = hostname or vendor or None
            seen[mac] = {
                "ip": lease.get("ip"),
                "name": name,
                "type": lease.get("host_type"),
                "connected": bool(lease.get("active", True)),
                "interface_type": "unknown",
                "rx_rate": None,
                "tx_rate": None,
            }

    async def _collect_lan_hosts(
        self,
        session,
        token: str,
        seen: Dict[str, Dict],
    ) -> None:
        if not self.freebox_api:
            return
        try:
            interfaces_data = await self.freebox_api.get_lan_interfaces(session, token)
            interfaces = interfaces_data.get("result", [])
        except Exception:
            logger.exception("Failed to fetch LAN interfaces")
            return

        for iface in interfaces:
            if not isinstance(iface, dict):
                continue
            iface_name = iface.get("name")
            if not iface_name:
                continue
            try:
                hosts_data = await self.freebox_api.get_lan_hosts(session, token, iface_name)
                hosts = hosts_data.get("result", [])
            except Exception:
                logger.exception("Failed to fetch LAN hosts for interface %s", iface_name)
                continue

            for host in hosts:
                mac = _host_mac(host)
                if not mac:
                    continue
                active = host.get("active", host.get("reachable", False))
                iface_type = _iface_type(host)
                name = _host_name(host)
                rx_rate, tx_rate = _host_rates(host)
                rx_bytes, tx_bytes = _host_bytes(host)
                if mac in seen:
                    existing = seen[mac]
                    existing["connected"] = bool(active)
                    existing["interface_type"] = iface_type
                    if rx_rate is not None:
                        existing["rx_rate"] = rx_rate
                    if tx_rate is not None:
                        existing["tx_rate"] = tx_rate
                    if rx_bytes is not None:
                        existing["rx_bytes"] = rx_bytes
                    if tx_bytes is not None:
                        existing["tx_bytes"] = tx_bytes
                    if name:
                        existing["name"] = name
                    if host.get("host_type") and not existing.get("type"):
                        existing["type"] = host["host_type"]
                else:
                    seen[mac] = {
                        "ip": host.get("ip"),
                        "name": name,
                        "type": host.get("host_type"),
                        "connected": bool(active),
                        "interface_type": iface_type,
                        "rx_rate": rx_rate,
                        "tx_rate": tx_rate,
                        "rx_bytes": rx_bytes,
                        "tx_bytes": tx_bytes,
                    }

    async def _collect_switch_status(
        self,
        session,
        token: str,
        seen: Dict[str, Dict],
    ) -> None:
        if not self.freebox_api:
            return
        try:
            status_data = await self.freebox_api.get_switch_status(session, token)
            ports = status_data.get("result", [])
        except Exception:
            logger.exception("Failed to fetch switch status")
            return

        wired_macs: set[str] = set()
        for port in ports:
            if not isinstance(port, dict):
                continue
            link = port.get("link", "down")
            name = (port.get("name") or "").lower()
            # Only physical Ethernet ports, ignore WiFi/SFP/downlinks
            if link != "up" or "wifi" in name or "freeplug" in name or "sfp" in name:
                continue
            for entry in port.get("mac_list") or []:
                if isinstance(entry, dict) and entry.get("mac"):
                    wired_macs.add(entry["mac"].lower().strip())

        for mac, info in seen.items():
            if mac.lower().strip() in wired_macs and info.get("interface_type") != "wifi":
                info["interface_type"] = "ethernet"

    async def run_periodically(self, interval: int):
        while True:
            await self.discover()
            await asyncio.sleep(interval)
