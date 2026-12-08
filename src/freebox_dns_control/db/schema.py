SCHEMA = """
CREATE TABLE IF NOT EXISTS dns_queries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    source_ip TEXT NOT NULL,
    source_mac TEXT,
    domain TEXT NOT NULL,
    query_type TEXT NOT NULL,
    blocked INTEGER DEFAULT 0,
    service_key TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_queries_time ON dns_queries(timestamp);
CREATE INDEX IF NOT EXISTS idx_queries_source_ip ON dns_queries(source_ip);
CREATE INDEX IF NOT EXISTS idx_queries_mac_ts ON dns_queries(source_mac, timestamp);
CREATE INDEX IF NOT EXISTS idx_queries_service_ts ON dns_queries(service_key, timestamp);
CREATE INDEX IF NOT EXISTS idx_queries_domain ON dns_queries(domain);
CREATE INDEX IF NOT EXISTS idx_queries_service ON dns_queries(service_key);

CREATE TABLE IF NOT EXISTS devices (
    mac TEXT PRIMARY KEY,
    ip TEXT,
    name TEXT,
    custom_name TEXT,
    type TEXT,
    custom_type TEXT,
    last_seen TEXT,
    static INTEGER DEFAULT 0,
    connected INTEGER DEFAULT 0,
    interface_type TEXT,
    rx_rate REAL,
    tx_rate REAL,
    profile_id INTEGER REFERENCES profiles(id),
    os_info TEXT,
    open_ports TEXT,
    last_scan_at TEXT,
    custom_interface_type TEXT
);

CREATE INDEX IF NOT EXISTS idx_devices_mac ON devices(mac);
-- connected index is created in connection.py _migrate after column is added

CREATE TABLE IF NOT EXISTS merged_macs (
    mac TEXT PRIMARY KEY,
    canonical_mac TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_merged_macs_canonical ON merged_macs(canonical_mac);

CREATE TABLE IF NOT EXISTS device_traffic_samples (
    mac TEXT NOT NULL,
    ts TEXT NOT NULL,
    rx_rate REAL,
    tx_rate REAL,
    rx_bytes INTEGER,
    tx_bytes INTEGER,
    connected INTEGER DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_traffic_samples_ts ON device_traffic_samples(ts, mac);
CREATE INDEX IF NOT EXISTS idx_traffic_samples_mac ON device_traffic_samples(mac, ts);

CREATE TABLE IF NOT EXISTS device_aliases (
    ip TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_device_aliases_name ON device_aliases(name);

CREATE TABLE IF NOT EXISTS blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    active INTEGER DEFAULT 1,
    reason TEXT,
    external_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_blocks_active ON blocks(active);

CREATE TABLE IF NOT EXISTS block_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER REFERENCES profiles(id),
    service TEXT NOT NULL,
    duration_minutes INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP,
    active INTEGER DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_block_rules_active ON block_rules(active);
CREATE INDEX IF NOT EXISTS idx_block_rules_expires ON block_rules(expires_at);

CREATE TABLE IF NOT EXISTS modes (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    detail TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_action_log_created ON action_log(created_at);

INSERT OR IGNORE INTO modes (key, value, updated_at) VALUES ('toggle_state', 'proxy', datetime('now'));
INSERT OR IGNORE INTO modes (key, value, updated_at) VALUES ('toggle_mode', 'manual', datetime('now'));

CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    color TEXT DEFAULT '#3b82f6',
    avatar TEXT DEFAULT '👤',
    daily_limit_minutes INTEGER DEFAULT 360,
    bonus_minutes INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_devices_profile_id ON devices(profile_id);
"""
