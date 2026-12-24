"""Тесты хендлеров: clean_answer, history_text, parse_sum_command."""
import unittest
from collections import deque
from types import SimpleNamespace

from bot.handlers import (
    CHAT_HISTORY,
    HISTORY_LIMIT,
    SUM_MAX,
    clean_answer,
    history_text,
    parse_sum_command,
)


class CleanAnswerTest(unittest.TestCase):
    def test_strips_bold_markers(self):
        self.assertEqual(clean_answer("**bold** text"), "bold text")

    def test_strips_bullet_markers(self):
        self.assertEqual(clean_answer("*   item"), "item")
        self.assertEqual(clean_answer("- item"), "item")
        self.assertEqual(clean_answer("• item"), "item")

    def test_strips_numbered_markers(self):
        self.assertEqual(clean_answer("1. item"), "item")
        self.assertEqual(clean_answer("2) item"), "item")

    def test_strips_section_labels(self):
        self.assertEqual(clean_answer("Итог: вывод"), "вывод")
        self.assertEqual(clean_answer("Вывод: факт"), "факт")
        self.assertEqual(clean_answer("Тезисы: пункты"), "пункты")

    def test_keeps_inline_label_content(self):
        self.assertEqual(
            clean_answer("Голова как трамплин: режим"), "Голова как трамплин: режим"
        )

    def test_collapses_blank_lines(self):
        self.assertEqual(clean_answer("a\n\n\n\nb"), "a\n\nb")

    def test_empty_and_none(self):
        self.assertEqual(clean_answer(""), "")
        self.assertIsNone(clean_answer(None))


class HistoryTextTest(unittest.TestCase):
    def setUp(self):
        CHAT_HISTORY.clear()

    def tearDown(self):
        CHAT_HISTORY.clear()

    def test_returns_last_n_lines(self):
        CHAT_HISTORY[7] = deque([f"m{i}" for i in range(10)], maxlen=HISTORY_LIMIT)
        self.assertEqual(history_text(7, 3), "m7\nm8\nm9")

    def test_limit_larger_than_history(self):
        CHAT_HISTORY[7] = deque(["a", "b"], maxlen=HISTORY_LIMIT)
        self.assertEqual(history_text(7, 100), "a\nb")

    def test_missing_chat_returns_none(self):
        self.assertIsNone(history_text(999, 10))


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


if __name__ == "__main__":
    unittest.main()