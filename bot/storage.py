"""SQLite-хранилище событий бота: запись и выборка логов."""
import sqlite3
import time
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
    text TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""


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
        conn.commit()
    finally:
        conn.close()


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
) -> None:
    truncated = (text or "")[:MAX_TEXT_CHARS]
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO events "
            "(ts, direction, user_id, username, full_name, chat_id, chat_type, text) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                time.time(),
                direction,
                user_id,
                username,
                full_name,
                chat_id,
                chat_type,
                truncated,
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
    columns = (
        "id, ts, direction, user_id, username, full_name, "
        "chat_id, chat_type, text"
    )
    sql = f"SELECT {columns} FROM events"
    params: list[object] = []
    has_filter = bool(user_filter)
    if has_filter:
        needle = f"%{user_filter}%"
        sql += (
            " WHERE username LIKE ? OR full_name LIKE ? "
            "OR CAST(user_id AS TEXT) LIKE ?"
        )
        params.extend([needle, needle, needle])
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    conn = connect(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()