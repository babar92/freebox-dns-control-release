#!/usr/bin/env python3
import sys
sys.path.insert(0, '/home/dns-proxy/freebox-dns-control/src')

from freebox_dns_control.web.main import BASE_DIR, templates_dir, static_dir

print(f"BASE_DIR: {BASE_DIR}")
print(f"templates_dir: {templates_dir}")
print(f"static_dir: {static_dir}")
print(f"templates exists: {templates_dir.exists()}")
print(f"static exists: {static_dir.exists()}")

# Lister le contenu
if templates_dir.exists():
    print(f"templates content: {list(templates_dir.iterdir())}")
