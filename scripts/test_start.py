#!/usr/bin/env python3
import sys
sys.path.insert(0, '/home/dns-proxy/freebox-dns-control/src')

try:
    from freebox_dns_control.main import entrypoint
    print("Import OK - starting...", flush=True)
    entrypoint()
except SystemExit as e:
    print(f"SystemExit: {e}", flush=True)
except Exception as e:
    print(f"ERROR: {type(e).__name__}: {e}", flush=True)
    import traceback
    traceback.print_exc()
