#!/usr/bin/env python3
"""Peuple la table `oui` (préfixe MAC -> constructeur) depuis la liste manuf de Wireshark.

Une seule fois à l'installation (ou quand on veut rafraîchir) :

    python3 scripts/build_oui.py            # télécharge + remplit
    python3 scripts/build_oui.py --offline  # met à jour depuis ./scripts/manuf.txt

La table vit dans la DB applicative (data/freebox_dns.db) ; le runtime ne fait
plus aucune requête réseau pour l'OUI.
"""

from __future__ import annotations

import re
import sqlite3
import sys
import urllib.request
from pathlib import Path

OUI_URL = "https://standards-oui.ieee.org/oui/oui.txt"
OUI_LOCAL = Path(__file__).resolve().parent / "oui.txt"


def fetch_manuf() -> str:
    if "--offline" in sys.argv:
        if not OUI_LOCAL.exists():
            sys.exit("oui.txt absent : retirez --offline ou déposez le fichier dans scripts/")
        return OUI_LOCAL.read_text(errors="replace")
    req = urllib.request.Request(OUI_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read().decode("utf-8", errors="replace")
    OUI_LOCAL.write_text(data)
    return data


_LINE_RE = re.compile(
    r"^\s*([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){2,8})(?:/\d+)?\s+\(hex\)\s+(.+?)\s*$"
)


def parse(manuf_text: str) -> list[tuple[str, str]]:
    """Format IEEE : `00-1A-2B   (hex)\tVENDOR` (24 bits) et OUI-36 (36 bits)."""
    out: list[tuple[str, str]] = []
    for line in manuf_text.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        hexpart = m.group(1).replace("-", "").lower()
        vendor = m.group(2).strip()
        if len(hexpart) not in (6, 9) or not vendor:
            continue
        out.append((hexpart, vendor))
    return out


def main() -> None:
    rows = parse(fetch_manuf())
    if not rows:
        sys.exit("manuf vide — rien à importer")
    db_path = Path(__file__).resolve().parents[1] / "data" / "freebox_dns.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE IF NOT EXISTS oui (prefix TEXT PRIMARY KEY, vendor TEXT NOT NULL)")
    conn.executemany(
        "INSERT INTO oui (prefix, vendor) VALUES (?, ?) "
        "ON CONFLICT(prefix) DO UPDATE SET vendor=excluded.vendor",
        rows,
    )
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM oui").fetchone()[0]
    conn.close()
    print(f"table oui peuplée : {len(rows)} lignes importées, {total} préfixes au total")


if __name__ == "__main__":
    main()
