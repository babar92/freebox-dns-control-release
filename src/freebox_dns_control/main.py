import asyncio
import logging
import signal
from pathlib import Path

import uvicorn

from freebox_dns_control.config import load_config
from freebox_dns_control.db.connection import init_db
from freebox_dns_control.devices.freebox_api import FreeboxAPI
from freebox_dns_control.dns.server import start_dns_server
from freebox_dns_control.dns.resolver import UpstreamResolver
from freebox_dns_control.dns.logger import QueryLogger
from freebox_dns_control.dns.dot_server import DoTServer
from freebox_dns_control.services.matcher import ServiceMatcher
from freebox_dns_control.blocks.engine import BlockEngine
from freebox_dns_control.blocks.quotas import QuotaEnforcer
from freebox_dns_control.web.quotas_api import router as quotas_router
from freebox_dns_control.blocks.scheduler import cleanup_expired_blocks
from freebox_dns_control.devices.resolver import DeviceResolver
from freebox_dns_control.devices.discovery import DeviceDiscovery
from freebox_dns_control.devices.arp import get_arp_cache
from freebox_dns_control.web.main import create_app
from freebox_dns_control.toggle.manager import ToggleManager

logger = logging.getLogger(__name__)


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )


def _load_app_token(cfg) -> str | None:
    if cfg.freebox.app_token:
        return cfg.freebox.app_token
    if cfg.freebox.token_path:
        token_file = Path(cfg.freebox.token_path)
        if token_file.exists():
            try:
                return token_file.read_text().strip()
            except OSError:
                logger.warning("Cannot read token file %s", token_file)
    return None


async def main():
    cfg = load_config()
    setup_logging(cfg.app.log_level)

    init_db(cfg.database.path)
    get_arp_cache().start()

    matcher = ServiceMatcher({k: v.__dict__ for k, v in cfg.services.items()})
    block_engine = BlockEngine()
    resolver = DeviceResolver(cfg.devices.static)
    resolver.sync_static_to_db()

    app_token = _load_app_token(cfg)
    freebox_api = None
    if cfg.freebox.enabled:
        if not app_token:
            logger.warning("Freebox app_token not configured: run scripts/pair_freebox.py")
        freebox_api = FreeboxAPI(
            host=cfg.freebox.host,
            port=cfg.freebox.port,
            app_id=cfg.freebox.app_id,
            app_token=app_token,
            token_path=Path(cfg.freebox.token_path) if cfg.freebox.token_path else None,
        )

    toggle_manager = ToggleManager(cfg, freebox_api=freebox_api)

    app = create_app()
    app.include_router(quotas_router)
    quota_enforcer = QuotaEnforcer(freebox_api, block_engine)
    app.state.config = cfg
    app.state.quota_enforcer = quota_enforcer
    app.state.service_matcher = matcher
    app.state.block_engine = block_engine
    app.state.device_resolver = resolver
    app.state.freebox_api = freebox_api
    app.state.toggle_manager = toggle_manager
    app.state.upstream_resolver = UpstreamResolver(cfg.dns.upstream_servers)
    app.state.query_logger = QueryLogger(matcher, log_dir=cfg.app.log_dir)

    discovery_cfg = cfg.devices.discovery
    discovery = DeviceDiscovery(
        freebox_api=freebox_api,
        enable_arp=discovery_cfg.arp,
        proxy_ip=cfg.toggle.proxy_dns,
    )
    discovery_task = None
    if discovery_cfg.enabled:
        # Run an initial discovery at startup, then periodically.
        try:
            await discovery.discover()
        except Exception:
            logger.exception("Initial device discovery failed")
        discovery_task = asyncio.create_task(
            discovery.run_periodically(discovery_cfg.interval)
        )

    cleanup_task = asyncio.create_task(cleanup_expired_blocks(block_engine, interval=60))

    # Coupure WiFi planifiée : évalue les fenêtres toutes les 30 s
    from freebox_dns_control.wifi.schedule import WifiScheduler
    wifi_scheduler = WifiScheduler(freebox_api=freebox_api)
    wifi_scheduler.ensure_schema()
    from freebox_dns_control.blocks.quotas import ensure_quota_schema
    ensure_quota_schema()
    app.state.wifi_scheduler = wifi_scheduler
    try:
        from freebox_dns_control.web import api as _web_api
        _web_api.register_wifi_scheduler(wifi_scheduler)
    except Exception:
        logger.exception("register_wifi_scheduler failed")
    try:
        await wifi_scheduler.evaluate()
    except Exception:
        logger.exception("Initial wifi schedule evaluation failed")
    wifi_task = asyncio.create_task(wifi_scheduler.run_periodically())

    # Quotas parentaux : évaluation toutes les 2 min (journalier trafic + services)
    try:
        await quota_enforcer.evaluate()
    except Exception:
        logger.exception("Initial quota evaluation failed")
    quota_task = asyncio.create_task(quota_enforcer.run_periodically(120))

    dns_server = start_dns_server(
        cfg.dns.bind_host,
        cfg.dns.bind_port,
        cfg.dns.upstream_servers,
        matcher,
        block_engine,
        resolver,
    )
    logger.info("DNS server started on %s:%s", cfg.dns.bind_host, cfg.dns.bind_port)

    dot_server = None
    dot_task = None
    if cfg.dot.enabled:
        dot_server = DoTServer(
            cfg.dot.bind_host,
            cfg.dot.bind_port,
            Path(cfg.dot.cert_path),
            Path(cfg.dot.key_path),
            app.state.upstream_resolver,
            app.state.query_logger,
            block_engine,
            resolver,
            matcher,
        )
        await dot_server.start()
        assert dot_server.server is not None
        async def _serve_dot():
            async with dot_server.server:
                await dot_server.server.serve_forever()
        dot_task = asyncio.create_task(_serve_dot())
        logger.info("DoT server started on %s:%s", cfg.dot.bind_host, cfg.dot.bind_port)

    web_config = uvicorn.Config(
        app=app,
        host=cfg.web.host,
        port=cfg.web.port,
        log_level="info",
    )
    web_server = uvicorn.Server(web_config)

    shutdown_event = asyncio.Event()

    def _signal_handler(*_):
        logger.info("Shutdown signal received")
        shutdown_event.set()

    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGINT, _signal_handler)
    loop.add_signal_handler(signal.SIGTERM, _signal_handler)

    try:
        await asyncio.wait(
            [
                asyncio.create_task(web_server.serve()),
                asyncio.create_task(shutdown_event.wait()),
            ],
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        logger.info("Stopping services...")
        get_arp_cache().stop()
        web_server.should_exit = True
        if discovery_task:
            discovery_task.cancel()
        cleanup_task.cancel()
        quota_task.cancel()
        dns_server.stop()
        if dot_server:
            dot_server.stop()
        if dot_task:
            dot_task.cancel()
        try:
            await asyncio.gather(
                discovery_task or asyncio.sleep(0),
                cleanup_task,
                quota_task,
                dot_task or asyncio.sleep(0),
                return_exceptions=True,
            )
        except asyncio.CancelledError:
            pass


def entrypoint():
    asyncio.run(main())


if __name__ == "__main__":
    entrypoint()
