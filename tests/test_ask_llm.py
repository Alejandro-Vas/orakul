"""Тесты ask_llm: логирование длительности и статуса ответа модели."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from aiogram.exceptions import TelegramRetryAfter

from bot.handlers import RESPONSE_CACHE, _answer_chunk, ask_llm
from orakul import storage
from orakul.config import Config
from orakul.llm import LLMError
from orakul.prompts import ANSWER_SYSTEM


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_chat_action(self, chat_id, action):
        pass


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

    async def answer(self, text, reply_markup=None):
        self.answers.append(text)
        self.last_reply_markup = reply_markup

    async def edit_text(self, text, reply_markup=None):
        self.edited = text
        self.last_reply_markup = reply_markup


class FakeLLM:
    def __init__(self, answer="", error=None):
        self._answer = answer
        self._error = error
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


class AskLlmTest(unittest.TestCase):
    def setUp(self):
        RESPONSE_CACHE.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "ask.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _ask(self, llm, text="вопрос", queued_at=None):
        message = FakeMessage()
        config = make_config(self.db)
        asyncio.run(
            ask_llm(message, llm, config, ANSWER_SYSTEM, text, queued_at=queued_at)
        )
        return message

    def _seed_question(self):
        storage.log_event(
            self.db, direction="in", chat_id=1, text="вопрос", user_id=42, msg_id=100
        )

    def test_logs_ok_with_duration(self):
        self._seed_question()
        message = self._ask(FakeLLM(answer="привет **мир**"))
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        answer = rows[0]["answer"]
        self.assertEqual(answer["status"], "ok")
        self.assertGreaterEqual(answer["duration_ms"], 0)
        self.assertIsNone(answer["total_ms"])
        self.assertEqual(message.answers, ["привет мир"])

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

    def test_truncates_long_input(self):
        llm = FakeLLM(answer="ок")
        self._ask(llm, text="очень-очень-очень-длинный входной текст")
        self.assertIn("обрезан", llm.last_user_content)

    def test_same_request_served_from_cache(self):
        llm = FakeLLM(answer="шар отвечает одинаково")
        first = self._ask(llm, text="что сулит завтра?")
        second = self._ask(llm, text="что сулит завтра?")
        self.assertEqual(llm.calls, 1)
        self.assertEqual(second.answers, first.answers)

    def test_case_insensitive_request_hits_cache(self):
        llm = FakeLLM(answer="то же")
        self._ask(llm, text="Привет?")
        self._ask(llm, text="привет?")
        self.assertEqual(llm.calls, 1)

    def test_custom_temperature_reaches_llm(self):
        llm = FakeLLM(answer="ок")
        message = FakeMessage()
        config = make_config(self.db)
        asyncio.run(
            ask_llm(message, llm, config, ANSWER_SYSTEM, "вопрос", temperature=0.6)
        )
        self.assertEqual(llm.last_temperature, 0.6)

    def test_answer_retries_on_retry_after(self):
        async def run():
            message = FakeMessage()
            calls = 0
            original = message.answer

            async def flaky(text):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise TelegramRetryAfter(SimpleNamespace(), "flood", 0)
                await original(text)

            message.answer = flaky
            await _answer_chunk(message, "текст")
            self.assertEqual(calls, 2)
            self.assertEqual(message.answers, ["текст"])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()