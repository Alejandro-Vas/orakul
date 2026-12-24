"""Middleware: защита от спама — не больше одного сообщения от юзера в интервал."""
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject


class UserRateLimitMiddleware(BaseMiddleware):
    """Пропускает не чаще одного сообщения от юзера в интервал; лишние молча отбрасывает."""

    def __init__(self, interval_seconds: float):
        super().__init__()
        self._interval = interval_seconds
        self._last_seen: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        is_disabled = self._interval <= 0
        is_message = isinstance(event, Message)
        if is_disabled or not is_message:
            return await handler(event, data)

        author = event.from_user
        if author is None:
            return await handler(event, data)

        now = time.monotonic()
        last = self._last_seen.get(author.id)
        is_too_soon = last is not None and now - last < self._interval
        if is_too_soon:
            return None

        self._last_seen[author.id] = now
        return await handler(event, data)