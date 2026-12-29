"""Тесты ask_llm: потоковый ответ, логирование длительности и статуса модели."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from aiogram.exceptions import TelegramRetryAfter

from bot import answer_flow, telegram_ui
from bot.answer_flow import (
    RESPONSE_CACHE,
    RETRY_STORE,
    RetryRequest,
    ask_llm,
    pop_retry_request,
    save_retry_request,
)
from bot.telegram_ui import STREAM_PLACEHOLDER, answer_chunk
from orakul import storage
from orakul.config import Config
from orakul.llm import LLMError
from orakul.prompts import ANSWER_SYSTEM


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_chat_action(self, chat_id, action):
        pass


class FakeStreamMessage:
    def __init__(self, owner, message_id):
        self._owner = owner
        self.message_id = message_id

    async def edit_text(self, text, reply_markup=None):
        self._owner.edited = text
        self._owner.last_reply_markup = reply_markup

    async def delete(self):
        self._owner.deleted = True


class FakeMessage:
    def __init__(self):
        self.bot = FakeBot()
        self.message_id = 100
        self.chat = SimpleNamespace(id=1, type="private")
        self.from_user = SimpleNamespace(id=42, username="vasin", full_name="Александр В")
        self.reply_to_message = None
        self.answers = []
        self.last_reply_markup = None
        self.edited = None
        self.deleted = False
        self._next_id = 200

    async def answer(self, text, reply_markup=None):
        self.answers.append(text)
        self.last_reply_markup = reply_markup
        self._next_id += 1
        return FakeStreamMessage(self, self._next_id)

    async def edit_text(self, text, reply_markup=None):
        self.edited = text
        self.last_reply_markup = reply_markup


class FakeNotice:
    def __init__(self):
        self.deleted = False

    async def delete(self):
        self.deleted = True


class FakeLLM:
    def __init__(self, answer="", error=None, error_after=None, stream_delay=0.0):
        self._answer = answer
        self._error = error
        self._error_after = error_after
        self._stream_delay = stream_delay
        self.last_user_content = None
        self.last_system_content = None
        self.last_temperature = None
        self.calls = 0

    async def chat(self, messages, **kwargs):
        if self._error is not None:
            raise self._error
        self.calls += 1
        self.last_system_content = messages[0]["content"]
        self.last_user_content = messages[-1]["content"]
        self.last_temperature = kwargs.get("temperature")
        return self._answer

    async def chat_stream(self, messages, **kwargs):
        if self._error is not None and self._error_after is None:
            raise self._error
        self.calls += 1
        self.last_system_content = messages[0]["content"]
        self.last_user_content = messages[-1]["content"]
        self.last_temperature = kwargs.get("temperature")
        chunks = [self._answer[i:i + 20] for i in range(0, len(self._answer), 20)]
        for index, chunk in enumerate(chunks):
            if self._error_after is not None and index == self._error_after:
                raise self._error
            yield chunk
            if self._stream_delay:
                await asyncio.sleep(self._stream_delay)


def make_config(db_path: str) -> Config:
    return Config(
        bot_token=None,
        llm_base_url="http://127.0.0.1:9999",
        llm_model="test-model",
        llm_timeout=1.0,
        max_input_chars=10,
        max_concurrent_updates=4,
        rate_limit_seconds=0,
        rate_limit_burst=3,
        db_path=db_path,
        dashboard_password=None,
        dashboard_secret=None,
        dashboard_host="127.0.0.1",
        dashboard_port=8090,
    )


class CountingBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.typing_count = 0

    async def send_chat_action(self, chat_id, action):
        self.typing_count += 1


class AskLlmTest(unittest.TestCase):
    def setUp(self):
        RESPONSE_CACHE.clear()
        RETRY_STORE.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "ask.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _ask(self, llm, text="вопрос", queued_at=None, **kwargs):
        message = FakeMessage()
        config = make_config(self.db)
        asyncio.run(
            ask_llm(message, llm, config, ANSWER_SYSTEM, text, queued_at=queued_at, **kwargs)
        )
        return message

    def _seed_question(self):
        storage.log_event(
            self.db, direction="in", chat_id=1, text="вопрос", user_id=42, msg_id=100
        )

    def test_streams_via_placeholder_and_final_edit(self):
        self._seed_question()
        message = self._ask(FakeLLM(answer="привет **мир**"))
        self.assertEqual(message.answers[0], STREAM_PLACEHOLDER)
        self.assertEqual(message.edited, "привет мир")

    def test_logs_ok_with_duration(self):
        self._seed_question()
        self._ask(FakeLLM(answer="привет **мир**"))
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        answer = rows[0]["answer"]
        self.assertEqual(answer["status"], "ok")
        self.assertGreaterEqual(answer["duration_ms"], 0)
        self.assertIsNone(answer["total_ms"])

    def test_logs_total_ms_from_queue_arrival(self):
        self._seed_question()
        queued_at = time.time() - 1.5
        self._ask(FakeLLM(answer="ок"), queued_at=queued_at)
        rows = storage.query_logs(self.db)
        self.assertGreaterEqual(rows[0]["answer"]["total_ms"], 1500.0)

    def test_logs_error_with_status(self):
        self._seed_question()
        message = self._ask(FakeLLM(error=LLMError("сервер упал")))
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        answer = rows[0]["answer"]
        self.assertEqual(answer["status"], "error")
        self.assertIn("сервер упал", answer["text"])
        self.assertEqual(message.answers, ["⚡ Модель не ответила: сервер упал"])

    def test_model_error_offers_retry_button_and_saves_request(self):
        self._seed_question()
        message = self._ask(FakeLLM(error=LLMError("сервер упал")))
        markup = message.last_reply_markup
        self.assertIsNotNone(markup)
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, "retry")
        request = pop_retry_request(1)
        self.assertIsNotNone(request)
        self.assertEqual(request.user_text, "вопрос")
        self.assertEqual(request.system_prompt, ANSWER_SYSTEM)
        self.assertIsNone(pop_retry_request(1))

    def test_midstream_error_finalizes_partial_answer(self):
        self._seed_question()
        answer = "первый кусок и второй кусок"
        llm = FakeLLM(answer=answer, error=LLMError("обрыв соединения"), error_after=1)
        message = self._ask(llm)
        self.assertEqual(message.edited, answer[:20])
        rows = storage.query_logs(self.db)
        self.assertEqual(rows[0]["answer"]["status"], "ok")

    def test_thinking_notice_deleted_on_first_token(self):
        self._seed_question()
        notice = FakeNotice()
        self._ask(FakeLLM(answer="ок"), thinking_notice=notice)
        self.assertTrue(notice.deleted)

    def test_feedback_keyboard_attached_to_stream_target(self):
        self._seed_question()
        message = self._ask(FakeLLM(answer="ок"), feedback=True)
        markup = message.last_reply_markup
        self.assertIsNotNone(markup)
        callbacks = [button.callback_data for button in markup.inline_keyboard[0]]
        self.assertEqual(callbacks[0], "fb:up:201")
        self.assertEqual(callbacks[1], "fb:down:201")

    def test_truncates_long_input(self):
        llm = FakeLLM(answer="ок")
        self._ask(llm, text="очень-очень-очень-длинный входной текст")
        self.assertIn("обрезан", llm.last_user_content)

    def test_same_request_served_from_cache(self):
        llm = FakeLLM(answer="шар отвечает одинаково")
        first = self._ask(llm, text="что сулит завтра?")
        second = self._ask(llm, text="что сулит завтра?")
        self.assertEqual(llm.calls, 1)
        self.assertEqual(first.edited, "шар отвечает одинаково")
        self.assertEqual(second.answers, ["шар отвечает одинаково"])

    def test_case_insensitive_request_hits_cache(self):
        llm = FakeLLM(answer="то же")
        self._ask(llm, text="Привет?")
        self._ask(llm, text="привет?")
        self.assertEqual(llm.calls, 1)

    def test_custom_temperature_reaches_llm(self):
        message = FakeMessage()
        config = make_config(self.db)
        llm = FakeLLM(answer="ок")
        asyncio.run(
            ask_llm(message, llm, config, ANSWER_SYSTEM, "вопрос", temperature=0.6)
        )
        self.assertEqual(llm.last_temperature, 0.6)

    def test_answer_retries_on_retry_after(self):
        async def run():
            message = FakeMessage()
            calls = 0
            original = message.answer

            async def flaky(text, reply_markup=None):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise TelegramRetryAfter(SimpleNamespace(), "flood", 0)
                await original(text)

            message.answer = flaky
            await answer_chunk(message, "текст")
            self.assertEqual(calls, 2)
            self.assertEqual(message.answers, ["текст"])

        asyncio.run(run())

    def test_draft_flood_degrades_to_full_answer(self):
        async def run():
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            db = str(Path(tmp.name) / "draft_flood.db")
            storage.init_db(db)
            RESPONSE_CACHE.clear()
            message = FakeMessage()
            calls = 0
            original = message.answer

            async def flaky(text, reply_markup=None):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise TelegramRetryAfter(SimpleNamespace(), "flood", 0)
                await original(text, reply_markup)

            message.answer = flaky
            llm = FakeLLM(answer="финальный текст")
            sent = await ask_llm(
                message, llm, make_config(db), ANSWER_SYSTEM, "вопрос"
            )
            self.assertEqual(sent, "финальный текст")
            self.assertEqual(message.answers, ["финальный текст"])

        asyncio.run(run())


class TypingKeepaliveTest(unittest.TestCase):
    def test_keep_typing_resends_until_cancelled(self):
        async def run():
            message = FakeMessage()
            message.bot = CountingBot()
            original_interval = telegram_ui.CHAT_ACTION_INTERVAL
            telegram_ui.CHAT_ACTION_INTERVAL = 0.05
            try:
                task = asyncio.create_task(telegram_ui.keep_typing(message))
                await asyncio.sleep(0.23)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                telegram_ui.CHAT_ACTION_INTERVAL = original_interval
            self.assertGreaterEqual(message.bot.typing_count, 3)

        asyncio.run(run())

    def test_ask_llm_cancels_keepalive_after_answer(self):
        async def run():
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            db = str(Path(tmp.name) / "keepalive.db")
            storage.init_db(db)
            message = FakeMessage()
            message.bot = CountingBot()
            original_interval = telegram_ui.CHAT_ACTION_INTERVAL
            telegram_ui.CHAT_ACTION_INTERVAL = 0.05
            try:
                await ask_llm(
                    message, FakeLLM(answer="ок"), make_config(db),
                    ANSWER_SYSTEM, "вопрос",
                )
            finally:
                telegram_ui.CHAT_ACTION_INTERVAL = original_interval
            self.assertLess(message.bot.typing_count, 5)

        asyncio.run(run())

    def test_typing_stops_on_first_token(self):
        async def run():
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            db = str(Path(tmp.name) / "typing.db")
            storage.init_db(db)
            message = FakeMessage()
            message.bot = CountingBot()
            original_interval = telegram_ui.CHAT_ACTION_INTERVAL
            telegram_ui.CHAT_ACTION_INTERVAL = 0.05
            try:
                llm = FakeLLM(answer="ок", stream_delay=0.25)
                await ask_llm(
                    message, llm, make_config(db),
                    ANSWER_SYSTEM, "вопрос",
                )
            finally:
                telegram_ui.CHAT_ACTION_INTERVAL = original_interval
            self.assertLessEqual(message.bot.typing_count, 1)

        asyncio.run(run())


class RetryRequestStoreTest(unittest.TestCase):
    def setUp(self):
        RETRY_STORE.clear()

    def tearDown(self):
        RETRY_STORE.clear()

    def test_saved_request_is_popped_once(self):
        save_retry_request(9, RetryRequest("текст", "промпт", 0.5, "интро: "))
        request = pop_retry_request(9)
        self.assertEqual(request.prefix, "интро: ")
        self.assertEqual(request.temperature, 0.5)
        self.assertIsNone(pop_retry_request(9))

    def test_expired_request_is_dropped(self):
        RETRY_STORE[7] = (
            time.time() - answer_flow.RETRY_TTL_SECONDS - 1,
            RetryRequest("текст", "промпт", 0.3, ""),
        )
        self.assertIsNone(pop_retry_request(7))


if __name__ == "__main__":
    unittest.main()