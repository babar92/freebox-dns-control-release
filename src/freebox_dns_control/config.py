from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml


@dataclass
class AppConfigSection:
    name: str = "Freebox DNS Control"
    timezone: str = "Europe/Paris"
    log_level: str = "INFO"
    log_dir: str = "logs"


@dataclass
class DNSConfig:
    bind_host: str = "0.0.0.0"
    bind_port: int = 5353
    upstream_servers: list[str] = field(default_factory=lambda: ["1.1.1.1", "8.8.8.8"])
    block_ttl: int = 60
    timeout: float = 3.0


@dataclass
class DoTConfig:
    enabled: bool = True
    bind_host: str = "0.0.0.0"
    bind_port: int = 853
    cert_path: str = "data/dot.crt"
    key_path: str = "data/dot.key"


@dataclass
class WebConfig:
    host: str = "0.0.0.0"
    port: int = 8085
    reload: bool = False


@dataclass
class DatabaseConfig:
    path: str = "data/freebox_dns.db"


@dataclass
class DiscoveryConfig:
    enabled: bool = True
    interval: int = 300
    arp: bool = True


@dataclass
class DevicesConfig:
    static: dict[str, Any] = field(default_factory=dict)
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)


@dataclass
class ServiceConfig:
    label: str
    icon: str
    domains: list[str]


@dataclass
class ToggleConfig:
    proxy_dns: str = "192.168.1.10"
    mode: str = "manual"
    default_state: str = "proxy"
    classic_dns: str | None = None
    proxy_secondary_dns: str = "1.0.0.1"


@dataclass
class FreeboxConfig:
    enabled: bool = True
    host: str = "mafreebox.freebox.fr"
    port: int = 443
    app_token: str | None = None
    # Optional separate file for the app_token (more secure than config.yaml)
    token_path: str | None = None
    app_id: str = "freebox-dns-control"
    permissions: list[str] = field(default_factory=lambda: ["settings", "lan"])


@dataclass
class Config:
    app: AppConfigSection = field(default_factory=AppConfigSection)
    dns: DNSConfig = field(default_factory=DNSConfig)
    dot: DoTConfig = field(default_factory=DoTConfig)
    web: WebConfig = field(default_factory=WebConfig)
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    devices: DevicesConfig = field(default_factory=DevicesConfig)
    services: dict[str, ServiceConfig] = field(default_factory=dict)
    toggle: ToggleConfig = field(default_factory=ToggleConfig)
    freebox: FreeboxConfig = field(default_factory=FreeboxConfig)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Config":
        raw = raw or {}
        services_raw = raw.get("services", {})
        services = {
            key: ServiceConfig(
                label=value.get("label", key),
                icon=value.get("icon", ""),
                domains=[d.lower() for d in value.get("domains", [])],
            )
            for key, value in services_raw.items()
        }
        devices_raw = raw.get("devices", {})
        devices = DevicesConfig(
            static=devices_raw.get("static", {}),
            discovery=DiscoveryConfig(**devices_raw.get("discovery", {})),
        )
        return cls(
            app=_section(raw, "app", AppConfigSection),
            dns=_section(raw, "dns", DNSConfig),
            dot=_section(raw, "dot", DoTConfig),
            web=_section(raw, "web", WebConfig),
            database=_section(raw, "database", DatabaseConfig),
            devices=devices,
            services=services,
            toggle=_section(raw, "toggle", ToggleConfig),
            freebox=_section(raw, "freebox", FreeboxConfig),
        )


def _section(parent: dict[str, Any], key: str, cls: type):
    raw = parent.get(key, {})
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in raw.items() if k in known})


def load_config(path: Path | str = Path("config.yaml")) -> Config:
    with open(path) as f:
        raw = yaml.safe_load(f)
    return Config.from_dict(raw or {})
