#!/home/dns-proxy/freebox-dns-control/.venv/bin/python
"""Watchdog: détecte les filtres WiFi blacklist Freebox orphelins.

Orphelin = filtre posé par DNS Control (« DNS Control » dans le commentaire)
sans bloc device actif correspondant en base. Ces filtres bloquent le WiFi
même après déblocage via l'API (external_id NULL → API unblock ne les voit pas).
Sortie: "ORPHANS:" + liste, ou "CLEAN" si aucun.
"""
import asyncio
import sqlite3
import sys
from pathlib import Path

import yaml

sys.path.insert(0, "/home/dns-proxy/freebox-dns-control/src")
from freebox_dns_control.devices.freebox_api import FreeboxAPI

CONFIG_PATH = Path("/home/dns-proxy/freebox-dns-control/config.yaml")
DB = "/home/dns-proxy/freebox-dns-control/data/freebox_dns.db"


def load_app_token() -> str:
    """Token lu depuis config.yaml (ou son fichier token_path), jamais hardcodé."""
    cfg = yaml.safe_load(CONFIG_PATH.read_text())
    fb = cfg.get("freebox", {})
    token = fb.get("app_token")
    if token:
        return token
    token_path = fb.get("token_path")
    if token_path:
        p = (CONFIG_PATH.parent / token_path).resolve()
        return p.read_text().strip()
    raise RuntimeError("Aucun app_token disponible (config.yaml vide)")


def active_macs():
    db = sqlite3.connect(DB)
    rows = db.execute(
        "SELECT DISTINCT target_id FROM blocks WHERE active = 1 AND target_id LIKE '%:%'"
    ).fetchall()
    db.close()
    return {r[0].upper() for r in rows}


async def main():
    known = active_macs()
    app_token = load_app_token()
    api = FreeboxAPI("mafreebox.freebox.fr", 443, "freebox-dns-control", app_token=app_token)
    async with api.session() as s:
        token = await api.login(s)
        resp = await api.get_wifi_mac_filters(s, token, "blacklist")
        items = resp.get("result", [])
        if isinstance(items, dict):
            items = items.get("result") or []
        orphans = []
        for f in items:
            mac = (f.get("mac") or "").upper()
            comment = f.get("comment") or ""
            # Seuls les filtres posés par DNS Control sont surveillés
            if "DNS Control" in comment and mac and mac not in known:
                orphans.append(f"{mac} ({comment})")
        if orphans:
            print("ORPHANS:")
            for o in orphans:
                print("-", o)
        else:
            print("CLEAN")


asyncio.run(main())
