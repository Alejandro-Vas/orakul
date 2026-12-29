"""Тесты хранилища: init_db, log_event, query_logs, метрики, миграция."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from orakul import storage


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "test.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _log(self, **kwargs):
        defaults = dict(
            direction="in",
            chat_id=1,
            text="текст",
            user_id=1,
            username="user",
            full_name="User",
            chat_type="private",
        )
        defaults.update(kwargs)
        storage.log_event(self.db, **defaults)

    def test_log_and_query_roundtrip(self):
        self._log(text="привет", user_id=42, username="vasin", full_name="Александр")
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "привет")
        self.assertEqual(rows[0]["user_id"], 42)
        self.assertEqual(rows[0]["direction"], "in")

    def test_filter_by_username(self):
        self._log(username="alice", full_name="Alice", text="a")
        self._log(username="bob", full_name="Bob", text="b")
        rows = storage.query_logs(self.db, user_filter="alice")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["username"], "alice")

    def test_filter_by_full_name(self):
        self._log(username="x1", full_name="Иван П", text="a")
        self._log(username="x2", full_name="Пётр С", text="b")
        rows = storage.query_logs(self.db, user_filter="Иван")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["full_name"], "Иван П")

    def test_filter_by_user_id(self):
        self._log(user_id=123, username="a", full_name="A", text="a")
        self._log(user_id=456, username="b", full_name="B", text="b")
        rows = storage.query_logs(self.db, user_filter="456")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["user_id"], 456)

    def test_limit_returns_newest_first(self):
        for i in range(5):
            self._log(text=f"m{i}", user_id=i)
        rows = storage.query_logs(self.db, limit=2)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["text"], "m4")
        self.assertEqual(rows[1]["text"], "m3")

    def test_text_truncation(self):
        self._log(text="x" * 5000)
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows[0]["text"]), storage.MAX_TEXT_CHARS)

    def test_empty_query(self):
        rows = storage.query_logs(self.db)
        self.assertEqual(rows, [])

    def test_answer_paired_by_msg_id(self):
        self._log(text="вопрос", msg_id=7)
        self._log(
            direction="out", text="ответ", msg_id=7, duration_ms=100.0, status="ok"
        )
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["answer"]["text"], "ответ")
        self.assertEqual(rows[0]["answer"]["duration_ms"], 100.0)
        self.assertEqual(rows[0]["answer"]["status"], "ok")

    def test_question_without_answer(self):
        self._log(text="вопрос без ответа", msg_id=7)
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["answer"])

    def test_answer_carries_total_ms(self):
        self._log(text="вопрос", msg_id=5)
        self._log(
            direction="out",
            text="ответ",
            msg_id=5,
            duration_ms=100.0,
            status="ok",
            total_ms=2500.0,
        )
        rows = storage.query_logs(self.db)
        self.assertEqual(rows[0]["answer"]["total_ms"], 2500.0)

    def test_out_events_not_in_feed(self):
        self._log(direction="out", text="осиротевший ответ")
        rows = storage.query_logs(self.db)
        self.assertEqual(rows, [])

    def test_answer_pairing_across_chats(self):
        self._log(chat_id=1, text="вопрос из группы", msg_id=7)
        self._log(chat_id=2, text="другой чат", msg_id=7)
        self._log(chat_id=2, direction="out", text="ответ из чата 2", msg_id=7)
        rows = storage.query_logs(self.db)
        by_chat = {row["chat_id"]: row for row in rows}
        self.assertIsNone(by_chat[1]["answer"])
        self.assertEqual(by_chat[2]["answer"]["text"], "ответ из чата 2")


class DeleteEventTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "del.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self, **kwargs):
        defaults = dict(direction="in", chat_id=1, text="текст", user_id=1)
        defaults.update(kwargs)
        storage.log_event(self.db, **defaults)

    def _ids(self):
        conn = storage.connect(self.db)
        try:
            return [row["id"] for row in conn.execute("SELECT id FROM events ORDER BY id")]
        finally:
            conn.close()

    def test_deletes_question_with_paired_answer(self):
        self._seed(text="вопрос", msg_id=7)
        self._seed(direction="out", text="ответ", msg_id=7, status="ok", duration_ms=10.0)
        question_id = self._ids()[0]
        deleted = storage.delete_event(self.db, question_id)
        self.assertEqual(deleted, 2)
        self.assertEqual(self._ids(), [])

    def test_deletes_question_without_answer(self):
        self._seed(text="вопрос", msg_id=7)
        deleted = storage.delete_event(self.db, self._ids()[0])
        self.assertEqual(deleted, 1)
        self.assertEqual(self._ids(), [])

    def test_deletes_answer_keeps_question(self):
        self._seed(text="вопрос", msg_id=7)
        self._seed(direction="out", text="ответ", msg_id=7, status="ok")
        answer_id = self._ids()[1]
        deleted = storage.delete_event(self.db, answer_id)
        self.assertEqual(deleted, 1)
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["answer"])

    def test_delete_missing_returns_zero(self):
        self.assertEqual(storage.delete_event(self.db, 999), 0)


class OrphanAnswerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "orphans.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _log_ago(self, seconds_ago: float, **kwargs):
        defaults = dict(direction="in", chat_id=1, text="текст", user_id=1)
        defaults.update(kwargs)
        storage.log_event(self.db, **defaults)
        conn = storage.connect(self.db)
        try:
            conn.execute(
                "UPDATE events SET ts = ? WHERE id = (SELECT MAX(id) FROM events)",
                (time.time() - seconds_ago,),
            )
            conn.commit()
        finally:
            conn.close()

    def test_old_pairing_by_time(self):
        self._log_ago(120, text="вопрос без msg_id")
        self._log_ago(
            110, direction="out", text="ответ без msg_id", status="ok", duration_ms=10.0
        )
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["answer"]["text"], "ответ без msg_id")

    def test_orphan_without_answer(self):
        self._log_ago(120, text="на вопрос не ответили")
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["answer"])

    def test_consumed_out_not_reused(self):
        self._log_ago(120, text="новый вопрос", msg_id=7)
        self._log_ago(
            110, direction="out", text="его ответ", msg_id=7, status="ok"
        )
        self._log_ago(60, text="старый вопрос без msg_id")
        rows = storage.query_logs(self.db)
        by_text = {row["text"]: row for row in rows}
        self.assertEqual(by_text["новый вопрос"]["answer"]["text"], "его ответ")
        self.assertIsNone(by_text["старый вопрос без msg_id"]["answer"])

    def test_lag_window_respected(self):
        self._log_ago(700, text="древний вопрос")
        self._log_ago(50, direction="out", text="свежий ответ", status="ok")
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["answer"])

    def test_closest_question_wins(self):
        self._log_ago(120, text="вопрос A")
        self._log_ago(115, text="вопрос B")
        self._log_ago(110, direction="out", text="один ответ", status="ok")
        rows = storage.query_logs(self.db)
        by_text = {row["text"]: row for row in rows}
        self.assertIsNotNone(by_text["вопрос B"]["answer"])
        self.assertIsNone(by_text["вопрос A"]["answer"])

    def test_other_chat_not_paired(self):
        self._log_ago(120, chat_id=1, text="вопрос из чата 1")
        self._log_ago(
            110, chat_id=2, direction="out", text="ответ из чата 2", status="ok"
        )
        rows = storage.query_logs(self.db)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["answer"])


class LatencyTimelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "lat.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_out(
        self, seconds_ago: float, duration_ms: float, total_ms: float | None, status="ok"
    ):
        conn = storage.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO events "
                "(ts, direction, chat_id, text, duration_ms, status, total_ms) "
                "VALUES (?, 'out', 1, 'ответ', ?, ?, ?)",
                (time.time() - seconds_ago, duration_ms, status, total_ms),
            )
            conn.commit()
        finally:
            conn.close()

    def test_e2e_stats(self):
        self._seed_out(60, 100.0, 300.0)
        self._seed_out(30, 200.0, 400.0)
        metrics = storage.get_metrics(self.db, minutes=60)
        self.assertEqual(metrics["e2e"]["count"], 2)
        self.assertEqual(metrics["e2e"]["avg_ms"], 350.0)
        self.assertEqual(metrics["latency"]["avg_ms"], 150.0)

    def test_latency_timeline_averages(self):
        self._seed_out(5, 100.0, 500.0)
        self._seed_out(5, 300.0, 700.0)
        timeline = storage.get_metrics(self.db, minutes=15)["latency_timeline"]
        filled = [t for t in timeline if t["count"] > 0]
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0]["model_avg_ms"], 200.0)
        self.assertEqual(filled[0]["e2e_avg_ms"], 600.0)
        self.assertEqual(filled[0]["count"], 2)

    def test_latency_timeline_grid_matches_activity_timeline(self):
        self._seed_out(5, 100.0, 500.0)
        metrics = storage.get_metrics(self.db, minutes=15)
        activity_buckets = [t["bucket"] for t in metrics["timeline"]]
        latency_buckets = [t["bucket"] for t in metrics["latency_timeline"]]
        self.assertEqual(latency_buckets, activity_buckets)

    def test_latency_timeline_ignores_null_total(self):
        self._seed_out(5, 100.0, None)
        timeline = storage.get_metrics(self.db, minutes=15)["latency_timeline"]
        filled = [t for t in timeline if t["count"] > 0]
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0]["model_avg_ms"], 100.0)
        self.assertIsNone(filled[0]["e2e_avg_ms"])

    def test_latency_timeline_skips_errors(self):
        self._seed_out(5, 100.0, 200.0, status="error")
        metrics = storage.get_metrics(self.db, minutes=15)
        self.assertTrue(all(t["count"] == 0 for t in metrics["latency_timeline"]))
        self.assertEqual(metrics["latency"]["count"], 0)
        self.assertEqual(metrics["e2e"]["count"], 0)


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "metrics.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(
        self,
        *,
        direction="in",
        user_id=None,
        username=None,
        duration_ms=None,
        status=None,
        chat_id=1,
    ):
        conn = storage.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO events "
                "(ts, direction, user_id, username, chat_id, text, duration_ms, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (time.time(), direction, user_id, username, chat_id, "текст", duration_ms, status),
            )
            conn.commit()
        finally:
            conn.close()

    def test_totals(self):
        self._seed(direction="in", user_id=1, username="a")
        self._seed(direction="in", user_id=2, username="b")
        self._seed(direction="out", user_id=1, username="a", duration_ms=100.0, status="ok")
        self._seed(direction="out", user_id=1, username="a", duration_ms=50.0, status="error")
        totals = storage.get_metrics(self.db)["totals"]
        self.assertEqual(totals["in_count"], 2)
        self.assertEqual(totals["out_count"], 2)
        self.assertEqual(totals["error_count"], 1)
        self.assertEqual(totals["users"], 2)
        self.assertEqual(totals["chats"], 1)

    def test_timeline_covers_window(self):
        timeline = storage.get_metrics(self.db, minutes=1440)["timeline"]
        self.assertGreaterEqual(len(timeline), 48)
        self.assertLessEqual(len(timeline), 50)
        self.assertIn("label", timeline[-1])

    def test_bucket_adapts_to_window(self):
        metrics = storage.get_metrics(self.db, minutes=5)
        self.assertEqual(metrics["bucket_seconds"], 30)
        metrics = storage.get_metrics(self.db, minutes=15)
        self.assertEqual(metrics["bucket_seconds"], 30)
        self.assertGreaterEqual(len(metrics["timeline"]), 30)
        metrics = storage.get_metrics(self.db, minutes=60)
        self.assertEqual(metrics["bucket_seconds"], 120)
        metrics = storage.get_metrics(self.db, minutes=180)
        self.assertEqual(metrics["bucket_seconds"], 300)
        metrics = storage.get_metrics(self.db, minutes=10080)
        self.assertEqual(metrics["bucket_seconds"], 21600)

    def test_totals_respect_window(self):
        conn = storage.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO events (ts, direction, chat_id, text) "
                "VALUES (?, 'in', 1, 'старое')",
                (time.time() - 7200,),
            )
            conn.commit()
        finally:
            conn.close()
        narrow = storage.get_metrics(self.db, minutes=15)["totals"]
        self.assertEqual(narrow["in_count"], 0)
        wide = storage.get_metrics(self.db, minutes=1440)["totals"]
        self.assertEqual(wide["in_count"], 1)

    def test_timeline_counts_current_hour(self):
        self._seed(direction="in", user_id=1)
        self._seed(direction="out", user_id=1, status="ok", duration_ms=10.0)
        last = storage.get_metrics(self.db, minutes=1440)["timeline"][-1]
        self.assertEqual(last["in"], 1)
        self.assertEqual(last["out"], 1)

    def test_latency_stats(self):
        for ms in (100.0, 200.0, 300.0):
            self._seed(direction="out", status="ok", duration_ms=ms)
        latency = storage.get_metrics(self.db)["latency"]
        self.assertEqual(latency["count"], 3)
        self.assertEqual(latency["avg_ms"], 200.0)
        self.assertEqual(latency["max_ms"], 300.0)
        self.assertEqual(latency["p95_ms"], 300.0)

    def test_latency_empty(self):
        latency = storage.get_metrics(self.db)["latency"]
        self.assertEqual(
            latency,
            {"count": 0, "avg_ms": None, "p95_ms": None, "max_ms": None},
        )

    def test_top_users(self):
        for _ in range(3):
            self._seed(direction="in", user_id=1, username="busy")
        self._seed(direction="in", user_id=2, username="rare")
        top = storage.get_metrics(self.db)["top_users"]
        self.assertEqual(top[0]["username"], "busy")
        self.assertEqual(top[0]["messages"], 3)
        self.assertEqual(top[1]["username"], "rare")


class MigrationTest(unittest.TestCase):
    def test_init_db_adds_columns_to_old_schema(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old_db = str(Path(tmp.name) / "old.db")

        conn = sqlite3.connect(old_db)
        try:
            conn.execute(
                "CREATE TABLE events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
                "direction TEXT NOT NULL, user_id INTEGER, username TEXT, "
                "full_name TEXT, chat_id INTEGER NOT NULL, chat_type TEXT, text TEXT)"
            )
            conn.execute(
                "INSERT INTO events (ts, direction, chat_id, text) "
                "VALUES (1.0, 'in', 7, 'старое')"
            )
            conn.commit()
        finally:
            conn.close()

        storage.init_db(old_db)
        rows = storage.query_logs(old_db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "старое")
        self.assertIn("msg_id", rows[0])
        conn = sqlite3.connect(old_db)
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(events)")}
        finally:
            conn.close()
        self.assertIn("total_ms", columns)


class UserFactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "facts.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_and_get_roundtrip(self):
        storage.add_user_fact(self.db, user_id=42, fact="не любит понедельники")
        self.assertEqual(storage.get_user_facts(self.db, 42), ["не любит понедельники"])

    def test_facts_ordered_by_insertion(self):
        storage.add_user_fact(self.db, user_id=42, fact="первый")
        storage.add_user_fact(self.db, user_id=42, fact="второй")
        self.assertEqual(storage.get_user_facts(self.db, 42), ["первый", "второй"])

    def test_facts_isolated_per_user(self):
        storage.add_user_fact(self.db, user_id=1, fact="факт юзера 1")
        storage.add_user_fact(self.db, user_id=2, fact="факт юзера 2")
        self.assertEqual(storage.get_user_facts(self.db, 1), ["факт юзера 1"])
        self.assertEqual(storage.get_user_facts(self.db, 2), ["факт юзера 2"])

    def test_unknown_user_has_no_facts(self):
        self.assertEqual(storage.get_user_facts(self.db, 999), [])

    def test_fact_truncated_to_max_chars(self):
        storage.add_user_fact(self.db, user_id=42, fact="x" * (storage.MAX_FACT_CHARS + 100))
        facts = storage.get_user_facts(self.db, 42)
        self.assertEqual(len(facts[0]), storage.MAX_FACT_CHARS)

    def test_clear_removes_all_and_returns_count(self):
        storage.add_user_fact(self.db, user_id=42, fact="один")
        storage.add_user_fact(self.db, user_id=42, fact="два")
        removed = storage.clear_user_facts(self.db, 42)
        self.assertEqual(removed, 2)
        self.assertEqual(storage.get_user_facts(self.db, 42), [])

    def test_clear_missing_user_returns_zero(self):
        self.assertEqual(storage.clear_user_facts(self.db, 999), 0)

    def test_clear_does_not_touch_other_users(self):
        storage.add_user_fact(self.db, user_id=1, fact="юзер 1")
        storage.add_user_fact(self.db, user_id=2, fact="юзер 2")
        storage.clear_user_facts(self.db, 1)
        self.assertEqual(storage.get_user_facts(self.db, 1), [])
        self.assertEqual(storage.get_user_facts(self.db, 2), ["юзер 2"])


class FeedbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "test.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_feedback_returns_id(self):
        added = storage.add_feedback(
            self.db, user_id=1, chat_id=2, msg_id=3, rating="up", answer_text="привет"
        )
        self.assertIsNotNone(added)

    def test_duplicate_vote_returns_none(self):
        storage.add_feedback(self.db, user_id=1, chat_id=2, msg_id=3, rating="up")
        again = storage.add_feedback(self.db, user_id=1, chat_id=2, msg_id=3, rating="down")
        self.assertIsNone(again)

    def test_different_user_can_vote_same_answer(self):
        storage.add_feedback(self.db, user_id=1, chat_id=2, msg_id=3, rating="up")
        other = storage.add_feedback(self.db, user_id=2, chat_id=2, msg_id=3, rating="down")
        self.assertIsNotNone(other)

    def test_answer_text_truncated(self):
        storage.add_feedback(
            self.db, user_id=1, chat_id=2, msg_id=3, rating="up", answer_text="x" * 3000
        )
        conn = sqlite3.connect(self.db)
        try:
            row = conn.execute("SELECT answer_text FROM feedback").fetchone()
        finally:
            conn.close()
        self.assertEqual(len(row[0]), storage.MAX_TEXT_CHARS)


class FactsOverviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "facts.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def _log(self, **kwargs):
        defaults = dict(
            direction="in",
            chat_id=1,
            text="текст",
            user_id=1,
            username="user",
            full_name="User",
            chat_type="private",
        )
        defaults.update(kwargs)
        storage.log_event(self.db, **defaults)

    def test_meta_roundtrip(self):
        self.assertIsNone(storage.get_meta(self.db, "k"))
        storage.set_meta(self.db, "k", "v")
        self.assertEqual(storage.get_meta(self.db, "k"), "v")
        storage.set_meta(self.db, "k", "v2")
        self.assertEqual(storage.get_meta(self.db, "k"), "v2")

    def test_last_hunt_ts_roundtrip(self):
        self.assertIsNone(storage.get_last_hunt_ts(self.db))
        storage.set_last_hunt_ts(self.db, 123.5)
        self.assertEqual(storage.get_last_hunt_ts(self.db), 123.5)

    def test_last_incoming_ignores_out(self):
        self._log(direction="out")
        self.assertIsNone(storage.last_incoming_ts(self.db))

    def test_last_incoming_ts_present(self):
        self._log(direction="in")
        self.assertGreater(storage.last_incoming_ts(self.db), 0)

    def test_users_incoming_since_filters_by_time(self):
        self._log(user_id=1)
        self._log(user_id=2)
        future = time.time() + 10
        self.assertEqual(storage.users_incoming_since(self.db, future, 50), [])
        past = time.time() - 10
        self.assertEqual(sorted(storage.users_incoming_since(self.db, past, 50)), [1, 2])

    def test_facts_overview_groups_and_names(self):
        storage.add_user_fact(self.db, user_id=1, fact="город — Сочи")
        storage.add_user_fact(self.db, user_id=1, fact="работа — фронтенд")
        storage.add_user_fact(self.db, user_id=2, fact="имя — Алёша")
        self._log(user_id=1, username="vasin", full_name="Александр В")
        self._log(user_id=2, username="alyosha", full_name="Алёша П")
        overview = storage.facts_overview(self.db)
        self.assertEqual(len(overview), 2)
        self.assertEqual(overview[0]["user_id"], 1)
        self.assertEqual(overview[0]["fact_count"], 2)
        self.assertEqual(overview[0]["full_name"], "Александр В")
        self.assertEqual(overview[0]["username"], "vasin")
        self.assertEqual(overview[0]["facts"], ["город — Сочи", "работа — фронтенд"])
        self.assertEqual(overview[1]["user_id"], 2)
        self.assertEqual(overview[1]["fact_count"], 1)

    def test_facts_overview_without_events_has_no_name(self):
        storage.add_user_fact(self.db, user_id=9, fact="факт")
        overview = storage.facts_overview(self.db)
        self.assertEqual(len(overview), 1)
        self.assertIsNone(overview[0]["full_name"])
        self.assertIsNone(overview[0]["username"])


class RamHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "ram.db")
        storage.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_and_timeline(self):
        storage.record_ram_sample(self.db, 4000, 8000)
        storage.record_ram_sample(self.db, 5000, 8000)
        timeline = storage.get_metrics(self.db, minutes=5)["ram_timeline"]
        self.assertTrue(any(t["used_mb"] is not None for t in timeline))
        last = [t for t in timeline if t["used_mb"] is not None][-1]
        self.assertEqual(last["used_mb"], 4500)
        self.assertEqual(last["total_mb"], 8000)

    def test_empty_timeline_when_no_samples(self):
        timeline = storage.get_metrics(self.db, minutes=5)["ram_timeline"]
        self.assertTrue(all(t["used_mb"] is None for t in timeline))

    def test_old_samples_pruned(self):
        conn = sqlite3.connect(self.db)
        conn.execute(
            "INSERT INTO system_metrics (ts, used_mb, total_mb) VALUES (?, ?, ?)",
            (time.time() - storage.RAM_RETENTION_SECONDS - 100, 100, 8000),
        )
        conn.commit()
        conn.close()
        storage.record_ram_sample(self.db, 4000, 8000)
        conn = sqlite3.connect(self.db)
        try:
            count = conn.execute("SELECT COUNT(*) FROM system_metrics").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()