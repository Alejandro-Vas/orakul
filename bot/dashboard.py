"""Веб-дашборд: просмотр логов с поллингом и парольной авторизацией."""
import hmac

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from bot import storage
from bot.config import Config

LOGIN_HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Оракул — вход</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#0d1117; color:#e6edf3; font-family:system-ui,Segoe UI,Roboto,sans-serif; }
  .card { background:#161b22; border:1px solid #30363d; border-radius:12px; padding:32px; width:320px; }
  h1 { font-size:20px; margin:0 0 20px; }
  input { width:100%; box-sizing:border-box; padding:10px 12px; border-radius:8px;
          border:1px solid #30363d; background:#0d1117; color:#e6edf3; font-size:14px; }
  button { margin-top:14px; width:100%; padding:10px; border:0; border-radius:8px;
           background:#238636; color:#fff; font-size:14px; font-weight:600; cursor:pointer; }
  .err { color:#f85149; font-size:13px; margin-top:12px; min-height:16px; }
</style>
</head>
<body>
  <form class="card" method="post" action="/login">
    <h1>Оракул — вход</h1>
    <input type="password" name="password" placeholder="Пароль" autofocus>
    <button type="submit">Войти</button>
    <div class="err" id="err"></div>
  </form>
  <script>
    if (new URLSearchParams(location.search).has("e")) {
      document.getElementById("err").textContent = "Неверный пароль";
    }
  </script>
</body>
</html>
"""

DASHBOARD_HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Оракул — логи</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; background:#0d1117; color:#e6edf3;
         font-family:system-ui,Segoe UI,Roboto,sans-serif; font-size:14px; }
  header { display:flex; align-items:center; gap:16px; flex-wrap:wrap;
           padding:12px 16px; background:#161b22; border-bottom:1px solid #30363d;
           position:sticky; top:0; z-index:10; }
  .logo { font-size:16px; font-weight:600; margin-right:auto; }
  .controls { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
  input[type=text] { padding:7px 10px; border-radius:8px; border:1px solid #30363d;
         background:#0d1117; color:#e6edf3; min-width:220px; }
  label { display:flex; align-items:center; gap:6px; color:#8b949e; cursor:pointer; }
  button { padding:7px 14px; border:0; border-radius:8px; background:#238636;
           color:#fff; font-weight:600; cursor:pointer; }
  a { color:#58a6ff; text-decoration:none; }
  main { padding:0; }
  table { width:100%; border-collapse:collapse; }
  th, td { text-align:left; padding:8px 12px; border-bottom:1px solid #21262d;
           vertical-align:top; }
  th { position:sticky; top:53px; background:#161b22; color:#8b949e; font-weight:600;
       font-size:12px; text-transform:uppercase; letter-spacing:.03em; }
  td.t { color:#8b949e; white-space:nowrap; font-variant-numeric:tabular-nums; }
  td.txt { max-width:640px; word-wrap:break-word; white-space:pre-wrap; }
  .badge { padding:2px 8px; border-radius:999px; font-size:12px; font-weight:600; }
  .badge.in { background:#1f6feb33; color:#58a6ff; }
  .badge.out { background:#23863633; color:#3fb950; }
  tr.out td.txt { color:#c9d1d9; }
  #status { padding:10px 16px; color:#8b949e; font-size:12px; }
  .empty { padding:24px 16px; color:#8b949e; }
</style>
</head>
<body>
  <header>
    <span class="logo">Оракул — логи</span>
    <div class="controls">
      <input type="text" id="filter" placeholder="Фильтр по юзеру (имя / @username / id)">
      <label><input type="checkbox" id="auto" checked> авто</label>
      <button id="refresh">Обновить</button>
      <a href="/logout">Выйти</a>
    </div>
  </header>
  <main>
    <table>
      <thead>
        <tr><th>Время</th><th>Напр</th><th>Юзер</th><th>Чат</th><th>Текст</th></tr>
      </thead>
      <tbody id="rows"></tbody>
    </table>
    <div id="status"></div>
  </main>
  <script>
    const rowsEl = document.getElementById("rows");
    const filterEl = document.getElementById("filter");
    const autoEl = document.getElementById("auto");
    const statusEl = document.getElementById("status");
    let timer = null;

    function esc(value) {
      return String(value == null ? "" : value)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;")
        .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }

    function fmtTime(ts) {
      return new Date(ts * 1000).toLocaleString("ru-RU");
    }

    function userLabel(row) {
      const name = row.full_name || "";
      const handle = row.username ? "@" + row.username : "";
      const who = [name, handle].filter(Boolean).join(" ");
      return who ? esc(who) : esc(row.user_id == null ? "—" : row.user_id);
    }

    async function load() {
      const user = filterEl.value.trim();
      const url = "/api/logs?limit=200&user=" + encodeURIComponent(user);
      try {
        const res = await fetch(url);
        if (res.status === 401) { location.href = "/login"; return; }
        const data = await res.json();
        const rows = data.logs || [];
        if (rows.length === 0) {
          rowsEl.innerHTML = "";
          statusEl.innerHTML = '<div class="empty">Нет записей' +
            (user ? " по фильтру «" + esc(user) + "»" : "") + "</div>";
          return;
        }
        rowsEl.innerHTML = rows.map(function (r) {
          const dir = r.direction === "in" ? "вход" : "ответ";
          return "<tr class=\"" + esc(r.direction) + "\">" +
            "<td class=\"t\">" + esc(fmtTime(r.ts)) + "</td>" +
            "<td><span class=\"badge " + esc(r.direction) + "\">" + esc(dir) + "</span></td>" +
            "<td>" + userLabel(r) + "</td>" +
            "<td class=\"t\">" + esc(r.chat_type || "") + " " + esc(r.chat_id) + "</td>" +
            "<td class=\"txt\">" + esc(r.text || "") + "</td></tr>";
        }).join("");
        statusEl.textContent = "Записей: " + rows.length +
          " · обновлено " + new Date().toLocaleTimeString("ru-RU");
      } catch (err) {
        statusEl.textContent = "Ошибка загрузки: " + err;
      }
    }

    function schedule() {
      if (timer) { clearInterval(timer); timer = null; }
      if (autoEl.checked) { timer = setInterval(load, 3000); }
    }

    filterEl.addEventListener("input", load);
    document.getElementById("refresh").addEventListener("click", load);
    autoEl.addEventListener("change", schedule);
    load();
    schedule();
  </script>
</body>
</html>
"""


def create_app(config: Config) -> FastAPI:
    app = FastAPI(title="Orakul Dashboard", docs_url=None, redoc_url=None)
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.dashboard_secret,
        same_site="lax",
        https_only=False,
    )

    def is_authed(request: Request) -> bool:
        return request.session.get("user") == "admin"

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True}

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if is_authed(request):
            return RedirectResponse("/", status_code=303)
        return HTMLResponse(LOGIN_HTML)

    @app.post("/login")
    async def login_submit(request: Request):
        form = await request.form()
        password = str(form.get("password", ""))
        expected = config.dashboard_password or ""
        password_ok = hmac.compare_digest(password, expected)
        if password_ok:
            request.session["user"] = "admin"
            return RedirectResponse("/", status_code=303)
        return RedirectResponse("/login?e=1", status_code=303)

    @app.get("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        if not is_authed(request):
            return RedirectResponse("/login", status_code=303)
        return HTMLResponse(DASHBOARD_HTML)

    @app.get("/api/logs")
    async def api_logs(request: Request, user: str = "", limit: int = 200):
        if not is_authed(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        bounded_limit = max(1, min(limit, 1000))
        logs = storage.query_logs(
            config.db_path, user_filter=user or None, limit=bounded_limit
        )
        return JSONResponse({"logs": logs})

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


if __name__ == "__main__":
    run()