from datetime import datetime, timedelta, timezone
from typing import Dict, List
from collections import defaultdict

from freebox_dns_control.db import connection


def get_db():
    db = connection.db
    if db is None:
        raise RuntimeError("Database not initialized")
    return db


class UsageAggregator:
    def activity_sessions(
        self,
        since_hours: int = 24,
        granularity_minutes: int = 5,
    ) -> List[Dict]:
        conn_db = get_db()
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=since_hours)).isoformat()
        with conn_db.connect() as conn:
            rows = conn.execute(
                """SELECT source_mac, source_ip, service_key,
                          strftime('%Y-%m-%d %H:%M:00', timestamp) as bucket
                   FROM dns_queries
                   WHERE timestamp > ? AND service_key IS NOT NULL
                   GROUP BY source_mac, service_key, bucket
                   ORDER BY bucket""",
                (cutoff,),
            ).fetchall()

        result: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for r in rows:
            mac = r["source_mac"] or r["source_ip"] or "unknown"
            svc = r["service_key"]
            result[mac][svc] += granularity_minutes

        return [
            {"mac": mac, "service": svc, "minutes": minutes}
            for mac, services in result.items()
            for svc, minutes in services.items()
        ]

    def profile_service_summary(self, since_hours: int = 24) -> List[Dict]:
        conn_db = get_db()
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=since_hours)).isoformat()
        with conn_db.connect() as conn:
            rows = conn.execute(
                """SELECT p.id as profile_id,
                          p.name as profile_name,
                          p.color as profile_color,
                          p.avatar as profile_avatar,
                          q.service_key,
                          COUNT(DISTINCT COALESCE(q.source_mac, '') || '-' || COALESCE(q.source_ip, '') || '-' || strftime('%Y-%m-%d %H:%M:00', q.timestamp)) as active_minutes,
                          COUNT(*) as request_count,
                          COUNT(DISTINCT d.mac) as device_count
                   FROM profiles p
                   JOIN devices d ON d.profile_id = p.id
                   JOIN dns_queries q ON q.source_mac = d.mac OR q.source_ip = d.ip
                   WHERE q.timestamp > ? AND q.service_key IS NOT NULL
                   GROUP BY p.id, q.service_key
                   ORDER BY p.name, active_minutes DESC""",
                (cutoff,),
            ).fetchall()
        return [dict(r) for r in rows]

    def device_summary(self, since_hours: int = 24) -> List[Dict]:
        conn_db = get_db()
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=since_hours)).isoformat()
        with conn_db.connect() as conn:
            rows = conn.execute(
                """SELECT d.mac, d.name, d.type,
                          COUNT(q.id) as query_count,
                          COUNT(CASE WHEN q.blocked=1 THEN 1 END) as blocked_count,
                          GROUP_CONCAT(DISTINCT q.service_key) as services
                   FROM devices d
                   LEFT JOIN dns_queries q ON d.mac = q.source_mac
                   WHERE q.timestamp > ? OR q.source_mac IS NULL
                   GROUP BY d.mac
                   ORDER BY query_count DESC""",
                (cutoff,),
            ).fetchall()
        return [
            {
                "mac": r["mac"],
                "name": r["name"],
                "type": r["type"],
                "query_count": r["query_count"] or 0,
                "blocked_count": r["blocked_count"] or 0,
                "services": r["services"].split(",") if r["services"] else [],
            }
            for r in rows
        ]
