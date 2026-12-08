#!/usr/bin/env python3
"""
Systemd-compatible entry point for Freebox DNS Control.
Uses asyncio.run() which properly handles signals (SIGTERM, SIGINT).
"""
import sys
import asyncio
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from freebox_dns_control.main import main

if __name__ == "__main__":
    # asyncio.run() handles SIGINT/SIGTERM properly for systemd
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass  # Normal shutdown via Ctrl+C or systemd stop
    # No explicit sys.exit() - let Python exit naturally
