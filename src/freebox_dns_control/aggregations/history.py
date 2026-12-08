"""Historique navigable des requêtes DNS (par appareil / profil / service).

Fouille du log brut ``dns_queries`` avec filtres explicites et pagination
serveur. Contrairement à :class:`~freebox_dns_control.aggregations.usage.UsageAggregator`
(agrégats tournants), ce module interroge l'historique complet conservé en
SQLite : chaque requête DNS reste interrogable des mois après coup.

Les JOINs SQL sont évités : les tables ``devices``, ``device_aliases`` et
``profiles`` sont petites (quelques dizaines de lignes) et sont lues une fois
par appel côté Python. Le mapping ip/mac -> appareil/profil est ainsi appliqué
en mémoire, ce qui laisse chaque requête SQL se limiter à la seule table
``dns_queries`` (indexable, ~7 M lignes) et évite les joins OR catastrophiques.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from freebox_dns_control.db import connection as db_connection

_MAX_RANGE_DAYS = 180
_PAGE_SIZES = (25, 50, 100, 200)
_DEFAULT_PER_PAGE = 50


@dataclass
class HistoryFilters:
    """Filtres explicites de l'historique, résolus en conditions SQL indexables."""

    device: Optional[str] = None  # ip ou mac d'un appareil
    profile_id: Optional[int] = None
    service: Optional[str] = None
    domain: Optional[str] = None  # sous-chaîne, insensible à la casse
    status: str = "all"  # all | blocked | allowed
    from_ts: Optional[str] = None  # ISO 8601 (UTC), bornes incluses
    to_ts: Optional[str] = None
    _ips: set = field(default_factory=set, repr=False)
    _macs: set = field(default_factory=set, repr=False)
    _resolved: bool = field(default=False, repr=False)

    # ------------------------------------------------------------------ #
    #  Résolution appareils / profils
    # ------------------------------------------------------------------ #

    def resolve(self, conn: Any) -> None:
        """Résout device / profile_id en ensembles d'ip et de mac."""
        if self._resolved:
            return
        self._resolved = True

        # device_aliases = ip -> nom d'affichage (pas de lien profil possible).
        devices: list[tuple[Optional[str], Optional[str], Optional[int]]] = []

        for mac, ip, profile_id in conn.execute(
            "SELECT mac, ip, profile_id FROM devices"
        ):
            devices.append((mac, ip, profile_id))

        macs: set[str] = set()
        ips: set[str] = set()

        if self.profile_id is not None:
            for d_mac, d_ip, d_profile in devices:
                if d_profile == self.profile_id:
                    macs.update(x for x in (d_mac,) if x)
                    ips.update(x for x in (d_ip,) if x)

        if self.device:
            target = self.device.strip()
            matched = False
            for d_mac, d_ip, _p in devices:
                if target in (d_mac, d_ip):
                    matched = True
                    macs.update(x for x in (d_mac,) if x)
                    ips.update(x for x in (d_ip,) if x)
            if not matched:
                # Valeur brute : ip ou mac hors registre (appareil inconnu).
                ips.add(target)
                macs.add(target)

        self._ips = ips
        self._macs = macs

    # ------------------------------------------------------------------ #
    #  Clause WHERE (table dns_queries seule)
    # ------------------------------------------------------------------ #

    def where(self) -> tuple[str, dict[str, Any]]:
        """Conditions SQL indexables sur dns_queries + paramètres nommés."""
        clauses: list[str] = []
        params: dict[str, Any] = {}

        if self._ips or self._macs:
            ors: list[str] = []
            if self._ips:
                keys = []
                for i, ip in enumerate(sorted(self._ips)):
                    key = f"ip{i}"
                    params[key] = ip
                    keys.append(f":{key}")
                ors.append(f"q.source_ip IN ({','.join(keys)})")
            if self._macs:
                keys = []
                for i, mac in enumerate(sorted(self._macs)):
                    key = f"mac{i}"
                    params[key] = mac
                    keys.append(f":{key}")
                ors.append(f"q.source_mac IN ({','.join(keys)})")
            clauses.append("(" + " OR ".join(ors) + ")")
        if self.service:
            clauses.append("q.service_key = :service")
            params["service"] = self.service
        if self.domain:
            clauses.append("q.domain LIKE :domain")
            params["domain"] = f"%{self.domain.lower()}%"
        if self.status == "blocked":
            clauses.append("q.blocked = 1")
        elif self.status == "allowed":
            clauses.append("q.blocked = 0")
        if self.from_ts:
            clauses.append("q.timestamp >= :from_ts")
            params["from_ts"] = str(self.from_ts).rstrip("Z")
        if self.to_ts:
            clauses.append("q.timestamp <= :to_ts")
            params["to_ts"] = str(self.to_ts).rstrip("Z")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where, params


# ---------------------------------------------------------------------- #
#  Lecture du registre appareils / profils (petites tables)
# ---------------------------------------------------------------------- #


def _load_registry(conn: Any) -> tuple[dict[str, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Retourne (index par ip/mac -> appareil, profils par id)."""
    profiles: dict[int, dict[str, Any]] = {}
    for pid, name, color, avatar in conn.execute(
        "SELECT id, name, color, avatar FROM profiles"
    ):
        profiles[pid] = {
            "id": pid, "name": name, "color": color, "avatar": avatar,
        }

    by_key: dict[str, dict[str, Any]] = {}

    def _put(key: Optional[str], info: dict[str, Any]) -> None:
        if not key:
            return
        existing = by_key.get(key)
        if existing is None or (info.get("profile_id") and not existing.get("profile_id")):
            by_key[key] = info

    for mac, ip, name, custom_name, profile_id in conn.execute(
        "SELECT mac, ip, name, custom_name, profile_id FROM devices"
    ):
        info = {
            "name": custom_name or name or ip or mac,
            "ip": ip,
            "mac": mac,
            "profile_id": profile_id,
        }
        _put(mac, info)
        _put(ip, info)
    for ip, name in conn.execute("SELECT ip, name FROM device_aliases"):
        if not ip:
            continue
        _put(ip, {"name": name, "ip": ip, "mac": None, "profile_id": None})
    return by_key, profiles


def _device_label(by_key: dict[str, dict[str, Any]], ip: Optional[str], mac: Optional[str]) -> Optional[str]:
    info = by_key.get(mac or "") or by_key.get(ip or "")
    return info["name"] if info else None


def _profile_of(by_key: dict[str, dict[str, Any]], profiles: dict[int, dict[str, Any]],
                ip: Optional[str], mac: Optional[str]) -> Optional[dict[str, Any]]:
    info = by_key.get(mac or "") or by_key.get(ip or "")
    if info and info.get("profile_id"):
        return profiles.get(info["profile_id"])
    return None


# ---------------------------------------------------------------------- #
#  Pagination
# ---------------------------------------------------------------------- #

_SELECT_ROW = """SELECT q.timestamp, q.source_ip, q.source_mac, q.domain,
       q.query_type, q.blocked, q.service_key"""


def normalize_range(from_ts: Optional[str], to_ts: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Bornes ISO normalisées (Z retiré) + garde-fou : max _MAX_RANGE_DAYS jours."""
    from datetime import datetime, timedelta

    def _parse(value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        try:
            return datetime.fromisoformat(str(value).rstrip("Z"))
        except ValueError:
            return None

    dt_from, dt_to = _parse(from_ts), _parse(to_ts)
    if dt_from is not None and dt_to is not None and dt_from > dt_to:
        dt_from, dt_to = dt_to, dt_from
    if dt_from is not None and dt_to is not None:
        if dt_to - dt_from > timedelta(days=_MAX_RANGE_DAYS):
            dt_from = dt_to - timedelta(days=_MAX_RANGE_DAYS)
    fmt = lambda d: d.isoformat() if d else None  # noqa: E731
    return fmt(dt_from), fmt(dt_to)


def page(
    filters: HistoryFilters,
    page_no: int = 1,
    per_page: int = _DEFAULT_PER_PAGE,
) -> dict[str, Any]:
    """Une page d'historique, la plus récente d'abord, enrichie appareil/profil."""
    db = db_connection.db
    if db is None:
        raise RuntimeError("DB non initialisée")
    with db.connect() as conn:
        filters.resolve(conn)
        filters.from_ts, filters.to_ts = normalize_range(filters.from_ts, filters.to_ts)
        where, params = filters.where()
        per_page = per_page if per_page in _PAGE_SIZES else _DEFAULT_PER_PAGE
        page_no = max(1, int(page_no))

        total = conn.execute(
            f"SELECT COUNT(*) FROM dns_queries q INDEXED BY idx_queries_time{where}", params
        ).fetchone()[0]
        pages = max(1, -(-total // per_page))
        page_no = min(page_no, pages)
        offset = (page_no - 1) * per_page

        rows = conn.execute(
            f"{_SELECT_ROW} FROM dns_queries q INDEXED BY idx_queries_time{where}"
            " ORDER BY q.timestamp DESC LIMIT :limit OFFSET :offset",
            {**params, "limit": per_page, "offset": offset},
        ).fetchall()

        by_key, profiles = _load_registry(conn)

    out = []
    for ts, ip, mac, domain, qtype, blocked, service in rows:
        profile = _profile_of(by_key, profiles, ip, mac)
        out.append({
            "timestamp": ts,
            "source_ip": ip,
            "source_mac": mac,
            "domain": domain,
            "query_type": qtype,
            "blocked": bool(blocked),
            "service_key": service,
            "device_name": _device_label(by_key, ip, mac),
            "profile_id": profile["id"] if profile else None,
            "profile_name": profile["name"] if profile else None,
            "profile_avatar": profile["avatar"] if profile else None,
            "profile_color": profile["color"] if profile else None,
        })
    return {"rows": out, "total": total, "page": page_no, "pages": pages,
            "per_page": per_page}


# ---------------------------------------------------------------------- #
#  Synthèse (KPIs + agrégats)
# ---------------------------------------------------------------------- #


def summary(filters: HistoryFilters) -> dict[str, Any]:
    """KPIs, top domaines, temps par service/appareil et série horaire."""
    started = time.monotonic()
    db = db_connection.db
    if db is None:
        raise RuntimeError("DB non initialisée")
    with db.connect() as conn:
        filters.resolve(conn)
        filters.from_ts, filters.to_ts = normalize_range(filters.from_ts, filters.to_ts)
        where, params = filters.where()

        total, unique_domains, total_minutes = conn.execute(
            f"""SELECT COUNT(*), COUNT(DISTINCT q.domain),
                       COUNT(DISTINCT substr(q.timestamp, 1, 16))
                FROM dns_queries q INDEXED BY idx_queries_time{where}""",
            params,
        ).fetchone()

        top_domains = conn.execute(
            f"""SELECT q.domain AS domain, COUNT(*) AS requests,
                       COUNT(DISTINCT substr(q.timestamp, 1, 16)) AS minutes
                FROM dns_queries q INDEXED BY idx_queries_time{where}
                GROUP BY q.domain ORDER BY requests DESC LIMIT 20""",
            params,
        ).fetchall()

        per_service = conn.execute(
            f"""SELECT COALESCE(q.service_key, 'autre') AS service, COUNT(*) AS requests,
                       COUNT(DISTINCT substr(q.timestamp, 1, 16)) AS minutes
                FROM dns_queries q INDEXED BY idx_queries_time{where}
                GROUP BY service ORDER BY minutes DESC""",
            params,
        ).fetchall()

        hourly = conn.execute(
            f"""SELECT substr(q.timestamp, 1, 13) || ':00:00' AS hour, COUNT(*) AS requests
                FROM dns_queries q INDEXED BY idx_queries_time{where}
                GROUP BY hour ORDER BY hour ASC""",
            params,
        ).fetchall()

        per_device_raw = conn.execute(
            f"""SELECT q.source_ip AS ip, q.source_mac AS mac, COUNT(*) AS requests,
                       COUNT(DISTINCT substr(q.timestamp, 1, 16)) AS minutes,
                       MAX(q.timestamp) AS last_seen
                FROM dns_queries q INDEXED BY idx_queries_time{where}
                GROUP BY q.source_ip, q.source_mac ORDER BY minutes DESC""",
            params,
        ).fetchall()

        block_where = (where + " AND q.blocked = 1") if where else " WHERE q.blocked = 1"
        blocked_count = conn.execute(
            f"SELECT COUNT(*) FROM dns_queries q INDEXED BY idx_queries_time{block_where}", params,
        ).fetchone()[0]

        by_key, profiles = _load_registry(conn)

    # Fusion des paires (ip, mac) d'un même appareil physique.
    merged: dict[str, dict[str, Any]] = {}
    for ip, mac, requests, minutes, last_seen in per_device_raw:
        info = by_key.get(mac or "") or by_key.get(ip or "")
        label = info["name"] if info else (ip or mac or "?")
        profile = None
        if info and info.get("profile_id"):
            profile = profiles.get(info["profile_id"])
        entry = merged.setdefault(label, {
            "device": label,
            "requests": 0,
            "minutes": 0,
            "profile_id": profile["id"] if profile else None,
            "profile_name": profile["name"] if profile else None,
            "profile_avatar": profile["avatar"] if profile else None,
        })
        entry["requests"] += requests
        entry["minutes"] = max(entry["minutes"], minutes)
    per_device = sorted(merged.values(), key=lambda d: d["minutes"], reverse=True)

    return {
        "total": total,
        "unique_domains": unique_domains,
        "total_minutes": total_minutes or 0,
        "blocked_count": blocked_count,
        "from_ts": filters.from_ts,
        "to_ts": filters.to_ts,
        "top_domains": [dict(r) for r in top_domains],
        "per_service": [dict(r) for r in per_service],
        "hourly": [{"hour": r[0], "requests": r[1]} for r in hourly],
        "per_device": per_device,
        "took_ms": int((time.monotonic() - started) * 1000),
    }
