"""Тесты фоновой охоты за фактами: парсинг, дедупликация, отбор сообщений, кап."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from bot.fact_hunter import (
    FACTS_CAP,
    active_user_ids,
    collect_messages,
    hunt_user,
    parse_facts,
)


class ParseFactsTest(unittest.TestCase):
    def test_strips_markers_and_blank_lines(self):
        raw = "- имя — Алёша\n\n1. город — Сочи\n• работа — фронтенд\n"
        self.assertEqual(
            parse_facts(raw, []),
            ["имя — Алёша", "город — Сочи", "работа — фронтенд"],
        )

    def test_empty_answer_yields_nothing(self):
        self.assertEqual(parse_facts("пусто", []), [])
        self.assertEqual(parse_facts("  пусто  \n", []), [])
        self.assertEqual(parse_facts("", []), [])

    def test_dedupes_against_known(self):
        known = ["живёт в Сочи", "работает фронтендером"]
        raw = "Живёт в Сочи\nлюбит котов и собак\n"
        self.assertEqual(parse_facts(raw, known), ["любит котов и собак"])

    def test_containment_dedupe(self):
        known = ["Алёша работает фронтендером в Сочи"]
        self.assertEqual(parse_facts("Алёша работает", known), [])

    def test_short_word_not_treated_as_substring(self):
        self.assertEqual(parse_facts("написал код", ["код"]), ["написал код"])

    def test_dedupes_within_answer(self):
        raw = "новый проект\nновый проект\n"
        self.assertEqual(parse_facts(raw, []), ["новый проект"])


class FactsDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "bot.db")
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE user_facts "
            "(id INTEGER PRIMARY KEY, user_id INTEGER, fact TEXT, created_at REAL)"
        )
        conn.execute(
            "CREATE TABLE events "
            "(id INTEGER PRIMARY KEY, direction TEXT, user_id INTEGER, text TEXT)"
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()


class HuntUserCapTest(FactsDbTest):
    async def test_cap_skips_llm_call(self):
        conn = sqlite3.connect(self.db_path)
        conn.executemany(
            "INSERT INTO user_facts (user_id, fact, created_at) VALUES (1, ?, 0)",
            [(f"факт {i}",) for i in range(FACTS_CAP)],
        )
        conn.commit()
        conn.close()

        class ExplodingLLM:
            async def chat(self, **kwargs):
                raise AssertionError("LLM не должен вызываться при заполненном капе")

        result = await hunt_user(ExplodingLLM(), self.db_path, 1)
        self.assertEqual(result, [])

    async def test_no_messages_skips_llm_call(self):
        class ExplodingLLM:
            async def chat(self, **kwargs):
                raise AssertionError("LLM не должен вызываться без сообщений")

        result = await hunt_user(ExplodingLLM(), self.db_path, 1)
        self.assertEqual(result, [])


class EventsDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "events.db")
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE events "
            "(id INTEGER PRIMARY KEY, direction TEXT, user_id INTEGER, text TEXT)"
        )
        rows = [
            ("in", 1, "первое"),
            ("in", 1, ""),
            ("in", 1, None),
            ("out", 1, "ответ бота"),
            ("in", 1, "третье"),
            ("in", 2, "чужое"),
        ]
        conn.executemany(
            "INSERT INTO events (direction, user_id, text) VALUES (?, ?, ?)", rows
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_collect_filters_and_orders(self):
        self.assertEqual(collect_messages(self.db_path, 1), "первое\nтретье")

    def test_collect_limit_takes_recent(self):
        conn = sqlite3.connect(self.db_path)
        conn.executemany(
            "INSERT INTO events (direction, user_id, text) VALUES ('in', 3, ?)",
            [(f"m{i}",) for i in range(5)],
        )
        conn.commit()
        conn.close()
        self.assertEqual(collect_messages(self.db_path, 3, limit=2), "m3\nm4")

    def test_active_user_ids_excludes_null_and_orders_by_recency(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO events (direction, user_id, text) VALUES ('in', NULL, 'анон')"
        )
        conn.commit()
        conn.close()
        self.assertEqual(active_user_ids(self.db_path), [2, 1])


if __name__ == "__main__":
    unittest.main()