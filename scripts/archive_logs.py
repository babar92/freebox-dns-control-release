#!/usr/bin/env python3
"""Archive, compress and rotate DNS JSONL logs."""
import argparse
import gzip
import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def compress_file(src: Path, keep: bool = False) -> Path:
    dst = src.with_suffix(src.suffix + ".gz")
    with open(src, "rb") as f_in, gzip.open(dst, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)
    if not keep:
        src.unlink()
    return dst


def rotate_logs(log_dir: Path, keep_days: int, archive_days: int) -> None:
    now = datetime.now(timezone.utc)
    if not log_dir.exists():
        logger.info("Log directory does not exist: %s", log_dir)
        return

    for path in log_dir.iterdir():
        if not path.is_file():
            continue
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except OSError:
            continue
        age_days = (now - mtime).days

        if path.suffix == ".jsonl" and age_days >= archive_days:
            dst = compress_file(path, keep=False)
            logger.info("Compressed %s -> %s", path.name, dst.name)

        if path.suffix == ".gz" and age_days >= keep_days:
            path.unlink()
            logger.info("Deleted old archive %s", path.name)


def export_sqlite(db_path: Path, log_dir: Path, batch_size: int = 10000) -> None:
    import sqlite3

    if not db_path.exists():
        logger.warning("Database not found: %s", db_path)
        return

    log_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # Export per day
    cur = conn.execute("""
        SELECT timestamp, source_ip, source_mac, domain, query_type, blocked, service_key
        FROM dns_queries
        WHERE timestamp < datetime('now', '-1 day')
        ORDER BY timestamp
    """)

    files: dict[str, list[dict]] = {}
    for row in cur.fetchall():
        ts = row["timestamp"]
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        day = ts[:10]
        files.setdefault(day, []).append({
            "timestamp": row["timestamp"],
            "source_ip": row["source_ip"],
            "source_mac": row["source_mac"],
            "domain": row["domain"],
            "query_type": row["query_type"],
            "blocked": bool(row["blocked"]),
            "service_key": row["service_key"],
        })

    for day, records in files.items():
        path = log_dir / f"dns_queries_{day}.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        logger.info("Exported %s records to %s", len(records), path.name)

    conn.execute("DELETE FROM dns_queries WHERE timestamp < datetime('now', '-1 day')")
    conn.commit()
    conn.close()


def main():
    parser = argparse.ArgumentParser(description="Archive DNS JSONL logs")
    parser.add_argument("--log-dir", default="logs", help="Directory containing JSONL logs")
    parser.add_argument("--db", default="data/freebox_dns.db", help="SQLite database path")
    parser.add_argument("--archive-days", type=int, default=1, help="Compress logs older than N days")
    parser.add_argument("--keep-days", type=int, default=90, help="Delete compressed logs older than N days")
    parser.add_argument("--export-sqlite", action="store_true", help="Export old SQLite rows to JSONL before rotation")
    args = parser.parse_args()

    log_dir = Path(args.log_dir)
    if args.export_sqlite:
        export_sqlite(Path(args.db), log_dir)
    rotate_logs(log_dir, args.keep_days, args.archive_days)


if __name__ == "__main__":
    main()
