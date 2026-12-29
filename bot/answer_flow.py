"""Оркестрация ответа: кеш, обрезка входа, потоковый инференс и логирование событий.

Слой сервисов: правила (TTL кеша, лимит входа, статусы лога) живут здесь;
представление (стрим-черновик, клавиатуры, индикатор) — в bot/telegram_ui.py."""
import asyncio
import logging
import time

from typing import NamedTuple

from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from bot.cache import ResponseCache
from bot.formatting import clean_answer, split_for_telegram
from bot.telegram_ui import (
    STREAM_EDIT_INTERVAL,
    STREAM_PLACEHOLDER,
    answer_chunk,
    delete_thinking_notice,
    edit_final,
    edit_stream_preview,
    feedback_keyboard,
    keep_typing,
    retry_keyboard,
    send_long,
)
from orakul import storage
from orakul.config import Config
from orakul.llm import LLMClient, LLMError

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 30.0

RESPONSE_CACHE = ResponseCache(CACHE_TTL_SECONDS)


class RetryRequest(NamedTuple):
    user_text: str
    system_prompt: str
    temperature: float
    prefix: str


RETRY_TTL_SECONDS = 600.0
RETRY_STORE: dict[int, tuple[float, RetryRequest]] = {}


def save_retry_request(chat_id: int, request: RetryRequest) -> None:
    """Запоминает упавший запрос чата: кнопка «Повторить» переотвечает на него."""
    RETRY_STORE[chat_id] = (time.time(), request)


def pop_retry_request(chat_id: int) -> RetryRequest | None:
    """Достаёт и стирает упавший запрос; None, если его нет или истёк TTL."""
    item = RETRY_STORE.pop(chat_id, None)
    if item is None:
        return None
    saved_at, request = item
    if time.time() - saved_at >= RETRY_TTL_SECONDS:
        return None
    return request


def log_message_event(
    message: Message,
    config: Config,
    direction: str,
    text: str,
    duration_ms: float | None = None,
    status: str | None = None,
    total_ms: float | None = None,
) -> None:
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
        duration_ms=duration_ms,
        status=status,
        msg_id=message.message_id,
        total_ms=total_ms,
    )


def elapsed_ms(since: float | None) -> float | None:
    if since is None:
        return None
    return (time.time() - since) * 1000


def trim_input(user_text: str, max_chars: int) -> str:
    """Вход модели не длиннее лимита config.max_input_chars: хвост меняется отметкой об обрезке."""
    if len(user_text) <= max_chars:
        return user_text
    return user_text[:max_chars] + "\n…(входной текст обрезан)"


async def ask_llm(
    message: Message,
    llm: LLMClient,
    config: Config,
    system_prompt: str,
    user_text: str,
    queued_at: float | None = None,
    temperature: float = 0.3,
    prefix: str = "",
    feedback: bool = False,
    thinking_notice: Message | None = None,
) -> str | None:
    """Дёргает модель и отвечает потоково: первый токен убирает заглушку
    «размышляет», затем создаётся черновик и правится по мере прихода кусков
    (не чаще раза в STREAM_EDIT_INTERVAL — лимиты правок Telegram).

    Индикатор «печатает» продляется фоновой задачей и гаснет на первом токене:
    дальше ход генерации виден в черновике, параллельный индикатор только мешает.
    Исключение — лимиты Telegram на создание черновика (429): индикатор продолжает
    гореть до готового ответа, который уходит одним сообщением без стриминга.

    duration_ms — чистое время inference; total_ms — от поступления запроса
    (постановки в очередь) до готовности ответа. Возвращает отправленный текст
    или None, если модель ответила ошибкой и ничего не успела."""
    author = message.from_user
    cache_text = user_text
    if author is not None:
        cached = RESPONSE_CACHE.get(author.id, system_prompt, cache_text)
        if cached is not None:
            log_message_event(
                message,
                config,
                "out",
                prefix + cached,
                duration_ms=0.0,
                status="ok",
                total_ms=elapsed_ms(queued_at),
            )
            await send_long(message, prefix + cached)
            return prefix + cached

    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    typing_task = asyncio.create_task(keep_typing(message))
    try:
        user_text = trim_input(user_text, config.max_input_chars)

        started = time.monotonic()
        parts: list[str] = []
        stream_target: Message | None = None
        draft_failed = False
        last_edit_at = 0.0
        stream_error: LLMError | None = None
        try:
            async for delta in llm.chat_stream(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_text},
                ],
                temperature=temperature,
            ):
                parts.append(delta)
                if stream_target is None and not draft_failed:
                    await delete_thinking_notice(thinking_notice)
                    try:
                        stream_target = await message.answer(STREAM_PLACEHOLDER)
                    except TelegramAPIError:
                        draft_failed = True
                        logger.warning(
                            "Черновик не создан (лимиты Telegram) — ответ уйдёт целиком после генерации"
                        )
                    else:
                        typing_task.cancel()
                now = time.monotonic()
                if stream_target is not None and now - last_edit_at >= STREAM_EDIT_INTERVAL:
                    last_edit_at = now
                    await edit_stream_preview(stream_target, "".join(parts))
        except LLMError as exc:
            stream_error = exc

        if stream_error is not None and not parts:
            duration_ms = (time.monotonic() - started) * 1000
            log_message_event(
                message,
                config,
                "out",
                f"Ошибка модели: {stream_error}",
                duration_ms=duration_ms,
                status="error",
                total_ms=elapsed_ms(queued_at),
            )
            save_retry_request(
                message.chat.id,
                RetryRequest(user_text, system_prompt, temperature, prefix),
            )
            await answer_chunk(
                message,
                f"⚡ Модель не ответила: {stream_error}",
                reply_markup=retry_keyboard(),
            )
            return None

        duration_ms = (time.monotonic() - started) * 1000
        cleaned = clean_answer("".join(parts))
        sent = prefix + cleaned if cleaned else "Модель вернула пустой ответ."
        if author is not None and parts and cleaned:
            RESPONSE_CACHE.set(author.id, system_prompt, cache_text, cleaned)
        log_message_event(
            message,
            config,
            "out",
            sent,
            duration_ms=duration_ms,
            status="ok",
            total_ms=elapsed_ms(queued_at),
        )
        if stream_target is not None:
            markup = feedback_keyboard(stream_target.message_id) if feedback else None
            chunks = split_for_telegram(sent)
            await edit_final(message, stream_target, chunks[0], markup)
            for chunk in chunks[1:]:
                await answer_chunk(message, chunk)
        else:
            await send_long(message, sent)
        return sent
    finally:
        typing_task.cancel()