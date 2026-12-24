"""SQLite-хранилище событий бота: запись, выборка логов и агрегаты метрик."""
import math
import sqlite3
import time
from datetime import datetime
from pathlib import Path

MAX_TEXT_CHARS = 2000

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    direction TEXT NOT NULL,
    user_id INTEGER,
    username TEXT,
    full_name TEXT,
    chat_id INTEGER NOT NULL,
    chat_type TEXT,
    text TEXT,
    duration_ms REAL,
    status TEXT,
    msg_id INTEGER
);
"""

SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_msg ON events(msg_id);
"""

NEW_COLUMNS = (
    ("duration_ms", "ALTER TABLE events ADD COLUMN duration_ms REAL"),
    ("status", "ALTER TABLE events ADD COLUMN status TEXT"),
    ("msg_id", "ALTER TABLE events ADD COLUMN msg_id INTEGER"),
)


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(db_path: str) -> None:
    parent = Path(db_path).parent
    parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        _add_missing_columns(conn)
        conn.executescript(SCHEMA_INDEXES)
        conn.commit()
    finally:
        conn.close()


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Добавляет колонки, появившиеся в схеме после создания старой БД."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(events)")}
    for name, ddl in NEW_COLUMNS:
        if name not in existing:
            conn.execute(ddl)


def log_event(
    db_path: str,
    *,
    direction: str,
    chat_id: int,
    text: str,
    user_id: int | None = None,
    username: str | None = None,
    full_name: str | None = None,
    chat_type: str | None = None,
    duration_ms: float | None = None,
    status: str | None = None,
    msg_id: int | None = None,
) -> None:
    truncated = (text or "")[:MAX_TEXT_CHARS]
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO events "
            "(ts, direction, user_id, username, full_name, chat_id, chat_type, text, "
            "duration_ms, status, msg_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                time.time(),
                direction,
                user_id,
                username,
                full_name,
                chat_id,
                chat_type,
                truncated,
                duration_ms,
                status,
                msg_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def query_logs(
    db_path: str,
    *,
    user_filter: str | None = None,
    limit: int = 200,
) -> list[dict]:
    """Лента вопросов: входящие сообщения с привязанным ответом бота (или None)."""
    columns = (
        "id, ts, direction, user_id, username, full_name, "
        "chat_id, chat_type, text, msg_id"
    )
    sql = f"SELECT {columns} FROM events WHERE direction = 'in'"
    params: list[object] = []
    has_filter = bool(user_filter)
    if has_filter:
        needle = f"%{user_filter}%"
        sql += (
            " AND (username LIKE ? OR full_name LIKE ? "
            "OR CAST(user_id AS TEXT) LIKE ?)"
        )
        params.extend([needle, needle, needle])
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    conn = connect(db_path)
    try:
        rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
        _attach_answers(conn, rows)
        return rows
    finally:
        conn.close()


def _attach_answers(conn: sqlite3.Connection, rows: list[dict]) -> None:
    """Подвязывает к каждой строке ответ бота по паре (chat_id, msg_id)."""
    for row in rows:
        row["answer"] = None
    pairs = [
        (row["chat_id"], row["msg_id"]) for row in rows if row["msg_id"] is not None
    ]
    if not pairs:
        return
    placeholders = ",".join("(?,?)" for _ in pairs)
    flat = [value for pair in pairs for value in pair]
    sql = (
        "SELECT chat_id, msg_id, text, duration_ms, status FROM events "
        "WHERE direction = 'out' AND (chat_id, msg_id) IN (VALUES "
        + placeholders
        + ")"
    )
    answers: dict[tuple[int, int], dict] = {}
    for row in conn.execute(sql, flat).fetchall():
        answers[(row["chat_id"], row["msg_id"])] = {
            "text": row["text"],
            "duration_ms": row["duration_ms"],
            "status": row["status"],
        }
    by_key = {(row["chat_id"], row["msg_id"]): row for row in rows}
    for key, answer in answers.items():
        row = by_key.get(key)
        if row is not None:
            row["answer"] = answer


def get_metrics(db_path: str, *, minutes: int = 1440) -> dict:
    """Агрегаты для дашборда: итог за окно, активность по бакетам, латентность, топ юзеров."""
    window_seconds = minutes * 60
    since = time.time() - window_seconds
    bucket_seconds = _pick_bucket_seconds(window_seconds)
    conn = connect(db_path)
    try:
        totals = _totals(conn, since)
        timeline = _timeline(conn, since, bucket_seconds)
        latency = _latency(conn, since)
        top_users = _top_users(conn, since)
    finally:
        conn.close()
    return {
        "window_minutes": minutes,
        "bucket_seconds": bucket_seconds,
        "totals": totals,
        "timeline": timeline,
        "latency": latency,
        "top_users": top_users,
    }


BUCKET_STEPS = (60, 300, 900, 3600, 43200, 86400)


def _pick_bucket_seconds(window_seconds: float) -> int:
    """Бакет под окно: не меньше 12 столбцов, самый крупный шаг из лестницы."""
    max_step = window_seconds / 12
    picked = BUCKET_STEPS[0]
    for step in BUCKET_STEPS:
        if step <= max_step:
            picked = step
    return picked


def _totals(conn: sqlite3.Connection, since: float) -> dict:
    row = conn.execute(
        "SELECT "
        "COALESCE(SUM(direction = 'in'), 0) AS in_count, "
        "COALESCE(SUM(direction = 'out'), 0) AS out_count, "
        "COALESCE(SUM(status = 'error'), 0) AS error_count, "
        "COUNT(DISTINCT user_id) AS users, "
        "COUNT(DISTINCT chat_id) AS chats "
        "FROM events WHERE ts >= ?",
        (since,),
    ).fetchone()
    return dict(row)


def _timeline(conn: sqlite3.Connection, since: float, bucket_seconds: int) -> list[dict]:
    rows = conn.execute(
        "SELECT CAST(ts / ? AS INTEGER) * ? AS bucket, "
        "COALESCE(SUM(direction = 'in'), 0) AS in_count, "
        "COALESCE(SUM(direction = 'out'), 0) AS out_count, "
        "COALESCE(SUM(status = 'error'), 0) AS error_count "
        "FROM events WHERE ts >= ? GROUP BY bucket ORDER BY bucket",
        (bucket_seconds, bucket_seconds, since),
    ).fetchall()
    by_bucket = {row["bucket"]: row for row in rows}

    date_format = "%d.%m %H:%M" if bucket_seconds >= 3600 else "%H:%M"
    start_bucket = int(since / bucket_seconds) * bucket_seconds
    end_bucket = int(time.time() / bucket_seconds) * bucket_seconds
    timeline = []
    bucket = start_bucket
    while bucket <= end_bucket:
        row = by_bucket.get(bucket)
        timeline.append(
            {
                "bucket": bucket,
                "label": datetime.fromtimestamp(bucket).strftime(date_format),
                "in": row["in_count"] if row else 0,
                "out": row["out_count"] if row else 0,
                "errors": row["error_count"] if row else 0,
            }
        )
        bucket += bucket_seconds
    return timeline


def _latency(conn: sqlite3.Connection, since: float) -> dict:
    rows = conn.execute(
        "SELECT duration_ms FROM events "
        "WHERE ts >= ? AND status = 'ok' AND duration_ms IS NOT NULL "
        "ORDER BY duration_ms",
        (since,),
    ).fetchall()
    values = [row["duration_ms"] for row in rows]
    if not values:
        return {"count": 0, "avg_ms": None, "p95_ms": None, "max_ms": None}
    p95_index = max(0, math.ceil(0.95 * len(values)) - 1)
    return {
        "count": len(values),
        "avg_ms": round(sum(values) / len(values), 1),
        "p95_ms": round(values[p95_index], 1),
        "max_ms": round(values[-1], 1),
    }


def _top_users(conn: sqlite3.Connection, since: float) -> list[dict]:
    rows = conn.execute(
        "SELECT user_id, username, full_name, COUNT(*) AS messages "
        "FROM events "
        "WHERE ts >= ? AND direction = 'in' AND user_id IS NOT NULL "
        "GROUP BY user_id ORDER BY messages DESC LIMIT 5",
        (since,),
    ).fetchall()
    return [dict(row) for row in rows]