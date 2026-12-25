"""Интеграционные тесты действий из свободного текста: apply_intents, on_plain_text, /sum с интро."""
import asyncio
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

from bot import history, wisdom
from bot.handlers import RESPONSE_CACHE, SUMMARY_INTROS, apply_intents, on_plain_text, on_summarize
from tests.test_ask_llm import FakeBot, FakeLLM
from orakul import storage
from orakul.config import Config


class IntentMessage:
    def __init__(self, text="", reply_to=None, chat_id=1, chat_type="private", author_id=42):
        self.bot = FakeBot()
        self.message_id = 100
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.from_user = SimpleNamespace(id=author_id, username="vasin", full_name="Александр В")
        self.text = text
        self.reply_to_message = reply_to
        self.answers = []

    async def answer(self, text, reply_markup=None):
        self.answers.append(text)


def make_config(db_path: str) -> Config:
    return Config(
        bot_token=None,
        llm_base_url="http://127.0.0.1:9999",
        llm_model="test-model",
        llm_timeout=1.0,
        max_input_chars=10000,
        max_concurrent_updates=4,
        rate_limit_seconds=0,
        rate_limit_burst=3,
        db_path=db_path,
        dashboard_password=None,
        dashboard_secret=None,
        dashboard_host="127.0.0.1",
        dashboard_port=8090,
    )


class ApplyIntentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "intents.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        self.orig_history_path = history.HISTORY_PATH
        self.orig_wisdom_path = wisdom.WISDOM_PATH
        history.HISTORY_PATH = Path(self.tmp.name) / "chat_history.json"
        wisdom.WISDOM_PATH = Path(self.tmp.name) / "wisdom.json"
        history.CHAT_HISTORY.clear()
        wisdom.USER_WISDOM.clear()
        RESPONSE_CACHE.clear()

    def tearDown(self):
        history.HISTORY_PATH = self.orig_history_path
        wisdom.WISDOM_PATH = self.orig_wisdom_path
        history.CHAT_HISTORY.clear()
        wisdom.USER_WISDOM.clear()
        RESPONSE_CACHE.clear()
        self.tmp.cleanup()

    def test_wisdom_steps_up_and_confirms(self):
        message = IntentMessage("стань мудрее")
        llm = FakeLLM(answer="ок")
        asyncio.run(apply_intents(message, llm, self.config, False, True))
        self.assertEqual(wisdom.get_level(42), "глубокий")
        self.assertEqual(len(message.answers), 1)
        self.assertIn("глубокий", message.answers[0])
        self.assertIn("Применяю", message.answers[0])
        self.assertEqual(llm.calls, 0)

    def test_summary_from_reply_uses_reply_text_without_prefix(self):
        replied = IntentMessage("длинный исходный текст")
        message = IntentMessage("суммаризуй", reply_to=replied)
        llm = FakeLLM(answer="выжимка")
        asyncio.run(apply_intents(message, llm, self.config, True, False, me_id=7))
        self.assertEqual(llm.last_user_content, "длинный исходный текст")
        self.assertEqual(message.answers, ["выжимка"])

    def test_reply_to_bot_message_summarizes_chat_history(self):
        history.CHAT_HISTORY[1] = deque(["а", "б", "в"], maxlen=history.HISTORY_LIMIT)
        bot_message = IntentMessage("предыдущее сообщение бота", author_id=7)
        message = IntentMessage(
            "суммаризуй", reply_to=bot_message, chat_type="supergroup"
        )
        llm = FakeLLM(answer="выжимка")
        asyncio.run(apply_intents(message, llm, self.config, True, False, me_id=7))
        self.assertEqual(len(message.answers), 1)
        self.assertTrue(any(message.answers[0].startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("3 сообщения:", message.answers[0])
        self.assertEqual(llm.last_user_content, "а\nб\nв")

    def test_summary_from_history_gets_intro_with_count(self):
        history.CHAT_HISTORY[1] = deque(["а", "б", "в"], maxlen=history.HISTORY_LIMIT)
        message = IntentMessage("перескажи")
        llm = FakeLLM(answer="выжимка")
        asyncio.run(apply_intents(message, llm, self.config, True, False))
        self.assertEqual(len(message.answers), 1)
        self.assertTrue(any(message.answers[0].startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("3 сообщения:", message.answers[0])
        self.assertTrue(llm.last_user_content.startswith("а\nб\nв"))

    def test_summary_without_source_asks_to_clarify(self):
        message = IntentMessage("суммаризуй")
        llm = FakeLLM(answer="ок")
        asyncio.run(apply_intents(message, llm, self.config, True, False))
        self.assertEqual(llm.calls, 0)
        self.assertIn("Не нашёл", message.answers[0])

    def test_combined_wisdom_and_summary(self):
        message = IntentMessage("суммаризовать и стать мудрее")
        llm = FakeLLM(answer="выжимка")
        asyncio.run(apply_intents(message, llm, self.config, True, True))
        self.assertEqual(wisdom.get_level(42), "глубокий")
        self.assertIn("глубокий", message.answers[0])
        self.assertIn("Не нашёл", message.answers[1])


class PlainTextIntentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "plain.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        self.orig_history_path = history.HISTORY_PATH
        self.orig_wisdom_path = wisdom.WISDOM_PATH
        history.HISTORY_PATH = Path(self.tmp.name) / "chat_history.json"
        wisdom.WISDOM_PATH = Path(self.tmp.name) / "wisdom.json"
        history.CHAT_HISTORY.clear()
        wisdom.USER_WISDOM.clear()
        RESPONSE_CACHE.clear()

    def tearDown(self):
        history.HISTORY_PATH = self.orig_history_path
        wisdom.WISDOM_PATH = self.orig_wisdom_path
        history.CHAT_HISTORY.clear()
        wisdom.USER_WISDOM.clear()
        RESPONSE_CACHE.clear()
        self.tmp.cleanup()

    def test_intent_message_is_not_added_to_history(self):
        message = IntentMessage("стань мудрее")
        llm = FakeLLM(answer="ок")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertIsNone(history.history_text(1, 100))
        self.assertEqual(wisdom.get_level(42), "глубокий")

    def test_plain_message_goes_to_history_and_answers(self):
        message = IntentMessage("привет, как дела?")
        llm = FakeLLM(answer="отвечаю")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertEqual(history.history_text(1, 100), "Александр В: привет, как дела?")
        self.assertEqual(message.answers, ["отвечаю"])

    def test_intent_logged_to_db(self):
        message = IntentMessage("стань мудрее")
        llm = FakeLLM(answer="ок")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "стань мудрее")

    def test_group_answer_gets_light_context(self):
        history.CHAT_HISTORY[1] = deque(
            [
                "очень старое сообщение",
                "старое 2",
                "Василий: пиво?",
                "Александр В: да",
                "ещё старое",
            ],
            maxlen=history.HISTORY_LIMIT,
        )
        message = IntentMessage("@orakul_bot а ты сам?", chat_type="supergroup")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        content = llm.last_user_content
        self.assertIn("Василий: пиво?", content)
        self.assertIn("Александр В: да", content)
        self.assertIn("@orakul_bot а ты сам?", content)
        self.assertIn("Ответь на последнее сообщение", content)
        self.assertNotIn("фон", content.lower())
        self.assertNotIn("очень старое сообщение", content)

    def test_private_answer_has_no_context(self):
        history.CHAT_HISTORY[1] = deque(["старое сообщение"], maxlen=history.HISTORY_LIMIT)
        message = IntentMessage("привет")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertEqual(llm.last_user_content, "привет")


class SummarizeIntroTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "sum.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        self.orig_history_path = history.HISTORY_PATH
        history.HISTORY_PATH = Path(self.tmp.name) / "chat_history.json"
        history.CHAT_HISTORY.clear()
        RESPONSE_CACHE.clear()

    def tearDown(self):
        history.HISTORY_PATH = self.orig_history_path
        history.CHAT_HISTORY.clear()
        RESPONSE_CACHE.clear()
        self.tmp.cleanup()

    def test_sum_history_gets_intro_with_count(self):
        history.CHAT_HISTORY[1] = deque(["а", "б"], maxlen=history.HISTORY_LIMIT)
        message = IntentMessage("/sum")
        llm = FakeLLM(answer="выжимка")
        asyncio.run(on_summarize(message, llm, self.config))
        self.assertEqual(len(message.answers), 1)
        self.assertTrue(any(message.answers[0].startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("2 сообщения:", message.answers[0])
        self.assertEqual(llm.last_user_content, "а\nб")

    def test_sum_text_argument_has_no_intro(self):
        message = IntentMessage("/sum вот текст")
        llm = FakeLLM(answer="выжимка")
        asyncio.run(on_summarize(message, llm, self.config))
        self.assertEqual(message.answers, ["выжимка"])
        self.assertEqual(llm.last_user_content, "вот текст")


if __name__ == "__main__":
    unittest.main()