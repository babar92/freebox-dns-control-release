#!/usr/bin/env python3
"""Step-by-step debug startup for Freebox DNS Control."""
import asyncio
import sys
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from freebox_dns_control.config import load_config
from freebox_dns_control.db.connection import init_db
from freebox_dns_control.devices.freebox_api import FreeboxAPI
from freebox_dns_control.services.matcher import ServiceMatcher
from freebox_dns_control.blocks.engine import BlockEngine
from freebox_dns_control.devices.resolver import DeviceResolver
from freebox_dns_control.dns.server import start_dns_server
from freebox_dns_control.web.main import create_app
from freebox_dns_control.toggle.manager import ToggleManager

print("=== Step 1: Load config ===", flush=True)
cfg = load_config()
print(
    f"Config loaded: DB={cfg.database.path}, DNS port={cfg.dns.bind_port}, Web port={cfg.web.port}",
    flush=True,
)
print(f"Freebox app_token: {'set' if cfg.freebox.app_token else 'not set'}", flush=True)

print("\n=== Step 2: Init DB ===", flush=True)
init_db(cfg.database.path)
print("DB initialized", flush=True)

print("\n=== Step 3: Create components ===", flush=True)
matcher = ServiceMatcher({k: v.__dict__ for k, v in cfg.services.items()})
block_engine = BlockEngine()
resolver = DeviceResolver(cfg.devices.static)
freebox_api = None
if cfg.freebox.enabled and cfg.freebox.app_token:
    freebox_api = FreeboxAPI(
        host=cfg.freebox.host,
        port=cfg.freebox.port,
        app_id=cfg.freebox.app_id,
        app_token=cfg.freebox.app_token,
    )
toggle_manager = ToggleManager(cfg)
print("Components created", flush=True)

print("\n=== Step 4: Start DNS server ===", flush=True)
dns_server = start_dns_server(
    cfg.dns.bind_host,
    cfg.dns.bind_port,
    cfg.dns.upstream_servers,
    matcher,
    block_engine,
    resolver,
)
print(f"DNS server started on {cfg.dns.bind_host}:{cfg.dns.bind_port}", flush=True)

print("\n=== Step 5: Start web server ===", flush=True)
app = create_app()
app.state.config = cfg
app.state.service_matcher = matcher
app.state.block_engine = block_engine
app.state.device_resolver = resolver
app.state.freebox_api = freebox_api
app.state.toggle_manager = toggle_manager

web_config = uvicorn.Config(
    app=app,
    host=cfg.web.host,
    port=cfg.web.port,
    log_level="info",
)
web_server = uvicorn.Server(web_config)

print(f"Web server config ready on {cfg.web.host}:{cfg.web.port}", flush=True)
print("\n=== All steps passed! Starting serve loop... ===", flush=True)

try:
    asyncio.run(web_server.serve())
except KeyboardInterrupt:
    print("Stopped by user", flush=True)
finally:
    dns_server.stop()
