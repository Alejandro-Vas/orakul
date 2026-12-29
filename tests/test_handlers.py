"""Тесты хендлеров: parse_sum_command и интро суммаризации."""
import unittest
from types import SimpleNamespace

from bot.handlers import SUM_MAX, parse_sum_command
from bot.telegram_ui import feedback_keyboard, parse_feedback_data
from bot.text_utils import (
    MAX_FACTS_IN_PROMPT,
    SUMMARY_INTROS,
    facts_block,
    facts_word,
    messages_word,
    summary_prefix,
)


class ParseSumCommandTest(unittest.TestCase):
    def test_plain_sum_returns_nothing(self):
        msg = SimpleNamespace(text="/sum", reply_to_message=None)
        self.assertEqual(parse_sum_command(msg), (None, None))

    def test_count_argument(self):
        msg = SimpleNamespace(text="/sum 500", reply_to_message=None)
        self.assertEqual(parse_sum_command(msg), (None, 500))

    def test_count_clamped_to_max(self):
        msg = SimpleNamespace(text="/sum 5000", reply_to_message=None)
        self.assertEqual(parse_sum_command(msg), (None, SUM_MAX))

    def test_count_zero_clamped_to_one(self):
        msg = SimpleNamespace(text="/sum 0", reply_to_message=None)
        self.assertEqual(parse_sum_command(msg), (None, 1))

    def test_text_argument(self):
        msg = SimpleNamespace(text="/sum какой-то текст", reply_to_message=None)
        self.assertEqual(parse_sum_command(msg), ("какой-то текст", None))

    def test_reply_to_message_takes_priority(self):
        replied = SimpleNamespace(text="исходный текст")
        msg = SimpleNamespace(text="/sum 500", reply_to_message=replied)
        self.assertEqual(parse_sum_command(msg), ("исходный текст", None))


class SummaryIntroTest(unittest.TestCase):
    def test_plural_one(self):
        self.assertEqual(messages_word(1), "сообщение")
        self.assertEqual(messages_word(21), "сообщение")
        self.assertEqual(messages_word(101), "сообщение")

    def test_plural_few(self):
        self.assertEqual(messages_word(2), "сообщения")
        self.assertEqual(messages_word(3), "сообщения")
        self.assertEqual(messages_word(121), "сообщение")

    def test_plural_many(self):
        self.assertEqual(messages_word(0), "сообщений")
        self.assertEqual(messages_word(5), "сообщений")
        self.assertEqual(messages_word(11), "сообщений")
        self.assertEqual(messages_word(100), "сообщений")

    def test_prefix_without_count_still_signals_summary(self):
        prefix = summary_prefix(None)
        intro = next(i for i in SUMMARY_INTROS if prefix.startswith(i))
        self.assertIn(intro, SUMMARY_INTROS)
        self.assertTrue(prefix.endswith(":\n\n"))
        self.assertNotIn("—", prefix)

    def test_prefix_signals_summary_and_count(self):
        for count in (1, 3, 42, 100):
            prefix = summary_prefix(count)
            intro = next(i for i in SUMMARY_INTROS if prefix.startswith(i))
            self.assertIn(f"{count} {messages_word(count)}:", prefix)
            self.assertTrue(prefix.endswith(":\n\n"))
            self.assertIn(intro, SUMMARY_INTROS)


class FactsWordTest(unittest.TestCase):
    def test_plural_one(self):
        self.assertEqual(facts_word(1), "факт")
        self.assertEqual(facts_word(21), "факт")
        self.assertEqual(facts_word(101), "факт")

    def test_plural_few(self):
        self.assertEqual(facts_word(2), "факта")
        self.assertEqual(facts_word(3), "факта")
        self.assertEqual(facts_word(122), "факта")

    def test_plural_many(self):
        self.assertEqual(facts_word(0), "фактов")
        self.assertEqual(facts_word(5), "фактов")
        self.assertEqual(facts_word(11), "фактов")
        self.assertEqual(facts_word(111), "фактов")


class FactsBlockTest(unittest.TestCase):
    def test_empty_facts_gives_empty_block(self):
        self.assertEqual(facts_block([]), "")

    def test_block_lists_facts(self):
        block = facts_block(["факт один", "факт два"])
        self.assertIn("Что ты знаешь о собеседнике", block)
        self.assertIn("- факт один", block)
        self.assertIn("- факт два", block)

    def test_block_respects_limit(self):
        facts = [f"факт-{i}" for i in range(MAX_FACTS_IN_PROMPT + 5)]
        block = facts_block(facts)
        self.assertEqual(block.count("- факт-"), MAX_FACTS_IN_PROMPT)
        self.assertNotIn(f"факт-{MAX_FACTS_IN_PROMPT}", block)


class FeedbackDataTest(unittest.TestCase):
    def test_parses_valid_data(self):
        self.assertEqual(parse_feedback_data("fb:up:123"), ("up", 123))
        self.assertEqual(parse_feedback_data("fb:down:7"), ("down", 7))

    def test_rejects_broken_data(self):
        broken = ("fb:sideways:1", "fb:up:abc", "up:123", "fb:up", "fb:up:1:2", "", "fb::5")
        for data in broken:
            self.assertIsNone(parse_feedback_data(data))


class FeedbackKeyboardTest(unittest.TestCase):
    def test_keyboard_has_up_and_down_buttons(self):
        markup = feedback_keyboard(55)
        buttons = markup.inline_keyboard[0]
        self.assertEqual([b.callback_data for b in buttons], ["fb:up:55", "fb:down:55"])


if __name__ == "__main__":
    unittest.main()