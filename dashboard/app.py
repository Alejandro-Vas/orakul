"""FastAPI-приложение дашборда: страницы, API логов, сессии."""
import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from bot.fact_hunter import hunt_all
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
TELEGRAM_MAX_MESSAGE_LEN = 4096
TG_API_TIMEOUT_SECONDS = 10.0


async def _tg_send_message(config: Config, chat_id: str, text: str) -> tuple[bool, str]:
    """Отправляет сообщение через Bot API; возвращает (успех, ошибка)."""
    url = f"https://api.telegram.org/bot{config.bot_token}/sendMessage"
    async with httpx.AsyncClient(timeout=TG_API_TIMEOUT_SECONDS) as client:
        resp = await client.post(url, json={"chat_id": chat_id, "text": text})
    try:
        data = resp.json()
    except ValueError:
        return False, f"HTTP {resp.status_code}"
    if data.get("ok"):
        return True, ""
    return False, str(data.get("description") or f"HTTP {resp.status_code}")


def render(template_name: str) -> str:
    """Читает HTML-шаблон из каталога templates/."""
    return (TEMPLATE_DIR / template_name).read_text(encoding="utf-8")


def read_ram_usage(meminfo_path: str = "/proc/meminfo") -> dict | None:
    """Загрузка системной RAM по /proc/meminfo; None, если файл недоступен."""
    try:
        with open(meminfo_path, encoding="utf-8") as meminfo:
            fields = {}
            for line in meminfo:
                key, _, rest = line.partition(":")
                parts = rest.split()
                if parts:
                    fields[key.strip()] = int(parts[0])
    except (OSError, ValueError):
        return None
    total = fields.get("MemTotal")
    available = fields.get("MemAvailable")
    if not total or available is None:
        return None
    used = total - available
    return {
        "total_mb": total // 1024,
        "used_mb": used // 1024,
        "used_percent": round(used / total * 100, 1),
    }


async def _ram_sampler(config: Config, interval_seconds: float = 60.0) -> None:
    """Фоновая проба загрузки RAM раз в interval_seconds."""
    while True:
        usage = read_ram_usage()
        if usage:
            storage.record_ram_sample(config.db_path, usage["used_mb"], usage["total_mb"])
        await asyncio.sleep(interval_seconds)


def create_app(config: Config) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sampler_task = asyncio.create_task(_ram_sampler(config))
        try:
            yield
        finally:
            sampler_task.cancel()

    app = FastAPI(
        title="Orakul Dashboard", docs_url=None, redoc_url=None, lifespan=lifespan
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.dashboard_secret,
        same_site="lax",
        https_only=False,
        max_age=SESSION_MAX_AGE_SECONDS,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    hunt_state = {
        "running": False,
        "finished_at": None,
        "processed": 0,
        "new_facts": 0,
        "error": None,
    }
    hunt_task: asyncio.Task | None = None

    async def _run_hunt() -> None:
        hunt_state["running"] = True
        hunt_state["error"] = None
        try:
            results = await hunt_all(config, all_users=True)
            hunt_state["processed"] = len(results)
            hunt_state["new_facts"] = sum(len(facts) for facts in results.values())
        except Exception as exc:
            hunt_state["error"] = str(exc)
        finally:
            hunt_state["running"] = False
            hunt_state["finished_at"] = time.time()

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

    @app.post("/api/send")
    async def api_send(request: Request):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        body = await request.json()
        chat_id = str(body.get("chat_id") or "").strip()
        text = str(body.get("text") or "").strip()
        if not chat_id or not text:
            return JSONResponse({"error": "chat_id и text обязательны"}, status_code=400)
        if len(text) > TELEGRAM_MAX_MESSAGE_LEN:
            return JSONResponse(
                {"error": f"сообщение длиннее {TELEGRAM_MAX_MESSAGE_LEN} символов"},
                status_code=400,
            )
        if not config.bot_token:
            return JSONResponse({"error": "BOT_TOKEN не задан в .env"}, status_code=500)
        ok, error = await _tg_send_message(config, chat_id, text)
        if not ok:
            return JSONResponse({"error": error}, status_code=502)
        return JSONResponse({"ok": True})

    @app.get("/api/metrics")
    async def api_metrics(request: Request, minutes: int = 1440):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        bounded_minutes = max(1, min(minutes, 10080))
        metrics = storage.get_metrics(config.db_path, minutes=bounded_minutes)
        metrics["ram"] = read_ram_usage()
        return JSONResponse(metrics)

    @app.get("/facts", response_class=HTMLResponse)
    async def facts_page(request: Request):
        if not is_authed(request):
            return RedirectResponse("/login", status_code=303)
        return HTMLResponse(render("facts.html"))

    @app.get("/api/facts")
    async def api_facts(request: Request):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse({"users": storage.facts_overview(config.db_path)})

    @app.get("/api/facts/hunt")
    async def api_facts_hunt_status(request: Request):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse(hunt_state)

    @app.post("/api/facts/hunt")
    async def api_facts_hunt_start(request: Request):
        nonlocal hunt_task
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if not config.extract_facts:
            return JSONResponse(
                {"error": "EXTRACT_FACTS выключен — сбор фактов недоступен"},
                status_code=409,
            )
        if hunt_state["running"]:
            return JSONResponse({"started": False, "running": True})
        hunt_task = asyncio.create_task(_run_hunt())
        return JSONResponse({"started": True})

    @app.delete("/api/facts/{user_id}")
    async def api_clear_facts(request: Request, user_id: int):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        deleted = storage.clear_user_facts(config.db_path, user_id)
        return JSONResponse({"deleted": deleted})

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