"""Персистентная история чатов: JSON на диске, переживает рестарт."""
import json
import os
import re
from collections import deque
from pathlib import Path

from aiogram.types import Message

HISTORY_LIMIT = 1000
ASK_SCAN_LIMIT = 500
ASK_WINDOW = 3
ASK_MAX_CHARS = 3000
ASK_FALLBACK_MESSAGES = 15

_QUESTION_STOPWORDS = frozenset((
    "этот", "эта", "эти", "этого", "этой", "этих", "такой", "такая", "такие",
    "какой", "какая", "какие", "когда", "почему", "зачем", "чтобы", "если",
    "было", "были", "будет", "быть", "более", "больше", "меньше", "очень",
    "просто", "можно", "надо", "нужно", "хочу", "хотел", "могу", "можешь",
    "твой", "твоя", "наш", "наша", "наше", "ваш", "ваша", "весь", "вся",
    "прошлый", "последний", "последняя",
))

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


def author_history(chat_id: int, full_name: str, limit: int) -> str | None:
    """Сообщения автора в истории чата (текст без имени), последние limit по времени.
    None, если в истории нет сообщений этого автора."""
    lines = CHAT_HISTORY.get(chat_id)
    if not lines:
        return None
    prefix = f"{full_name}:"
    picked = [line[len(prefix):] for line in lines if line.startswith(prefix)]
    if not picked:
        return None
    return "\n".join(picked[-limit:])


def _normalize_words(text: str) -> set[str]:
    """lower + ё→е, только слова."""
    return set(re.findall(r"[а-яa-z]+", text.lower().replace("ё", "е")))


def _question_tokens(question: str) -> set[str]:
    """Смысловые слова вопроса: длина от 4 символов, стоп-слова исключены."""
    words = _normalize_words(question)
    return {word for word in words if len(word) >= 4} - _QUESTION_STOPWORDS


def _tokens_match(token: str, words: set[str]) -> bool:
    """Мягкое совпадение по префиксам: «стейджингом» найдёт «стейджинг», «кодом» — «код»."""
    stem = token[:5]
    return any(
        word.startswith(stem) or (len(word) >= 3 and stem.startswith(word[:5]))
        for word in words
    )


def _message_score(line: str, tokens: set[str]) -> int:
    """Сколько слов вопроса встречаются в строке истории."""
    words = _normalize_words(line)
    return sum(1 for token in tokens if _tokens_match(token, words))


def _cap_recent_lines(lines: list[str], max_chars: int) -> list[str]:
    """Оставляет свежие строки в пределах бюджетов символов."""
    result: list[str] = []
    total = 0
    for line in reversed(lines):
        if result and total + len(line) + 1 > max_chars:
            break
        result.append(line)
        total += len(line) + 1
    return list(reversed(result))


def relevant_history(chat_id: int, question: str) -> str | None:
    """Фрагмент истории чата по вопросу: совпавшие сообщения и их соседи.
    Если совпадений нет или в вопросе нет ключевых слов — последние сообщения.
    None, если в чате истории нет."""
    lines = CHAT_HISTORY.get(chat_id)
    if not lines:
        return None
    scanned = list(lines)[-ASK_SCAN_LIMIT:]
    tokens = _question_tokens(question)
    picked: set[int] = set()
    for index, line in enumerate(scanned):
        if tokens and _message_score(line, tokens) > 0:
            start = max(0, index - ASK_WINDOW)
            end = min(len(scanned), index + ASK_WINDOW + 1)
            picked.update(range(start, end))
    if picked:
        selected = [scanned[i] for i in sorted(picked)]
    else:
        selected = scanned[-ASK_FALLBACK_MESSAGES:]
    return "\n".join(_cap_recent_lines(selected, ASK_MAX_CHARS))