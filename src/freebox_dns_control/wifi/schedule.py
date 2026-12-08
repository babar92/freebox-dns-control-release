"""Coupure WiFi planifiée : applique/retire des filtres MAC Freebox selon un agenda.

Principe : chaque plan cible un profil (les appareils rattachés au profil).
Pendant la fenêtre (ex. 22h00 → 07h00, jours choisis), les MAC des appareils
du profil sont ajoutées en blacklist WiFi Freebox (réutilisation de
add_wifi_mac_filter / delete_wifi_mac_filter déjà présentes). En dehors de la
fenêtre, les filtres créés par le planificateur sont retirés (sauf si l'appareil
est aussi bloqué manuellement dans `blocks`, auquel cas on ne touche pas).

Une seule tâche asyncio évalue les plans toutes les N secondes ; l'état
appliqué est gardé en mémoire pour éviter le churn API.
"""

from __future__ import annotations

import logging
import sqlite3
import time as _time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set

from freebox_dns_control.db import connection

logger = logging.getLogger(__name__)

MARKER = "Wifi Schedule DNS Control"
# Profils protégés : jamais ciblés par un plan de coupure (appareils de l'adulte)
PROTECTED_PROFILE_NAMES = {"aurel"}
SCHEDULE_SCHEMA = """
CREATE TABLE IF NOT EXISTS wifi_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL,
    days TEXT NOT NULL DEFAULT '1111111',
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    exclude_macs TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""

DAY_LABELS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]


def _now_local() -> datetime:
    """Heure locale Europe/Paris, indépendante de la timezone système."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Europe/Paris")).replace(tzinfo=None)
    except Exception:
        return datetime.now()


class WifiScheduler:
    def __init__(self, freebox_api=None, interval: int = 30):
        self.freebox_api = freebox_api
        self.interval = interval
        # schedule_id -> set(mac) actuellement appliqués (None = jamais évalué)
        self._applied: Dict[int, Optional[Set[str]]] = {}

    def protected_profile_ids(self) -> Set[int]:
        try:
            with connection.db.connect() as conn:
                names = {r[0]: (r[1] or "") for r in conn.execute("SELECT id, name FROM profiles")}
            return {i for i, n in names.items() if n.strip().lower() in PROTECTED_PROFILE_NAMES}
        except Exception:
            return set()

    async def _mac_filter_state(self, session, token) -> str:
        try:
            cfg = await self.freebox_api._call(session, "GET", "/wifi/config/", headers={"X-Fbx-App-Auth": token})
            return (cfg.get("result") or {}).get("mac_filter_state") or "disabled"
        except Exception:
            return "disabled"

    async def _set_mac_filter_state(self, session, token, state: str) -> None:
        try:
            await self.freebox_api.set_mac_filter_state(session, token, state)
        except Exception as exc:
            logger.error("Wifi schedule: activation filtrage MAC (%s) impossible: %s", state, exc)

    async def list_external_cuts(self) -> List[Dict]:
        """Coupures WiFi blacklist actives créées hors planificateur (appli Free
        Connect, etc.) : filtres sans MARKER. Utilisé par le widget sidebar."""
        if not self.freebox_api:
            return []
        try:
            async with self.freebox_api.session() as session:
                token = await self.freebox_api.login(session)
                if await self._mac_filter_state(session, token) != "blacklist":
                    return []  # filtrage désactivé : aucune coupure en vigueur
                resp = await self.freebox_api.get_wifi_mac_filters(session, token, "blacklist")
            res = resp.get("result")
            items = res.get("result") if isinstance(res, dict) else res or []
            out = []
            for f in items:
                if (f.get("type") or "blacklist") != "blacklist":
                    continue  # l'API renvoie aussi les whitelists : ignorer
                comment = f.get("comment") or ""
                if MARKER in comment:
                    continue
                host = f.get("host") or {}
                names = host.get("names") or []
                hostname = (names[0].get("name") if names else None) or f.get("hostname") or f.get("mac")
                out.append({"mac": f.get("mac"), "hostname": hostname})
            return out
        except Exception as exc:
            logger.warning("Wifi schedule: lecture coupures externes impossible: %s", exc)
            return []

    def _protected_macs(self, protected_ids: Set[int]) -> Set[str]:
        if not protected_ids:
            return set()
        try:
            with connection.db.connect() as conn:
                rows = conn.execute(
                    "SELECT mac FROM devices WHERE profile_id IN (%s)" % ",".join("?" * len(protected_ids)),
                    tuple(protected_ids),
                ).fetchall()
            return {r[0].lower() for r in rows if r[0]}
        except Exception:
            return set()

    def ensure_schema(self) -> None:
        with connection.db.connect() as conn:
            conn.executescript(SCHEDULE_SCHEMA)
            try:
                conn.execute("ALTER TABLE wifi_schedules ADD COLUMN exclude_macs TEXT NOT NULL DEFAULT ''")
            except Exception:
                pass  # colonne déjà présente

    # ---------- CRUD ----------
    def list_schedules(self) -> List[dict]:
        with connection.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM wifi_schedules ORDER BY id"
            ).fetchall()
            macs_by_profile: Dict[int, List[str]] = {}
            for r in conn.execute(
                "SELECT profile_id, mac FROM devices WHERE profile_id IS NOT NULL"
            ):
                macs_by_profile.setdefault(r[0], []).append(r[1])
        out = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            excluded = {m.lower() for m in (d.get("exclude_macs") or "").split(",") if m}
            all_devs = macs_by_profile.get(d["profile_id"], [])
            d["devices"] = [m for m in all_devs if m.lower() not in excluded]
            d["excluded_macs"] = [m for m in all_devs if m.lower() in excluded]
            d["active_now"] = self._is_active_now(d) if d["enabled"] else False
            d["applied"] = self._applied.get(d["id"]) is not None
            out.append(d)
        return out

    def add(self, profile_id: int, days: str, start_time: str, end_time: str,
            enabled: bool = True, exclude_macs: Optional[List[str]] = None) -> int:
        exclude = ",".join(m.lower() for m in (exclude_macs or []))
        with connection.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO wifi_schedules (profile_id, days, start_time, end_time, enabled, exclude_macs, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (profile_id, days, start_time, end_time, int(enabled), exclude, _now_local().isoformat()),
            )
            return cur.lastrowid

    async def update(self, schedule_id: int, **fields) -> None:
        exclude = fields.pop("exclude_macs", None)
        allowed = {k: v for k, v in fields.items() if k in ("profile_id", "days", "start_time", "end_time", "enabled")}
        if exclude is not None:
            allowed["exclude_macs"] = ",".join(m.lower() for m in exclude)
        if not allowed:
            return
        sets = ", ".join(f"{k}=?" for k in allowed)
        with connection.db.connect() as conn:
            conn.execute(f"UPDATE wifi_schedules SET {sets} WHERE id=?", (*allowed.values(), schedule_id))
        # si le plan est actif, retirer immédiatement les filtres des MAC nouvellement exclues
        applied = self._applied.get(schedule_id)
        if applied and exclude is not None:
            ex = {m.lower() for m in exclude}
            to_remove = [m for m in applied if m.lower() in ex]
            if to_remove:
                await self._remove(to_remove)
            self._applied[schedule_id] = {m for m in applied if m.lower() not in ex}
        # forcer une réévaluation immédiate si d'autres champs ont changé
        if exclude is None:
            self._applied.pop(schedule_id, None)

    async def delete(self, schedule_id: int) -> None:
        # retirer d'abord les filtres encore appliqués (sinon ils restent sur la Freebox)
        applied = self._applied.pop(schedule_id, None)
        if applied:
            await self._remove(list(applied))
        with connection.db.connect() as conn:
            conn.execute("DELETE FROM wifi_schedules WHERE id=?", (schedule_id,))

    # ---------- logique d'activation ----------
    @staticmethod
    def _is_active_now(sched: dict) -> bool:
        now = _now_local()
        h, m = (int(x) for x in sched["start_time"].split(":"))
        eh, em = (int(x) for x in sched["end_time"].split(":"))
        start = h * 60 + m
        end = eh * 60 + em
        cur = now.hour * 60 + now.minute
        days = sched["days"] if len(sched["days"]) == 7 else "1111111"
        if start <= end:
            return days[now.weekday()] == "1" and start <= cur <= end
        # fenêtre à cheval sur minuit : 22h->7h
        if cur >= start:
            return days[now.weekday()] == "1"
        if cur <= end:
            return days[(now - timedelta(days=1)).weekday()] == "1"
        return False

    async def _fb(self):
        if not self.freebox_api:
            return None, None
        session = await self.freebox_api.session().__aenter__()
        token = await self.freebox_api.login(session)
        return session, token

    async def _apply(self, macs: List[str]) -> None:
        if not self.freebox_api or not macs:
            return
        try:
            async with self.freebox_api.session() as session:
                token = await self.freebox_api.login(session)
                existing = await self.freebox_api.get_wifi_mac_filters(session, token, "blacklist")
                known = {
                    (f.get("mac") or "").upper()
                    for f in (existing.get("result") or {}).get("result") or []
                } if isinstance(existing.get("result"), dict) else {
                    (f.get("mac") or "").upper()
                    for f in existing.get("result") or []
                }
                for mac in macs:
                    if mac.upper() in known:
                        continue
                    try:
                        await self.freebox_api.add_wifi_mac_filter(
                            session, token, mac, filter_type="blacklist", comment=MARKER
                        )
                    except Exception as exc:
                        logger.warning("Wifi schedule: filtre %s non créé: %s", mac, exc)
                # activer le filtrage MAC sinon les filtres ne s'appliquent pas
                if await self._mac_filter_state(session, token) != "blacklist":
                    await self._set_mac_filter_state(session, token, "blacklist")
        except Exception as exc:
            logger.error("Wifi schedule: application impossible: %s", exc)

    async def _remove(self, macs: List[str]) -> List[str]:
        """Retire uniquement les filtres portant le MARKER du planificateur.

        Retourne les MAC effectivement retirées (utile pour nettoyer les
        lignes blocks importées par le sync).
        """
        if not self.freebox_api or not macs:
            return []
        removed = []
        try:
            async with self.freebox_api.session() as session:
                token = await self.freebox_api.login(session)
                resp = await self.freebox_api.get_wifi_mac_filters(session, token, "blacklist")
                res = resp.get("result")
                items = res.get("result") if isinstance(res, dict) else res or []
                comments = {
                    (f.get("mac") or "").upper(): (f.get("comment") or "")
                    for f in items
                }
                for mac in macs:
                    comment = comments.get(mac.upper())
                    if comment is not None and MARKER not in comment:
                        # filtre créé en dehors du planificateur (Connect app, autre app) : on n'y touche pas
                        continue
                    try:
                        await self.freebox_api.delete_wifi_mac_filter(session, token, mac)
                        removed.append(mac)
                    except Exception as exc:
                        logger.warning("Wifi schedule: filtre %s non retiré: %s", mac, exc)
        except Exception as exc:
            logger.error("Wifi schedule: retrait impossible: %s", exc)
        # désactiver le filtrage MAC si plus aucun filtre blacklist (tous origin confondus)
        try:
            async with self.freebox_api.session() as session:
                token = await self.freebox_api.login(session)
                resp = await self.freebox_api.get_wifi_mac_filters(session, token, "blacklist")
                res = resp.get("result")
                remaining = res.get("result") if isinstance(res, dict) else res or []
                has_blacklist = any((f.get("type") or "blacklist") == "blacklist" for f in remaining)
                if not has_blacklist and await self._mac_filter_state(session, token) == "blacklist":
                    await self._set_mac_filter_state(session, token, "disabled")
        except Exception as exc:
            logger.warning("Wifi schedule: désactivation filtrage impossible: %s", exc)
        # désactiver les lignes blocks importées par le sync pour ces MAC
        if removed:
            try:
                with connection.db.connect() as conn:
                    ph = ",".join("?" * len(removed))
                    lows = [m.lower() for m in removed]
                    conn.execute(
                        f"UPDATE blocks SET active=0 WHERE target_type='device' "
                        f"AND lower(target_id) IN ({ph}) AND reason='Synced from Freebox Connect'",
                        lows,
                    )
            except Exception as exc:
                logger.warning("Wifi schedule: nettoyage blocks impossible: %s", exc)
        return removed

    def _manual_blocks(self) -> Set[str]:
        try:
            with connection.db.connect() as conn:
                rows = conn.execute(
                    "SELECT target_id FROM blocks WHERE target_type='device' AND active=1"
                ).fetchall()
            return {r[0].lower() for r in rows if r[0]}
        except Exception:
            return set()

    async def evaluate(self) -> dict:
        rows = self.list_schedules()
        changes = []
        manual = self._manual_blocks()
        protected = self.protected_profile_ids()
        protected_macs = self._protected_macs(protected)
        for sched in rows:
            sid = sched["id"]
            if sched["profile_id"] in protected:
                # sécurité : le profil Aurel n'est jamais coupé
                have = self._applied.get(sid)
                if have:
                    todo = [m for m in have if m.lower() not in manual]
                    if todo:
                        await self._remove(todo)
                    self._applied.pop(sid, None)
                continue
            want = sched["active_now"]
            have = self._applied.get(sid)
            macs = [m for m in sched["devices"] if m and m.lower() not in protected_macs]
            if want:
                if have is None or not have:
                    todo = [m for m in macs if m not in (have or set())]
                    if todo:
                        await self._apply(todo)
                        changes.append({"schedule_id": sid, "action": "apply", "macs": todo})
                    self._applied[sid] = set(macs)
            else:
                if have:
                    # _remove ne retire que les filtres MARKER ; les blocages
                    # externes (Connect app) sont préservés
                    todo = [m for m in have if m.lower() not in protected_macs]
                    removed = await self._remove(todo)
                    changes.append({"schedule_id": sid, "action": "remove", "macs": removed})
                    self._applied.pop(sid, None)
                elif have is None and not sched["enabled"]:
                    self._applied[sid] = set()
                elif have is None and sid not in getattr(self, "_seen", set()):
                    # premier passage après (re)démarrage : si le plan est inactif
                    # mais qu'un filtre traîne d'une exécution précédente, on le retire
                    self._applied[sid] = set()
                    if macs:
                        await self._remove(macs)
            self._seen = getattr(self, "_seen", set()) | {sid}
        return {"evaluated": len(rows), "changes": changes}

    async def set_enabled(self, schedule_id: int, enabled: bool) -> None:
        with connection.db.connect() as conn:
            conn.execute("UPDATE wifi_schedules SET enabled=? WHERE id=?", (int(enabled), schedule_id))
        if not enabled:
            # désactivation : retirer immédiatement les filtres appliqués
            applied = self._applied.pop(schedule_id, None)
            if applied:
                await self._remove(list(applied))
        else:
            self._applied.pop(schedule_id, None)  # forcer réévaluation

    async def run_periodically(self, interval: Optional[int] = None):
        interval = interval or self.interval
        while True:
            try:
                await self.evaluate()
            except Exception:
                logger.exception("Wifi scheduler tick failed")
            await _asyncio_sleep(interval)


async def _asyncio_sleep(seconds: int):
    import asyncio
    await asyncio.sleep(seconds)
