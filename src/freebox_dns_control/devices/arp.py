import logging
import re
import subprocess
import threading
import time
from typing import Dict

logger = logging.getLogger(__name__)


def parse_arp_table() -> Dict[str, str]:
    """Parse the kernel ARP/neighbour table."""
    cmd = "/usr/sbin/ip"
    try:
        result = subprocess.run([cmd, "neigh"], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        logger.error("%s command not found", cmd)
        return {}
    if result.returncode != 0:
        logger.error("%s neigh failed: rc=%s stderr=%s", cmd, result.returncode, result.stderr[:200])
        return {}
    if not result.stdout.strip():
        logger.warning("%s neigh returned empty output", cmd)
    mapping: Dict[str, str] = {}
    for line in result.stdout.splitlines():
        match = re.match(r"([\d.]+)\s+dev\s+\S+\s+lladdr\s+([\da-f:]+)", line, re.I)
        if match:
            ip, mac = match.groups()
            mapping[ip] = mac.lower()
    return mapping


class ArpCache:
    """Thread-safe periodic ARP cache."""

    def __init__(self, ttl: float = 60.0):
        self._ttl = ttl
        self._table: Dict[str, str] = {}
        self._last_update = 0.0
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._refresh()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="arp-cache")
        self._thread.start()
        logger.info("ARP cache updater started")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self._ttl):
            try:
                self._refresh()
            except Exception:
                logger.exception("ARP cache refresh failed")

    def _refresh(self) -> Dict[str, str]:
        table = parse_arp_table()
        with self._lock:
            self._table = table
            self._last_update = time.monotonic()
        logger.debug("ARP cache refreshed: %d entries", len(table))
        return table

    def get_table(self) -> Dict[str, str]:
        with self._lock:
            return self._table.copy()

    def lookup(self, ip: str) -> str | None:
        with self._lock:
            return self._table.get(ip)


# Module-level singleton
_arp_cache: ArpCache | None = None


def get_arp_cache() -> ArpCache:
    global _arp_cache
    if _arp_cache is None:
        _arp_cache = ArpCache()
    return _arp_cache


def get_arp_table() -> Dict[str, str]:
    return get_arp_cache().get_table()
