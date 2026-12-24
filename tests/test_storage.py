"""Тесты хранилища: init_db, log_event, query_logs."""
import tempfile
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


if __name__ == "__main__":
    unittest.main()