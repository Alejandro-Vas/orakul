"""Тесты истории чатов: history_text."""
import unittest
from collections import deque

from bot.history import CHAT_HISTORY, HISTORY_LIMIT, history_text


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


if __name__ == "__main__":
    unittest.main()