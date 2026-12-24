"""Хендлеры: команды и ответы на сообщения."""
from aiogram import F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from bot.config import Config
from bot.llm import LLMClient, LLMError
from bot.prompts import ANSWER_SYSTEM, SUMMARY_SYSTEM

router = Router()

TELEGRAM_MESSAGE_LIMIT = 4096

HELP_TEXT = (
    "Привет! Я Оракул.\n\n"
    "Что умею:\n"
    "— /sum в ответ на сообщение — суммаризация (в группе или личке);\n"
    "— /sum <текст> — суммаризация текста;\n"
    "— в личке просто напиши вопрос — отвечу по делу.\n\n"
    "В группе отвечаю только на команды."
)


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
    """Показывает «печатает», дёргает модель, отвечает (или сообщением об ошибке)."""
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

    await send_long(message, answer or "Модель вернула пустой ответ.")


@router.message(CommandStart())
async def on_start(message: Message) -> None:
    await message.answer(HELP_TEXT)


@router.message(Command("help"))
async def on_help(message: Message) -> None:
    await message.answer(HELP_TEXT)


def extract_source_text(message: Message) -> str | None:
    """Что суммаризировать: сообщение-ответ или аргументы команды /sum."""
    replied = message.reply_to_message
    if replied is not None and replied.text:
        return replied.text

    text = message.text or ""
    _, _, args = text.partition(" ")
    return args.strip() or None


@router.message(Command("sum"))
async def on_summarize(message: Message, llm: LLMClient, config: Config) -> None:
    source = extract_source_text(message)
    if source is None:
        await message.answer(
            "Не нашёл, что суммаризировать.\n"
            "Ответь на сообщение командой /sum или передай текст: /sum <текст>."
        )
        return
    await ask_llm(message, llm, config, SUMMARY_SYSTEM, source)


@router.message(F.text & ~F.text.startswith("/"))
async def on_plain_text(message: Message, llm: LLMClient, config: Config) -> None:
    """Свободный текст: в личке отвечаем по делу, в группе игнорируем."""
    if message.chat.type != "private":
        return
    await ask_llm(message, llm, config, ANSWER_SYSTEM, message.text or "")