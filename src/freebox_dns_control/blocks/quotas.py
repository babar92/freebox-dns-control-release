"""Quotas parentaux : journalier par profil (temps actif trafic) + par service (minutes DNS).

- Quota JOURNALIER : temps actif réel = trafic Freebox (rx+tx >= 50 KB/s),
  autoritaire dès qu'un appareil a des échantillons avec données, sinon
  fallback = minutes DNS (union). Pings inactifs exclus (trafic ~0 en veille).
- Quota PAR SERVICE : minutes DNS distinctes avec >= 2 requêtes au service
  dans la minute (1 seule requête = keepalive inactif, écarté). Le service
  spécial « web » = minutes avec >= 2 requêtes NON classées.
- Enforcement : journalier -> filtres MAC WiFi Freebox (coupure réelle) ;
  service -> block_rules DNS (profile_id + service), expirées à minuit Paris.
- Alertes Telegram à 80 % (une fois/jour/profil/service) pour le parent.
"""
import asyncio
import logging
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from freebox_dns_control.db import connection
from freebox_dns_control.blocks.engine import BlockEngine

logger = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")
TRAFFIC_ACTIVE_BPS = 50_000
TRAFFIC_SAMPLE_MINUTES = 5  # intervalle de discovery
WEB_SERVICE_KEY = "web"  # pseudo-service : requêtes DNS non classées
TG_ENV_FILE = os.environ.get(
    "TELEGRAM_ENV_FILE", "/home/dns-proxy/freebox-dns-control/.secrets/telegram.env"
)


def get_db():
    db = connection.db
    if db is None:
        raise RuntimeError("Database not initialized")
    return db


def ensure_quota_schema() -> None:
    with get_db().connect() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS service_quotas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL REFERENCES profiles(id),
                service TEXT NOT NULL,
                limit_minutes INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(profile_id, service)
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS service_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL REFERENCES profiles(id),
                service TEXT NOT NULL,
                days TEXT NOT NULL DEFAULT '1111111',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(profile_id, service)
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS profile_daily_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER NOT NULL REFERENCES profiles(id),
                days TEXT NOT NULL DEFAULT '1111111',
                limit_minutes INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(profile_id)
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS quota_alerts (
                day TEXT NOT NULL,
                profile_id INTEGER NOT NULL,
                service TEXT NOT NULL,
                kind TEXT NOT NULL,
                sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (day, profile_id, service, kind)
            )"""
        )


def _paris_day_bounds() -> tuple[datetime, datetime]:
    now = datetime.now(PARIS)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def _minutes_until_paris_midnight() -> int:
    _start, end = _paris_day_bounds()
    return max(1, int((end - datetime.now(timezone.utc)).total_seconds() // 60))


def _day_stats(conn) -> dict[str, Any]:
    """Stats du jour (fenêtre minuit Paris) : temps actif, services, web."""
    start, end = _paris_day_bounds()
    # Bornes en format ISO avec 'T' : les lignes anciennes (format espace)
    # tombent hors fenêtre par ordre textuel, les récentes sont incluses.
    lower = start.strftime("%Y-%m-%dT%H:%M:%S")
    upper = end.strftime("%Y-%m-%dT%H:%M:%S")

    dev_map: dict[str, tuple[Optional[int], str]] = {}
    for mac, ip, pid, name, custom_name in conn.execute(
        "SELECT mac, ip, profile_id, name, custom_name FROM devices"
    ):
        label = custom_name or name or ip or mac
        if not label:
            continue
        if mac:
            dev_map[mac.lower()] = (pid, label)
        if ip:
            dev_map.setdefault(ip, (pid, label))

    profile_ids = [r[0] for r in conn.execute(
        "SELECT id FROM profiles WHERE daily_limit_minutes IS NOT NULL"
    ).fetchall()]

    # --- Services : 1 ligne par (ip, mac, service, minute) ---
    svc_minutes: dict[int, dict[str, int]] = {}
    for ip, mac, service, _minute, cnt in conn.execute(
        """SELECT q.source_ip, q.source_mac, q.service_key, substr(q.timestamp, 1, 16), COUNT(*)
           FROM dns_queries q INDEXED BY idx_queries_time
           WHERE q.timestamp > :lower AND q.timestamp < :upper AND q.service_key IS NOT NULL
             AND q.blocked = 0
           GROUP BY q.source_ip, q.source_mac, q.service_key, substr(q.timestamp, 1, 16)""",
        {"lower": lower, "upper": upper},
    ):
        pid, _ = _resolve(dev_map, mac, ip)
        if pid is None:
            continue
        if cnt >= 2:  # 1 requête seule = keepalive, écartée
            d = svc_minutes.setdefault(pid, {})
            d[service] = d.get(service, 0) + 1

    # --- Minutes DNS par clé (mac|ip) + web (>= 2 requêtes non classées/minute) ---
    dns_sets: dict[str, set] = {}
    web_minutes: dict[int, set] = {}
    for mac, ip, minute, total, classified in conn.execute(
        """SELECT source_mac, source_ip, substr(timestamp, 1, 16), COUNT(*),
                  SUM(CASE WHEN service_key IS NOT NULL THEN 1 ELSE 0 END)
           FROM dns_queries INDEXED BY idx_queries_time
           WHERE timestamp > :lower AND timestamp < :upper AND blocked = 0
           GROUP BY source_mac, source_ip, substr(timestamp, 1, 16)""",
        {"lower": lower, "upper": upper},
    ):
        if mac:
            dns_sets.setdefault(mac.lower(), set()).add(minute)
        if ip:
            dns_sets.setdefault(ip, set()).add(minute)
        if total - classified >= 2:
            pid, _ = _resolve(dev_map, mac, ip)
            if pid is not None:
                web_minutes.setdefault(pid, set()).add(minute)

    # --- Trafic Freebox : minutes actives par MAC (delta compteurs filaire) ---
    traffic_minutes: dict[str, int] = {}
    prev: dict[str, tuple] = {}
    for mac, ts, rxr, txr, rxb, txb in conn.execute(
        """SELECT mac, ts, COALESCE(rx_rate,0), COALESCE(tx_rate,0),
                  COALESCE(rx_bytes,0), COALESCE(tx_bytes,0)
           FROM device_traffic_samples WHERE ts > :lower AND ts < :upper ORDER BY mac, ts""",
        {"lower": lower, "upper": upper},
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

    sample_counts: dict[str, int] = {}
    has_traffic: set[str] = set()
    for mac, n, n_data in conn.execute(
        """SELECT mac, COUNT(*),
                  SUM(CASE WHEN COALESCE(rx_rate,0)+COALESCE(tx_rate,0) > 0
                        OR COALESCE(rx_bytes,0)+COALESCE(tx_bytes,0) > 0 THEN 1 ELSE 0 END)
           FROM device_traffic_samples WHERE ts > :lower AND ts < :upper GROUP BY mac""",
        {"lower": lower, "upper": upper},
    ):
        sample_counts[mac.lower()] = n
        if n_data:
            has_traffic.add(mac.lower())

    # --- Agrégation par appareil (label) puis par profil : métrique usage24 ---
    groups: dict[str, tuple[Optional[int], set, int, bool]] = {}
    for mac, ip, pid, name, custom_name in conn.execute(
        "SELECT mac, ip, profile_id, name, custom_name FROM devices"
    ):
        label = custom_name or name or ip or mac
        if not label:
            continue
        pid0, dns_set, traf, auth0 = groups.get(label, (pid, set(), 0, False))
        if mac:
            dns_set |= dns_sets.get(mac.lower(), set()) or set()
            traf = max(traf, traffic_minutes.get(mac.lower(), 0))
        if ip:
            dns_set |= dns_sets.get(ip.lower(), set()) or set()
        authoritative = bool(mac and mac.lower() in has_traffic and sample_counts.get(mac.lower(), 0) >= 6)
        groups[label] = (pid0 if pid0 is not None else pid, dns_set, traf, authoritative or auth0)

    profile_minutes: dict[int, int] = {}
    for pid, dns_set, traf, authoritative in groups.values():
        if pid is None:
            continue
        total = traf if authoritative else len(dns_set)
        profile_minutes[pid] = profile_minutes.get(pid, 0) + min(total, 1440)

    return {
        "profile_minutes": {pid: m for pid, m in profile_minutes.items() if pid in profile_ids},
        "service_minutes": svc_minutes,
        "web_minutes": {pid: len(s) for pid, s in web_minutes.items() if pid in profile_ids},
        "expires_midnight": end.isoformat(),
    }


def _resolve(dev_map: dict, mac: Optional[str], ip: Optional[str]) -> tuple[Optional[int], Optional[str]]:
    pid, label = dev_map.get((mac or "").lower(), (None, None))
    if pid is None and ip:
        pid, label = dev_map.get(ip, (None, None))
    return pid, label


def _tg_send(text: str) -> bool:
    """Alerte Telegram pour le parent. Variables d'env ou fichier .env dédié."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token:
        try:
            for line in open(TG_ENV_FILE, encoding="utf-8"):
                line = line.strip()
                if line.startswith("TELEGRAM_BOT_TOKEN="):
                    token = line.split("=", 1)[1].strip().strip('"')
                elif line.startswith("TELEGRAM_CHAT_ID="):
                    chat = line.split("=", 1)[1].strip().strip('"')
        except OSError:
            pass
    if not token or not chat:
        logger.warning("Quota alert non envoyee : Telegram non configure (%s)", TG_ENV_FILE)
        return False
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=urllib.parse.urlencode({"chat_id": chat, "text": text}).encode(),
        )
        urllib.request.urlopen(req, timeout=10)
        return True
    except Exception as exc:
        logger.warning("Quota alert Telegram KO : %s", exc)
        return False


class QuotaEnforcer:
    """Évalue les quotas et applique les blocages. Boucle toutes les 2 min."""

    def __init__(self, freebox_api, block_engine: BlockEngine):
        self.freebox_api = freebox_api
        self.block_engine = block_engine
        ensure_quota_schema()

    async def evaluate(self) -> dict[str, Any]:
        decisions = await asyncio.get_running_loop().run_in_executor(None, self._decide)
        await self._apply(decisions)
        self.block_engine.invalidate_cache()
        return decisions

    # ---------- décision (sync, DB seule) ----------

    def _decide(self) -> dict[str, Any]:
        conn_db = get_db()
        with conn_db.connect() as conn:
            stats = _day_stats(conn)
            profiles = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM profiles").fetchall()}
            limits = {r[0]: (r[1] or 0) for r in conn.execute(
                "SELECT id, daily_limit_minutes FROM profiles").fetchall()}
            # Plages hebdomadaires des limites journalières : les jours planifiés
            # remplacent la limite statique du profil (Europe/Paris).
            weekday = datetime.now(PARIS).weekday()
            for sched in conn.execute(
                "SELECT profile_id, days, limit_minutes FROM profile_daily_schedules WHERE enabled=1"
            ).fetchall():
                if len(sched[1]) == 7 and sched[1][weekday] == "1":
                    limits[sched[0]] = sched[2]
            svc_quotas = [dict(r) for r in conn.execute(
                "SELECT id, profile_id, service, limit_minutes FROM service_quotas").fetchall()]
            day = datetime.now(PARIS).strftime("%Y-%m-%d")

        out: dict[str, Any] = {"ok": True, "day": day, "blocks": [], "releases": [],
                               "rule_blocks": [], "rule_releases": [], "stats": {
                                   "profile_minutes": stats["profile_minutes"],
                                   "service_minutes": stats["service_minutes"],
                                   "web_minutes": stats["web_minutes"]}}

        for pid in sorted(profiles):
            name = profiles[pid]
            used = stats["profile_minutes"].get(pid, 0)
            limit = limits.get(pid, 0)
            if not limit:
                continue
            pct = used / limit
            if pct >= 1.0:
                out["blocks"].append({"pid": pid, "name": name, "used": used, "limit": limit})
            elif pct < 1.0:
                out["releases"].append({"pid": pid, "name": name})
            self._alert_once(day, pid, "", "daily80", pct, name, used, limit)

        for q in svc_quotas:
            pid, service, s_limit = q["profile_id"], q["service"], q["limit_minutes"]
            if service == WEB_SERVICE_KEY:
                svc_used = stats["web_minutes"].get(pid, 0)
            else:
                svc_used = stats["service_minutes"].get(pid, {}).get(service, 0)
            name = profiles.get(pid, str(pid))
            pct = svc_used / s_limit if s_limit else 0
            if svc_used >= s_limit:
                out["rule_blocks"].append({"pid": pid, "service": service, "name": name,
                                           "used": svc_used, "limit": s_limit,
                                           "expires": stats["expires_midnight"]})
            else:
                out["rule_releases"].append({"pid": pid, "service": service, "expires": stats["expires_midnight"]})
            self._alert_once(day, pid, service, "service80", pct, name, svc_used, s_limit)
        return out

    # ---------- application (async, Freebox + DB) ----------

    async def _apply(self, d: dict[str, Any]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        # --- blocages journalier (filtres MAC WiFi) ---
        for b in d["blocks"]:
            with get_db().connect() as conn:
                macs = [r[0].lower() for r in conn.execute(
                    "SELECT mac FROM devices WHERE profile_id = ?", (b["pid"],)).fetchall()]
                already = {r[0].lower() for r in conn.execute(
                    """SELECT target_id FROM blocks WHERE target_type='device'
                       AND reason LIKE 'Quota journalier%' AND active=1 AND expires_at > ?""",
                    (now_iso,)).fetchall()}
            todo = [m for m in macs if m not in already]
            if not todo:
                continue
            duration = _minutes_until_paris_midnight()
            for mac in todo:
                external_id = await self._add_filter(mac)
                with get_db().connect() as conn:
                    conn.execute(
                        """INSERT INTO blocks (target_type, target_id, started_at, expires_at, reason, external_id)
                           VALUES ('device', ?, ?, ?, 'Quota journalier DNS Control', ?)""",
                        (mac, now_iso,
                         (datetime.now(timezone.utc) + timedelta(minutes=duration)).isoformat(),
                         external_id),
                    )
                conn_log = get_db().connect()
                with conn_log as c:
                    c.execute(
                        "INSERT INTO action_log (action, target_type, target_id, detail) "
                        "VALUES ('quota_block', 'device', ?, ?)",
                        (mac, f"quota journalier {b['name']} : {b['used']}/{b['limit']} min"),
                    )
        # --- levée des blocages journalier (nouveau jour / quota relevé) ---
        paris_hour = datetime.now(PARIS).hour
        for r in d["releases"]:
            with get_db().connect() as conn:
                macs = {m.lower() for m in [x[0] for x in conn.execute(
                    "SELECT mac FROM devices WHERE profile_id = ?", (r["pid"],)).fetchall()]}
                rows = conn.execute(
                    """SELECT id, target_id, external_id FROM blocks WHERE target_type='device'
                       AND reason LIKE 'Quota journalier%' AND active=1""").fetchall()
            for bid, mac, ext in rows:
                if mac.lower() not in macs:
                    continue
                with get_db().connect() as conn:
                    conn.execute("UPDATE blocks SET active=0 WHERE id=?", (bid,))
                # Garde-fou : l'horaire nocturne (00h-7h) possède ses propres filtres
                if paris_hour < 7:
                    continue
                await self._delete_filter(mac)
        # --- blocages service (block_rules DNS) ---
        for b in d["rule_blocks"]:
            with get_db().connect() as conn:
                row = conn.execute(
                    """SELECT id FROM block_rules WHERE profile_id=? AND service=? AND active=1
                       AND (expires_at IS NULL OR expires_at > ?) LIMIT 1""",
                    (b["pid"], b["service"], now_iso)).fetchone()
                if not row:
                    conn.execute(
                        """INSERT INTO block_rules (profile_id, service, duration_minutes, expires_at, active)
                           VALUES (?, ?, 0, ?, 1)""",
                        (b["pid"], b["service"], b["expires"]),
                    )
                    conn.execute(
                        "INSERT INTO action_log (action, target_type, target_id, detail) "
                        "VALUES ('quota_block', 'block_rule', ?, ?)",
                        (b["service"], f"profile={b['name']} quota {b['service']} atteint : {b['used']}/{b['limit']} min"),
                    )
        # --- levée des règles service (quota relevé / nouveau jour) ---
        for r in d["rule_releases"]:
            with get_db().connect() as conn:
                conn.execute(
                    """UPDATE block_rules SET active=0 WHERE profile_id=? AND service=? AND active=1
                       AND expires_at IS NOT NULL AND expires_at > ? AND expires_at < ?""",
                    (r["pid"], r["service"], now_iso, r["expires"]),
                )

    async def _add_filter(self, mac: str) -> Optional[str]:
        if not self.freebox_api:
            return None
        try:
            async with self.freebox_api.session() as session:
                token = await self.freebox_api.login(session)
                result = await self.freebox_api.add_wifi_mac_filter(
                    session, token, mac, filter_type="blacklist",
                    comment="Quota journalier DNS Control")
                return result.get("result", {}).get("id") if isinstance(result, dict) else None
        except Exception as exc:
            logger.warning("Filtre quota %s KO : %s", mac, exc)
            return None

    async def _delete_filter(self, mac: str) -> None:
        if not self.freebox_api:
            return
        try:
            async with self.freebox_api.session() as session:
                token = await self.freebox_api.login(session)
                resp = await self.freebox_api.get_wifi_mac_filters(session, token, "blacklist")
                res = resp.get("result")
                items = (res.get("result") if isinstance(res, dict) else res) or []
                for f in items:
                    if (f.get("mac") or "").upper() != mac.upper():
                        continue
                    if "Quota journalier" not in (f.get("comment") or ""):
                        # filtre créé en dehors du quota (dashboard, planificateur) : ne pas le supprimer
                        logger.info("Filtre quota %s non retiré (commentaire=%s)", mac, f.get("comment"))
                        return
                await self.freebox_api.delete_wifi_mac_filter(session, token, mac)
        except Exception as exc:
            logger.warning("Suppression filtre quota %s KO : %s", mac, exc)

    def _alert_once(self, day: str, pid: int, service: str, kind: str, pct: float,
                    name: str, used: int, limit: int) -> None:
        if pct < 0.8 or not limit:
            return
        try:
            with get_db().connect() as conn:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO quota_alerts (day, profile_id, service, kind) VALUES (?, ?, ?, ?)",
                    (day, pid, service, kind),
                )
                if cur.rowcount == 0:
                    return
        except Exception:
            return
        label = f"{name} · {service}" if service else f"{name} · total"
        text = f"⏱️ Quota {label} : {int(round(pct*100))}% ({used}/{limit} min ce jour)"
        if kind == "daily80":
            text += "\nCoupure totale à 100% (temps actif)."
        else:
            text += f"\nBlocage {service} à 100% (fin du quota)."
        _tg_send(text)

    async def run_periodically(self, interval: int = 120) -> None:
        while True:
            try:
                await self.evaluate()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Quota evaluate failed")
            await asyncio.sleep(interval)
