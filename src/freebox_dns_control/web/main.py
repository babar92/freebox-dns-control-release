from pathlib import Path

import yaml
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse

from freebox_dns_control.web.api import router


def create_app() -> FastAPI:
    app = FastAPI(title="Freebox DNS Control")
    app.include_router(router)

    BASE_DIR = Path(__file__).parent.parent.parent.parent
    static_dir = BASE_DIR / "static"
    templates_dir = BASE_DIR / "templates"

    static_dir.mkdir(exist_ok=True)
    templates_dir.mkdir(exist_ok=True)

    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    templates = Jinja2Templates(directory=str(templates_dir))

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return templates.TemplateResponse("index.html", {"request": request})

    # POST/PUT/DELETE interdits hors 127.0.0.1 / WG sans cle admin (06/12)
    app.add_middleware(AdminWriteGuard)

    return app


# Backwards-compatible module-level app for scripts that import it directly.

# --- Garde-fou anti-modification par les enfants (ajoute 06/12) ---
# POST/PUT/DELETE interdits hors 127.0.0.1 / 10.66.66.x sans X-Admin-Key.
_ADMIN_CFG = Path(__file__).resolve().parents[3] / 'config.yaml'

def _admin_key():
    try:
        return (yaml.safe_load(_ADMIN_CFG.read_text()) or {}).get('admin_api_key')
    except Exception:
        return None

class AdminWriteGuard(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method in ('POST', 'PUT', 'DELETE', 'PATCH'):
            ip = request.client.host if request.client else ''
            trusted = ip in ('127.0.0.1', '::1') or ip.startswith('10.66.66.')
            if not trusted and request.headers.get('X-Admin-Key', '') != (_admin_key() or 'NOKEY'):
                return JSONResponse({'error': 'admin key required (X-Admin-Key)'}, status_code=403)
        return await call_next(request)

# Backwards-compatible module-level app for scripts that import it directly.
app = create_app()

