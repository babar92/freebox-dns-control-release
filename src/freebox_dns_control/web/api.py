from typing import Optional, List, Any
import json
import logging
import os
import re as _re
import signal
import socket
import subprocess
import threading
import time as _time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import Response
from pydantic import BaseModel

from freebox_dns_control.db import connection
from freebox_dns_control.dns.nmap_parser import parse_nmap_output
from freebox_dns_control.devices import oui as oui_lookup
from freebox_dns_control.wifi.schedule import WifiScheduler, DAY_LABELS
from freebox_dns_control.blocks.engine import BlockEngine
from freebox_dns_control.blocks.quotas import ensure_quota_schema
from freebox_dns_control.aggregations.usage import UsageAggregator
from freebox_dns_control.aggregations import history as history_module
from freebox_dns_control.services.matcher import ServiceMatcher
from freebox_dns_control.dns.doh_dot import resolve_dns_message
from freebox_dns_control.dns.resolver import UpstreamResolver

router = APIRouter()
logger = logging.getLogger(__name__)
usage_aggregator = UsageAggregator()


def get_db():
    """Get database connection, raise error if not initialized."""
    db = connection.db
    if db is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return db


def _log_action(action: str, target_type: Optional[str] = None, target_id: Optional[str] = None, detail: Optional[str] = None):
    conn_db = get_db()
    try:
        with conn_db.connect() as conn:
            conn.execute(
                "INSERT INTO action_log (action, target_type, target_id, detail) VALUES (?, ?, ?, ?)",
                (action, target_type, target_id, detail),
            )
    except Exception as exc:
        logger.warning("Failed to log action: %s", exc)


class BlockRequest(BaseModel):
    target_type: str
    target_id: str
    duration_minutes: int
    reason: str = ""


class PauseRequest(BaseModel):
    target_type: str
    target_id: str
    duration_minutes: int = 15
    reason: str = "Pause rapide"


class DeviceUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    interface_type: Optional[str] = None


class AgentStatus(BaseModel):
    state: str = "idle"
    label: Optional[str] = None


class DeviceProfileUpdate(BaseModel):
    profile_id: Optional[int] = None


class ProfileCreate(BaseModel):
    name: str
    color: Optional[str] = "#3b82f6"
    avatar: Optional[str] = "👤"
    daily_limit_minutes: Optional[int] = 360


class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    color: Optional[str] = None
    avatar: Optional[str] = None
    daily_limit_minutes: Optional[int] = None


class BonusUpdate(BaseModel):
    delta_minutes: int

class AliasUpdate(BaseModel):
    ip: str
    name: str


@router.get("/api/devices")
def list_devices():
    conn_db = get_db()
    now = datetime.now(timezone.utc).isoformat()
    with conn_db.connect() as conn:
        rows = conn.execute(
            """SELECT d.mac, d.ip,
                      COALESCE(d.custom_name, d.name) as name,
                      d.custom_name, d.name as raw_name, d.type, d.last_seen, d.static, d.connected,
                      d.interface_type, d.rx_rate, d.tx_rate,
                      d.profile_id, p.name as profile_name, p.color as profile_color,
                      d.os_info, d.open_ports, d.last_scan_at,
                      (SELECT 1 FROM blocks b WHERE b.target_type='device' AND b.target_id=d.mac 
                       AND b.active=1 AND b.expires_at > ? LIMIT 1) as blocked
               FROM devices d
               LEFT JOIN profiles p ON d.profile_id = p.id
               ORDER BY blocked DESC, (COALESCE(d.tx_rate, 0) + COALESCE(d.rx_rate, 0)) DESC, name COLLATE NOCASE ASC, d.mac""",
            (now,),
        ).fetchall()
    result = []
    for r in rows:
        row = dict(r)
        for key in ("os_info", "open_ports"):
            if row.get(key):
                try:
                    row[key] = json.loads(row[key])
                except Exception:
                    pass
        row["vendor"] = oui_lookup.vendor_of(row.get("mac"))
        row["type_hint"] = oui_lookup.type_hint(row.get("mac"))
        result.append(row)
    return result


@router.put("/api/devices/{mac}")
def update_device(mac: str, req: DeviceUpdate):
    conn_db = get_db()
    with conn_db.connect() as conn:
        fields = []
        params = []
        if req.name is not None:
            fields.append("custom_name=?")
            fields.append("name=?")
            params.extend([req.name, req.name])
        if req.type is not None:
            fields.append("custom_type=?")
            fields.append("type=?")
            params.extend([req.type, req.type])
        if req.interface_type is not None:
            fields.append("custom_interface_type=?")
            fields.append("interface_type=?")
            params.extend([req.interface_type, req.interface_type])
        if not fields:
            return {"ok": False, "error": "no fields"}
        params.append(mac.lower())
        conn.execute(f"UPDATE devices SET {', '.join(fields)} WHERE mac=?", params)
    return {"ok": True}


@router.put("/api/devices/{mac}/profile")
def update_device_profile(mac: str, req: DeviceProfileUpdate):
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute(
            "UPDATE devices SET profile_id=? WHERE mac=?",
            (req.profile_id, mac.lower()),
        )
    return {"ok": True}


@router.post("/api/devices/{mac}/block")
async def block_device(mac: str, request: Request):
    engine = _get_block_engine(request)
    fb_api = getattr(request.app.state, "freebox_api", None)
    external_id: Optional[str] = None
    if fb_api:
        try:
            async with fb_api.session() as session:
                token = await fb_api.login(session)
                result = await fb_api.add_wifi_mac_filter(
                    session,
                    token,
                    mac,
                    filter_type="blacklist",
                    comment="Blocked by DNS Control",
                )
                external_id = result.get("result", {}).get("id")
        except Exception as exc:
            logger.warning("Freebox WiFi MAC filter creation failed: %s", exc)
    bid = engine.add_block("device", mac.lower(), 1440, reason="Blocked from dashboard", external_id=external_id)
    engine.invalidate_cache()
    _log_action("block", "device", mac.lower(), "Blocked from dashboard")
    return {"id": bid, "blocked": True, "external_id": external_id}


@router.post("/api/devices/{mac}/unblock")
async def unblock_device(mac: str, request: Request):
    engine = _get_block_engine(request)
    conn_db = get_db()
    external_ids = []
    with conn_db.connect() as conn:
        rows = conn.execute(
            "SELECT external_id FROM blocks WHERE target_type='device' AND target_id=? AND active=1",
            (mac.lower(),),
        ).fetchall()
        external_ids = [r["external_id"] for r in rows if r["external_id"]]
        conn.execute(
            "UPDATE blocks SET active=0 WHERE target_type='device' AND target_id=? AND active=1",
            (mac.lower(),),
        )
    fb_api = getattr(request.app.state, "freebox_api", None)
    if fb_api:
        for ext_id in external_ids:
            try:
                async with fb_api.session() as session:
                    token = await fb_api.login(session)
                    await fb_api.delete_wifi_mac_filter(session, token, mac)
            except Exception as exc:
                logger.warning("Freebox WiFi MAC filter deletion failed for %s: %s", ext_id, exc)
    engine.invalidate_cache()
    _log_action("unblock", "device", mac.lower(), "Unblocked from dashboard")
    return {"ok": True, "blocked": False}


@router.post("/api/sync/freebox")
async def sync_freebox_connect(request: Request):
    """Synchronize device block state with Freebox Connect WiFi MAC filters."""
    fb_api = getattr(request.app.state, "freebox_api", None)
    if not fb_api:
        raise HTTPException(status_code=503, detail="Freebox API not configured")

    conn_db = get_db()
    now = datetime.now(timezone.utc).isoformat()
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()

    try:
        async with fb_api.session() as session:
            token = await fb_api.login(session)
            filters_resp = await fb_api.get_wifi_mac_filters(session, token, filter_type="blacklist")
    except Exception as exc:
        logger.error("Failed to fetch Freebox WiFi MAC filters: %s", exc)
        raise HTTPException(status_code=502, detail=f"Freebox API error: {exc}") from exc

    filters = filters_resp.get("result", []) if isinstance(filters_resp, dict) else []
    freebox_macs = {f["mac"].lower() for f in filters if f.get("mac") and f.get("type", "blacklist") == "blacklist"}

    with conn_db.connect() as conn:
        rows = conn.execute(
            "SELECT target_id, id, external_id FROM blocks WHERE target_type='device' AND active=1 AND expires_at > ?",
            (now,),
        ).fetchall()
        active_blocks = {r["target_id"].lower(): {"id": r["id"], "external_id": r["external_id"]} for r in rows}
        all_device_macs = {r["mac"].lower() for r in conn.execute("SELECT mac FROM devices").fetchall()}

    created = 0
    deactivated = 0

    with conn_db.connect() as conn:
        # Freebox has filter but we don't have active block -> create block
        for mac in freebox_macs:
            if mac not in active_blocks:
                conn.execute(
                    """INSERT INTO blocks (target_type, target_id, started_at, expires_at, reason, active, external_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    ("device", mac, now, tomorrow, "Synced from Freebox Connect", 1, f"{mac.upper()}-blacklist"),
                )
                created += 1

        # We have active block but Freebox has no filter -> deactivate
        for mac, info in active_blocks.items():
            if mac not in freebox_macs and mac in all_device_macs:
                conn.execute(
                    "UPDATE blocks SET active=0 WHERE id=?",
                    (info["id"],),
                )
                deactivated += 1

    engine = _get_block_engine(request)
    engine.invalidate_cache()

    return {
        "ok": True,
        "freebox_filters": len(freebox_macs),
        "created": created,
        "deactivated": deactivated,
        "filters": sorted(freebox_macs),
    }


@router.post("/api/devices/refresh")
async def trigger_discovery(request: Request):
    from freebox_dns_control.devices.discovery import DeviceDiscovery

    state = request.app.state
    discovery = DeviceDiscovery(freebox_api=getattr(state, "freebox_api", None), enable_arp=True)
    await discovery.discover()
    return {"ok": True}


@router.get("/api/agent-status")
def get_agent_status():
    conn_db = get_db()
    with conn_db.connect() as conn:
        row = conn.execute(
            "SELECT value FROM modes WHERE key = 'agent_status'"
        ).fetchone()
    if not row:
        return {"state": "idle", "label": None}
    try:
        return json.loads(row[0])
    except Exception:
        return {"state": "idle", "label": None}


# ==================== Capture tcpdump à la demande ====================
# Une seule capture active à la fois, lancée sur demande (clic sur un hôte
# dans le fil "wireshark"). tcpdump tourne via sudo -n (NOPASSWD), sortie
# texte dans data/captures/, filtrée : trafic DNS + IPs résolues du domaine.
_capture_lock = threading.Lock()
_capture: Optional[dict] = None


def _capture_dir() -> Path:
    base = Path(__file__).resolve().parents[3] / "data" / "captures"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _resolve_domain_ips(domain: str) -> List[str]:
    try:
        infos = socket.getaddrinfo(domain, None)
        return sorted({i[4][0] for i in infos})
    except Exception:
        return []


_TCPDUMP_RE = _re.compile(r"^(\d{2}:\d{2}:\d{2}\.\d+)\s+(?:\S+\s+(?:In|Out)\s+)?(?:IP|IP6)\s+(\S+)\s*>\s*(\S+?):\s+(.*)$")
_DNS_Q_RE = _re.compile(r"(\d+)[+\-*]*(?:\s+\[[^\]]+\])?\s+([A-Z0-9]+)\?\s+(\S+?)\.?\s*(?:\(\d+\))?$")
_DNS_R_RE = _re.compile(r"(?:\d+\*?\s+)?(\d+/\d+/\d+)\s+(.*)")
_FLAGS = {"[S]": "SYN", "[S.]": "SYN-ACK", "[P.]": "DATA", "[.]": "ACK", "[F.]": "FIN", "[R]": "RST", "[FP.]": "FIN+DATA"}


def _split_host(h: str):
    """'192.168.1.5.52344' -> ('192.168.1.5', '52344') ; IPv6 : port après '.' final."""
    h = h.rstrip(".,")
    if ":" in h:
        m = _re.match(r"^(.+)\.(\d+)$", h)
        if m and h.count(":") >= 2:
            return m.group(1), m.group(2)
        return h, ""
    parts = h.rsplit(".", 1)
    if len(parts) == 2 and parts[1].isdigit():
        return parts[0], parts[1]
    return h, ""


def _friendly_line(raw: str) -> str:
    """Trame tcpdump brute -> résumé ASCII lisible (pas d'hexa)."""
    m = _TCPDUMP_RE.match(raw.strip())
    if not m:
        return raw.rstrip()
    ts, src, dst, rest = m.groups()
    sh, sp = _split_host(src)
    dh, dp = _split_host(dst)
    peer = lambda h: h if len(h) < 24 else h  # noqa: E731

    # DNS question : "16455+ A? www.x.com. (52)"
    qm = _DNS_Q_RE.search(rest)
    if qm:
        rtype, name = qm.group(2), qm.group(3).rstrip(".")
        return f"{ts}  {peer(sh)}  ❓ DNS  {rtype} {name}"

    # DNS réponse : "2/0/0 A 1.2.3.4, A 5.6.7.8"
    rm = _DNS_R_RE.search(rest)
    if rm and " A " in f" {rm.group(2)}":
        answers = rm.group(2).strip().rstrip(")").strip()
        answers = _re.sub(r"\(\d+\)?\s*$", "", answers).strip()
        return f"{ts}  {peer(sh)}  ✅ DNS  {answers}"

    # TCP avec flags
    for flag, label in _FLAGS.items():
        if flag in rest:
            return f"{ts}  {peer(sh)}:{sp}  →  {peer(dh)}:{dp}  TCP {label}"

    # UDP / autres
    um = _re.search(r"UDP, length (\d+)", rest)
    if um:
        return f"{ts}  {peer(sh)}:{sp}  →  {peer(dh)}:{dp}  UDP ({um.group(1)} octets)"
    # ICMP
    if "ICMP" in rest or "icmp" in rest:
        return f"{ts}  {peer(sh)}  →  {peer(dh)}  ICMP  {rest.strip()}"
    return f"{ts}  {peer(sh)}:{sp}  →  {peer(dh)}:{dp}  {rest.strip()}"


def _capture_relevant(line: str, domain: str, ips: List[str]) -> bool:
    if domain in line:
        return True
    return any(ip in line for ip in ips)


@router.get("/api/capture")
def capture_status():
    c = _capture
    if not c:
        return {"active": False}
    alive = c["proc"] is not None and c["proc"].poll() is None
    return {
        "active": alive,
        "finished": c.get("finished", False),
        "domain": c["domain"],
        "ips": c["ips"],
        "started_at": c["started_at"],
        "limit_reason": c.get("limit_reason"),
    }


class CaptureRequest(BaseModel):
    domain: str


@router.post("/api/capture/start")
def capture_start(request: CaptureRequest):
    global _capture
    domain = request.domain.strip().lower().rstrip(".")
    if not _re.fullmatch(r"[a-z0-9._-]{1,253}", domain):
        raise HTTPException(400, "domaine invalide")
    ips = _resolve_domain_ips(domain)

    with _capture_lock:
        if _capture and _capture["proc"] and _capture["proc"].poll() is None:
            try:
                os.killpg(_capture["proc"].pid, signal.SIGTERM)
            except Exception:
                pass
        _time.sleep(0.3)

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out_file = _capture_dir() / f"capture-{stamp}.txt"
        handle = open(out_file, "w", buffering=1, encoding="utf-8", errors="replace")
        bpf = "port 53"
        if ips:
            bpf += " or (" + " or ".join(f"host {ip}" for ip in ips) + ")"
        proc = subprocess.Popen(
            ["/usr/bin/tcpdump", "-i", "any", "-nn", "-l",
             "-s", "512", "-c", "4000", bpf],
            stdout=handle, stderr=subprocess.PIPE,
            start_new_session=True,
        )
        _capture = {
            "proc": proc, "domain": domain, "ips": ips,
            "file": str(out_file), "handle": handle,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished": False, "limit_reason": None,
        }

        def _watchdog():
            try:
                proc.wait(timeout=600)
                _capture["limit_reason"] = _capture["limit_reason"] or "fin (limite ou arrêt)"
            except Exception:
                pass
            _capture["finished"] = True
            try:
                _capture["handle"].close()
            except Exception:
                pass

        threading.Thread(target=_watchdog, daemon=True).start()

    return {"ok": True, "domain": domain, "ips": ips, "file": out_file.name}


@router.post("/api/capture/stop")
def capture_stop():
    global _capture
    with _capture_lock:
        if _capture and _capture["proc"] and _capture["proc"].poll() is None:
            try:
                os.killpg(_capture["proc"].pid, signal.SIGTERM)
            except Exception:
                pass
            _capture["finished"] = True
            _capture["limit_reason"] = "arrêté manuellement"
    return {"ok": True}


@router.get("/api/capture/tail")
def capture_tail(after: int = 0, limit: int = 200):
    c = _capture
    if not c:
        raise HTTPException(404, "aucune capture")
    try:
        with open(c["file"], encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
    except FileNotFoundError:
        return {"lines": [], "next": after, "total": 0, "active": False}
    total = len(all_lines)
    # après=0 -> fenêtre glissante sur la fin du fichier ; sinon lecture incrémentale
    start = after if after > 0 else max(0, total - limit)
    lines = all_lines[start:start + limit]
    kept = [
        _friendly_line(ln)
        for ln in lines
        if _capture_relevant(ln, c["domain"], c["ips"])
    ]
    alive = c["proc"] is not None and c["proc"].poll() is None
    return {
        "lines": kept, "next": min(after + limit, total), "total": total,
        "active": alive, "finished": c.get("finished", False),
        "domain": c["domain"], "ips": c["ips"],
        "limit_reason": c.get("limit_reason"),
    }


# ==================== Coupure WiFi planifiée ====================

class WifiScheduleIn(BaseModel):
    profile_id: int
    days: str  # 7 caractères 0/1, index 0 = lundi
    start_time: str  # "HH:MM"
    end_time: str    # "HH:MM"
    enabled: bool = True
    exclude_macs: List[str] = []


_WIFI_SCHEDULER = None


def register_wifi_scheduler(sched) -> None:
    """Appelé par main.py au démarrage (l'instance uvicorn de l'app n'est
    pas la même que web.main.app, on garde donc une référence directe)."""
    global _WIFI_SCHEDULER
    _WIFI_SCHEDULER = sched


def _get_scheduler_if_available() -> WifiScheduler:
    if _WIFI_SCHEDULER is not None:
        return _WIFI_SCHEDULER
    try:
        from freebox_dns_control.web.main import app
        sched = getattr(app.state, "wifi_scheduler", None)
    except Exception:
        sched = None
    if not sched:
        raise HTTPException(503, "planificateur WiFi indisponible")
    return sched


def _get_wifi_scheduler(request: Request) -> WifiScheduler:
    sched = getattr(request.app.state, "wifi_scheduler", None)
    if not sched:
        raise HTTPException(503, "planificateur WiFi indisponible")
    return sched


@router.get("/api/wifi-schedule")
def wifi_schedule_list(request: Request):
    sched = _get_wifi_scheduler(request)
    conn_db = get_db()
    with conn_db.connect() as conn:
        profiles = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM profiles")}
    out = []
    for s in sched.list_schedules():
        s["profile_name"] = profiles.get(s["profile_id"], f"Profil {s['profile_id']}")
        s["days_labels"] = [DAY_LABELS[i] for i, c in enumerate(s["days"]) if c == "1"]
        out.append(s)
    return out


@router.get("/api/wifi-schedule/external")
async def wifi_schedule_external(request: Request):
    """Coupures WiFi en vigueur créées hors dashboard (appli Free Connect, etc.)."""
    sched = _get_wifi_scheduler(request)
    try:
        cuts = await sched.list_external_cuts()
    except Exception:
        cuts = []
    return cuts


@router.post("/api/wifi-schedule")
def wifi_schedule_create(request: WifiScheduleIn, http_request: Request):
    if len(request.days) != 7 or any(c not in "01" for c in request.days):
        raise HTTPException(400, "days doit contenir 7 caractères 0/1")
    conn_db = get_db()
    with conn_db.connect() as conn:
        if not conn.execute("SELECT 1 FROM profiles WHERE id=?", (request.profile_id,)).fetchone():
            raise HTTPException(404, "profil inconnu")
    sched_obj = _get_scheduler_if_available()
    if request.profile_id in sched_obj.protected_profile_ids():
        raise HTTPException(403, "Ce profil est protégé : il ne peut pas faire l'objet d'une coupure WiFi planifiée.")
    sid = sched_obj.add(request.profile_id, request.days, request.start_time, request.end_time,
                        request.enabled, exclude_macs=request.exclude_macs)
    _log_action("wifi_schedule_create", "profile", str(request.profile_id), f"{request.start_time}-{request.end_time}")
    return {"ok": True, "id": sid}


@router.put("/api/wifi-schedule/{schedule_id}")
async def wifi_schedule_update(schedule_id: int, request: WifiScheduleIn):
    if len(request.days) != 7 or any(c not in "01" for c in request.days):
        raise HTTPException(400, "days doit contenir 7 caractères 0/1")
    conn_db = get_db()
    with conn_db.connect() as conn:
        if not conn.execute("SELECT 1 FROM wifi_schedules WHERE id=?", (schedule_id,)).fetchone():
            raise HTTPException(404, "plan introuvable")
    sched_obj = _get_scheduler_if_available()
    if request.profile_id in sched_obj.protected_profile_ids():
        raise HTTPException(403, "Ce profil est protégé : il ne peut pas faire l'objet d'une coupure WiFi planifiée.")
    await sched_obj.update(schedule_id, profile_id=request.profile_id, days=request.days,
                           start_time=request.start_time, end_time=request.end_time,
                           enabled=request.enabled, exclude_macs=request.exclude_macs)
    _log_action("wifi_schedule_update", "profile", str(request.profile_id), f"#{schedule_id} {request.start_time}-{request.end_time}")
    return {"ok": True}


@router.post("/api/wifi-schedule/{schedule_id}/toggle")
async def wifi_schedule_toggle(request: Request, schedule_id: int):
    sched = _get_wifi_scheduler(request)
    conn_db = get_db()
    with conn_db.connect() as conn:
        row = conn.execute("SELECT enabled FROM wifi_schedules WHERE id=?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(404, "plan introuvable")
    await sched.set_enabled(schedule_id, not bool(row[0]))
    return {"ok": True, "enabled": not bool(row[0])}


@router.delete("/api/wifi-schedule/{schedule_id}")
async def wifi_schedule_delete(request: Request, schedule_id: int):
    sched = _get_wifi_scheduler(request)
    await sched.delete(schedule_id)
    _log_action("wifi_schedule_delete", "profile", str(schedule_id), "")
    return {"ok": True}


@router.post("/api/agent-status")
def set_agent_status(req: AgentStatus):
    conn_db = get_db()
    now = datetime.now(timezone.utc).isoformat()
    with conn_db.connect() as conn:
        conn.execute(
            """INSERT INTO modes (key, value, updated_at) VALUES (:k, :v, :u)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            {"k": "agent_status", "v": json.dumps({"state": req.state, "label": req.label, "since": now}), "u": now},
        )
    return {"ok": True}


@router.get("/api/recent-actions")
def list_recent_actions():
    conn_db = get_db()
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    with conn_db.connect() as conn:
        rows = conn.execute(
            "SELECT id, action, target_type, target_id, detail, created_at FROM action_log ORDER BY created_at DESC LIMIT 12"
        ).fetchall()
        active_blocks = {
            (r[0], r[1])
            for r in conn.execute(
                """SELECT target_type, target_id FROM blocks
                   WHERE active = 1 AND (expires_at IS NULL OR expires_at > :now)""",
                {"now": now},
            )
        }
    # Un blocage n'est montré que tant qu'il est réellement actif.
    out = []
    for r in rows:
        if r["action"] == "block" and (r["target_type"], r["target_id"]) not in active_blocks:
            continue
        out.append(dict(r))
        if len(out) >= 3:
            break
    return out


@router.get("/api/events")
def list_events(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
):
    conn_db = get_db()
    now = datetime.now(timezone.utc)
    try:
        start = datetime.fromisoformat(from_date) if from_date else now - timedelta(hours=24)
    except ValueError:
        start = now - timedelta(hours=24)
    try:
        end = datetime.fromisoformat(to_date) if to_date else now
    except ValueError:
        end = now
    start_str = start.strftime('%Y-%m-%d %H:%M:%S')
    end_str = end.strftime('%Y-%m-%d %H:%M:%S')
    with conn_db.connect() as conn:
        rows = conn.execute(
            """SELECT a.id, a.action, a.target_type, a.target_id, a.detail, a.created_at,
                      d.name as device_name
               FROM action_log a
               LEFT JOIN devices d ON a.target_type = 'device' AND a.target_id = d.mac
               WHERE a.created_at BETWEEN ? AND ?
               ORDER BY a.created_at""",
            (start_str, end_str),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/aliases")
def list_aliases():
    conn_db = get_db()
    with conn_db.connect() as conn:
        rows = conn.execute("SELECT ip, name FROM device_aliases ORDER BY name").fetchall()
    return [dict(r) for r in rows]


@router.get("/api/profiles")
def list_profiles():
    """Profils + temps actif 24 h.

    Deux passes indexées (par mac, puis par ip sans mac) au lieu d'un
    sous-select corrélé avec JOIN OR : sur 7 M lignes l'OR empêche tout
    usage d'index et la requête corrélée rescannait une fois par profil.
    """
    conn_db = get_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    with conn_db.connect() as conn:
        rows = conn.execute(
            """SELECT p.*, COALESCE(dc.cnt, 0) as device_count
               FROM profiles p
               LEFT JOIN (
                   SELECT profile_id, COUNT(mac) AS cnt
                   FROM devices WHERE profile_id IS NOT NULL GROUP BY profile_id
               ) dc ON dc.profile_id = p.id
               ORDER BY p.name""",
        ).fetchall()

        by_profile: dict[int, dict[str, int]] = {}
        passes = (
            # Pass A : correspondance par mac (la plus fiable)
            "dev.mac IS NOT NULL AND dev.mac = q.source_mac",
            # Pass B : correspondance par ip uniquement quand pas de mac (anti double comptage)
            "dev.ip IS NOT NULL AND dev.ip = q.source_ip AND q.source_mac IS NULL",
        )
        for cond in passes:
            stats = conn.execute(
                f"""SELECT dev.profile_id AS pid, COUNT(*) AS requests,
                           COUNT(DISTINCT q.source_ip || '|' || COALESCE(q.source_mac, '')
                                 || '|' || substr(q.timestamp, 1, 16)) AS minutes
                    FROM dns_queries q INDEXED BY idx_queries_time
                    JOIN devices dev ON {cond}
                    WHERE q.timestamp > :cutoff AND q.service_key IS NOT NULL
                    GROUP BY dev.profile_id""",
                {"cutoff": cutoff},
            ).fetchall()
            for pid, requests, minutes in stats:
                if pid is None:
                    continue
                entry = by_profile.setdefault(pid, {"requests": 0, "minutes": 0})
                entry["requests"] += requests
                entry["minutes"] += minutes

    out = []
    for r in rows:
        d = dict(r)
        agg = by_profile.get(d["id"], {"requests": 0, "minutes": 0})
        d["used_minutes"] = agg["minutes"]
        d["used_requests"] = agg["requests"]
        out.append(d)
    return out


@router.post("/api/profiles")
def create_profile(req: ProfileCreate):
    conn_db = get_db()
    with conn_db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO profiles (name, color, avatar, daily_limit_minutes) VALUES (?, ?, ?, ?)",
            (req.name.strip(), req.color, req.avatar, req.daily_limit_minutes),
        )
    return {"id": cur.lastrowid}


@router.put("/api/profiles/{profile_id}")
def update_profile(profile_id: int, req: ProfileUpdate):
    conn_db = get_db()
    fields: List[str] = []
    values: List[Any] = []
    if req.name is not None:
        fields.append("name=?")
        values.append(req.name.strip())
    if req.color is not None:
        fields.append("color=?")
        values.append(req.color)
    if req.avatar is not None:
        fields.append("avatar=?")
        values.append(req.avatar)
    if req.daily_limit_minutes is not None:
        fields.append("daily_limit_minutes=?")
        values.append(req.daily_limit_minutes)
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")
    values.append(profile_id)
    with conn_db.connect() as conn:
        conn.execute(f"UPDATE profiles SET {', '.join(fields)} WHERE id=?", values)
    return {"ok": True}


@router.post("/api/profiles/{profile_id}/bonus")
def update_profile_bonus(profile_id: int, req: BonusUpdate):
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute(
            "UPDATE profiles SET bonus_minutes = bonus_minutes + ? WHERE id=?",
            (req.delta_minutes, profile_id),
        )
        row = conn.execute("SELECT bonus_minutes FROM profiles WHERE id=?", (profile_id,)).fetchone()
    return {"ok": True, "bonus_minutes": row["bonus_minutes"] if row else 0}


@router.delete("/api/profiles/{profile_id}")
def delete_profile(profile_id: int):
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute("UPDATE devices SET profile_id=NULL WHERE profile_id=?", (profile_id,))
        conn.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
    return {"ok": True}


@router.put("/api/aliases/{ip}")
def upsert_alias(ip: str, req: AliasUpdate):
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute(
            """INSERT INTO device_aliases (ip, name, updated_at)
               VALUES (?, ?, datetime('now'))
               ON CONFLICT(ip) DO UPDATE SET
               name=excluded.name, updated_at=excluded.updated_at""",
            (ip, req.name.strip()),
        )
    return {"ok": True}


@router.delete("/api/aliases/{ip}")
def delete_alias(ip: str):
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute("DELETE FROM device_aliases WHERE ip=?", (ip,))
    return {"ok": True}


def _get_block_engine(request: Request) -> BlockEngine:
    engine: BlockEngine | None = getattr(request.app.state, "block_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="Block engine not initialized")
    return engine


@router.post("/api/pause")
def create_pause(req: PauseRequest, request: Request):
    if req.target_type not in ("device", "service"):
        raise HTTPException(status_code=400, detail="Invalid target_type")
    engine = _get_block_engine(request)
    bid = engine.add_block(req.target_type, req.target_id, req.duration_minutes, req.reason)
    return {"id": bid}


@router.get("/api/usage")
def usage(since_hours: int = 24):
    return usage_aggregator.activity_sessions(since_hours=since_hours)


@router.get("/api/usage/by-child")
def usage_by_child(since_hours: int = 24):
    return usage_aggregator.profile_service_summary(since_hours=since_hours)


@router.get("/api/usage/by-child/hourly")
def usage_by_child_hourly(since_hours: int = 24):
    conn_db = get_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=since_hours)).isoformat()
    with conn_db.connect() as conn:
        rows = conn.execute(
            """SELECT
                      p.id AS profile_id,
                      p.name AS profile_name,
                      p.avatar AS profile_avatar,
                      p.color AS profile_color,
                      strftime('%Y-%m-%dT%H:00:00', q.timestamp) AS hour,
                      COUNT(DISTINCT COALESCE(q.source_mac, '') || '-' || COALESCE(q.source_ip, '') || '-' || strftime('%Y-%m-%d %H:%M:00', q.timestamp)) AS active_minutes
               FROM dns_queries q
               LEFT JOIN devices d ON d.mac = q.source_mac OR d.ip = q.source_ip
               LEFT JOIN profiles p ON p.id = d.profile_id
               WHERE q.timestamp > ? AND p.id IS NOT NULL
               GROUP BY p.id, hour
               ORDER BY hour ASC""",
            (cutoff,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/devices/summary")
def device_summary(since_hours: int = 24):
    return usage_aggregator.device_summary(since_hours=since_hours)


@router.get("/api/history")
def history(
    device: Optional[str] = None,
    profile_id: Optional[int] = None,
    service: Optional[str] = None,
    domain: Optional[str] = None,
    status: str = Query("all"),
    from_ts: Optional[str] = None,
    to_ts: Optional[str] = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(50),
):
    """Historique paginé des requêtes DNS (la plus récente d'abord)."""
    f = history_module.HistoryFilters(
        device=device, profile_id=profile_id, service=service,
        domain=domain, status=status, from_ts=from_ts, to_ts=to_ts,
    )
    return history_module.page(f, page_no=page, per_page=per_page)


@router.get("/api/history/summary")
def history_summary(
    device: Optional[str] = None,
    profile_id: Optional[int] = None,
    service: Optional[str] = None,
    domain: Optional[str] = None,
    status: str = Query("all"),
    from_ts: Optional[str] = None,
    to_ts: Optional[str] = None,
):
    """KPIs, top domaines, temps par service et série horaire de l'historique."""
    f = history_module.HistoryFilters(
        device=device, profile_id=profile_id, service=service,
        domain=domain, status=status, from_ts=from_ts, to_ts=to_ts,
    )
    return history_module.summary(f)


@router.get("/api/profiles/usage24")
def profiles_usage24():
    """Temps consommé sur 24 h par profil : par service et par appareil.

    Une seule passe indexée sur dns_queries (grouper par ip+mac+service),
    fusion en Python via le registre appareils -> profils. Les profils
    enfants (Enfant3, Enfant2, Enfant1) sont listés en premier.
    """
    conn_db = get_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    with conn_db.connect() as conn:
        profiles = [dict(r) for r in conn.execute(
            "SELECT id, name, color, avatar FROM profiles ORDER BY name"
        ).fetchall()]
        # mac/ip -> (profile_id, device_name)
        dev_map: dict[str, tuple[Optional[int], Optional[str]]] = {}
        for mac, ip, pid, name, custom_name in conn.execute(
            "SELECT mac, ip, profile_id, name, custom_name FROM devices"
        ):
            label = custom_name or name or ip or mac
            if mac:
                dev_map[mac.lower()] = (pid, label)
            if ip:
                dev_map.setdefault(ip, (pid, label))
        alias_map = {r[0]: r[1] for r in conn.execute(
            "SELECT ip, name FROM device_aliases"
        )}

        cells = conn.execute(
            """SELECT q.source_ip AS ip, q.source_mac AS mac, q.service_key AS service,
                      COUNT(*) AS requests,
                      COUNT(DISTINCT substr(q.timestamp, 1, 16)) AS minutes
               FROM dns_queries q INDEXED BY idx_queries_time
               WHERE q.timestamp > :cutoff AND q.service_key IS NOT NULL
               GROUP BY q.source_ip, q.source_mac, q.service_key""",
            {"cutoff": cutoff},
        ).fetchall()

        # Densité d'activité par heure (proxy d'usage réel : un appareil
        # en veille génère ~0 requêtes, un usage actif en génère en continu)
        # Fenêtre de nuit en heures UTC (locale 22h-7h)
        # La VM NAS tourne en UTC : offset Paris explicite (sinon 0 en hiver
        # et fenêtre nocturne décalée d'1 h).
        utc_off = int((datetime.now(ZoneInfo("Europe/Paris")).utcoffset() or timedelta(0)).total_seconds() // 3600)
        night_utc_hours = sorted({(h - utc_off) % 24 for h in range(22, 24)} | {(h - utc_off) % 24 for h in range(0, 7)})
        night_hh = [f"{h:02d}" for h in night_utc_hours]
        hh_ph = ",".join("?" for _ in night_hh)
        night_min_rows = conn.execute(
            f"""SELECT q.source_mac, q.service_key, substr(q.timestamp, 1, 16) AS minute
               FROM dns_queries q INDEXED BY idx_queries_time
               WHERE q.timestamp > ? AND q.source_mac IS NOT NULL
                 AND q.service_key IS NOT NULL AND substr(q.timestamp, 12, 2) IN ({hh_ph})""",
            (cutoff, *night_hh),
        ).fetchall()

        hourly: dict[str, dict[int, int]] = {}
        for mac, h, m in conn.execute(
            """SELECT q.source_mac, CAST(strftime('%H', q.timestamp) AS INT),
                      COUNT(DISTINCT substr(q.timestamp, 1, 16))
               FROM dns_queries q INDEXED BY idx_queries_time
               WHERE q.timestamp > :cutoff AND q.source_mac IS NOT NULL
               GROUP BY q.source_mac, strftime('%H', q.timestamp)""",
            {"cutoff": cutoff},
        ):
            hourly[mac.lower()] = hourly.get(mac.lower(), {})
            hourly[mac.lower()][h] = m

        # Minutes réelles par appareil : TOUTES les requêtes DNS (pas seulement
        # les services reconnus) + trafic Freebox rx/tx (le cache DNS local
        # d'un PC en jeu/vidéo ne génère quasi aucune requête pendant des heures).
        minutes_dns: dict[str, set] = {}
        for mac, ip, minute in conn.execute(
            """SELECT source_mac, source_ip, substr(timestamp, 1, 16)
               FROM dns_queries INDEXED BY idx_queries_time
               WHERE timestamp > :cutoff""",
            {"cutoff": cutoff},
        ):
            if mac:
                minutes_dns.setdefault(mac.lower(), set()).add(minute)
            if ip:
                minutes_dns.setdefault(ip, set()).add(minute)
        # Seuil d'activité réseau : rx+tx >= 50 KB/s (inactif ~0.1-0.4 KB/s).
        # Le filaire n'expose pas de rate instantané : on utilise le delta des
        # compteurs cumulés rx_bytes/tx_bytes entre deux échantillons.
        TRAFFIC_ACTIVE_BPS = 50_000
        TRAFFIC_SAMPLE_MINUTES = 5  # intervalle de discovery
        traffic_minutes: dict[str, int] = {}
        prev: dict[str, tuple] = {}
        for mac, ts, rxr, txr, rxb, txb in conn.execute(
            """SELECT mac, ts,
                      COALESCE(rx_rate, 0), COALESCE(tx_rate, 0),
                      COALESCE(rx_bytes, 0), COALESCE(tx_bytes, 0)
               FROM device_traffic_samples
               WHERE ts > :cutoff ORDER BY mac, ts""",
            {"cutoff": cutoff},
        ):
            active = (rxr + txr) >= TRAFFIC_ACTIVE_BPS
            p = prev.get(mac)
            if p is not None:
                try:
                    dt = (datetime.fromisoformat(ts) - datetime.fromisoformat(p[0])).total_seconds()
                except Exception:
                    dt = 0.0
                if 60 <= dt <= 900:
                    delta = max(0, rxb - p[1]) + max(0, txb - p[2])
                    if delta >= TRAFFIC_ACTIVE_BPS * dt:
                        active = True
            prev[mac] = (ts, rxb, txb)
            if active:
                traffic_minutes[mac] = traffic_minutes.get(mac, 0) + TRAFFIC_SAMPLE_MINUTES

    per_profile: dict[int, dict[str, Any]] = {
        p["id"]: {
            "profile_id": p["id"], "profile_name": p["name"], "avatar": p["avatar"],
            "color": p["color"], "total_minutes": 0, "total_requests": 0,
            "services": {}, "devices": {},
        }
        for p in profiles
    }
    unassigned = {"services": {}, "devices": {}, "total_minutes": 0, "total_requests": 0}

    for ip, mac, service, requests, minutes in cells:
        pid, label = dev_map.get((mac or "").lower() if mac else None, (None, None)) or (None, None)
        if label is None and ip:
            pid2, label2 = dev_map.get(ip, (None, None))
            if label2:
                pid, label = pid2, label2
        if label is None and ip:
            label = alias_map.get(ip) or ip
        bucket = per_profile.get(pid) if pid else unassigned
        if label is None:
            continue
        svc = bucket["services"].setdefault(service, {"service": service, "minutes": 0, "requests": 0})
        svc["minutes"] += minutes
        svc["requests"] += requests
        dev = bucket["devices"].setdefault(label, {"device": label, "minutes": 0, "requests": 0})
        dev["minutes"] += minutes
        dev["requests"] += requests
        bucket["total_requests"] += requests

    # Minutes réelles par appareil : trafic Freebox autoritaire quand les
    # compteurs/rates sont disponibles (sinon fallback = minutes DNS toutes
    # requêtes, union par appareil — un même appareil à plusieurs MACs est
    # compté une seule fois, pas de somme multi-MAC).
    with conn_db.connect() as conn:
        sample_counts: dict[str, int] = {}
        has_traffic: set[str] = set()
        for mac, n, n_data in conn.execute(
            """SELECT mac, COUNT(*),
                      SUM(CASE WHEN COALESCE(rx_rate,0)+COALESCE(tx_rate,0) > 0
                            OR COALESCE(rx_bytes,0)+COALESCE(tx_bytes,0) > 0
                          THEN 1 ELSE 0 END)
               FROM device_traffic_samples WHERE ts > :cutoff GROUP BY mac""",
            {"cutoff": cutoff},
        ):
            sample_counts[mac.lower()] = n
            if n_data:
                has_traffic.add(mac.lower())
        groups: dict[str, tuple[Optional[int], set, int, bool]] = {}
        for mac, ip, pid, name, custom_name in conn.execute(
            "SELECT mac, ip, profile_id, name, custom_name FROM devices"
        ):
            label = custom_name or name or ip or mac
            if not label:
                continue
            pid0, dns_set, traf, auth0 = groups.get(label, (pid, set(), 0, False))
            if mac:
                dns_set |= minutes_dns.get(mac.lower(), set()) or set()
                traf = max(traf, traffic_minutes.get(mac.lower(), 0))
            if ip:
                dns_set |= minutes_dns.get(ip, set()) or set()
            authoritative = False
            if mac and mac.lower() in has_traffic and sample_counts.get(mac.lower(), 0) >= 6:
                authoritative = True
            groups[label] = (pid0 if pid0 is not None else pid, dns_set, traf, authoritative or auth0)
        for label, (pid, dns_set, traf, authoritative) in groups.items():
            total = traf if authoritative else len(dns_set)
            total = min(total, 1440)  # fenêtre 24 h
            if total <= 0:
                continue
            bucket = per_profile.get(pid) if pid else unassigned
            dev = bucket["devices"].setdefault(label, {"device": label, "minutes": 0, "requests": 0})
            dev["minutes"] = max(dev["minutes"], total)
    for bucket in list(per_profile.values()) + [unassigned]:
        bucket["total_minutes"] = sum(d["minutes"] for d in bucket["devices"].values())

    # Services nocturnes par appareil : minutes + plus longue session continue
    def _longest_run(minutes_set: set) -> int:
        best = cur = 0
        prev = None
        for m in sorted(minutes_set):
            try:
                cur_min = int(m[11:13]) * 60 + int(m[14:16])
            except Exception:
                continue
            if prev is not None and cur_min - prev == 1:
                cur += 1
            else:
                cur = 1
            best = max(best, cur)
            prev = cur_min
        return best

    mac_service_night: dict[str, dict[str, list[str]]] = {}
    for mac, service, minute in night_min_rows:
        mac_service_night.setdefault((mac or "").lower(), {}).setdefault(service, []).append(minute)

    # heures locales (offset UTC -> Europe/Paris) + détection nocturne
    utc_offset = int((datetime.now(ZoneInfo("Europe/Paris")).utcoffset() or timedelta(0)).total_seconds() // 3600)
    label_to_mac = {lbl: m for m, (pid, lbl) in dev_map.items() if ":" in m}
    for data in list(per_profile.values()) + [unassigned]:
        for dev in data["devices"].values():
            dev_hours = [0] * 24
            mac = label_to_mac.get(dev["device"])
            if mac and mac in hourly:
                for h, m in hourly[mac].items():
                    dev_hours[(h + utc_offset) % 24] += m
            dev["hours"] = dev_hours
            mac = label_to_mac.get(dev["device"])
            svc_map = mac_service_night.get(mac or "", {})
            from datetime import datetime as _dt, timedelta as _td

            def _night_span(minutes: list) -> dict:
                """Plage locale active + segments d'heures contigus."""
                local_mins = []
                for m in minutes:
                    try:
                        dt = _dt.strptime(m, "%Y-%m-%dT%H:%M")
                    except Exception:
                        continue
                    local = dt + _td(hours=utc_off)
                    local_mins.append(local)
                if not local_mins:
                    return {}
                local_mins.sort()
                start, end = local_mins[0], local_mins[-1]
                hours = sorted({(start + _td(hours=i)).hour for i in range((end.date() - start.date()).days * 24 + end.hour - start.hour + 1)})
                hours = sorted(set(dt.hour for dt in local_mins))
                segments = []
                for h in hours:
                    if segments and h == segments[-1][1] + 1:
                        segments[-1][1] = h
                    else:
                        segments.append([h, h])
                ranges = [
                    f"{a:02d}h" if a == b else f"{a:02d}h→{(b + 1) % 24:02d}h"
                    for a, b in segments
                ]
                return {
                    "span_start": start.strftime("%H:%M"),
                    "span_end": end.strftime("%H:%M"),
                    "hour_ranges": ranges,
                }

            dev["night_services"] = sorted(
                (
                    {
                        "service": s,
                        "minutes": len(set(ms)),
                        "longest_run": _longest_run(set(ms)),
                        **_night_span(ms),
                    }
                    for s, ms in svc_map.items()
                ),
                key=lambda x: x["minutes"], reverse=True,
            )[:5]

    out = []
    children_first = {"Enfant3": 0, "Enfant2": 1, "Enfant1": 2}
    for p in sorted(profiles, key=lambda x: (children_first.get(x["name"], 99), x["name"].lower())):
        data = per_profile[p["id"]]
        data["services"] = sorted(data["services"].values(), key=lambda s: s["minutes"], reverse=True)
        data["devices"] = sorted(data["devices"].values(), key=lambda d: d["minutes"], reverse=True)
        out.append(data)
    unassigned["services"] = sorted(unassigned["services"].values(), key=lambda s: s["minutes"], reverse=True)
    unassigned["devices"] = sorted(unassigned["devices"].values(), key=lambda d: d["minutes"], reverse=True)
    return {"profiles": out, "unassigned": unassigned, "cutoff": cutoff}


@router.get("/api/nightly-sessions")
def nightly_sessions(
    days: int = 7,
    start_hour: int = 22,
    end_hour: int = 7,
    service: Optional[str] = None,
):
    """Sessions nocturnes (fenêtre locale, défaut 22h→7h) par profil/appareil/service.

    Les timestamps DNS sont en UTC : conversion en heure locale, puis
    regroupement en sessions (écart <= 8 min). Les blocs isolés (< 3 requêtes
    ET < 4 min) sont écartés — keepalives, pas usage réel. Les sessions
    traversant minuit local sont rattachées à la date de leur début.
    """
    conn_db = get_db()
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
    # La VM NAS tourne en UTC : l'offset "local" est Europe/Paris, pas le TZ
    # système (sinon utc_off = 0 et la fenêtre nocturne est décalée d'1 h).
    paris_now = datetime.now(ZoneInfo("Europe/Paris"))
    utc_off = int((paris_now.utcoffset() or timedelta(0)).total_seconds() // 3600)
    night_hours_utc = sorted(
        {(h - utc_off) % 24 for h in range(start_hour, 24)}
        | {(h - utc_off) % 24 for h in range(0, max(end_hour, 1))}
    )
    # substr() renvoie du TEXTE : les heures doivent être passées en
    # chaînes 'HH' (des entiers ne matchent jamais).
    night_hh = [f"{h:02d}" for h in night_hours_utc]
    hh_ph = ",".join("?" for _ in night_hh)
    with conn_db.connect() as conn:
        profiles = [dict(r) for r in conn.execute(
            "SELECT id, name, color, avatar FROM profiles"
        ).fetchall()]
        merged = {m.lower(): c.lower() for m, c in conn.execute(
            "SELECT mac, canonical_mac FROM merged_macs"
        )}
        dev_map: dict[str, tuple[Optional[int], Optional[str]]] = {}
        label_pid: dict[str, Optional[int]] = {}
        for mac, ip, pid, name, custom_name in conn.execute(
            "SELECT mac, ip, profile_id, name, custom_name FROM devices"
        ):
            label = custom_name or name or ip or mac
            if not label:
                continue
            if mac:
                cm = merged.get(mac.lower(), mac.lower())
                dev_map[cm] = (pid, label)
                label_pid.setdefault(label, pid)
            if ip:
                dev_map.setdefault(ip, (pid, label))
                label_pid.setdefault(label, pid)

        sql = f"""SELECT substr(timestamp, 1, 16) AS minute, source_mac, source_ip, service_key
               FROM dns_queries INDEXED BY idx_queries_time
               WHERE timestamp > ? AND substr(timestamp, 12, 2) IN ({hh_ph})
                 AND service_key IS NOT NULL"""
        params: list[Any] = [cutoff, *night_hh]
        if service:
            sql += " AND service_key = ?"
            params.append(service)
        events: dict[tuple[str, str], list[datetime]] = {}
        for minute, mac, ip, svc in conn.execute(sql, params):
            label = None
            if mac:
                cm = merged.get(mac.lower(), mac.lower())
                label = dev_map.get(cm, (None, None))[1]
            if not label and ip:
                label = dev_map.get(ip, (None, None))[1]
            if not label:
                label = ip
            if not label:
                continue
            try:
                dt = datetime.strptime(minute, "%Y-%m-%dT%H:%M")
            except ValueError:
                try:
                    dt = datetime.strptime(minute, "%Y-%m-%d %H:%M")
                except ValueError:
                    continue
            events.setdefault((label, svc), []).append(dt + timedelta(hours=utc_off))

    def _clusters(mins: list[datetime]) -> list[tuple[list, int]]:
        ordered = sorted(mins)
        out: list[tuple[list, int]] = []
        cur = [ordered[0], ordered[0]]
        n = 1
        for dt in ordered[1:]:
            if (dt - cur[1]).total_seconds() <= 8 * 60:
                cur[1] = dt
                n += 1
            else:
                out.append((cur, n))
                cur = [dt, dt]
                n = 1
        out.append((cur, n))
        return out

    per_profile: dict[Optional[int], dict[str, Any]] = {
        p["id"]: {
            "profile_id": p["id"], "profile_name": p["name"], "avatar": p["avatar"],
            "color": p["color"], "total_requests": 0, "devices": {},
        }
        for p in profiles
    }
    unassigned = {"profile_id": None, "profile_name": "Non assignés", "avatar": "❓",
                  "color": None, "total_requests": 0, "devices": {}}

    for (label, svc), locals_ in events.items():
        mins_set = sorted(set(locals_))
        kept = [c for c in _clusters(mins_set)
                if c[1] >= 3 or (c[0][1] - c[0][0]).total_seconds() >= 4 * 60]
        if not kept:
            continue
        days_map: dict[str, list[str]] = {}
        for s, _n in kept:
            d = s[0].strftime("%Y-%m-%d")
            rng = f"{s[0].strftime('%H:%M')}–{s[1].strftime('%H:%M')}"
            days_map.setdefault(d, []).append(rng)
        entry = {
            "service": svc,
            "requests": len(locals_),
            "nights": len(days_map),
            "sessions": [{"date": d, "ranges": rs} for d, rs in sorted(days_map.items())],
            "last": max(locals_).strftime("%H:%M"),
        }
        bucket = per_profile.get(label_pid.get(label)) or unassigned
        dev = bucket["devices"].setdefault(label, {"device": label, "total_requests": 0, "services": []})
        dev["services"].append(entry)
        dev["total_requests"] += len(locals_)
        bucket["total_requests"] += len(locals_)

    children_first = {"Enfant3": 0, "Enfant2": 1, "Enfant1": 2}
    out = []
    for p in sorted(profiles, key=lambda x: (children_first.get(x["name"], 99), x["name"].lower())):
        data = per_profile[p["id"]]
        data["devices"] = sorted(
            (d for d in data["devices"].values() if d["services"]),
            key=lambda d: d["total_requests"], reverse=True,
        )
        for d in data["devices"]:
            d["services"].sort(key=lambda s: s["requests"], reverse=True)
        out.append(data)
    unassigned["devices"] = sorted(
        (d for d in unassigned["devices"].values() if d["services"]),
        key=lambda d: d["total_requests"], reverse=True,
    )
    return {
        "window": {"start_hour": start_hour, "end_hour": end_hour, "days": days},
        "profiles": out,
        "unassigned": unassigned,
    }


@router.get("/api/queries/recent")
def recent_queries(
    limit: int = 50,
    profile_id: Optional[int] = None,
    device: Optional[str] = None,
):
    conn_db = get_db()
    with conn_db.connect() as conn:
        sql = """SELECT q.timestamp, q.source_ip, q.source_mac, q.domain,
                        q.query_type, q.blocked, q.service_key,
                        COALESCE(a.name, d.custom_name, d.name, q.source_ip) AS device_name,
                        p.id AS profile_id,
                        p.name AS profile_name,
                        p.avatar AS profile_avatar
                 FROM dns_queries q
                 LEFT JOIN device_aliases a ON a.ip = q.source_ip
                 LEFT JOIN devices d ON d.mac = q.source_mac OR d.ip = q.source_ip
                 LEFT JOIN profiles p ON p.id = d.profile_id"""
        params: list[Any] = []
        where_clauses = []
        if profile_id is not None:
            where_clauses.append("p.id = ?")
            params.append(profile_id)
        if device:
            where_clauses.append("(q.source_ip = ? OR q.source_mac = ?)")
            params.extend([device, device.lower()])
        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)
        sql += " ORDER BY q.timestamp DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@router.get("/api/stats/services")
def service_stats(since_hours: int = 24):
    conn_db = get_db()
    with conn_db.connect() as conn:
        rows = conn.execute(
            """SELECT service_key,
                      COUNT(*) as requests,
                      COUNT(DISTINCT source_ip) as devices
               FROM dns_queries
               WHERE timestamp > datetime('now', ?) AND service_key IS NOT NULL
               GROUP BY service_key
               ORDER BY requests DESC""",
            (f"-{since_hours} hours",),
        ).fetchall()
    return [{"service": r["service_key"], "requests": r["requests"], "devices": r["devices"]} for r in rows]


@router.get("/api/blocks")
def list_blocks(request: Request):
    engine = _get_block_engine(request)
    return [b.model_dump() for b in engine.list_active()]


@router.post("/api/blocks")
def create_block(req: BlockRequest, request: Request):
    if req.target_type not in ("device", "service"):
        raise HTTPException(status_code=400, detail="Invalid target_type")
    engine = _get_block_engine(request)
    bid = engine.add_block(req.target_type, req.target_id, req.duration_minutes, req.reason)
    return {"id": bid}


@router.delete("/api/blocks/{block_id}")
def delete_block(block_id: int, request: Request):
    engine = _get_block_engine(request)
    engine.remove_block(block_id)
    return {"ok": True}


@router.get("/api/services")
def list_services(request: Request):
    matcher: Optional[ServiceMatcher] = getattr(request.app.state, "service_matcher", None)
    if matcher is None:
        return []
    return matcher.list_services()


@router.get("/api/status")
def api_status(request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    cfg = getattr(request.app.state, "config", None)
    return {
        "freebox_configured": freebox_api is not None and bool(freebox_api.app_token),
        "freebox_host": cfg.freebox.host if cfg else None,
    }


@router.get("/api/connection")
async def connection_status(request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    if not freebox_api or not freebox_api.app_token:
        raise HTTPException(status_code=503, detail="Freebox API not configured")
    try:
        async with freebox_api.session() as session:
            token = await freebox_api.login(session)
            result = await freebox_api.get_connection_status(session, token)
            data = result.get("result", {})
            return {
                "rate_down": data.get("rate_down", 0),
                "rate_up": data.get("rate_up", 0),
                "bandwidth_down": data.get("bandwidth_down", 0),
                "bandwidth_up": data.get("bandwidth_up", 0),
                "type": data.get("type"),
                "media": data.get("media"),
                "state": data.get("state"),
            }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


def _iso_epoch(t: int) -> str:
    return datetime.fromtimestamp(int(t), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _bandwidth_peaks(points: List[dict]) -> List[dict]:
    """Pics de débit (down) -> service le plus sollicité autour de chaque pic."""
    if len(points) < 6:
        return []
    vals = [p.get("rate_down") or 0 for p in points]
    mean = sum(vals) / len(vals)
    step = max(30, (points[-1]["time"] - points[0]["time"]) // max(1, len(points) - 1))
    threshold = max(mean * 1.8, 3_000_000)  # 1,8x la moyenne, min 3 Mbit/s
    candidates = [
        i for i in range(1, len(points) - 1)
        if vals[i] > threshold and vals[i] >= vals[i - 1] and vals[i] >= vals[i + 1]
    ]
    candidates.sort(key=lambda i: -vals[i])
    selected: List[int] = []
    for i in candidates:
        if all(abs(i - j) > 3 for j in selected):
            selected.append(i)
        if len(selected) >= 5:
            break
    selected.sort()

    conn_db = connection.db
    dev_map: dict[str, Optional[int]] = {}
    profiles: dict[int, dict] = {}
    out = []
    try:
        with conn_db.connect() as conn:
            for pid, pname, pav, pcol in conn.execute(
                "SELECT id, name, avatar, color FROM profiles"
            ):
                profiles[pid] = {"profile_id": pid, "name": pname, "avatar": pav, "color": pcol}
            for mac, ip, pid in conn.execute(
                "SELECT mac, ip, profile_id FROM devices"
            ):
                if mac:
                    dev_map.setdefault(mac.lower(), pid)
                if ip:
                    dev_map.setdefault(ip, pid)
            for i in selected:
                t = points[i]["time"]
                half = max(90, step // 2 + 30)
                svc = None
                # Fenêtre réduite : agrégation Python (pas de JOIN OR sur dns_queries)
                agg: dict[str, dict[int, dict]] = {}
                svc_requests: dict[str, int] = {}
                for service, mac, ip, minute in conn.execute(
                    """SELECT service_key, source_mac, source_ip, substr(timestamp, 1, 16)
                       FROM dns_queries INDEXED BY idx_queries_time
                       WHERE timestamp >= :f AND timestamp <= :t
                         AND service_key IS NOT NULL""",
                    {"f": _iso_epoch(t - half), "t": _iso_epoch(t + half)},
                ):
                    svc_requests[service] = svc_requests.get(service, 0) + 1
                    pid = None
                    if mac:
                        pid = dev_map.get(mac.lower())
                    if pid is None and ip:
                        pid = dev_map.get(ip)
                    bucket = agg.setdefault(service, {})
                    entry = bucket.setdefault(pid, {"requests": 0, "minutes": set()})
                    entry["requests"] += 1
                    entry["minutes"].add(minute)
                if svc_requests:
                    top = max(svc_requests, key=svc_requests.get)
                    prof_rows = []
                    for pid, e in agg.get(top, {}).items():
                        if pid is None or pid not in profiles:
                            continue
                        p = profiles[pid]
                        prof_rows.append({
                            "profile_id": pid, "name": p["name"],
                            "avatar": p["avatar"], "color": p["color"],
                            "minutes": len(e["minutes"]), "requests": e["requests"],
                        })
                    prof_rows.sort(key=lambda r: (-r["minutes"], -r["requests"]))
                    svc = {"service": top, "requests": svc_requests[top], "profiles": prof_rows}
                out.append({"idx": i, "time": t, "rate_down": vals[i],
                            **(svc or {"service": None, "requests": 0, "profiles": []})})
    except Exception:
        out = [{"idx": i, "time": points[i]["time"], "rate_down": vals[i],
                "service": None, "requests": 0, "profiles": []} for i in selected]
    # L'utilisateur ne veut pas voir de pics « non résolu » : ne garder que
    # les pics avec un service dominant identifié.
    return [p for p in out if p.get("service")]


@router.get("/api/connection/history")
async def connection_history(request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    if not freebox_api or not freebox_api.app_token:
        raise HTTPException(status_code=503, detail="Freebox API not configured")
    try:
        async with freebox_api.session() as session:
            token = await freebox_api.login(session)
            result = await freebox_api.get_rrd(session, token, db="net", fields=["rate_down", "rate_up"], precision=5)
            data = result.get("result", {})
            points = [
                {"time": row.get("time"), "rate_down": row.get("rate_down", 0), "rate_up": row.get("rate_up", 0)}
                for row in data.get("data", [])
                if row.get("time") is not None
            ]
            return {
                "date_start": data.get("date_start"),
                "date_end": data.get("date_end"),
                "points": points,
                "peaks": _bandwidth_peaks(points),
            }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/api/system")
async def system_status(request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    if not freebox_api or not freebox_api.app_token:
        raise HTTPException(status_code=503, detail="Freebox API not configured")
    try:
        async with freebox_api.session() as session:
            token = await freebox_api.login(session)
            result = await freebox_api.get_system_status(session, token)
            data = result.get("result", {})
            sensors = data.get("sensors", [])
            return {
                "model": data.get("model_name"),
                "firmware": data.get("firmware_version"),
                "sensors": [
                    {"id": s.get("id"), "name": s.get("name"), "value": s.get("value"), "unit": s.get("unit")}
                    for s in sensors
                ],
            }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


def _band_from_channel(channel: int) -> str:
    if not channel:
        return "unknown"
    if channel <= 14:
        return "2d4g"
    return "5g"


@router.get("/api/wifi/channels")
async def wifi_channels(request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    if not freebox_api or not freebox_api.app_token:
        raise HTTPException(status_code=503, detail="Freebox API not configured")
    try:
        async with freebox_api.session() as session:
            token = await freebox_api.login(session)
            aps_resp = await freebox_api.get_wifi_ap_list(session, token)
            aps = []
            neighbors = []
            for ap in aps_resp.get("result", []):
                status = ap.get("status", {})
                cfg = ap.get("config", {})
                aps.append({
                    "id": ap.get("id"),
                    "name": ap.get("name"),
                    "band": status.get("band") or _band_from_channel(status.get("primary_channel")),
                    "primary_channel": status.get("primary_channel"),
                    "secondary_channel": status.get("secondary_channel"),
                    "channel_width": status.get("channel_width"),
                    "state": status.get("state"),
                    "enabled": cfg.get("enabled", False),
                })
                try:
                    n_resp = await freebox_api.get_wifi_neighbors(session, token, ap.get("id"))
                    for n in n_resp.get("result", []):
                        neighbors.append({
                            "ssid": n.get("ssid") or "(caché)",
                            "bssid": n.get("bssid"),
                            "band": n.get("band"),
                            "channel": n.get("channel"),
                            "secondary_channel": n.get("secondary_channel"),
                            "channel_width": n.get("channel_width"),
                            "signal": n.get("signal"),
                        })
                except Exception as exc:
                    logger.warning("Failed to fetch neighbors for ap %s: %s", ap.get("id"), exc)
            return {"aps": aps, "neighbors": neighbors}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/api/static-leases")
async def list_static_leases(request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    if not freebox_api or not freebox_api.app_token:
        raise HTTPException(status_code=503, detail="Freebox API not configured")
    try:
        async with freebox_api.session() as session:
            token = await freebox_api.login(session)
            result = await freebox_api.get_static_leases(session, token)
            return result.get("result", [])
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class StaticLeaseCreate(BaseModel):
    mac: str
    ip: str
    hostname: Optional[str] = None
    comment: Optional[str] = None


@router.post("/api/static-leases")
async def create_static_lease(req: StaticLeaseCreate, request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    if not freebox_api or not freebox_api.app_token:
        raise HTTPException(status_code=503, detail="Freebox API not configured")
    try:
        async with freebox_api.session() as session:
            token = await freebox_api.login(session)
            result = await freebox_api.add_static_lease(
                session, token, mac=req.mac.lower(), ip=req.ip,
                hostname=req.hostname, comment=req.comment,
            )
            return result.get("result", {})
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.delete("/api/static-leases/{lease_id}")
async def delete_static_lease(lease_id: str, request: Request):
    freebox_api = getattr(request.app.state, "freebox_api", None)
    if not freebox_api or not freebox_api.app_token:
        raise HTTPException(status_code=503, detail="Freebox API not configured")
    try:
        async with freebox_api.session() as session:
            token = await freebox_api.login(session)
            await freebox_api.delete_static_lease(session, token, lease_id)
            return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/api/health")
def health(request: Request):
    """Lightweight health check for DB, DNS and Freebox API readiness."""
    db_ok = False
    try:
        conn_db = get_db()
        with conn_db.connect() as conn:
            conn.execute("SELECT 1")
        db_ok = True
    except Exception:
        pass

    freebox_api = getattr(request.app.state, "freebox_api", None)
    cfg = getattr(request.app.state, "config", None)
    freebox_host = None
    if cfg and cfg.freebox:
        freebox_host = cfg.freebox.host
    return {
        "status": "ok" if db_ok else "error",
        "database": db_ok,
        "freebox_configured": freebox_api is not None and bool(freebox_api.app_token),
        "freebox_host": freebox_host,
    }


@router.get("/api/toggle/state")
async def toggle_state(request: Request):
    manager = getattr(request.app.state, "toggle_manager", None)
    if not manager:
        raise HTTPException(status_code=503, detail="Toggle manager not configured")
    return await manager.get_state()


@router.post("/api/toggle/proxy")
async def toggle_proxy(request: Request):
    manager = getattr(request.app.state, "toggle_manager", None)
    if not manager:
        raise HTTPException(status_code=503, detail="Toggle manager not configured")
    return await manager.set_proxy()


@router.post("/api/toggle/classic")
async def toggle_classic(request: Request):
    manager = getattr(request.app.state, "toggle_manager", None)
    if not manager:
        raise HTTPException(status_code=503, detail="Toggle manager not configured")
    return await manager.set_classic()


class BlockRuleRequest(BaseModel):
    profile_id: Optional[int] = None
    service: str
    duration_minutes: int = 60


class ServiceScheduleRequest(BaseModel):
    profile_id: int
    service: str
    days: str  # 7 caractères '0'/'1', index = weekday() (lundi=0) : '1' = proscrit


@router.get("/api/service-schedules")
def list_service_schedules():
    ensure_quota_schema()
    conn_db = get_db()
    with conn_db.connect() as conn:
        rows = conn.execute(
            """SELECT ss.*, p.name as profile_name FROM service_schedules ss
               LEFT JOIN profiles p ON ss.profile_id = p.id ORDER BY ss.id"""
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/api/service-schedules")
def create_service_schedule(req: ServiceScheduleRequest, request: Request):
    ensure_quota_schema()
    if len(req.days) != 7 or any(c not in "01" for c in req.days):
        raise HTTPException(422, "days doit contenir 7 caractères '0'/'1' (lundi=0)")
    service = req.service.strip().lower()
    conn_db = get_db()
    with conn_db.connect() as conn:
        existing = conn.execute(
            "SELECT id FROM service_schedules WHERE profile_id=? AND service=?",
            (req.profile_id, service)).fetchone()
        if existing:
            conn.execute(
                "UPDATE service_schedules SET days=?, enabled=1 WHERE id=?",
                (req.days, existing[0]))
            schedule_id = existing[0]
        else:
            cur = conn.execute(
                """INSERT INTO service_schedules (profile_id, service, days, enabled)
                   VALUES (?, ?, ?, 1)""",
                (req.profile_id, service, req.days))
            schedule_id = cur.lastrowid
    block_engine = getattr(request.app.state, "block_engine", None)
    if isinstance(block_engine, BlockEngine):
        block_engine.invalidate_cache()
    _log_action("create_schedule", "service_schedule", str(schedule_id),
                f"{service} days={req.days} profile_id={req.profile_id}")
    return {"id": schedule_id}


@router.delete("/api/service-schedules/{schedule_id}")
def delete_service_schedule(schedule_id: int, request: Request):
    ensure_quota_schema()
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute("DELETE FROM service_schedules WHERE id=?", (schedule_id,))
    block_engine = getattr(request.app.state, "block_engine", None)
    if isinstance(block_engine, BlockEngine):
        block_engine.invalidate_cache()
    _log_action("delete_schedule", "service_schedule", str(schedule_id))
    return {"ok": True}


@router.post("/api/service-schedules/{schedule_id}/toggle")
def toggle_service_schedule(schedule_id: int, request: Request):
    ensure_quota_schema()
    conn_db = get_db()
    with conn_db.connect() as conn:
        row = conn.execute("SELECT enabled FROM service_schedules WHERE id=?",
                           (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(404, "plage introuvable")
        conn.execute("UPDATE service_schedules SET enabled=? WHERE id=?",
                     (0 if row[0] else 1, schedule_id))
    block_engine = getattr(request.app.state, "block_engine", None)
    if isinstance(block_engine, BlockEngine):
        block_engine.invalidate_cache()
    return {"ok": True, "enabled": 0 if row[0] else 1}


class ProfileDailyScheduleRequest(BaseModel):
    profile_id: int
    days: str          # 7 caractères '0'/'1', index = weekday() (lundi=0) : '1' = jour planifié
    limit_minutes: int


@router.get("/api/profile-schedules")
def list_profile_schedules():
    ensure_quota_schema()
    conn_db = get_db()
    with conn_db.connect() as conn:
        rows = conn.execute(
            """SELECT ps.*, p.name as profile_name FROM profile_daily_schedules ps
               LEFT JOIN profiles p ON ps.profile_id = p.id ORDER BY ps.id"""
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/api/profile-schedules")
def create_profile_schedule(req: ProfileDailyScheduleRequest):
    ensure_quota_schema()
    if len(req.days) != 7 or any(c not in "01" for c in req.days):
        raise HTTPException(422, "days doit contenir 7 caractères '0'/'1' (lundi=0)")
    if req.limit_minutes <= 0:
        raise HTTPException(422, "limit_minutes doit être > 0")
    conn_db = get_db()
    with conn_db.connect() as conn:
        existing = conn.execute(
            "SELECT id FROM profile_daily_schedules WHERE profile_id=?",
            (req.profile_id,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE profile_daily_schedules SET days=?, limit_minutes=?, enabled=1 WHERE id=?",
                (req.days, req.limit_minutes, existing[0]))
            schedule_id = existing[0]
        else:
            cur = conn.execute(
                """INSERT INTO profile_daily_schedules (profile_id, days, limit_minutes, enabled)
                   VALUES (?, ?, ?, 1)""",
                (req.profile_id, req.days, req.limit_minutes))
            schedule_id = cur.lastrowid
    _log_action("create_schedule", "profile_schedule", str(schedule_id),
                f"limit={req.limit_minutes} days={req.days} profile_id={req.profile_id}")
    return {"id": schedule_id}


@router.delete("/api/profile-schedules/{schedule_id}")
def delete_profile_schedule(schedule_id: int):
    ensure_quota_schema()
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute("DELETE FROM profile_daily_schedules WHERE id=?", (schedule_id,))
    _log_action("delete_schedule", "profile_schedule", str(schedule_id))
    return {"ok": True}


@router.post("/api/profile-schedules/{schedule_id}/toggle")
def toggle_profile_schedule(schedule_id: int):
    ensure_quota_schema()
    conn_db = get_db()
    with conn_db.connect() as conn:
        row = conn.execute("SELECT enabled FROM profile_daily_schedules WHERE id=?",
                           (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(404, "plage introuvable")
        conn.execute("UPDATE profile_daily_schedules SET enabled=? WHERE id=?",
                     (0 if row[0] else 1, schedule_id))
    return {"ok": True, "enabled": 0 if row[0] else 1}


@router.get("/api/block-rules")
def list_block_rules(state: str = "all"):
    active_only = state == "active"
    conn_db = get_db()
    now = datetime.now(timezone.utc).isoformat()
    with conn_db.connect() as conn:
        sql = """SELECT br.*, p.name as profile_name, p.avatar as profile_avatar, p.color as profile_color,
                        CASE WHEN br.active=1 AND (br.expires_at IS NULL OR br.expires_at > ?) THEN 1 ELSE 0 END as is_active
                 FROM block_rules br
                 LEFT JOIN profiles p ON br.profile_id = p.id"""
        params: list[Any] = [now]
        if active_only:
            sql += " WHERE br.active=1 AND (br.expires_at IS NULL OR br.expires_at > ?)"
            params.append(now)
        sql += " ORDER BY br.created_at DESC"
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@router.post("/api/block-rules")
def create_block_rule(req: BlockRuleRequest, request: Request):
    conn_db = get_db()
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(minutes=req.duration_minutes)).isoformat() if req.duration_minutes > 0 else None
    with conn_db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO block_rules (profile_id, service, duration_minutes, expires_at) VALUES (?, ?, ?, ?)",
            (req.profile_id, req.service.lower(), req.duration_minutes, expires),
        )
    block_engine = getattr(request.app.state, "block_engine", None)
    if isinstance(block_engine, BlockEngine):
        block_engine.invalidate_cache()
    _log_action("create_rule", "block_rule", str(cur.lastrowid), f"service={req.service}, profile_id={req.profile_id}")
    return {"id": cur.lastrowid}


@router.delete("/api/block-rules/{rule_id}")
def delete_block_rule(rule_id: int, request: Request):
    conn_db = get_db()
    with conn_db.connect() as conn:
        conn.execute("UPDATE block_rules SET active=0 WHERE id=?", (rule_id,))
    block_engine = getattr(request.app.state, "block_engine", None)
    if isinstance(block_engine, BlockEngine):
        block_engine.invalidate_cache()
    _log_action("delete_rule", "block_rule", str(rule_id))
    return {"ok": True}


@router.get("/api/devices/{mac}/nmap")
def nmap_device(mac: str):
    import subprocess
    conn_db = get_db()
    with conn_db.connect() as conn:
        row = conn.execute("SELECT ip FROM devices WHERE mac=?", (mac.lower(),)).fetchone()
    if not row or not row["ip"]:
        raise HTTPException(status_code=404, detail="Device IP not found")
    ip = row["ip"]
    try:
        result = subprocess.run(
            ["/usr/bin/nmap", "--privileged", "-O", "--osscan-guess", "-sS", "-sV",
             "--version-light", "-F", "--max-retries", "1", "--max-rtt-timeout", "500ms",
             "--host-timeout", "110s", ip],
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    output = result.stdout or result.stderr or ""
    if result.returncode != 0 and not output:
        raise HTTPException(status_code=500, detail=f"nmap exited {result.returncode}")
    parsed = parse_nmap_output(output)
    now = datetime.now(timezone.utc).isoformat()
    with conn_db.connect() as conn:
        conn.execute(
            "UPDATE devices SET os_info=?, open_ports=?, last_scan_at=? WHERE mac=?",
            (parsed["os"], json.dumps(parsed["ports"], ensure_ascii=False), now, mac.lower()),
        )
    return {
        "ip": ip,
        "os": parsed["os"],
        "ports": parsed["ports"],
        "services": parsed.get("services", []),
        "vendor": oui_lookup.vendor_of(mac),
        "raw": output,
    }


@router.get("/api/backgrounds")
def list_backgrounds():
    img_dir = Path(__file__).resolve().parents[3] / "static" / "images"
    image_exts = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
    video_exts = {".mp4", ".webm", ".mov"}
    pattern_exts = {".svg"}
    files = []
    for p in sorted(img_dir.glob("*")):
        ext = p.suffix.lower()
        if ext in image_exts | video_exts | pattern_exts:
            if ext in video_exts:
                bg_type = "video"
            elif ext in pattern_exts:
                bg_type = "pattern"
            else:
                bg_type = "image"
            files.append({
                "name": p.stem,
                "url": f"/static/images/{p.name}",
                "type": bg_type,
                "ext": ext.lstrip("."),
            })
    return files


@router.delete("/api/backgrounds/{filename}")
def delete_background(filename: str):
    img_dir = Path(__file__).resolve().parents[3] / "static" / "images"
    safe = Path(filename).name
    if not safe or safe.startswith("."):
        raise HTTPException(status_code=400, detail="Invalid filename")
    target = img_dir / safe
    try:
        target.resolve().relative_to(img_dir.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid filename")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Not found")
    try:
        target.unlink()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return {"ok": True}


@router.get("/dns-query")
@router.post("/dns-query")
async def doh_query(request: Request):
    """DNS over HTTPS (RFC 8484)."""
    body = await request.body()
    if request.method == "GET":
        import base64
        encoded = request.query_params.get("dns", "")
        # RFC 8484: base64url encoding without padding
        padded = encoded + "=" * ((4 - len(encoded) % 4) % 4)
        try:
            body = base64.urlsafe_b64decode(padded)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid dns parameter: {exc}")

    if not body:
        raise HTTPException(status_code=400, detail="Empty DNS query")

    state = request.app.state
    upstream = getattr(state, "upstream_resolver", None)
    if not isinstance(upstream, UpstreamResolver):
        raise HTTPException(status_code=503, detail="DNS resolver not initialized")

    client_ip = request.client.host if request.client else "127.0.0.1"
    client_port = request.client.port if request.client else 0

    response_data = resolve_dns_message(
        body,
        client_ip,
        client_port,
        upstream,
        getattr(state, "query_logger"),
        getattr(state, "block_engine"),
        getattr(state, "device_resolver"),
        getattr(state, "service_matcher"),
    )
    return Response(content=response_data, media_type="application/dns-message")
