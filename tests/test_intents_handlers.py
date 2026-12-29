"""Интеграционные тесты действий из свободного текста: apply_intents, on_plain_text, /sum с интро."""
import asyncio
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

from orakul.llm import LLMError

from bot import handlers, history, wisdom
from bot.answer_flow import RESPONSE_CACHE, RETRY_STORE, RetryRequest, save_retry_request
from bot.handlers import (
    PREDICTION_CACHE,
    apply_intents,
    on_facts,
    on_forget,
    on_plain_text,
    on_predict,
    on_remember,
    on_retry,
    on_start,
    on_summarize,
    on_think,
)
from bot.text_utils import SUMMARY_INTROS, needs_context
from tests.test_ask_llm import FakeBot, FakeLLM, FakeStreamMessage
from orakul import storage
from orakul.config import Config
from orakul.prompts import ANSWER_SYSTEM


class IntentMessage:
    def __init__(self, text="", reply_to=None, chat_id=1, chat_type="private", author_id=42):
        self.bot = FakeBot()
        self.message_id = 100
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.from_user = SimpleNamespace(id=author_id, username="vasin", full_name="Александр В")
        self.text = text
        self.reply_to_message = reply_to
        self.answers = []
        self.edited = None
        self.last_reply_markup = None
        self._next_id = 200

    async def answer(self, text, reply_markup=None):
        self.answers.append(text)
        self.last_reply_markup = reply_markup
        self._next_id += 1
        return FakeStreamMessage(self, self._next_id)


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

    def test_summary_from_reply_uses_reply_text_with_intro(self):
        replied = IntentMessage("длинный исходный текст")
        message = IntentMessage("суммаризуй", reply_to=replied)
        llm = FakeLLM(answer="выжимка")
        asyncio.run(apply_intents(message, llm, self.config, True, False, me_id=7))
        self.assertEqual(llm.last_user_content, "длинный исходный текст")
        self.assertTrue(any(message.edited.startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("выжимка", message.edited)

    def test_reply_to_bot_message_summarizes_chat_history(self):
        history.CHAT_HISTORY[1] = deque(["а", "б", "в"], maxlen=history.HISTORY_LIMIT)
        bot_message = IntentMessage("предыдущее сообщение бота", author_id=7)
        message = IntentMessage(
            "суммаризуй", reply_to=bot_message, chat_type="supergroup"
        )
        llm = FakeLLM(answer="выжимка")
        asyncio.run(apply_intents(message, llm, self.config, True, False, me_id=7))
        self.assertTrue(any(message.edited.startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("3 сообщения:", message.edited)
        self.assertEqual(llm.last_user_content, "а\nб\nв")

    def test_summary_from_history_gets_intro_with_count(self):
        history.CHAT_HISTORY[1] = deque(["а", "б", "в"], maxlen=history.HISTORY_LIMIT)
        message = IntentMessage("перескажи")
        llm = FakeLLM(answer="выжимка")
        asyncio.run(apply_intents(message, llm, self.config, True, False))
        self.assertTrue(any(message.edited.startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("3 сообщения:", message.edited)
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

    def test_remember_saves_fact_and_confirms(self):
        message = IntentMessage("запомни, что я люблю кофе")
        llm = FakeLLM(answer="ок")
        asyncio.run(apply_intents(message, llm, self.config, False, False, True))
        self.assertEqual(storage.get_user_facts(self.db, 42), ["я люблю кофе"])
        self.assertIn("Запомнил", message.answers[0])
        self.assertIn("я люблю кофе", message.answers[0])
        self.assertEqual(llm.calls, 0)

    def test_remember_without_fact_asks_to_clarify(self):
        message = IntentMessage("запомни")
        llm = FakeLLM(answer="ок")
        asyncio.run(apply_intents(message, llm, self.config, False, False, True))
        self.assertEqual(storage.get_user_facts(self.db, 42), [])
        self.assertIn("Что запомнить", message.answers[0])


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
        self.assertEqual(message.edited, "отвечаю")

    def test_intent_logged_to_db(self):
        message = IntentMessage("стань мудрее")
        llm = FakeLLM(answer="ок")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "стань мудрее")

    def test_needs_context_detects_anaphora(self):
        self.assertTrue(needs_context("а ты сам?"))
        self.assertTrue(needs_context("а сколько это стоит?"))
        self.assertTrue(needs_context("он там был?"))
        self.assertFalse(needs_context("придумай стишок про Леху"))
        self.assertFalse(needs_context("😍"))
        self.assertFalse(needs_context("дай совет"))
        self.assertFalse(needs_context("сообщение в окно"))

    def test_needs_context_detects_continuation(self):
        self.assertTrue(needs_context("А теперь с Евгений Березин"))
        self.assertTrue(needs_context("а теперь про пса"))
        self.assertTrue(needs_context("ещё раз, но короче"))
        self.assertTrue(needs_context("продолжи"))
        self.assertTrue(needs_context("продолжим"))
        self.assertTrue(needs_context("то же самое, но для Лёши"))
        self.assertTrue(needs_context("аналогично"))
        self.assertTrue(needs_context("повтори предыдущее"))
        self.assertTrue(needs_context("давай ещё"))
        self.assertTrue(needs_context("в том же духе"))
        self.assertTrue(needs_context("как в прошлый раз"))
        self.assertTrue(needs_context("по аналогии"))
        self.assertTrue(needs_context("сгенерируй ещё пять"))
        self.assertFalse(needs_context("сгенерируй 100 имён со словом Леха"))

    def test_group_self_contained_answer_has_no_context(self):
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
        message = IntentMessage("@orakul_bot придумай стишок", chat_type="supergroup")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        content = llm.last_user_content
        self.assertEqual(content, "@orakul_bot придумай стишок")
        self.assertNotIn("Василий", content)

    def test_group_anaphoric_answer_gets_context(self):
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
        self.assertIn("Александр В: да", content)
        self.assertIn("ещё старое", content)
        self.assertIn("@orakul_bot а ты сам?", content)
        self.assertIn("Ответь на последнее сообщение", content)
        self.assertNotIn("очень старое сообщение", content)

    def test_private_self_contained_answer_has_no_context(self):
        history.CHAT_HISTORY[1] = deque(["старое сообщение"], maxlen=history.HISTORY_LIMIT)
        message = IntentMessage("привет")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertEqual(llm.last_user_content, "привет")

    def test_private_anaphoric_answer_gets_context(self):
        history.CHAT_HISTORY[1] = deque(
            ["кофе стоит 200", "а норм"],
            maxlen=history.HISTORY_LIMIT,
        )
        message = IntentMessage("а сколько это стоит?")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        content = llm.last_user_content
        self.assertIn("кофе стоит 200", content)
        self.assertIn("а сколько это стоит?", content)
        self.assertIn("Ответь на последнее сообщение", content)

    def test_remember_intent_saves_fact_without_llm(self):
        message = IntentMessage("запомни, что я не люблю понедельники")
        llm = FakeLLM(answer="ок")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertEqual(storage.get_user_facts(self.db, 42), ["я не люблю понедельники"])
        self.assertIn("Запомнил", message.answers[0])
        self.assertEqual(llm.calls, 0)
        self.assertIsNone(history.history_text(1, 100))

    def test_facts_injected_into_system_prompt(self):
        storage.add_user_fact(self.db, user_id=42, fact="люблю кофе")
        message = IntentMessage("как дела?")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertIn("Что ты знаешь о собеседнике", llm.last_system_content)
        self.assertIn("люблю кофе", llm.last_system_content)

    def test_without_facts_no_block_in_prompt(self):
        message = IntentMessage("привет")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertNotIn("Что ты знаешь о собеседнике", llm.last_system_content)


class MemoryCommandsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "memory.db")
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

    def test_remember_command_saves_fact(self):
        message = IntentMessage("/запомни не люблю понедельники")
        asyncio.run(on_remember(message, self.config))
        self.assertEqual(storage.get_user_facts(self.db, 42), ["не люблю понедельники"])
        self.assertIn("Запомнил", message.answers[0])

    def test_remember_latin_alias(self):
        message = IntentMessage("/remember кофе по утрам")
        asyncio.run(on_remember(message, self.config))
        self.assertEqual(storage.get_user_facts(self.db, 42), ["кофе по утрам"])

    def test_remember_without_args_asks_format(self):
        message = IntentMessage("/запомни")
        asyncio.run(on_remember(message, self.config))
        self.assertIn("Формат", message.answers[0])
        self.assertEqual(storage.get_user_facts(self.db, 42), [])

    def test_facts_command_lists_facts(self):
        storage.add_user_fact(self.db, user_id=42, fact="первый")
        storage.add_user_fact(self.db, user_id=42, fact="второй")
        message = IntentMessage("/факты")
        asyncio.run(on_facts(message, self.config))
        self.assertIn("первый", message.answers[0])
        self.assertIn("второй", message.answers[0])
        self.assertIn("Стереть", message.answers[0])

    def test_facts_command_empty_memory(self):
        message = IntentMessage("/факты")
        asyncio.run(on_facts(message, self.config))
        self.assertIn("Пусто", message.answers[0])

    def test_forget_command_clears_memory(self):
        storage.add_user_fact(self.db, user_id=42, fact="один")
        storage.add_user_fact(self.db, user_id=42, fact="два")
        message = IntentMessage("/забыть")
        asyncio.run(on_forget(message, self.config))
        self.assertEqual(storage.get_user_facts(self.db, 42), [])
        self.assertIn("Забыл 2 факта", message.answers[0])

    def test_forget_command_empty_memory(self):
        message = IntentMessage("/забыть")
        asyncio.run(on_forget(message, self.config))
        self.assertIn("Стирать нечего", message.answers[0])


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
        self.assertTrue(any(message.edited.startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("2 сообщения:", message.edited)
        self.assertEqual(llm.last_user_content, "а\nб")

    def test_sum_text_argument_gets_intro_without_count(self):
        message = IntentMessage("/sum вот текст")
        llm = FakeLLM(answer="выжимка")
        asyncio.run(on_summarize(message, llm, self.config))
        self.assertTrue(any(message.edited.startswith(i) for i in SUMMARY_INTROS))
        self.assertIn("выжимка", message.edited)
        self.assertEqual(llm.last_user_content, "вот текст")


class PredictionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "predict.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        self.orig_history_path = history.HISTORY_PATH
        history.HISTORY_PATH = Path(self.tmp.name) / "chat_history.json"
        history.CHAT_HISTORY.clear()
        RESPONSE_CACHE.clear()
        PREDICTION_CACHE.clear()

    def tearDown(self):
        history.HISTORY_PATH = self.orig_history_path
        history.CHAT_HISTORY.clear()
        RESPONSE_CACHE.clear()
        PREDICTION_CACHE.clear()
        self.tmp.cleanup()

    def test_predict_answers_once_per_day(self):
        llm = FakeLLM(answer="Сегодня судьба подбросит тебе кофе.")
        first = IntentMessage("/предсказание")
        asyncio.run(on_predict(first, llm, self.config))
        second = IntentMessage("/предсказание")
        asyncio.run(on_predict(second, llm, self.config))
        self.assertEqual(llm.calls, 1)
        self.assertEqual(second.answers, [first.edited])

    def test_prediction_cache_is_per_day(self):
        llm = FakeLLM(answer="прогноз дня")
        first = IntentMessage("/предсказание")
        asyncio.run(on_predict(first, llm, self.config))
        self.assertEqual(llm.calls, 1)

        real_date = handlers.date

        class OtherDay:
            @staticmethod
            def today():
                return real_date(2000, 2, 1)

        handlers.date = OtherDay
        try:
            RESPONSE_CACHE.clear()
            second = IntentMessage("/предсказание")
            asyncio.run(on_predict(second, llm, self.config))
            self.assertEqual(llm.calls, 2)
        finally:
            handlers.date = real_date

    def test_predict_injects_facts(self):
        storage.add_user_fact(self.db, user_id=42, fact="не любит понедельники")
        message = IntentMessage("/предсказание")
        llm = FakeLLM(answer="прогноз")
        asyncio.run(on_predict(message, llm, self.config))
        self.assertIn("не любит понедельники", llm.last_system_content)
        self.assertEqual(llm.last_user_content, "Предскажи на сегодня.")

    def test_predict_error_is_not_cached(self):
        llm = FakeLLM(error=LLMError("туманы пророчеств иссякли"))
        first = IntentMessage("/предсказание")
        asyncio.run(on_predict(first, llm, self.config))
        self.assertIn("туманы", first.answers[0])
        self.assertEqual(len(PREDICTION_CACHE), 0)
        llm._error = None
        llm._answer = "теперь прогноз"
        second = IntentMessage("/предсказание")
        asyncio.run(on_predict(second, llm, self.config))
        self.assertEqual(second.edited, "теперь прогноз")
        self.assertEqual(llm.calls, 1)


class ReflectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "reflect.db")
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

    def test_deep_question_uses_reflect_prompt(self):
        message = IntentMessage("в чём смысл жизни")
        llm = FakeLLM(answer="🤔 Размышляю: …")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertIn("Размышляю", llm.last_system_content)
        self.assertEqual(llm.last_temperature, 0.5)

    def test_explicit_podumay_in_free_text_reflects(self):
        message = IntentMessage("подумай вслух про любовь")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertIn("Размышляю", llm.last_system_content)

    def test_question_without_je_still_reflects(self):
        message = IntentMessage("в чем смысл жишн")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertIn("Размышляю", llm.last_system_content)

    def test_factual_question_uses_answer_prompt(self):
        message = IntentMessage("сколько стоит кофе")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertNotIn("Размышляю", llm.last_system_content)
        default_temp = wisdom.WISDOM_LEVELS[wisdom.DEFAULT_LEVEL]["temperature"]
        self.assertEqual(llm.last_temperature, default_temp)

    def test_deep_level_does_not_force_reflection(self):
        wisdom.set_level(42, "глубокий")
        message = IntentMessage("как дела")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertNotIn("Размышляю", llm.last_system_content)
        level = wisdom.WISDOM_LEVELS["глубокий"]
        self.assertIn(level["tone"], llm.last_system_content)

    def test_reflection_injects_facts(self):
        storage.add_user_fact(self.db, user_id=42, fact="любит кофе")
        message = IntentMessage("в чём смысл бытия")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_plain_text(message, llm, self.config, me_id=7, me_username="orakul_bot"))
        self.assertIn("любит кофе", llm.last_system_content)

    def test_think_command_uses_reflect_prompt(self):
        message = IntentMessage("/подумай о чём бы ты подумал")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_think(message, llm, self.config))
        self.assertIn("Размышляю", llm.last_system_content)
        self.assertEqual(llm.last_user_content, "о чём бы ты подумал")

    def test_think_command_without_question_asks(self):
        message = IntentMessage("/подумай")
        llm = FakeLLM(answer="ответ")
        asyncio.run(on_think(message, llm, self.config))
        self.assertIn("Над чем размышлять", message.answers[0])
        self.assertEqual(llm.calls, 0)


class OnStartQuickRepliesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "start.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, chat_type):
        message = IntentMessage(text="/start", chat_type=chat_type)
        asyncio.run(on_start(message, self.config))
        return message

    def test_private_gets_quick_replies_keyboard(self):
        message = self._run("private")
        markup = message.last_reply_markup
        self.assertIsNotNone(markup)
        buttons = [button.text for row in markup.keyboard for button in row]
        self.assertEqual(buttons, ["/predict", "/sum", "/games", "/wisdom"])

    def test_group_gets_no_keyboard(self):
        message = self._run("supergroup")
        self.assertIsNone(message.last_reply_markup)


class FakeRetryCallback:
    def __init__(self, message):
        self.data = "retry"
        self.from_user = SimpleNamespace(id=42, username="vasin", full_name="Александр В")
        self.message = message
        self.answers = []

    async def answer(self, text=None):
        self.answers.append(text)


class OnRetryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "retry.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        RETRY_STORE.clear()
        RESPONSE_CACHE.clear()

    def tearDown(self):
        RETRY_STORE.clear()
        RESPONSE_CACHE.clear()
        self.tmp.cleanup()

    def test_retry_reruns_saved_request(self):
        save_retry_request(1, RetryRequest("старый вопрос", ANSWER_SYSTEM, 0.6, ""))
        message = IntentMessage(text="⚡ Модель не ответила")
        callback = FakeRetryCallback(message)
        llm = FakeLLM(answer="новый ответ")
        asyncio.run(on_retry(callback, llm, self.config))
        self.assertEqual(llm.last_user_content, "старый вопрос")
        self.assertEqual(llm.last_temperature, 0.6)
        self.assertEqual(message.edited, "новый ответ")

    def test_retry_without_saved_request_answers_fallback(self):
        message = IntentMessage(text="⚡ Модель не ответила")
        callback = FakeRetryCallback(message)
        llm = FakeLLM(answer="не должен вызываться")
        asyncio.run(on_retry(callback, llm, self.config))
        self.assertEqual(llm.calls, 0)
        self.assertIn("Повтор недоступен", callback.answers[0])


if __name__ == "__main__":
    unittest.main()