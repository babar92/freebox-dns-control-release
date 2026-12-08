"""Shared DoH/DoT DNS resolution logic."""
from dnslib import DNSRecord
from dnslib.dns import RCODE

from freebox_dns_control.dns.resolver import UpstreamResolver
from freebox_dns_control.dns.logger import QueryLogger
from freebox_dns_control.services.matcher import ServiceMatcher
from freebox_dns_control.blocks.engine import BlockEngine
from freebox_dns_control.devices.resolver import DeviceResolver


def resolve_dns_message(
    data: bytes,
    client_ip: str,
    client_port: int,
    upstream: UpstreamResolver,
    logger: QueryLogger,
    block_engine: BlockEngine,
    device_resolver: DeviceResolver,
    service_matcher: ServiceMatcher,
) -> bytes:
    request = DNSRecord.parse(data)
    client_mac = device_resolver.resolve_mac(client_ip)
    qname = str(request.q.qname).rstrip(".").lower()
    qtype = request.q.qtype

    service = service_matcher.match(qname)
    blocked = block_engine.is_blocked(client_mac, client_ip, qname, service)

    logger.log(client_ip, client_mac, qname, str(qtype), blocked)

    if blocked:
        reply = request.reply()
        reply.header.rcode = RCODE.NXDOMAIN
        return bytes(reply.pack())

    reply = upstream.resolve(request)
    return bytes(reply.pack())
