"""Тесты истории чатов: history_text, пропуск дублей в add_to_history и отбор по вопросу."""
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

from bot import history
from bot.history import (
    CHAT_HISTORY,
    HISTORY_LIMIT,
    add_to_history,
    history_text,
    relevant_history,
)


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


class RelevantHistoryTest(unittest.TestCase):
    def setUp(self):
        CHAT_HISTORY.clear()

    def tearDown(self):
        CHAT_HISTORY.clear()

    def test_picks_matching_lines_with_neighbors(self):
        CHAT_HISTORY[7] = deque([
            "Леха: привет",
            "Аня: привет",
            "Серёга: стейджинг опять упал",
            "Леха: опять?",
            "Серёга: кривой скрипт",
            "Аня: ок",
            "Леха: всем пока",
        ], maxlen=HISTORY_LIMIT)
        fragment = relevant_history(7, "что было со стейджингом")
        self.assertIsNotNone(fragment)
        self.assertIn("стейджинг опять упал", fragment)
        self.assertIn("кривой скрипт", fragment)
        self.assertIn("привет", fragment)
        self.assertNotIn("всем пока", fragment)

    def test_morphology_prefix_match(self):
        CHAT_HISTORY[7] = deque(["Вася: починил скрипт"], maxlen=HISTORY_LIMIT)
        fragment = relevant_history(7, "что сделали со скриптом")
        self.assertIn("починил скрипт", fragment)

    def test_no_matches_falls_back_to_recent(self):
        CHAT_HISTORY[7] = deque([f"msg{i}" for i in range(20)], maxlen=HISTORY_LIMIT)
        fragment = relevant_history(7, "котики")
        self.assertEqual(fragment, "\n".join(f"msg{i}" for i in range(5, 20)))

    def test_missing_chat_returns_none(self):
        self.assertIsNone(relevant_history(999, "что обсудили"))

    def test_caps_to_max_chars(self):
        CHAT_HISTORY[7] = deque(["x" * 100] * 50, maxlen=HISTORY_LIMIT)
        original = history.ASK_MAX_CHARS
        history.ASK_MAX_CHARS = 250
        try:
            fragment = relevant_history(7, "котики")
        finally:
            history.ASK_MAX_CHARS = original
        self.assertLessEqual(len(fragment), 250)


if __name__ == "__main__":
    unittest.main()