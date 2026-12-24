"""Тесты хендлеров: parse_sum_command."""
import unittest
from types import SimpleNamespace

from bot.handlers import SUM_MAX, parse_sum_command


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