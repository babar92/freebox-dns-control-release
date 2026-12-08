from dnslib.server import DNSServer, BaseResolver, DNSHandler, DNSRecord
from dnslib.dns import RCODE

from freebox_dns_control.dns.resolver import UpstreamResolver
from freebox_dns_control.dns.logger import QueryLogger
from freebox_dns_control.services.matcher import ServiceMatcher
from freebox_dns_control.blocks.engine import BlockEngine
from freebox_dns_control.devices.resolver import DeviceResolver


class ProxyResolver(BaseResolver):
    def __init__(
        self,
        upstream: UpstreamResolver,
        logger: QueryLogger,
        block_engine: BlockEngine,
        device_resolver: DeviceResolver,
        service_matcher: ServiceMatcher,
    ):
        self.upstream = upstream
        self.logger = logger
        self.block_engine = block_engine
        self.device_resolver = device_resolver
        self.service_matcher = service_matcher

    def resolve(self, request: DNSRecord, handler: DNSHandler):
        client_ip = handler.client_address[0]
        client_mac = self.device_resolver.resolve_mac(client_ip)
        qname = str(request.q.qname).rstrip(".").lower()
        qtype = request.q.qtype

        service = self.service_matcher.match(qname)
        blocked = self.block_engine.is_blocked(client_mac, client_ip, qname, service)

        self.logger.log(client_ip, client_mac, qname, str(qtype), blocked)

        if blocked:
            reply = request.reply()
            reply.header.rcode = RCODE.NXDOMAIN
            return reply

        return self.upstream.resolve(request)


def start_dns_server(
    host: str,
    port: int,
    upstream_servers: list[str],
    matcher: ServiceMatcher,
    block_engine: BlockEngine,
    device_resolver: DeviceResolver,
):
    resolver = UpstreamResolver(upstream_servers)
    logger = QueryLogger(matcher)
    proxy = ProxyResolver(resolver, logger, block_engine, device_resolver, matcher)
    server = DNSServer(proxy, port=port, address=host, logger=None)
    server.start_thread()
    return server
