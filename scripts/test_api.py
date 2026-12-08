import asyncio
from freebox_dns_control.config import load_config
from freebox_dns_control.devices.freebox_api import FreeboxAPI

cfg = load_config("config.yaml")
fb = FreeboxAPI(host=cfg.freebox.host, port=cfg.freebox.port, app_id=cfg.freebox.app_id, app_token=cfg.freebox.app_token)

async def main():
    async with fb.session() as session:
        await fb.login(session)
        token = fb._session_token
        for endpoint in ["/wifi/stations/", "/wifi/ap/", "/lan/browser/pub/"]:
            try:
                async with session.get(f"https://mafreebox.freebox.fr/api/v6{endpoint}", headers={"X-Fbx-App-Auth": token}, ssl=False) as resp:
                    data = await resp.json()
                    print(endpoint, "=>", data)
            except Exception as e:
                print(endpoint, "ERR", e)

asyncio.run(main())
