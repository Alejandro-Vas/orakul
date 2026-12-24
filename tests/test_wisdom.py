"""Тесты мудрости: apply_wisdom, пер-юзер хранение, команда /wisdom, кнопки выбора."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bot import wisdom
from bot.handlers import on_wisdom, on_wisdom_callback
from orakul import storage
from tests.test_ask_llm import FakeMessage, make_config


class ApplyWisdomTest(unittest.TestCase):
    def setUp(self):
        wisdom.USER_WISDOM.clear()

    def tearDown(self):
        wisdom.USER_WISDOM.clear()

    def test_unknown_user_gets_default_level(self):
        prompt, temperature = wisdom.apply_wisdom(999, "БАЗА")
        self.assertEqual(prompt, "БАЗА")
        default_temperature = wisdom.WISDOM_LEVELS[wisdom.DEFAULT_LEVEL]["temperature"]
        self.assertEqual(temperature, default_temperature)

    def test_default_level_keeps_base_prompt(self):
        wisdom.USER_WISDOM[42] = "сбалансированный"
        prompt, _temperature = wisdom.apply_wisdom(42, "БАЗА")
        self.assertEqual(prompt, "БАЗА")

    def test_level_appends_tone_and_sets_temperature(self):
        wisdom.USER_WISDOM[42] = "глубокий"
        prompt, temperature = wisdom.apply_wisdom(42, "БАЗА")
        level = wisdom.WISDOM_LEVELS["глубокий"]
        self.assertEqual(prompt, f"БАЗА\n{level['tone']}")
        self.assertEqual(temperature, level["temperature"])


class WisdomStorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = wisdom.WISDOM_PATH
        wisdom.WISDOM_PATH = Path(self.tmp.name) / "wisdom.json"
        wisdom.USER_WISDOM.clear()

    def tearDown(self):
        wisdom.WISDOM_PATH = self.original_path
        wisdom.USER_WISDOM.clear()
        self.tmp.cleanup()

    def test_set_level_persists_and_reloads(self):
        wisdom.set_level(42, "глубокий")
        wisdom.USER_WISDOM.clear()
        wisdom.load_wisdom()
        self.assertEqual(wisdom.get_level(42), "глубокий")

    def test_load_ignores_unknown_level(self):
        wisdom.WISDOM_PATH.write_text('{"42": "хаотичный"}', encoding="utf-8")
        wisdom.load_wisdom()
        self.assertEqual(wisdom.get_level(42), wisdom.DEFAULT_LEVEL)


class OnWisdomCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = wisdom.WISDOM_PATH
        wisdom.WISDOM_PATH = Path(self.tmp.name) / "wisdom.json"
        wisdom.USER_WISDOM.clear()
        self.db = str(Path(self.tmp.name) / "wisdom.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)

    def tearDown(self):
        wisdom.WISDOM_PATH = self.original_path
        wisdom.USER_WISDOM.clear()
        self.tmp.cleanup()

    def _run(self, text):
        message = FakeMessage()
        message.text = text
        asyncio.run(on_wisdom(message, self.config))
        return message

    def test_no_args_shows_current_level(self):
        message = self._run("/wisdom")
        self.assertIn(wisdom.DEFAULT_LEVEL, message.answers[0])

    def test_no_args_offers_keyboard_with_all_levels(self):
        message = self._run("/wisdom")
        button_texts = [
            button.text
            for row in message.last_reply_markup.inline_keyboard
            for button in row
        ]
        self.assertEqual(button_texts, list(wisdom.WISDOM_LEVELS))

    def test_sets_known_level(self):
        message = self._run("/wisdom глубокий")
        self.assertEqual(wisdom.get_level(42), "глубокий")
        self.assertIn("глубокий", message.answers[0])

    def test_unknown_level_is_rejected(self):
        message = self._run("/wisdom хаотичный")
        self.assertEqual(wisdom.get_level(42), wisdom.DEFAULT_LEVEL)
        self.assertIn("хаотичный", message.answers[0])


class StepUpWisdomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = wisdom.WISDOM_PATH
        wisdom.WISDOM_PATH = Path(self.tmp.name) / "wisdom.json"
        wisdom.USER_WISDOM.clear()

    def tearDown(self):
        wisdom.WISDOM_PATH = self.original_path
        wisdom.USER_WISDOM.clear()
        self.tmp.cleanup()

    def test_steps_up_from_default(self):
        wisdom.step_up(42)
        self.assertEqual(wisdom.get_level(42), "глубокий")

    def test_steps_up_from_lowest(self):
        wisdom.USER_WISDOM[42] = "игривый"
        wisdom.step_up(42)
        self.assertEqual(wisdom.get_level(42), "сбалансированный")

    def test_stays_at_top(self):
        wisdom.USER_WISDOM[42] = "глубокий"
        wisdom.step_up(42)
        self.assertEqual(wisdom.get_level(42), "глубокий")


class FakeCallbackQuery:
    def __init__(self, data):
        self.data = data
        self.from_user = SimpleNamespace(id=42, username="vasin", full_name="Александр В")
        self.message = FakeMessage()
        self.answers = []

    async def answer(self, text=None):
        self.answers.append(text)


class OnWisdomCallbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_path = wisdom.WISDOM_PATH
        wisdom.WISDOM_PATH = Path(self.tmp.name) / "wisdom.json"
        wisdom.USER_WISDOM.clear()

    def tearDown(self):
        wisdom.WISDOM_PATH = self.original_path
        wisdom.USER_WISDOM.clear()
        self.tmp.cleanup()

    def _run(self, data):
        callback = FakeCallbackQuery(data)
        asyncio.run(on_wisdom_callback(callback))
        return callback

    def test_valid_level_is_set_and_message_edited(self):
        callback = self._run("wisdom:глубокий")
        self.assertEqual(wisdom.get_level(42), "глубокий")
        self.assertIn("глубокий", callback.message.edited)

    def test_unknown_level_rejected_without_change(self):
        callback = self._run("wisdom:хаотичный")
        self.assertEqual(wisdom.get_level(42), wisdom.DEFAULT_LEVEL)
        self.assertIn("Такой мудрости нет", callback.answers[0])
        self.assertIsNone(callback.message.edited)

    def test_missing_data_is_safe(self):
        callback = self._run("")
        self.assertEqual(wisdom.get_level(42), wisdom.DEFAULT_LEVEL)
        self.assertIn("Такой мудрости нет", callback.answers[0])


if __name__ == "__main__":
    unittest.main()