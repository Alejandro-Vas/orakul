"""Middleware: очередь сообщений по чату и токен-бакет на юзера — ничего не отбрасывается, sustained-скорость ограничена."""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, TelegramObject

from bot.answer_flow import RESPONSE_CACHE
from bot.gating import is_bot_mentioned, is_reply_to_bot
from bot.handlers import parse_sum_command
from bot.telegram_ui import delete_thinking_notice, send_thinking_notice
from bot.wisdom import apply_wisdom
from orakul.prompts import SUMMARY_SYSTEM, answer_system

logger = logging.getLogger(__name__)

MAX_QUEUE_PER_CHAT = 20
CACHE_HIT_INTERVAL_SECONDS = 1.0
DROPPED_NOTICE = (
    "⚠️ Твоё сообщение отброшено: очередь бота перегружена — оно не будет "
    "обработано. Напиши ещё раз."
)


class _TokenBucket:
    """Токены: не больше capacity сразу, пополнение по одному за refill_interval секунд."""

    def __init__(self, capacity: int, refill_interval: float):
        self._capacity = capacity
        self._refill_interval = refill_interval
        self._tokens = float(capacity)
        self._updated = time.monotonic()

    async def acquire(self) -> None:
        while True:
            self._refill()
            has_token = self._tokens >= 1
            if has_token:
                self._tokens -= 1
                return
            await asyncio.sleep((1 - self._tokens) * self._refill_interval)

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._updated
        self._updated = now
        added = elapsed / self._refill_interval
        self._tokens = min(self._capacity, self._tokens + added)


class ChatQueueMiddleware(BaseMiddleware):
    """Сообщения одного чата обрабатываются по порядку (FIFO) и не теряются;
    разные чаты (в том числе личка и группа одного юзера) не блокируют друг друга.

    Токен-бакет ограничивает sustained-скорость на юзера: всплеск до
    rate_limit_burst сообщений, дальше не чаще одного в rate_limit_seconds.
    Глобальный семафор ограничивает число одновременно выполняемых обработчиков;
    очередь на чат ограничена — при переполнении отбрасывается самое старое.
    """

    def __init__(
        self,
        max_concurrent: int,
        rate_limit_seconds: float,
        rate_limit_burst: int,
        max_queue_per_chat: int = MAX_QUEUE_PER_CHAT,
        cache_hit_interval: float = CACHE_HIT_INTERVAL_SECONDS,
    ):
        super().__init__()
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._rate_limit_seconds = rate_limit_seconds
        self._rate_limit_burst = rate_limit_burst
        self._max_queue = max_queue_per_chat
        self._cache_hit_interval = cache_hit_interval
        self._queues: dict[int, asyncio.Queue] = {}
        self._workers: dict[int, asyncio.Task] = {}
        self._buckets: dict[int, _TokenBucket] = {}
        self._hit_buckets: dict[int, _TokenBucket] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        is_message = isinstance(event, Message)
        if not is_message:
            return await handler(event, data)

        author = event.from_user
        if author is None:
            return await handler(event, data)

        bot = data.get("bot")
        is_cache_hit = self._is_cache_hit(event)
        if bot is not None and self._should_send_notice(event, data) and not is_cache_hit:
            data["thinking_notice"] = await send_thinking_notice(event, bot)

        queue = self._queues.setdefault(event.chat.id, asyncio.Queue())
        await self._drop_oldest_if_full(event.chat.id, queue)
        await queue.put((handler, event, data, time.time()))
        self._ensure_worker(event.chat.id, queue)
        return None

    def _should_send_notice(self, event: Message, data: dict[str, Any]) -> bool:
        """Заглушка шлётся сразу при постановке в очередь, до инференса.

        В личке — на весь текст и /sum; в группе — только если бота упомянули
        или ответили на его сообщение (плюс /sum: на команду бот отвечает всегда).
        Команды /start, /help и /wisdom заглушки не получают — они отвечают мгновенно."""
        text = (event.text or "").strip()
        if not text:
            return False
        if text.startswith("/"):
            command = text[1:].split("@", 1)[0].split(" ", 1)[0].lower()
            return command == "sum"
        if event.chat.type == "private":
            return True
        me_id = data.get("me_id")
        me_username = data.get("me_username")
        if me_id is None or me_username is None:
            return False
        return is_reply_to_bot(event, me_id) or is_bot_mentioned(event, me_username)

    async def _drop_oldest_if_full(self, chat_id: int, queue: asyncio.Queue) -> None:
        is_full = queue.qsize() >= self._max_queue
        if not is_full:
            return
        dropped_handler, dropped_event, dropped_data, _queued_at = queue.get_nowait()
        logger.warning(
            "Очередь чата %s переполнена (%s сообщений), самое старое отброшено",
            chat_id,
            self._max_queue,
        )
        await delete_thinking_notice(dropped_data.get("thinking_notice"))
        await self._notify_dropped(dropped_event, dropped_data)

    async def _notify_dropped(self, event: Message, data: dict[str, Any]) -> None:
        """Юзер узнаёт, что его сообщение не дошло до модели: тихий дроп дезориентирует."""
        bot = data.get("bot")
        if bot is None or not self._will_respond(event, data):
            return
        try:
            await bot.send_message(
                chat_id=event.chat.id,
                text=DROPPED_NOTICE,
                reply_to_message_id=event.message_id,
            )
        except TelegramAPIError:
            pass

    def _ensure_worker(self, chat_id: int, queue: asyncio.Queue) -> None:
        worker = self._workers.get(chat_id)
        is_alive = worker is not None and not worker.done()
        if is_alive:
            return
        self._workers[chat_id] = asyncio.create_task(self._consume(chat_id, queue))

    def _is_cache_hit(self, event: Message) -> bool:
        """Кеш-хит не ждёт токен-бакет: ответ отдаётся без модели, спамить нечем."""
        author = event.from_user
        if author is None:
            return False
        text = event.text or ""
        stripped = text.strip()
        if stripped.startswith("/"):
            command = stripped[1:].split("@", 1)[0].split(" ", 1)[0].lower()
            if command != "sum":
                return False
            source, _count = parse_sum_command(event)
            if source is None:
                return False
            prompt = SUMMARY_SYSTEM
            key_text = source
        else:
            prompt, _temperature = apply_wisdom(author.id, answer_system(text))
            key_text = text
        return RESPONSE_CACHE.get(author.id, prompt, key_text) is not None

    def _will_respond(self, event: Message, data: dict[str, Any]) -> bool:
        """Ответит ли бот: в личке — на всё, в группе — на команду, упоминание или ответ на своё сообщение."""
        text = (event.text or "").strip()
        if not text:
            return False
        if event.chat.type == "private":
            return True
        if text.startswith("/"):
            return True
        me_id = data.get("me_id")
        me_username = data.get("me_username")
        if me_id is None or me_username is None:
            return False
        return is_reply_to_bot(event, me_id) or is_bot_mentioned(event, me_username)

    async def _acquire_token(self, user_id: int) -> None:
        is_limited = self._rate_limit_seconds > 0
        if not is_limited:
            return
        bucket = self._buckets.get(user_id)
        if bucket is None:
            bucket = _TokenBucket(self._rate_limit_burst, self._rate_limit_seconds)
            self._buckets[user_id] = bucket
        await bucket.acquire()

    async def _acquire_chat_floor(self, event: Message) -> None:
        """Кеш-хиты не летят потоком: на чат не чаще одного в cache_hit_interval."""
        bucket = self._hit_buckets.get(event.chat.id)
        if bucket is None:
            bucket = _TokenBucket(1, self._cache_hit_interval)
            self._hit_buckets[event.chat.id] = bucket
        await bucket.acquire()

    async def _consume(self, chat_id: int, queue: asyncio.Queue) -> None:
        while True:
            handler, event, data, queued_at = await queue.get()
            try:
                data["queued_at"] = queued_at
                if self._is_cache_hit(event):
                    await self._acquire_chat_floor(event)
                elif self._will_respond(event, data):
                    await self._acquire_token(event.from_user.id)
                async with self._semaphore:
                    await handler(event, data)
            except Exception:
                logger.exception("Ошибка обработки сообщения из чата %s", chat_id)
            finally:
                queue.task_done()
                await delete_thinking_notice(data.get("thinking_notice"))