"""Хендлеры: команды и ответы на сообщения."""
import json
import re
from collections import deque
from pathlib import Path

from aiogram import F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from bot import storage
from bot.config import Config
from bot.llm import LLMClient, LLMError
from bot.prompts import ANSWER_SYSTEM, SUMMARY_SYSTEM

router = Router()

TELEGRAM_MESSAGE_LIMIT = 4096
SUM_DEFAULT = 100
SUM_MAX = 1000
HISTORY_LIMIT = SUM_MAX

ROOT = Path(__file__).resolve().parents[1]
HISTORY_PATH = ROOT / "data" / "chat_history.json"

CHAT_HISTORY: dict[int, deque[str]] = {}


def save_history() -> None:
    """Сохраняет историю чатов на диск."""
    payload = {str(chat_id): list(lines) for chat_id, lines in CHAT_HISTORY.items()}
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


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
    """Сохраняет текстовое сообщение в историю чата (в пределах HISTORY_LIMIT)."""
    text = message.text
    has_text = text is not None and text != ""
    has_author = message.from_user is not None
    if not (has_text and has_author):
        return
    lines = CHAT_HISTORY.setdefault(message.chat.id, deque(maxlen=HISTORY_LIMIT))
    lines.append(f"{message.from_user.full_name}: {text}")
    save_history()


def history_text(chat_id: int, limit: int) -> str | None:
    """Последние limit сообщений истории чата в формате «Имя: текст» по строкам."""
    lines = CHAT_HISTORY.get(chat_id)
    if not lines:
        return None
    return "\n".join(list(lines)[-limit:])


def is_reply_to_bot(message: Message, me_id: int) -> bool:
    """Ответ именно на сообщение бота."""
    replied = message.reply_to_message
    has_reply = replied is not None
    has_author = has_reply and replied.from_user is not None
    if not has_author:
        return False
    return replied.from_user.id == me_id


def is_bot_mentioned(message: Message, me_username: str) -> bool:
    """Есть ли в тексте упоминание @username бота."""
    text = message.text
    if text is None:
        return False
    return f"@{me_username}" in text.lower()


def log_message_event(message: Message, config: Config, direction: str, text: str) -> None:
    """Пишет событие сообщения в лог бота (SQLite): direction — in или out."""
    author = message.from_user
    author_id = author.id if author else None
    author_username = author.username if author else None
    author_full_name = author.full_name if author else None
    storage.log_event(
        config.db_path,
        direction=direction,
        chat_id=message.chat.id,
        text=text,
        user_id=author_id,
        username=author_username,
        full_name=author_full_name,
        chat_type=message.chat.type,
    )


HELP_TEXT = (
    "Привет! Я Оракул.\n\n"
    "Что умею:\n"
    "— /sum в ответ на сообщение — суммаризация (в группе или личке);\n"
    "— /sum — суммаризировать последние 100 сообщений, которые я видел (/sum 500 — последние 500, максимум 1000);\n"
    "— /sum <текст> — суммаризация текста;\n"
    "— в личке просто напиши вопрос — отвечу по делу.\n\n"
    "В группе коплю историю; отвечаю, если меня упомянули или ответили на моё сообщение."
)


BULLET_RE = re.compile(r"^[*\-•–]\s+")
NUMBERED_RE = re.compile(r"^\d+[.)]\s+")
SECTION_LABEL_RE = re.compile(
    r"^(вывод|итог|тезисы|заключение|резюме|подытог)\s*:?\s*",
    re.IGNORECASE,
)


def clean_answer(text: str) -> str:
    """Убирает из ответа модели markdown-разметку и служебную структуру разделов."""
    if not text:
        return text
    text = text.replace("**", "").replace("__", "")
    lines = []
    for raw in text.split("\n"):
        line = raw.strip()
        line = BULLET_RE.sub("", line)
        line = NUMBERED_RE.sub("", line)
        line = SECTION_LABEL_RE.sub("", line)
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_for_telegram(text: str) -> list[str]:
    """Режет длинный текст на куски под лимит Telegram (4096 символов)."""
    chunks: list[str] = []
    while len(text) > TELEGRAM_MESSAGE_LIMIT:
        cut = text.rfind("\n", 0, TELEGRAM_MESSAGE_LIMIT)
        if cut <= 0:
            cut = TELEGRAM_MESSAGE_LIMIT
        chunks.append(text[:cut])
        text = text[cut:].lstrip()
    if text:
        chunks.append(text)
    return chunks or [""]


async def send_long(message: Message, text: str) -> None:
    for chunk in split_for_telegram(text):
        await message.answer(chunk)


async def ask_llm(
    message: Message, llm: LLMClient, config: Config, system_prompt: str, user_text: str
) -> None:
    """Показывает «печатает», дёргает модель, логирует ответ, отвечает (или сообщением об ошибке)."""
    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)

    max_chars = config.max_input_chars
    if len(user_text) > max_chars:
        user_text = user_text[:max_chars] + "\n…(входной текст обрезан)"

    try:
        answer = await llm.chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ]
        )
    except LLMError as exc:
        await message.answer(f"Модель не ответила: {exc}")
        return

    cleaned = clean_answer(answer)
    log_message_event(message, config, "out", cleaned or "")
    await send_long(message, cleaned or "Модель вернула пустой ответ.")


@router.message(CommandStart())
async def on_start(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    await message.answer(HELP_TEXT)


@router.message(Command("help"))
async def on_help(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    await message.answer(HELP_TEXT)


def parse_sum_command(message: Message) -> tuple[str | None, int | None]:
    """Разбирает /sum: возвращает (текст для суммаризации, число сообщений из аргумента)."""
    replied = message.reply_to_message
    if replied is not None and replied.text:
        return replied.text, None

    text = message.text or ""
    _, _, args = text.partition(" ")
    args = args.strip()
    is_count = args.isdigit()
    if is_count:
        count = max(1, min(int(args), SUM_MAX))
        return None, count
    return (args or None), None


@router.message(Command("sum"))
async def on_summarize(message: Message, llm: LLMClient, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    source, count = parse_sum_command(message)
    if source is None:
        limit = count if count is not None else SUM_DEFAULT
        source = history_text(message.chat.id, limit)
    if source is None:
        await message.answer(
            "Не нашёл, что суммаризировать.\n"
            "Ответь на сообщение командой /sum, передай текст: /sum <текст>,\n"
            "или /sum — возьму последние 100 сообщений истории (/sum 500 — последние 500, максимум 1000)."
        )
        return
    await ask_llm(message, llm, config, SUMMARY_SYSTEM, source)


@router.message(F.text & ~F.text.startswith("/"))
async def on_plain_text(
    message: Message, llm: LLMClient, config: Config, me_id: int, me_username: str
) -> None:
    """Свободный текст: пишем в БД и историю; отвечаем в личке, в группе — по упоминанию или на ответ."""
    add_to_history(message)
    log_message_event(message, config, "in", message.text or "")
    is_private = message.chat.type == "private"
    is_reply = is_reply_to_bot(message, me_id)
    is_mention = is_bot_mentioned(message, me_username)
    should_reply = is_private or is_reply or is_mention
    if not should_reply:
        return
    await ask_llm(message, llm, config, ANSWER_SYSTEM, message.text or "")