"""Тесты фоновой охоты за фактами: парсинг, дедупликация, отбор сообщений, кап, гейты."""
import asyncio
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from bot.fact_hunter import (
    FACTS_CAP,
    active_user_ids,
    bot_is_idle,
    candidate_user_ids,
    collect_messages,
    hunt_all,
    hunt_user,
    parse_facts,
)
from orakul import storage
from orakul.config import Config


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

    def test_drops_third_person_framing(self):
        raw = "Автор имеет имя Евгений Березин\nПользователь использует сарказм\nгород — Сочи\n"
        self.assertEqual(parse_facts(raw, []), ["город — Сочи"])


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


class HuntGatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "bot.db")
        storage.init_db(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def _add_incoming(self, user_id, ts):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO events (ts, direction, user_id, chat_id, text) "
            "VALUES (?, 'in', ?, 1, 'сообщение')",
            (ts, user_id),
        )
        conn.commit()
        conn.close()

    def test_idle_when_no_incoming(self):
        self.assertTrue(bot_is_idle(self.db_path, 10))

    def test_not_idle_right_after_message(self):
        self._add_incoming(1, time.time())
        self.assertFalse(bot_is_idle(self.db_path, 10))

    def test_idle_after_long_quiet(self):
        self._add_incoming(1, time.time() - 3600)
        self.assertTrue(bot_is_idle(self.db_path, 10))

    def test_candidate_first_run_takes_all_active(self):
        self._add_incoming(1, time.time())
        self._add_incoming(2, time.time())
        self.assertEqual(sorted(candidate_user_ids(self.db_path)), [1, 2])

    def test_candidate_since_last_hunt_filters_old(self):
        now = time.time()
        self._add_incoming(1, now - 100)
        self._add_incoming(2, now)
        storage.set_last_hunt_ts(self.db_path, now - 50)
        self.assertEqual(candidate_user_ids(self.db_path), [2])

    def _config(self):
        return Config(
            bot_token=None,
            llm_base_url="http://127.0.0.1:9",
            llm_model="m",
            llm_timeout=1.0,
            max_input_chars=100,
            max_concurrent_updates=1,
            rate_limit_seconds=1.0,
            rate_limit_burst=1,
            db_path=self.db_path,
            dashboard_password=None,
            dashboard_secret=None,
            dashboard_host="127.0.0.1",
            dashboard_port=1,
        )

    def test_hunt_all_advances_watermark(self):
        self._add_incoming(1, time.time())

        class FakeLLM:
            def __init__(self, **kwargs):
                pass

            async def chat(self, **kwargs):
                return "пусто"

        with patch("bot.fact_hunter.LLMClient", FakeLLM):
            results = asyncio.run(hunt_all(self._config()))
        self.assertEqual(results, {1: []})
        self.assertIsNotNone(storage.get_last_hunt_ts(self.db_path))

    def test_hunt_all_users_ignores_watermark(self):
        now = time.time()
        self._add_incoming(1, now - 3600)
        storage.set_last_hunt_ts(self.db_path, now)
        self.assertEqual(candidate_user_ids(self.db_path), [])

        class FakeLLM:
            def __init__(self, **kwargs):
                pass

            async def chat(self, **kwargs):
                return "пусто"

        with patch("bot.fact_hunter.LLMClient", FakeLLM):
            results = asyncio.run(hunt_all(self._config(), all_users=True))
        self.assertEqual(results, {1: []})


if __name__ == "__main__":
    unittest.main()