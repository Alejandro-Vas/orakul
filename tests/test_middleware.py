"""Тесты rate-limit middleware: пропуск и отбрасывание сообщений по юзеру."""
import asyncio
import unittest
from datetime import datetime, timezone

from aiogram.types import Chat, Message, User

from bot.middleware import UserRateLimitMiddleware


def make_message(user_id: int, text: str = "привет") -> Message:
    return Message(
        message_id=user_id,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Test"),
        text=text,
    )


class UserRateLimitMiddlewareTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handled: list[Message] = []

        async def handler(event, data):
            self.handled.append(event)
            return "ok"

        self.handler = handler

    async def test_allows_first_message_and_drops_too_soon(self):
        middleware = UserRateLimitMiddleware(interval_seconds=10)
        result = await middleware(self.handler, make_message(1), {})
        self.assertEqual(result, "ok")

        dropped = await middleware(self.handler, make_message(1), {})
        self.assertIsNone(dropped)
        self.assertEqual(len(self.handled), 1)

    async def test_different_users_do_not_block_each_other(self):
        middleware = UserRateLimitMiddleware(interval_seconds=10)
        await middleware(self.handler, make_message(1), {})
        await middleware(self.handler, make_message(2), {})
        self.assertEqual(len(self.handled), 2)

    async def test_allows_after_interval(self):
        middleware = UserRateLimitMiddleware(interval_seconds=0.05)
        await middleware(self.handler, make_message(1), {})
        await asyncio.sleep(0.06)
        await middleware(self.handler, make_message(1), {})
        self.assertEqual(len(self.handled), 2)

    async def test_disabled_with_zero_interval(self):
        middleware = UserRateLimitMiddleware(interval_seconds=0)
        await middleware(self.handler, make_message(1), {})
        await middleware(self.handler, make_message(1), {})
        self.assertEqual(len(self.handled), 2)

    async def test_non_message_event_passes(self):
        middleware = UserRateLimitMiddleware(interval_seconds=10)
        result = await middleware(self.handler, object(), {})
        self.assertEqual(result, "ok")


if __name__ == "__main__":
    unittest.main()