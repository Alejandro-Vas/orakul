"""Персистентная история чатов: JSON на диске, переживает рестарт."""
import json
import os
from collections import deque
from pathlib import Path

from aiogram.types import Message

HISTORY_LIMIT = 1000

ROOT = Path(__file__).resolve().parents[1]
HISTORY_PATH = ROOT / "data" / "chat_history.json"

CHAT_HISTORY: dict[int, deque[str]] = {}


def save_history() -> None:
    """Сохраняет историю чатов на диск атомарно: temp-файл затем replace —
    при падении во время записи предыдущая версия остаётся целой."""
    payload = {str(chat_id): list(lines) for chat_id, lines in CHAT_HISTORY.items()}
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = HISTORY_PATH.with_name(HISTORY_PATH.name + ".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, HISTORY_PATH)


def load_history() -> None:
    """Загружает историю чатов с диска при старте."""
    if not HISTORY_PATH.exists():
        return
    try:
        payload = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return
    for chat_id, lines in payload.items():
        CHAT_HISTORY[int(chat_id)] = deque(lines, maxlen=HISTORY_LIMIT)


def add_to_history(message: Message) -> None:
    """Сохраняет текстовое сообщение в историю чата; подряд идущие дубли одного автора пропускаются."""
    text = message.text
    has_text = text is not None and text != ""
    has_author = message.from_user is not None
    if not (has_text and has_author):
        return
    lines = CHAT_HISTORY.setdefault(message.chat.id, deque(maxlen=HISTORY_LIMIT))
    line = f"{message.from_user.full_name}: {text}"
    if lines and lines[-1] == line:
        return
    lines.append(line)
    save_history()


def history_text(chat_id: int, limit: int) -> str | None:
    """Последние limit сообщений истории чата в формате «Имя: текст» по строкам."""
    lines = CHAT_HISTORY.get(chat_id)
    if not lines:
        return None
    return "\n".join(list(lines)[-limit:])


def history_count(chat_id: int, limit: int) -> int:
    """Сколько сообщений истории чата попало в выжимку (не больше limit)."""
    lines = CHAT_HISTORY.get(chat_id)
    if not lines:
        return 0
    return min(limit, len(lines))