"""Тесты middleware очереди: отсутствие потерь, порядок FIFO, токен-бакет, лимит конкурентности."""
import asyncio
import time
import unittest
from datetime import datetime, timezone

from aiogram.types import Chat, Message, User

from bot.middleware import UserQueueMiddleware


def make_message(user_id: int, text: str = "привет") -> Message:
    return Message(
        message_id=user_id,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Test"),
        text=text,
    )


class UserQueueMiddlewareTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handled: list[str] = []

        async def handler(event, data):
            self.handled.append(event.text)
            return "ok"

        self.handler = handler

    async def _wait_until(self, predicate, attempts=400):
        for _ in range(attempts):
            if predicate():
                return True
            await asyncio.sleep(0.005)
        return False

    async def test_processes_all_messages_in_order(self):
        middleware = UserQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        for text in ("a", "b", "c"):
            result = await middleware(self.handler, make_message(1, text), {})
            self.assertIsNone(result)
        done = await self._wait_until(lambda: len(self.handled) == 3)
        self.assertTrue(done)
        self.assertEqual(self.handled, ["a", "b", "c"])

    async def test_different_users_do_not_block_each_other(self):
        middleware = UserQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        await middleware(self.handler, make_message(1), {})
        await middleware(self.handler, make_message(2), {})
        done = await self._wait_until(lambda: len(self.handled) == 2)
        self.assertTrue(done)

    async def test_queued_at_passed_to_handler(self):
        seen: dict = {}

        async def handler(event, data):
            seen["queued_at"] = data.get("queued_at")

        middleware = UserQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        before = time.time()
        await middleware(handler, make_message(1), {})
        done = await self._wait_until(lambda: "queued_at" in seen)
        self.assertTrue(done)
        self.assertGreaterEqual(seen["queued_at"], before)
        self.assertLessEqual(seen["queued_at"], time.time())

    async def test_non_message_event_passes(self):
        middleware = UserQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )

        async def handler(event, data):
            return "ok"

        result = await middleware(handler, object(), {})
        self.assertEqual(result, "ok")

    async def test_burst_allowed_then_throttled(self):
        middleware = UserQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=10, rate_limit_burst=3
        )
        for i in range(4):
            await middleware(self.handler, make_message(1, f"m{i}"), {})
        burst_done = await self._wait_until(
            lambda: len(self.handled) == 3, attempts=20
        )
        self.assertTrue(burst_done)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.handled), 3)

    async def test_token_bucket_spaces_messages(self):
        middleware = UserQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0.1, rate_limit_burst=2
        )
        started = asyncio.get_running_loop().time()
        for i in range(4):
            await middleware(self.handler, make_message(1, f"m{i}"), {})
        done = await self._wait_until(lambda: len(self.handled) == 4)
        elapsed = asyncio.get_running_loop().time() - started
        self.assertTrue(done)
        self.assertGreaterEqual(elapsed, 0.19)
        self.assertLess(elapsed, 1.0)

    async def test_full_queue_drops_oldest(self):
        gate = asyncio.Event()
        processed: list[str] = []

        async def handler(event, data):
            await gate.wait()
            processed.append(event.text)

        middleware = UserQueueMiddleware(
            max_concurrent=1,
            rate_limit_seconds=0,
            rate_limit_burst=3,
            max_queue_per_user=2,
        )
        await middleware(handler, make_message(1, "m1"), {})
        taken = await self._wait_until(lambda: middleware._queues[1].empty())
        self.assertTrue(taken)
        for text in ("m2", "m3", "m4"):
            await middleware(handler, make_message(1, text), {})
        gate.set()
        done = await self._wait_until(lambda: len(processed) == 3)
        self.assertTrue(done)
        self.assertEqual(processed, ["m1", "m3", "m4"])

    async def test_handler_error_does_not_break_queue(self):
        async def handler(event, data):
            if event.text == "bad":
                raise RuntimeError("boom")
            self.handled.append(event.text)

        middleware = UserQueueMiddleware(
            max_concurrent=1, rate_limit_seconds=0, rate_limit_burst=3
        )
        with self.assertLogs("bot.middleware", level="ERROR"):
            await middleware(handler, make_message(1, "bad"), {})
            await middleware(handler, make_message(1, "good"), {})
            done = await self._wait_until(lambda: "good" in self.handled)
        self.assertTrue(done)

    async def test_concurrency_limited_globally(self):
        active = 0
        max_active = 0
        finished = 0

        async def handler(event, data):
            nonlocal active, max_active, finished
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            active -= 1
            finished += 1

        middleware = UserQueueMiddleware(
            max_concurrent=1, rate_limit_seconds=0, rate_limit_burst=3
        )
        for user_id in (1, 2, 3):
            await middleware(handler, make_message(user_id), {})
        done = await self._wait_until(lambda: finished == 3)
        self.assertTrue(done)
        self.assertEqual(max_active, 1)


if __name__ == "__main__":
    unittest.main()