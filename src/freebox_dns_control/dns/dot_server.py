"""DNS over TLS (DoT) server (RFC 7858)."""
import asyncio
import ssl
import logging
from pathlib import Path

from freebox_dns_control.dns.resolver import UpstreamResolver
from freebox_dns_control.dns.logger import QueryLogger
from freebox_dns_control.dns.doh_dot import resolve_dns_message
from freebox_dns_control.services.matcher import ServiceMatcher
from freebox_dns_control.blocks.engine import BlockEngine
from freebox_dns_control.devices.resolver import DeviceResolver

logger = logging.getLogger(__name__)


class DoTServer:
    def __init__(
        self,
        host: str,
        port: int,
        cert_path: Path,
        key_path: Path,
        upstream: UpstreamResolver,
        query_logger: QueryLogger,
        block_engine: BlockEngine,
        device_resolver: DeviceResolver,
        service_matcher: ServiceMatcher,
    ):
        self.host = host
        self.port = port
        self.cert_path = cert_path
        self.key_path = key_path
        self.upstream = upstream
        self.query_logger = query_logger
        self.block_engine = block_engine
        self.device_resolver = device_resolver
        self.service_matcher = service_matcher
        self.server: asyncio.Server | None = None
        self._ssl_context = self._build_ssl_context()

    def _build_ssl_context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        if not self.cert_path.exists() or not self.key_path.exists():
            self._generate_self_signed_cert()
        context.load_cert_chain(str(self.cert_path), str(self.key_path))
        return context

    def _generate_self_signed_cert(self) -> None:
        import subprocess
        logger.info("Generating self-signed certificate for DoT")
        self.cert_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "/usr/bin/openssl", "req", "-x509", "-nodes", "-days", "3650",
                "-newkey", "rsa:2048",
                "-keyout", str(self.key_path),
                "-out", str(self.cert_path),
                "-subj", "/C=FR/ST=Local/L=Local/O=Freebox DNS Control/CN=dns-proxy.local",
                "-addext", "subjectAltName=DNS:dns-proxy.local",
            ],
            check=True,
            capture_output=True,
        )

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client_addr = writer.get_extra_info("peername") or ("0.0.0.0", 0)
        client_ip, client_port = client_addr[0], client_addr[1]
        try:
            while True:
                length_bytes = await reader.readexactly(2)
                length = int.from_bytes(length_bytes, "big")
                if length == 0:
                    break
                data = await reader.readexactly(length)
                response = resolve_dns_message(
                    data,
                    client_ip,
                    client_port,
                    self.upstream,
                    self.query_logger,
                    self.block_engine,
                    self.device_resolver,
                    self.service_matcher,
                )
                writer.write(len(response).to_bytes(2, "big"))
                writer.write(response)
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        except Exception:
            logger.exception("DoT client error")
        finally:
            writer.close()
            await writer.wait_closed()

    async def start(self) -> None:
        self.server = await asyncio.start_server(
            self._handle_client,
            self.host,
            self.port,
            ssl=self._ssl_context,
        )
        logger.info("DoT server started on %s:%s", self.host, self.port)

    def stop(self) -> None:
        if self.server:
            self.server.close()
