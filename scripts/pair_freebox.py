#!/usr/bin/env python3
"""
Freebox DNS Control - Pairing helper script

Run this script to pair the application with your Freebox.
It will display a track_id to validate on the Freebox screen,
then poll for approval and save the app_token.

Usage:
    python scripts/pair_freebox.py [--force] [--no-restart]
"""

import argparse
import asyncio
import os
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from freebox_dns_control.config import load_config
from freebox_dns_control.devices.freebox_api import FreeboxAPI


def _confirm_overwrite() -> bool:
    try:
        answer = input("app_token already configured. Overwrite? (y/n): ").strip().lower()
    except EOFError:
        print("Non-interactive environment. Aborting.")
        return False
    return answer == "y"


def _secure_write(path: Path, data: str) -> None:
    """Write token to disk and restrict permissions to owner-only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        print(f"Warning: could not chmod {path}: {exc}")


def _load_raw_config(path: Path) -> dict:
    if path.exists():
        return yaml.safe_load(path.read_text()) or {}
    return {}


def _save_raw_config(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, default_flow_style=False, sort_keys=False))


async def main(force: bool = False, restart_service: bool = True):
    cfg = load_config()
    fb_cfg = cfg.freebox

    if not fb_cfg.enabled:
        print("Freebox API is disabled in config.yaml")
        return 1

    api = FreeboxAPI(
        host=fb_cfg.host,
        port=fb_cfg.port,
        app_id=fb_cfg.app_id,
        app_token=fb_cfg.app_token,
    )

    config_path = Path("config.yaml")
    raw_cfg = _load_raw_config(config_path)
    raw_freebox = raw_cfg.setdefault("freebox", {})
    token_path_str = raw_freebox.get("token_path")
    token_path = Path(token_path_str) if token_path_str else None

    if api.app_token and not force:
        if not _confirm_overwrite():
            print("Aborted.")
            return 0

    async with api.session() as session:
        print("Requesting authorization from Freebox...")
        result = await api.authorize(session)

        if not result.get("success"):
            print(f"Authorization failed: {result}")
            return 1

        track_id = result["result"]["track_id"]
        app_token = result["result"]["app_token"]

        print("\nPlease validate on your Freebox screen:")
        print(f"   Track ID: {track_id}")

        if token_path:
            _secure_write(token_path, app_token)
            raw_freebox["app_token"] = None
            print(f"\napp_token saved to {token_path} (mode 0o600)")
        else:
            print("\nNo token_path configured in config.yaml. Add one (recommended) or the token")
            print("will be written directly to config.yaml.")
            raw_freebox["app_token"] = app_token
            print("\napp_token saved to config.yaml")
        _save_raw_config(config_path, raw_cfg)

        print("\nWaiting for approval...")
        while True:
            await asyncio.sleep(3)
            status = await api.track_authorization(session, track_id)
            status_result = status.get("result", {})

            if status_result.get("status") == "granted":
                print("\nAuthorization granted!")
                break
            elif status_result.get("status") == "denied":
                print("\nAuthorization denied.")
                return 1
            elif status_result.get("status") == "timeout":
                print("\nAuthorization timeout.")
                return 1
            else:
                print(".", end="", flush=True)

        print("   You can now use Freebox API features.")

        if restart_service:
            import subprocess
            try:
                subprocess.run(["sudo", "systemctl", "restart", "freebox-dns-control"], check=True)
                print("Service restarted.")
            except Exception as exc:
                print(f"Could not restart service: {exc}")

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pair Freebox DNS Control with your Freebox")
    parser.add_argument("--force", "-f", action="store_true", help="Overwrite existing app_token")
    parser.add_argument("--no-restart", action="store_true", help="Do not restart systemd service after pairing")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(force=args.force, restart_service=not args.no_restart)))
