"""Тесты истории чатов: history_text и пропуск дублей в add_to_history."""
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

from bot import history
from bot.history import CHAT_HISTORY, HISTORY_LIMIT, add_to_history, history_text


def make_message(text, full_name="Вася", chat_id=7):
    return SimpleNamespace(
        text=text,
        from_user=SimpleNamespace(full_name=full_name),
        chat=SimpleNamespace(id=chat_id),
    )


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


class AddToHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_path = history.HISTORY_PATH
        history.HISTORY_PATH = Path(self.tmp.name) / "chat_history.json"
        CHAT_HISTORY.clear()

    def tearDown(self):
        history.HISTORY_PATH = self.orig_path
        CHAT_HISTORY.clear()
        self.tmp.cleanup()

    def test_appends_author_line(self):
        add_to_history(make_message("привет"))
        self.assertEqual(history_text(7, 10), "Вася: привет")

    def test_skips_consecutive_duplicates(self):
        add_to_history(make_message("хуй"))
        add_to_history(make_message("хуй"))
        add_to_history(make_message("хуй"))
        self.assertEqual(history_text(7, 10), "Вася: хуй")

    def test_duplicate_after_other_message_is_kept(self):
        add_to_history(make_message("да"))
        add_to_history(make_message("нет"))
        add_to_history(make_message("да"))
        self.assertEqual(history_text(7, 10), "Вася: да\nВася: нет\nВася: да")

    def test_same_text_different_author_is_kept(self):
        add_to_history(make_message("да", full_name="Вася"))
        add_to_history(make_message("да", full_name="Петя"))
        self.assertEqual(history_text(7, 10), "Вася: да\nПетя: да")

    def test_message_without_text_ignored(self):
        add_to_history(SimpleNamespace(
            text=None,
            from_user=SimpleNamespace(full_name="Вася"),
            chat=SimpleNamespace(id=7),
        ))
        self.assertIsNone(history_text(7, 10))

    def test_save_writes_valid_json(self):
        import json

        add_to_history(make_message("привет"))
        payload = json.loads(history.HISTORY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(payload["7"], ["Вася: привет"])

    def test_save_leaves_no_temp_file(self):
        add_to_history(make_message("привет"))
        leftovers = [p for p in Path(self.tmp.name).iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()