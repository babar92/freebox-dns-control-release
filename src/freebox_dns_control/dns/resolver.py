import socket
from dnslib import DNSRecord


class UpstreamResolver:
    def __init__(self, servers: list[str], port: int = 53, timeout: float = 3.0):
        self.servers = servers
        self.port = port
        self.timeout = timeout

    def _resolve_addr(self, server: str) -> tuple:
        """Return (family, address) for a server string."""
        try:
            info = socket.getaddrinfo(server, self.port, 0, socket.SOCK_DGRAM)
        except socket.gaierror:
            # Fallback to IPv4 if hostname resolution fails
            return (socket.AF_INET, (server, self.port))
        if not info:
            return (socket.AF_INET, (server, self.port))
        family, _, _, _, sockaddr = info[0]
        return family, sockaddr

    def resolve(self, request: DNSRecord) -> DNSRecord:
        raw = request.pack()
        last_error: Exception | None = None
        for server in self.servers:
            family, addr = self._resolve_addr(server)
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.settimeout(self.timeout)
            try:
                sock.connect(addr)
                sock.send(raw)
                data = sock.recv(65535)
                return DNSRecord.parse(data)
            except Exception as e:
                last_error = e
            finally:
                sock.close()
        raise last_error or RuntimeError("No upstream server responded")
