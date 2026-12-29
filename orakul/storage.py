"""SQLite-хранилище событий бота: запись, выборка логов и агрегаты метрик."""
import math
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from alembic import command
from alembic.config import Config

MAX_TEXT_CHARS = 2000
MAX_FACT_CHARS = 500


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(db_path: str) -> None:
    parent = Path(db_path).parent
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")


def get_meta(db_path: str, key: str) -> str | None:
    """Значение из таблицы meta по ключу; None, если ключа нет."""
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row is not None else None
    finally:
        conn.close()


def set_meta(db_path: str, key: str, value: str) -> None:
    """Сохраняет значение в meta по ключу (upsert)."""
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


def get_last_hunt_ts(db_path: str) -> float | None:
    """Метка времени прошлого сбора фактов; None, если сбора ещё не было."""
    raw = get_meta(db_path, "last_hunt_ts")
    return float(raw) if raw is not None else None


def set_last_hunt_ts(db_path: str, ts: float) -> None:
    """Фиксирует метку времени сбора фактов."""
    set_meta(db_path, "last_hunt_ts", str(ts))


def last_incoming_ts(db_path: str) -> float | None:
    """Метка времени последнего входящего сообщения; None, если входящих не было."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT MAX(ts) AS ts FROM events WHERE direction = 'in'"
        ).fetchone()
        if row is None or row["ts"] is None:
            return None
        return row["ts"]
    finally:
        conn.close()


def users_incoming_since(db_path: str, since_ts: float, limit: int) -> list[int]:
    """Юзеры с входящим сообщением позже since_ts: от свежих к ранним."""
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT user_id FROM events "
            "WHERE direction = 'in' AND user_id IS NOT NULL AND ts > ? "
            "GROUP BY user_id ORDER BY MAX(id) DESC LIMIT ?",
            (since_ts, limit),
        ).fetchall()
        return [row["user_id"] for row in rows]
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
    duration_ms: float | None = None,
    status: str | None = None,
    msg_id: int | None = None,
    total_ms: float | None = None,
) -> None:
    truncated = (text or "")[:MAX_TEXT_CHARS]
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO events "
            "(ts, direction, user_id, username, full_name, chat_id, chat_type, text, "
            "duration_ms, status, msg_id, total_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                total_ms,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def delete_event(db_path: str, event_id: int) -> int:
    """Удаляет событие; для вопроса удаляет и связанный ответ. Возвращает число удалённых строк."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT direction, chat_id, msg_id FROM events WHERE id = ?", (event_id,)
        ).fetchone()
        if row is None:
            return 0
        cursor = conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
        deleted = cursor.rowcount
        is_question = row["direction"] == "in"
        has_link = row["msg_id"] is not None
        if is_question and has_link:
            cursor = conn.execute(
                "DELETE FROM events WHERE direction = 'out' AND chat_id = ? AND msg_id = ?",
                (row["chat_id"], row["msg_id"]),
            )
            deleted += cursor.rowcount
        conn.commit()
        return deleted
    finally:
        conn.close()


def _user_filter_sql(user_filter: str | None) -> tuple[str, list[object]]:
    if not user_filter:
        return "", []
    needle = f"%{user_filter}%"
    return (
        " AND (username LIKE ? OR full_name LIKE ? "
        "OR CAST(user_id AS TEXT) LIKE ?)",
        [needle, needle, needle],
    )


def count_logs(db_path: str, *, user_filter: str | None = None) -> int:
    """Сколько всего вопросов под фильтром — для пагинации."""
    filter_sql, params = _user_filter_sql(user_filter)
    sql = f"SELECT COUNT(*) FROM events WHERE direction = 'in'{filter_sql}"
    conn = connect(db_path)
    try:
        return int(conn.execute(sql, params).fetchone()[0])
    finally:
        conn.close()


def query_logs(
    db_path: str,
    *,
    user_filter: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict]:
    """Лента вопросов: входящие сообщения с привязанным ответом бота (или None)."""
    columns = (
        "id, ts, direction, user_id, username, full_name, "
        "chat_id, chat_type, text, msg_id"
    )
    filter_sql, params = _user_filter_sql(user_filter)
    sql = f"SELECT {columns} FROM events WHERE direction = 'in'{filter_sql}"
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    conn = connect(db_path)
    try:
        rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
        _attach_answers(conn, rows)
        return rows
    finally:
        conn.close()


ANSWER_LAG_SECONDS = 600


def _attach_answers(conn: sqlite3.Connection, rows: list[dict]) -> None:
    """Подвязывает к каждой строке ответ бота: точная пара (chat_id, msg_id),
    для старых записей без msg_id — ближайший ответ того же чата по времени."""
    for row in rows:
        row["answer"] = None
    consumed_ids: set[int] = set()
    pairs = [
        (row["chat_id"], row["msg_id"]) for row in rows if row["msg_id"] is not None
    ]
    if pairs:
        placeholders = ",".join("(?,?)" for _ in pairs)
        flat = [value for pair in pairs for value in pair]
        sql = (
            "SELECT id, chat_id, msg_id, text, duration_ms, status, total_ms "
            "FROM events "
            "WHERE direction = 'out' AND (chat_id, msg_id) IN (VALUES "
            + placeholders
            + ")"
        )
        answers: dict[tuple[int, int], dict] = {}
        for row in conn.execute(sql, flat).fetchall():
            consumed_ids.add(row["id"])
            answers[(row["chat_id"], row["msg_id"])] = {
                "text": row["text"],
                "duration_ms": row["duration_ms"],
                "status": row["status"],
                "total_ms": row["total_ms"],
            }
        by_key = {(row["chat_id"], row["msg_id"]): row for row in rows}
        for key, answer in answers.items():
            row = by_key.get(key)
            if row is not None:
                row["answer"] = answer
    orphans = [row for row in rows if row["msg_id"] is None]
    _attach_orphans(conn, orphans, consumed_ids)


def _attach_orphans(
    conn: sqlite3.Connection, orphans: list[dict], consumed_ids: set[int]
) -> None:
    """Строки без msg_id: каждый свободный ответ привязывается к ближайшему
    написанному раньше вопросу того же чата (не позже ANSWER_LAG_SECONDS)."""
    if not orphans:
        return
    chat_ids = sorted({row["chat_id"] for row in orphans})
    min_ts = min(row["ts"] for row in orphans)
    placeholders = ",".join("?" for _ in chat_ids)
    sql = (
        f"SELECT id, chat_id, ts, text, duration_ms, status, total_ms FROM events "
        f"WHERE direction = 'out' AND chat_id IN ({placeholders}) AND ts >= ?"
    )
    out_rows = [dict(row) for row in conn.execute(sql, [*chat_ids, min_ts]).fetchall()]
    available = [row for row in out_rows if row["id"] not in consumed_ids]
    available.sort(key=lambda row: row["ts"])
    for out in available:
        best = None
        best_lag = None
        for row in orphans:
            if row["chat_id"] != out["chat_id"] or row["answer"] is not None:
                continue
            lag = out["ts"] - row["ts"]
            is_after = lag >= -1
            within_lag = lag <= ANSWER_LAG_SECONDS
            if not (is_after and within_lag):
                continue
            if best_lag is None or lag < best_lag:
                best = row
                best_lag = lag
        if best is not None:
            best["answer"] = {
                "text": out["text"],
                "duration_ms": out["duration_ms"],
                "status": out["status"],
                "total_ms": out["total_ms"],
            }


def get_metrics(db_path: str, *, minutes: int = 1440) -> dict:
    """Агрегаты для дашборда: итог за окно, активность по бакетам, латентность, топ юзеров."""
    window_seconds = minutes * 60
    since = time.time() - window_seconds
    bucket_seconds = _pick_bucket_seconds(window_seconds)
    conn = connect(db_path)
    try:
        totals = _totals(conn, since)
        timeline = _timeline(conn, since, bucket_seconds)
        latency = _latency_stats(conn, since, "duration_ms")
        e2e = _latency_stats(conn, since, "total_ms")
        latency_timeline = _latency_timeline(conn, since, bucket_seconds)
        ram_timeline = _ram_timeline(conn, since, bucket_seconds)
        top_users = _top_users(conn, since)
    finally:
        conn.close()
    return {
        "window_minutes": minutes,
        "bucket_seconds": bucket_seconds,
        "totals": totals,
        "timeline": timeline,
        "latency": latency,
        "e2e": e2e,
        "latency_timeline": latency_timeline,
        "ram_timeline": ram_timeline,
        "top_users": top_users,
    }


BUCKET_STEPS = (30, 60, 120, 300, 900, 1800, 21600, 43200, 86400)


def _pick_bucket_seconds(window_seconds: float) -> int:
    """Бакет под окно: не меньше 24 столбцов, самый крупный шаг из лестницы."""
    max_step = window_seconds / 24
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


def _latency_stats(conn: sqlite3.Connection, since: float, column: str) -> dict:
    rows = conn.execute(
        f"SELECT {column} AS value FROM events "
        f"WHERE ts >= ? AND status = 'ok' AND {column} IS NOT NULL "
        "ORDER BY value",
        (since,),
    ).fetchall()
    values = [row["value"] for row in rows]
    if not values:
        return {"count": 0, "avg_ms": None, "p95_ms": None, "max_ms": None}
    p95_index = max(0, math.ceil(0.95 * len(values)) - 1)
    return {
        "count": len(values),
        "avg_ms": round(sum(values) / len(values), 1),
        "p95_ms": round(values[p95_index], 1),
        "max_ms": round(values[-1], 1),
    }


def _latency_timeline(
    conn: sqlite3.Connection, since: float, bucket_seconds: int
) -> list[dict]:
    """Среднее время по бакетам: чистый inference (duration_ms) и
    от запроса до ответа (total_ms); только успешные ответы.
    Сетка бакетов общая с _timeline — графики синхронны по времени."""
    rows = conn.execute(
        "SELECT CAST(ts / ? AS INTEGER) * ? AS bucket, COUNT(*) AS count, "
        "AVG(duration_ms) AS model_avg_ms, AVG(total_ms) AS e2e_avg_ms "
        "FROM events "
        "WHERE ts >= ? AND status = 'ok' AND duration_ms IS NOT NULL "
        "GROUP BY bucket ORDER BY bucket",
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
                "count": row["count"] if row else 0,
                "model_avg_ms": round(row["model_avg_ms"], 1) if row else None,
                "e2e_avg_ms": round(row["e2e_avg_ms"], 1)
                if row is not None and row["e2e_avg_ms"] is not None
                else None,
            }
        )
        bucket += bucket_seconds
    return timeline


RAM_RETENTION_SECONDS = 8 * 86400


def record_ram_sample(db_path: str, used_mb: int, total_mb: int) -> None:
    """Проба загрузки RAM в system_metrics; старые пробы (>8 суток) удаляются."""
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO system_metrics (ts, used_mb, total_mb) VALUES (?, ?, ?)",
            (time.time(), used_mb, total_mb),
        )
        conn.execute(
            "DELETE FROM system_metrics WHERE ts < ?",
            (time.time() - RAM_RETENTION_SECONDS,),
        )
        conn.commit()
    finally:
        conn.close()


def _ram_timeline(
    conn: sqlite3.Connection, since: float, bucket_seconds: int
) -> list[dict]:
    """Средняя загрузка RAM по бакетам; сетка общая с _timeline."""
    rows = conn.execute(
        "SELECT CAST(ts / ? AS INTEGER) * ? AS bucket, AVG(used_mb) AS used_mb, "
        "AVG(total_mb) AS total_mb "
        "FROM system_metrics WHERE ts >= ? GROUP BY bucket ORDER BY bucket",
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
                "used_mb": round(row["used_mb"]) if row else None,
                "total_mb": round(row["total_mb"]) if row else None,
            }
        )
        bucket += bucket_seconds
    return timeline


def _top_users(conn: sqlite3.Connection, since: float) -> list[dict]:
    rows = conn.execute(
        "SELECT user_id, username, full_name, COUNT(*) AS messages "
        "FROM events "
        "WHERE ts >= ? AND direction = 'in' AND user_id IS NOT NULL "
        "GROUP BY user_id ORDER BY messages DESC LIMIT 5",
        (since,),
    ).fetchall()
    return [dict(row) for row in rows]


def add_user_fact(db_path: str, *, user_id: int, fact: str) -> int:
    """Сохраняет факт о юзере (обрезает до MAX_FACT_CHARS), возвращает id записи."""
    conn = connect(db_path)
    try:
        cursor = conn.execute(
            "INSERT INTO user_facts (user_id, fact, created_at) VALUES (?, ?, ?)",
            (user_id, fact[:MAX_FACT_CHARS], time.time()),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def get_user_facts(db_path: str, user_id: int) -> list[str]:
    """Все факты юзера в порядке добавления."""
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT fact FROM user_facts WHERE user_id = ? ORDER BY id",
            (user_id,),
        ).fetchall()
        return [row["fact"] for row in rows]
    finally:
        conn.close()


def clear_user_facts(db_path: str, user_id: int) -> int:
    """Удаляет все факты юзера, возвращает число удалённых записей."""
    conn = connect(db_path)
    try:
        cursor = conn.execute("DELETE FROM user_facts WHERE user_id = ?", (user_id,))
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def facts_overview(db_path: str) -> list[dict]:
    """Факты по юзерам: персонаж, его факты и последнее имя из событий.
    Сортировка: сначала персонажи с большим числом фактов."""
    conn = connect(db_path)
    try:
        fact_rows = conn.execute(
            "SELECT user_id, fact FROM user_facts ORDER BY user_id, id"
        ).fetchall()
        name_rows = conn.execute(
            "SELECT user_id, full_name, username FROM events "
            "WHERE user_id IS NOT NULL AND id IN "
            "(SELECT MAX(id) FROM events WHERE user_id IS NOT NULL GROUP BY user_id)"
        ).fetchall()
    finally:
        conn.close()
    names = {row["user_id"]: row for row in name_rows}
    grouped: dict[int, list[str]] = {}
    for row in fact_rows:
        grouped.setdefault(row["user_id"], []).append(row["fact"])
    overview = []
    for user_id, facts in grouped.items():
        name_row = names.get(user_id)
        overview.append(
            {
                "user_id": user_id,
                "full_name": name_row["full_name"] if name_row else None,
                "username": name_row["username"] if name_row else None,
                "fact_count": len(facts),
                "facts": facts,
            }
        )
    overview.sort(key=lambda item: (-item["fact_count"], item["user_id"]))
    return overview


def add_game_point(db_path: str, *, game: str, key: str, points: int = 1) -> int:
    """Начисляет очки в игровой зачётной книжке (game, key); возвращает новый итог."""
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO game_scores (game, key, points) VALUES (?, ?, ?) "
            "ON CONFLICT(game, key) DO UPDATE SET points = points + excluded.points",
            (game, key, points),
        )
        conn.commit()
        row = conn.execute(
            "SELECT points FROM game_scores WHERE game = ? AND key = ?",
            (game, key),
        ).fetchone()
        return int(row["points"])
    finally:
        conn.close()


def add_feedback(
    db_path: str,
    *,
    user_id: int,
    chat_id: int,
    msg_id: int,
    rating: str,
    answer_text: str = "",
) -> int | None:
    """Сохраняет оценку ответа (up/down) вместе с текстом; None, если юзер
    уже голосовал за этот ответ."""
    conn = connect(db_path)
    try:
        existing = conn.execute(
            "SELECT 1 FROM feedback WHERE user_id = ? AND msg_id = ?",
            (user_id, msg_id),
        ).fetchone()
        if existing is not None:
            return None
        cursor = conn.execute(
            "INSERT INTO feedback (ts, user_id, chat_id, msg_id, rating, answer_text) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                time.time(),
                user_id,
                chat_id,
                msg_id,
                rating,
                answer_text[:MAX_TEXT_CHARS],
            ),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()