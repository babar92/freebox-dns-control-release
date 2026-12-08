#!/usr/bin/env python3
"""Scan devices with nmap and store OS + open ports in the database."""
import argparse
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freebox_dns_control.db.connection import init_db
from freebox_dns_control.dns.nmap_parser import parse_nmap_output

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def run_nmap(ip: str) -> dict:
    cmd = [
        "/usr/bin/nmap",
        "--privileged",
        "-O",
        "--osscan-guess",
        "-sS",
        "-F",
        "--max-retries", "1",
        "--max-rtt-timeout", "500ms",
        ip,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return {"os": "unknown", "ports": [], "error": "timeout"}
    except Exception as exc:
        return {"os": "unknown", "ports": [], "error": str(exc)}

    output = result.stdout + result.stderr
    parsed = parse_nmap_output(output)
    return {"os": parsed["os"], "ports": parsed["ports"], "raw": output[:500]}


def scan_devices(db_path: str, only_connected: bool = True) -> None:
    db = init_db(db_path)
    with db.connect() as conn:
        sql = "SELECT mac, ip, name FROM devices WHERE ip IS NOT NULL"
        if only_connected:
            sql += " AND connected=1"
        rows = conn.execute(sql).fetchall()

    for row in rows:
        mac, ip, name = row["mac"], row["ip"], row["name"]
        logger.info("Scanning %s (%s - %s)", ip, mac, name)
        result = run_nmap(ip)
        logger.info("  OS: %s | Ports: %s", result["os"], result["ports"])
        with db.connect() as conn:
            conn.execute(
                "UPDATE devices SET os_info=?, open_ports=?, last_scan_at=? WHERE mac=?",
                (
                    json.dumps(result["os"]) if result["os"] else None,
                    json.dumps(result["ports"]) if result["ports"] else None,
                    datetime.now(timezone.utc).isoformat(),
                    mac,
                ),
            )


def main():
    parser = argparse.ArgumentParser(description="Scan devices with nmap")
    parser.add_argument("--db", default="data/freebox_dns.db", help="Database path")
    parser.add_argument("--all", action="store_true", help="Scan all devices, not only connected ones")
    args = parser.parse_args()
    scan_devices(args.db, only_connected=not args.all)


if __name__ == "__main__":
    main()
