#!/usr/bin/env python3
"""Dédup des appareils : fusion des MACs randomisées et purge des entrées mortes.

Idempotent. À lancer sur la VM dns-proxy :
    cd /home/dns-proxy/freebox-dns-control && .venv/bin/python scripts/dedup_devices.py

Règles :
  1. Purge des lignes devices : aucune requête DNS depuis 90 jours, pas de bail
     statique, pas de nom personnalisé, pas de bloc actif.
  2. Fusion (merged_macs) des doublons de nom :
     - canonique = MAC avec bail statique, sinon MAC réelle (non randomisée) la
       plus active sur 30 j, sinon last_seen le plus récent ;
     - un doublon n'est fusionné que s'il est local (randomisé) ou inactif —
       deux MACs réelles actives ne sont jamais fusionnées (machines distinctes) ;
     - profil / custom_name / custom_type copiés sur le canonique si manquants ;
     - dns_queries.source_mac réécrit vers la MAC canonique (historique cohérent).
"""
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "freebox_dns.db"
INACTIVITY_DAYS = 90


def is_local(mac: str) -> bool:
    try:
        return bool(int(mac[0:2], 16) & 0x02)
    except (ValueError, IndexError):
        return False


def main() -> None:
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute(
        """CREATE TABLE IF NOT EXISTS merged_macs (
            mac TEXT PRIMARY KEY,
            canonical_mac TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )"""
    )

    # MACs bloquées actuellement (actif ET non expiré) : jamais touchées
    now_iso = datetime.now(timezone.utc).isoformat()
    blocked = {r[0].lower() for r in db.execute(
        "SELECT target_id FROM blocks WHERE target_type='device' AND target_id IS NOT NULL"
        " AND active=1 AND expires_at > ?", (now_iso,))}

    # 1) Purge des entrées mortes
    last_activity = {
        r[0].lower(): r[1]
        for r in db.execute(
            "SELECT source_mac, MAX(timestamp) FROM dns_queries WHERE source_mac IS NOT NULL GROUP BY source_mac"
        )
    }
    cutoff = (datetime.now(timezone.utc) - timedelta(days=INACTIVITY_DAYS)).isoformat()
    fresh_cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    purge = []
    for r in db.execute("SELECT mac, ip, custom_name, last_seen FROM devices"):
        mac = (r["mac"] or "").lower()
        if mac in blocked or r["custom_name"]:
            continue
        if r["ip"] in ("192.168.1.10",):
            continue  # proxy lui-même
        last = last_activity.get(mac)
        if last is not None and last >= cutoff:
            continue  # actif récemment : on garde (la fusion décide plus bas)
        # Vu récemment par discovery (connecté ou présent sur le LAN) : on garde
        if r["last_seen"] and r["last_seen"] >= fresh_cutoff:
            continue
        # static ? colonne devices.static (sync baux statiques)
        st = db.execute("SELECT static FROM devices WHERE mac=?", (r["mac"],)).fetchone()
        if st and st["static"]:
            continue
        purge.append(r["mac"])
    for mac in purge:
        db.execute("DELETE FROM devices WHERE mac=?", (mac,))
    print(f"Purge : {len(purge)} appareils supprimés (sans activité 90 j, sans bail statique)")
    for m in purge:
        print(f"  - {m}")

    # 2) Fusion des doublons de nom
    groups: dict[str, list[dict]] = {}
    for r in db.execute(
        "SELECT mac, ip, name, custom_name, profile_id, custom_type, last_seen, static FROM devices"
    ):
        r = dict(r)
        nm = ((r["custom_name"] or r["name"] or "").strip().upper())
        if nm:
            groups.setdefault(nm, []).append(r)

    merged_count = 0
    skipped = []
    for nm, rows in groups.items():
        if len(rows) < 2:
            continue
        def activity(mac: str) -> int:
            return db.execute(
                """SELECT COUNT(*) FROM dns_queries
                   WHERE source_mac=? AND timestamp > datetime('now', ?)""",
                (mac.lower(), f"-30 days"),
            ).fetchone()[0]

        def sort_key(r):
            # Canonique : MAC réelle d'abord, puis bail statique, puis activité
            return (0 if is_local(r["mac"]) else 1, 1 if r["static"] else 0, activity(r["mac"]))

        rows.sort(key=sort_key, reverse=True)
        canon = rows[0]
        for cand in rows[1:]:
            mac_c = cand["mac"].lower()
            mac_n = canon["mac"].lower()
            if mac_c in blocked or mac_n in blocked:
                skipped.append((mac_c, nm, "mac bloquée"))
                continue
            cand_local = is_local(mac_c)
            cand_act = activity(mac_c)
            canon_act = max(activity(mac_n), 1)
            if not cand_local and cand_act * 5 > canon_act:
                # MAC réelle avec activité significative : machine distincte
                skipped.append((mac_c, nm, f"MAC réelle active ({cand_act} vs {canon_act})"))
                continue
            # Reporter profil / custom_name / custom_type si le canonique en manque
            if not canon["profile_id"] and cand["profile_id"]:
                db.execute("UPDATE devices SET profile_id=? WHERE mac=?", (cand["profile_id"], canon["mac"]))
                canon["profile_id"] = cand["profile_id"]
            if not canon["custom_name"] and cand["custom_name"]:
                db.execute("UPDATE devices SET custom_name=? WHERE mac=?", (cand["custom_name"], canon["mac"]))
            if not canon["custom_type"] and cand["custom_type"]:
                db.execute("UPDATE devices SET custom_type=? WHERE mac=?", (cand["custom_type"], canon["mac"]))
            db.execute(
                "INSERT OR IGNORE INTO merged_macs (mac, canonical_mac) VALUES (?, ?)",
                (mac_c, mac_n),
            )
            # Résoudre les chaînes : les macs déjà fusionnées vers mac_c
            # doivent pointer directement vers le nouveau canonique
            db.execute(
                "UPDATE merged_macs SET canonical_mac=? WHERE canonical_mac=?",
                (mac_n, mac_c),
            )
            n = db.execute("UPDATE dns_queries SET source_mac=? WHERE source_mac=?",
                           (mac_n, mac_c)).rowcount
            db.execute("DELETE FROM devices WHERE mac=?", (cand["mac"],))
            merged_count += 1
            print(f"  Fusion {mac_c} -> {mac_n} [{nm}] ({n} requêtes réécrites)")

    # 3) Zombies : des MACs déjà fusionnées ne doivent plus exister comme
    # appareils (recréées par une ancienne version de discovery).
    zombie = [r[0] for r in db.execute(
        "SELECT mac FROM devices WHERE mac IN (SELECT mac FROM merged_macs)")]
    for mac in zombie:
        canon = db.execute("SELECT canonical_mac FROM merged_macs WHERE mac=?", (mac,)).fetchone()[0]
        n = db.execute("UPDATE dns_queries SET source_mac=? WHERE source_mac=?",
                       (canon, mac)).rowcount
        db.execute("DELETE FROM devices WHERE mac=?", (mac,))
        print(f"  Zombie {mac} -> {canon} ({n} requêtes réécrites)")

    db.commit()
    print(f"Fusion : {merged_count} doublons fusionnés, {len(skipped)} écartés")
    for mac, nm, why in skipped:
        print(f"  - {mac} [{nm}] : {why}")
    total = db.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
    print(f"Appareils restants : {total}")


if __name__ == "__main__":
    main()
