"""FastAPI-приложение дашборда: страницы, API логов, сессии."""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from dashboard.auth import (
    check_password,
    is_authed,
    login_blocked,
    note_login_failure,
    reset_login_failures,
)
from orakul import storage
from orakul.config import Config

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSION_MAX_AGE_SECONDS = 86400


def render(template_name: str) -> str:
    """Читает HTML-шаблон из каталога templates/."""
    return (TEMPLATE_DIR / template_name).read_text(encoding="utf-8")


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="Orakul Dashboard", docs_url=None, redoc_url=None)
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.dashboard_secret,
        same_site="lax",
        https_only=False,
        max_age=SESSION_MAX_AGE_SECONDS,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True}

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if is_authed(request):
            return RedirectResponse("/", status_code=303)
        return HTMLResponse(render("login.html"))

    @app.post("/login")
    async def login_submit(request: Request):
        client_ip = request.client.host if request.client else "unknown"
        if login_blocked(client_ip):
            return HTMLResponse(render("login.html"), status_code=429)
        form = await request.form()
        password = str(form.get("password", ""))
        password_ok = check_password(password, config.dashboard_password or "")
        if password_ok:
            reset_login_failures(client_ip)
            request.session["user"] = "admin"
            return RedirectResponse("/", status_code=303)
        note_login_failure(client_ip)
        return RedirectResponse("/login?e=1", status_code=303)

    @app.get("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        if not is_authed(request):
            return RedirectResponse("/login", status_code=303)
        return HTMLResponse(render("index.html"))

    @app.get("/metrics", response_class=HTMLResponse)
    async def metrics_page(request: Request):
        if not is_authed(request):
            return RedirectResponse("/login", status_code=303)
        return HTMLResponse(render("metrics.html"))

    @app.get("/api/logs")
    async def api_logs(request: Request, user: str = "", limit: int = 200, offset: int = 0):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        bounded_limit = max(1, min(limit, 1000))
        bounded_offset = max(0, offset)
        logs = storage.query_logs(
            config.db_path,
            user_filter=user or None,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        total = storage.count_logs(config.db_path, user_filter=user or None)
        return JSONResponse({"logs": logs, "total": total})

    @app.delete("/api/logs/{event_id}")
    async def api_delete_log(request: Request, event_id: int):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        deleted = storage.delete_event(config.db_path, event_id)
        if deleted == 0:
            return JSONResponse({"error": "not found"}, status_code=404)
        return JSONResponse({"deleted": deleted})

    @app.get("/api/metrics")
    async def api_metrics(request: Request, minutes: int = 1440):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        bounded_minutes = max(1, min(minutes, 10080))
        return JSONResponse(storage.get_metrics(config.db_path, minutes=bounded_minutes))

    return app


def run() -> None:
    import uvicorn

    config = Config.from_env()
    if not config.dashboard_password:
        raise SystemExit(
            "Для дашборда нужен DASHBOARD_PASSWORD в .env. "
            'Сгенерируй: python -c "import secrets;print(secrets.token_urlsafe(18))"'
        )
    if not config.dashboard_secret:
        raise SystemExit(
            "Для дашборда нужен DASHBOARD_SECRET в .env. "
            'Сгенерируй: python -c "import secrets;print(secrets.token_urlsafe(32))"'
        )
    storage.init_db(config.db_path)
    app = create_app(config)
    uvicorn.run(
        app,
        host=config.dashboard_host,
        port=config.dashboard_port,
        log_level="warning",
    )