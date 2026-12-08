"""API quotas (journalier profil + par service) — router intégré par main.py."""
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from freebox_dns_control.web.api import get_db, _log_action
from freebox_dns_control.blocks.quotas import WEB_SERVICE_KEY, ensure_quota_schema, QuotaEnforcer

logger = logging.getLogger(__name__)
router = APIRouter()


class QuotaRequest(BaseModel):
    profile_id: int
    service: Optional[str] = None  # None = quota journalier du profil
    limit_minutes: int = 0         # 0 = supprimer le quota


def _enforcer(request: Request) -> QuotaEnforcer:
    enforcer = getattr(request.app.state, "quota_enforcer", None)
    if enforcer is None:
        enforcer = QuotaEnforcer(
            getattr(request.app.state, "freebox_api", None),
            request.app.state.block_engine,
        )
        request.app.state.quota_enforcer = enforcer
    return enforcer


@router.get("/api/quotas")
def get_quotas(request: Request):
    ensure_quota_schema()
    enforcer = _enforcer(request)
    d = enforcer._decide()
    conn_db = get_db()
    with conn_db.connect() as conn:
        profiles = conn.execute(
            "SELECT id, name, avatar, color, COALESCE(daily_limit_minutes, 0) AS dl FROM profiles ORDER BY name"
        ).fetchall()
        svc_rows = conn.execute("SELECT id, profile_id, service, limit_minutes FROM service_quotas ORDER BY id").fetchall()

    def _svc_entry(pid: int, service: str, limit: int) -> dict[str, Any]:
        if service == WEB_SERVICE_KEY:
            used = d["stats"]["web_minutes"].get(pid, 0)
        else:
            used = d["stats"]["service_minutes"].get(pid, {}).get(service, 0)
        pct = min(1.0, used / limit) if limit else 0.0
        return {"service": service, "limit_minutes": limit, "used_today": used,
                "pct": round(pct, 3), "blocked": bool(limit and used >= limit)}

    matcher = getattr(request.app.state, "service_matcher", None)
    catalog = matcher.list_services() if matcher else []

    out = []
    svc_by_profile: dict[int, list] = {}
    for q in svc_rows:
        svc_by_profile.setdefault(q["profile_id"], []).append(q)
    for p in profiles:
        services = [
            dict(
                _svc_entry(p["id"], q["service"], q["limit_minutes"]),
                id=q["id"],
            )
            for q in svc_by_profile.get(p["id"], [])
        ]
        daily_usage = d["stats"]["profile_minutes"].get(p["id"], 0)
        daily_pct = min(1.0, daily_usage / p["dl"]) if p["dl"] else 0.0
        out.append({
            "profile_id": p["id"], "name": p["name"], "avatar": p["avatar"], "color": p["color"],
            "daily_limit_minutes": p["dl"], "used_today": daily_usage,
            "pct": round(daily_pct, 3), "daily_blocked": bool(p["dl"] and daily_usage >= p["dl"]),
            "services": services,
        })
    return {"profiles": out, "services_catalog": catalog,
            "generated_at": datetime.now(timezone.utc).isoformat()}


@router.post("/api/quotas")
async def set_quota(req: QuotaRequest, request: Request):
    ensure_quota_schema()
    conn_db = get_db()
    enforcer = _enforcer(request)
    if req.service is None:
        with conn_db.connect() as conn:
            if req.limit_minutes <= 0:
                conn.execute("UPDATE profiles SET daily_limit_minutes=NULL WHERE id=?", (req.profile_id,))
            else:
                conn.execute("UPDATE profiles SET daily_limit_minutes=? WHERE id=?", (req.limit_minutes, req.profile_id))
        _log_action("quota_daily", "profile", str(req.profile_id), f"limit={req.limit_minutes}")
    else:
        service = req.service.strip().lower()
        if not service:
            raise HTTPException(status_code=422, detail="service vide")
        with conn_db.connect() as conn:
            if req.limit_minutes <= 0:
                conn.execute("DELETE FROM service_quotas WHERE profile_id=? AND service=?", (req.profile_id, service))
                conn.execute(
                    "UPDATE block_rules SET active=0 WHERE profile_id=? AND service=? AND active=1",
                    (req.profile_id, service))
            else:
                existing = conn.execute(
                    "SELECT id FROM service_quotas WHERE profile_id=? AND service=?",
                    (req.profile_id, service)).fetchone()
                if existing:
                    conn.execute("UPDATE service_quotas SET limit_minutes=? WHERE id=?",
                                 (req.limit_minutes, existing[0]))
                else:
                    conn.execute(
                        "INSERT INTO service_quotas (profile_id, service, limit_minutes) VALUES (?, ?, ?)",
                        (req.profile_id, service, req.limit_minutes))
        _log_action("quota_service", "profile", str(req.profile_id), f"{service}={req.limit_minutes}")
    return await enforcer.evaluate()


@router.delete("/api/quotas/service/{quota_id}")
async def delete_service_quota(quota_id: int, request: Request):
    ensure_quota_schema()
    conn_db = get_db()
    enforcer = _enforcer(request)
    with conn_db.connect() as conn:
        row = conn.execute("SELECT profile_id, service FROM service_quotas WHERE id=?", (quota_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="quota introuvable")
        conn.execute("DELETE FROM service_quotas WHERE id=?", (quota_id,))
        conn.execute("UPDATE block_rules SET active=0 WHERE profile_id=? AND service=? AND active=1",
                     (row[0], row[1]))
    _log_action("quota_delete", "service_quota", str(quota_id), f"profile={row[0]} service={row[1]}")
    return await enforcer.evaluate()


@router.post("/api/quotas/enforce")
async def enforce_now(request: Request):
    enforcer = _enforcer(request)
    return await enforcer.evaluate()
