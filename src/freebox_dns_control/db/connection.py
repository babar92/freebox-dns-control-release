import sqlite3
from pathlib import Path
from contextlib import contextmanager

from freebox_dns_control.db.schema import SCHEMA


class Database:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            yield conn
            conn.commit()
        finally:
            conn.close()


db: Database | None = None


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate(conn: sqlite3.Connection):
    """Add columns/indexes/tables that were introduced after the initial schema."""
    devices_columns = _table_columns(conn, "devices")
    devices_migrations = [
        ("connected", "ALTER TABLE devices ADD COLUMN connected INTEGER DEFAULT 0"),
        ("interface_type", "ALTER TABLE devices ADD COLUMN interface_type TEXT"),
        ("rx_rate", "ALTER TABLE devices ADD COLUMN rx_rate REAL"),
        ("tx_rate", "ALTER TABLE devices ADD COLUMN tx_rate REAL"),
        ("profile_id", "ALTER TABLE devices ADD COLUMN profile_id INTEGER REFERENCES profiles(id)"),
        ("custom_name", "ALTER TABLE devices ADD COLUMN custom_name TEXT"),
        ("custom_type", "ALTER TABLE devices ADD COLUMN custom_type TEXT"),
        ("os_info", "ALTER TABLE devices ADD COLUMN os_info TEXT"),
        ("open_ports", "ALTER TABLE devices ADD COLUMN open_ports TEXT"),
        ("last_scan_at", "ALTER TABLE devices ADD COLUMN last_scan_at TEXT"),
        ("custom_interface_type", "ALTER TABLE devices ADD COLUMN custom_interface_type TEXT"),
    ]
    for column, sql in devices_migrations:
        if column not in devices_columns:
            conn.execute(sql)

    blocks_columns = _table_columns(conn, "blocks")
    if "external_id" not in blocks_columns:
        conn.execute("ALTER TABLE blocks ADD COLUMN external_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_devices_connected ON devices(connected)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS block_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id INTEGER REFERENCES profiles(id),
            service TEXT NOT NULL,
            duration_minutes INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            active INTEGER DEFAULT 1
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_block_rules_active ON block_rules(active)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_block_rules_expires ON block_rules(expires_at)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS device_aliases (
            ip TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_device_aliases_name ON device_aliases(name)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS merged_macs (
            mac TEXT PRIMARY KEY,
            canonical_mac TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_merged_macs_canonical ON merged_macs(canonical_mac)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS device_traffic_samples (
            mac TEXT NOT NULL,
            ts TEXT NOT NULL,
            rx_rate REAL,
            tx_rate REAL,
            rx_bytes INTEGER,
            tx_bytes INTEGER,
            connected INTEGER DEFAULT 1
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_traffic_samples_ts ON device_traffic_samples(ts, mac)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_traffic_samples_mac ON device_traffic_samples(mac, ts)")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            color TEXT DEFAULT '#3b82f6',
            avatar TEXT DEFAULT '👤',
            daily_limit_minutes INTEGER DEFAULT 360,
            bonus_minutes INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_profiles_name ON profiles(name)")
    profile_cols = {row[1] for row in conn.execute("PRAGMA table_info(profiles)")}
    if "daily_limit_minutes" not in profile_cols:
        conn.execute("ALTER TABLE profiles ADD COLUMN daily_limit_minutes INTEGER DEFAULT 360")
        # Backfill une seule fois, à la création de la colonne uniquement.
        # NULL = pas de limite (ne PAS écraser à chaque démarrage).
    if "bonus_minutes" not in profile_cols:
        conn.execute("ALTER TABLE profiles ADD COLUMN bonus_minutes INTEGER DEFAULT 0")
    conn.execute("UPDATE profiles SET bonus_minutes = 0 WHERE bonus_minutes IS NULL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS action_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            target_type TEXT,
            target_id TEXT,
            detail TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_action_log_created ON action_log(created_at)")


def init_db(path: str) -> Database:
    global db
    db = Database(path)
    with db.connect() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
    return db


def get_db() -> Database:
    if db is None:
        raise RuntimeError("Database not initialized")
    return db
