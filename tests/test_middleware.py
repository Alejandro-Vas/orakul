"""Тесты middleware очереди: отсутствие потерь, порядок FIFO, токен-бакет, лимит конкурентности."""
import asyncio
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from aiogram.types import Chat, Message, User

from bot.answer_flow import RESPONSE_CACHE
from bot.telegram_ui import THINKING_NOTICES
from bot.middleware import DROPPED_NOTICE, ChatQueueMiddleware
from orakul.prompts import answer_system


def make_message(
    user_id: int,
    text: str = "привет",
    chat: Chat | None = None,
    reply_to_message: Message | None = None,
) -> Message:
    return Message(
        message_id=user_id,
        date=datetime.now(timezone.utc),
        chat=chat or Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Test"),
        text=text,
        reply_to_message=reply_to_message,
    )


class ChatQueueMiddlewareTest(unittest.IsolatedAsyncioTestCase):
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
        middleware = ChatQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        for text in ("a", "b", "c"):
            result = await middleware(self.handler, make_message(1, text), {})
            self.assertIsNone(result)
        done = await self._wait_until(lambda: len(self.handled) == 3)
        self.assertTrue(done)
        self.assertEqual(self.handled, ["a", "b", "c"])

    async def test_different_users_do_not_block_each_other(self):
        middleware = ChatQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        await middleware(self.handler, make_message(1), {})
        await middleware(self.handler, make_message(2), {})
        done = await self._wait_until(lambda: len(self.handled) == 2)
        self.assertTrue(done)

    async def test_same_user_different_chats_do_not_block_each_other(self):
        gate = asyncio.Event()
        processed: list[str] = []

        async def handler(event, data):
            if event.chat.type == "private":
                await gate.wait()
            processed.append(event.text)

        middleware = ChatQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        await middleware(handler, make_message(1, "личка"), {})
        taken = await self._wait_until(lambda: middleware._queues[1].empty())
        self.assertTrue(taken)
        group_chat = Chat(id=-5, type="supergroup")
        await middleware(handler, make_message(1, "группа", chat=group_chat), {})
        done = await self._wait_until(lambda: "группа" in processed)
        self.assertTrue(done)
        gate.set()
        done = await self._wait_until(lambda: "личка" in processed)
        self.assertTrue(done)

    async def test_messages_in_one_chat_keep_order_across_users(self):
        middleware = ChatQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        group_chat = Chat(id=-5, type="supergroup")
        for user_id, text in ((1, "a"), (2, "b"), (1, "c")):
            await middleware(
                self.handler, make_message(user_id, text, chat=group_chat), {}
            )
        done = await self._wait_until(lambda: len(self.handled) == 3)
        self.assertTrue(done)
        self.assertEqual(self.handled, ["a", "b", "c"])

    async def test_queued_at_passed_to_handler(self):
        seen: dict = {}

        async def handler(event, data):
            seen["queued_at"] = data.get("queued_at")

        middleware = ChatQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )
        before = time.time()
        await middleware(handler, make_message(1), {})
        done = await self._wait_until(lambda: "queued_at" in seen)
        self.assertTrue(done)
        self.assertGreaterEqual(seen["queued_at"], before)
        self.assertLessEqual(seen["queued_at"], time.time())

    async def test_non_message_event_passes(self):
        middleware = ChatQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=0, rate_limit_burst=3
        )

        async def handler(event, data):
            return "ok"

        result = await middleware(handler, object(), {})
        self.assertEqual(result, "ok")

    async def test_burst_allowed_then_throttled(self):
        middleware = ChatQueueMiddleware(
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
        middleware = ChatQueueMiddleware(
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

    async def test_ignored_group_message_skips_token(self):
        middleware = ChatQueueMiddleware(
            max_concurrent=4, rate_limit_seconds=1.0, rate_limit_burst=1
        )
        data = {"me_id": 7, "me_username": "ora_bot"}
        group_chat = Chat(id=-5, type="supergroup")
        started = asyncio.get_running_loop().time()
        await middleware(
            self.handler,
            make_message(1, "болтовня", chat=group_chat),
            data,
        )
        await middleware(
            self.handler,
            make_message(1, "@ora_bot ответь", chat=group_chat),
            data,
        )
        done = await self._wait_until(lambda: len(self.handled) == 2)
        elapsed = asyncio.get_running_loop().time() - started
        self.assertTrue(done)
        self.assertLess(elapsed, 0.5)

    async def test_cache_hit_skips_token_wait(self):
        RESPONSE_CACHE.clear()
        RESPONSE_CACHE.set(1, answer_system("повтор"), "повтор", "кеш-ответ")
        middleware = ChatQueueMiddleware(
            max_concurrent=4,
            rate_limit_seconds=0.3,
            rate_limit_burst=1,
            cache_hit_interval=0.05,
        )
        started = asyncio.get_running_loop().time()
        for _ in range(3):
            await middleware(self.handler, make_message(1, "повтор"), {})
        done = await self._wait_until(lambda: len(self.handled) == 3)
        elapsed = asyncio.get_running_loop().time() - started
        self.assertTrue(done)
        self.assertLess(elapsed, 0.3)

    async def test_cache_hits_are_floored_per_chat(self):
        RESPONSE_CACHE.clear()
        RESPONSE_CACHE.set(1, answer_system("повтор"), "повтор", "кеш-ответ")
        middleware = ChatQueueMiddleware(
            max_concurrent=4,
            rate_limit_seconds=0,
            rate_limit_burst=3,
            cache_hit_interval=0.05,
        )
        started = asyncio.get_running_loop().time()
        for _ in range(3):
            await middleware(self.handler, make_message(1, "повтор"), {})
        done = await self._wait_until(lambda: len(self.handled) == 3)
        elapsed = asyncio.get_running_loop().time() - started
        self.assertTrue(done)
        self.assertGreaterEqual(elapsed, 0.05)

    async def test_full_queue_drops_oldest(self):
        gate = asyncio.Event()
        processed: list[str] = []

        async def handler(event, data):
            await gate.wait()
            processed.append(event.text)

        middleware = ChatQueueMiddleware(
            max_concurrent=1,
            rate_limit_seconds=0,
            rate_limit_burst=3,
            max_queue_per_chat=2,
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

        middleware = ChatQueueMiddleware(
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

        middleware = ChatQueueMiddleware(
            max_concurrent=1, rate_limit_seconds=0, rate_limit_burst=3
        )
        for user_id in (1, 2, 3):
            await middleware(handler, make_message(user_id), {})
        done = await self._wait_until(lambda: finished == 3)
        self.assertTrue(done)
        self.assertEqual(max_active, 1)


class NoticeBot:
    """Фейковый бот: записывает отправленные заглушки и позволяет их «удалять»."""

    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        sent = SimpleNamespace(text=text, kwargs=kwargs, deleted=False)

        async def _delete():
            sent.deleted = True

        sent.delete = _delete
        self.sent.append(sent)
        return sent


class ThinkingNoticeTest(unittest.IsolatedAsyncioTestCase):
    """Заглушка «Оракул размышляет» шлётся сразу при постановке в очередь
    и удаляется после обработки (успех, ошибка или дроп из переполненной очереди)."""

    async def _wait_until(self, predicate, attempts=400):
        for _ in range(attempts):
            if predicate():
                return True
            await asyncio.sleep(0.005)
        return False

    def _middleware(self, **options):
        defaults = {
            "max_concurrent": 4,
            "rate_limit_seconds": 0,
            "rate_limit_burst": 3,
        }
        defaults.update(options)
        return ChatQueueMiddleware(**defaults)

    async def test_cache_hit_gets_no_notice(self):
        bot = NoticeBot()
        middleware = self._middleware()
        RESPONSE_CACHE.clear()
        RESPONSE_CACHE.set(1, answer_system("повтор"), "повтор", "кеш-ответ")

        async def handler(event, data):
            pass

        await middleware(handler, make_message(1, "повтор"), {"bot": bot})
        self.assertEqual(bot.sent, [])

    async def test_private_message_gets_notice_on_enqueue(self):
        bot = NoticeBot()
        middleware = self._middleware()
        data = {"bot": bot}

        async def handler(event, data):
            pass

        await middleware(handler, make_message(1, "привет"), data)
        self.assertEqual(len(bot.sent), 1)
        self.assertIn(bot.sent[0].text, THINKING_NOTICES)
        self.assertEqual(bot.sent[0].kwargs.get("reply_to_message_id"), 1)
        self.assertIn("thinking_notice", data)

    async def test_notice_removed_after_processing(self):
        bot = NoticeBot()
        middleware = self._middleware()
        data = {"bot": bot}

        async def handler(event, data):
            pass

        await middleware(handler, make_message(1, "привет"), data)
        notice = data["thinking_notice"]
        done = await self._wait_until(lambda: notice.deleted)
        self.assertTrue(done)

    async def test_notice_removed_on_handler_error(self):
        bot = NoticeBot()
        middleware = self._middleware(max_concurrent=1)
        data = {"bot": bot}

        async def failing_handler(event, data):
            raise RuntimeError("boom")

        with self.assertLogs("bot.middleware", level="ERROR"):
            await middleware(failing_handler, make_message(1, "плохой"), data)
            notice = data["thinking_notice"]
            done = await self._wait_until(lambda: notice.deleted)
        self.assertTrue(done)
        self.assertTrue(notice.deleted)

    async def test_notice_removed_when_dropped_from_full_queue(self):
        bot = NoticeBot()
        gate = asyncio.Event()
        processed: list[str] = []

        async def blocking_handler(event, data):
            await gate.wait()
            processed.append(event.text)

        middleware = self._middleware(max_concurrent=1, max_queue_per_chat=2)
        await middleware(blocking_handler, make_message(1, "m1"), {"bot": bot})
        taken = await self._wait_until(lambda: middleware._queues[1].empty())
        self.assertTrue(taken)

        second_data = {"bot": bot}
        await middleware(blocking_handler, make_message(1, "m2"), second_data)
        dropped_notice = second_data["thinking_notice"]
        await middleware(blocking_handler, make_message(1, "m3"), {"bot": bot})
        await middleware(blocking_handler, make_message(1, "m4"), {"bot": bot})
        gate.set()
        done = await self._wait_until(lambda: len(processed) == 3)
        self.assertTrue(done)
        self.assertEqual(processed, ["m1", "m3", "m4"])
        self.assertTrue(dropped_notice.deleted)

    async def test_dropped_message_user_notified_when_will_respond(self):
        bot = NoticeBot()
        gate = asyncio.Event()
        processed: list[str] = []

        async def blocking_handler(event, data):
            await gate.wait()
            processed.append(event.text)

        middleware = self._middleware(max_concurrent=1, max_queue_per_chat=2)
        await middleware(blocking_handler, make_message(1, "m1"), {"bot": bot})
        taken = await self._wait_until(lambda: middleware._queues[1].empty())
        self.assertTrue(taken)
        for text in ("m2", "m3", "m4"):
            await middleware(blocking_handler, make_message(1, text), {"bot": bot})
        gate.set()
        done = await self._wait_until(lambda: len(processed) == 3)
        self.assertTrue(done)
        notices = [item for item in bot.sent if item.text == DROPPED_NOTICE]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].kwargs.get("reply_to_message_id"), 1)

    async def test_dropped_ignored_group_message_stays_silent(self):
        bot = NoticeBot()
        data = {"bot": bot, "me_id": 7, "me_username": "ora_bot"}
        gate = asyncio.Event()
        processed: list[str] = []

        async def blocking_handler(event, data):
            await gate.wait()
            processed.append(event.text)

        middleware = self._middleware(max_concurrent=1, max_queue_per_chat=2)
        group_chat = Chat(id=-5, type="supergroup")
        await middleware(blocking_handler, make_message(1, "m1", chat=group_chat), data)
        taken = await self._wait_until(lambda: middleware._queues[-5].empty())
        self.assertTrue(taken)
        for text in ("m2", "m3", "m4"):
            await middleware(blocking_handler, make_message(1, text, chat=group_chat), data)
        gate.set()
        done = await self._wait_until(lambda: len(processed) == 3)
        self.assertTrue(done)
        notices = [item for item in bot.sent if item.text == DROPPED_NOTICE]
        self.assertEqual(notices, [])

    async def test_commands_other_than_sum_get_no_notice(self):
        bot = NoticeBot()
        middleware = self._middleware()

        async def handler(event, data):
            pass

        for text in ("/start", "/help", "/unknown"):
            await middleware(handler, make_message(1, text), {"bot": bot})
        self.assertEqual(bot.sent, [])

    async def test_sum_gets_notice_in_private_and_group(self):
        bot = NoticeBot()
        middleware = self._middleware()

        async def handler(event, data):
            pass

        await middleware(handler, make_message(1, "/sum"), {"bot": bot})
        group_chat = Chat(id=-5, type="supergroup")
        await middleware(handler, make_message(1, "/sum", chat=group_chat), {"bot": bot})
        self.assertEqual(len(bot.sent), 2)

    async def test_group_notice_only_on_mention_or_reply(self):
        bot = NoticeBot()
        middleware = self._middleware()
        data = {"bot": bot, "me_id": 7, "me_username": "ora_bot"}

        async def handler(event, data):
            pass

        group_chat = Chat(id=-5, type="supergroup")
        plain = make_message(1, "болтовня без упоминания", chat=group_chat)
        await middleware(handler, plain, data)
        self.assertEqual(bot.sent, [])

        mentioned = make_message(1, "@ora_bot ответь", chat=group_chat)
        await middleware(handler, mentioned, data)
        self.assertEqual(len(bot.sent), 1)

        replied = Message(
            message_id=2,
            date=datetime.now(timezone.utc),
            chat=group_chat,
            from_user=User(id=7, is_bot=True, first_name="Ora"),
            text="прошлое сообщение бота",
        )
        reply = make_message(1, "ок", chat=group_chat, reply_to_message=replied)
        await middleware(handler, reply, data)
        self.assertEqual(len(bot.sent), 2)


if __name__ == "__main__":
    unittest.main()