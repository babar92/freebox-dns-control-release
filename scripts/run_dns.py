#!/usr/bin/env python3
"""Convenience entry point to run the DNS control server manually."""
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

print("Starting Freebox DNS Control...", flush=True)

try:
    from freebox_dns_control.main import entrypoint

    entrypoint()
except Exception:
    print("FATAL ERROR:", flush=True)
    traceback.print_exc()
    sys.exit(1)
