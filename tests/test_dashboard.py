"""Тесты дашборда: авторизация, сессия, API логов."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from starlette.testclient import TestClient

from dashboard import auth
from dashboard.app import create_app, read_ram_usage
from orakul import storage
from orakul.config import Config

PASSWORD = "test-password"
SECRET = "test-secret"


def make_config(
    db_path: str, bot_token: str | None = None, extract_facts: bool = False
) -> Config:
    return Config(
        bot_token=bot_token,
        llm_base_url="http://127.0.0.1:9999",
        llm_model="test-model",
        llm_timeout=1.0,
        max_input_chars=100,
        max_concurrent_updates=4,
        rate_limit_seconds=3.0,
        rate_limit_burst=3,
        db_path=db_path,
        dashboard_password=PASSWORD,
        dashboard_secret=SECRET,
        dashboard_host="127.0.0.1",
        dashboard_port=8090,
        extract_facts=extract_facts,
    )


class DashboardTest(unittest.TestCase):
    def setUp(self):
        auth._failures.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "dash.db")
        storage.init_db(self.db)
        self.client = TestClient(create_app(make_config(self.db)))

    def tearDown(self):
        self.tmp.cleanup()

    def test_healthz(self):
        res = self.client.get("/healthz")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["ok"])

    def test_dashboard_requires_login(self):
        res = self.client.get("/", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/login")

    def test_logs_page_with_session(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("detail-btn", res.text)
        self.assertIn("delete-btn", res.text)
        self.assertIn("modal-overlay", res.text)
        self.assertIn("Подробности", res.text)
        self.assertIn("Удаление записи", res.text)

    def test_metrics_page_requires_login(self):
        res = self.client.get("/metrics", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/login")

    def test_metrics_page_with_session(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/metrics")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Метрики", res.text)
        self.assertIn("/api/metrics", res.text)

    def test_static_css_served(self):
        res = self.client.get("/static/style.css")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/css", res.headers["content-type"])

    def test_api_logs_unauthorized(self):
        res = self.client.get("/api/logs")
        self.assertEqual(res.status_code, 401)

    def test_login_wrong_password(self):
        res = self.client.post(
            "/login", data={"password": "wrong"}, follow_redirects=False
        )
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/login?e=1")

    def test_login_blocked_after_five_failures(self):
        for _ in range(5):
            self.client.post("/login", data={"password": "wrong"})
        res = self.client.post("/login", data={"password": PASSWORD})
        self.assertEqual(res.status_code, 429)

    def test_successful_login_resets_failure_counter(self):
        for _ in range(4):
            self.client.post("/login", data={"password": "wrong"})
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.post(
            "/login", data={"password": "wrong"}, follow_redirects=False
        )
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/login?e=1")

    def test_login_and_api_logs(self):
        storage.log_event(
            self.db,
            direction="in",
            chat_id=1,
            text="привет",
            user_id=42,
            username="vasin",
        )
        res = self.client.post(
            "/login", data={"password": PASSWORD}, follow_redirects=False
        )
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/")

        res = self.client.get("/api/logs")
        self.assertEqual(res.status_code, 200)
        logs = res.json()["logs"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["username"], "vasin")

    def test_api_logs_questions_with_answers(self):
        storage.log_event(
            self.db,
            direction="in",
            chat_id=1,
            text="вопрос",
            user_id=42,
            username="vasin",
            msg_id=7,
        )
        storage.log_event(
            self.db,
            direction="out",
            chat_id=1,
            text="ответ бота",
            user_id=42,
            username="vasin",
            msg_id=7,
            duration_ms=120.0,
            status="ok",
        )
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/api/logs")
        logs = res.json()["logs"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["direction"], "in")
        self.assertEqual(logs[0]["answer"]["text"], "ответ бота")
        self.assertEqual(logs[0]["answer"]["status"], "ok")

    def test_api_logs_pagination(self):
        for i in range(60):
            storage.log_event(
                self.db,
                direction="in",
                chat_id=1,
                text=f"вопрос {i}",
                user_id=42,
                username="vasin",
            )
        self.client.post("/login", data={"password": PASSWORD})
        page1 = self.client.get("/api/logs?limit=50&offset=0").json()
        self.assertEqual(len(page1["logs"]), 50)
        self.assertEqual(page1["total"], 60)
        page2 = self.client.get("/api/logs?limit=50&offset=50").json()
        self.assertEqual(len(page2["logs"]), 10)
        self.assertEqual(page2["total"], 60)
        self.assertEqual(page1["logs"][0]["id"], 60)
        self.assertEqual(page2["logs"][-1]["id"], 1)

    def test_api_logs_pagination_with_filter(self):
        for i in range(3):
            storage.log_event(
                self.db, direction="in", chat_id=1, text=f"а{i}", user_id=1, username="one"
            )
        for i in range(4):
            storage.log_event(
                self.db, direction="in", chat_id=1, text=f"б{i}", user_id=2, username="two"
            )
        self.client.post("/login", data={"password": PASSWORD})
        data = self.client.get("/api/logs?user=two&limit=20&offset=0").json()
        self.assertEqual(data["total"], 4)
        self.assertEqual(len(data["logs"]), 4)
        self.assertTrue(all(row["username"] == "two" for row in data["logs"]))

    def test_logout_clears_session(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/logout", follow_redirects=False)
        self.assertEqual(res.status_code, 303)

        res = self.client.get("/api/logs")
        self.assertEqual(res.status_code, 401)

    def test_api_delete_unauthorized(self):
        res = self.client.delete("/api/logs/1")
        self.assertEqual(res.status_code, 401)

    def test_api_delete_with_session(self):
        storage.log_event(
            self.db, direction="in", chat_id=1, text="вопрос", user_id=42, msg_id=7
        )
        storage.log_event(
            self.db,
            direction="out",
            chat_id=1,
            text="ответ",
            user_id=42,
            msg_id=7,
            status="ok",
        )
        self.client.post("/login", data={"password": PASSWORD})
        logs = self.client.get("/api/logs").json()["logs"]
        self.assertEqual(len(logs), 1)
        event_id = logs[0]["id"]

        res = self.client.delete(f"/api/logs/{event_id}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["deleted"], 2)

        logs = self.client.get("/api/logs").json()["logs"]
        self.assertEqual(logs, [])

    def test_api_delete_not_found(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.delete("/api/logs/999")
        self.assertEqual(res.status_code, 404)

    def test_api_metrics_unauthorized(self):
        res = self.client.get("/api/metrics")
        self.assertEqual(res.status_code, 401)

    def test_api_metrics_with_session(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/api/metrics")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["window_minutes"], 1440)
        self.assertIn("totals", data)
        self.assertGreaterEqual(len(data["timeline"]), 24)
        self.assertIn("latency", data)
        self.assertIn("e2e", data)
        self.assertIn("latency_timeline", data)
        self.assertIn("top_users", data)

    def test_api_metrics_window_param(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/api/metrics?minutes=5")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["window_minutes"], 5)
        self.assertEqual(data["bucket_seconds"], 30)
        res = self.client.get("/api/metrics?minutes=15")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["window_minutes"], 15)
        self.assertEqual(data["bucket_seconds"], 30)


class SendTest(unittest.TestCase):
    def setUp(self):
        auth._failures.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "send.db")
        storage.init_db(self.db)
        self.client = TestClient(create_app(make_config(self.db, bot_token="123:token")))

    def tearDown(self):
        self.tmp.cleanup()

    def login(self):
        self.client.post("/login", data={"password": PASSWORD})

    def test_send_requires_session(self):
        res = self.client.post("/api/send", json={"chat_id": "1", "text": "привет"})
        self.assertEqual(res.status_code, 401)

    def test_send_requires_fields(self):
        self.login()
        res = self.client.post("/api/send", json={"chat_id": "1", "text": "   "})
        self.assertEqual(res.status_code, 400)
        res = self.client.post("/api/send", json={"chat_id": "", "text": "привет"})
        self.assertEqual(res.status_code, 400)

    def test_send_rejects_long_text(self):
        self.login()
        res = self.client.post("/api/send", json={"chat_id": "1", "text": "x" * 4097})
        self.assertEqual(res.status_code, 400)

    def test_send_without_token(self):
        client = TestClient(create_app(make_config(self.db)))
        client.post("/login", data={"password": PASSWORD})
        res = client.post("/api/send", json={"chat_id": "1", "text": "привет"})
        self.assertEqual(res.status_code, 500)

    def test_send_success(self):
        self.login()
        with patch(
            "dashboard.app._tg_send_message", new=AsyncMock(return_value=(True, ""))
        ) as send:
            res = self.client.post(
                "/api/send", json={"chat_id": "-100123", "text": "привет"}
            )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["ok"])
        send.assert_awaited_once()
        args = send.await_args.args
        self.assertEqual(args[1], "-100123")
        self.assertEqual(args[2], "привет")

    def test_send_tg_error(self):
        self.login()
        with patch(
            "dashboard.app._tg_send_message",
            new=AsyncMock(return_value=(False, "Bad Request: chat not found")),
        ):
            res = self.client.post(
                "/api/send", json={"chat_id": "1", "text": "привет"}
            )
        self.assertEqual(res.status_code, 502)
        self.assertIn("chat not found", res.json()["error"])

    def test_facts_page_requires_login(self):
        res = self.client.get("/facts", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["location"], "/login")

    def test_facts_page_with_session(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/facts")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Собрать факты по всем", res.text)
        self.assertIn("/api/facts", res.text)

    def test_api_facts_unauthorized(self):
        res = self.client.get("/api/facts")
        self.assertEqual(res.status_code, 401)

    def test_api_facts_lists_users_with_names(self):
        self.client.post("/login", data={"password": PASSWORD})
        storage.add_user_fact(self.db, user_id=1, fact="город — Сочи")
        storage.log_event(
            self.db,
            direction="in",
            chat_id=1,
            text="привет",
            user_id=1,
            username="vasin",
            full_name="Александр",
        )
        res = self.client.get("/api/facts")
        self.assertEqual(res.status_code, 200)
        users = res.json()["users"]
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["user_id"], 1)
        self.assertEqual(users[0]["full_name"], "Александр")
        self.assertEqual(users[0]["facts"], ["город — Сочи"])

    def test_clear_facts(self):
        self.client.post("/login", data={"password": PASSWORD})
        storage.add_user_fact(self.db, user_id=1, fact="факт A")
        storage.add_user_fact(self.db, user_id=1, fact="факт B")
        res = self.client.delete("/api/facts/1")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["deleted"], 2)
        self.assertEqual(storage.get_user_facts(self.db, 1), [])

    def test_clear_facts_unauthorized(self):
        res = self.client.delete("/api/facts/1")
        self.assertEqual(res.status_code, 401)

    def test_hunt_status_unauthorized(self):
        res = self.client.get("/api/facts/hunt")
        self.assertEqual(res.status_code, 401)

    def test_hunt_status_initial(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/api/facts/hunt")
        self.assertEqual(res.status_code, 200)
        state = res.json()
        self.assertFalse(state["running"])
        self.assertEqual(state["new_facts"], 0)

    def test_hunt_start_disabled(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.post("/api/facts/hunt")
        self.assertEqual(res.status_code, 409)

    def test_hunt_start_runs_when_enabled(self):
        client = TestClient(create_app(make_config(self.db, extract_facts=True)))
        client.post("/login", data={"password": PASSWORD})
        with patch("dashboard.app.hunt_all", new=AsyncMock(return_value={})):
            res = client.post("/api/facts/hunt")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["started"])


class RamUsageTest(unittest.TestCase):
    def test_parses_meminfo(self):
        with tempfile.NamedTemporaryFile("w", suffix=".meminfo", delete=False) as f:
            f.write(
                "MemTotal:       8165608 kB\n"
                "MemFree:         500000 kB\n"
                "MemAvailable:   2048000 kB\n"
                "Buffers:          10000 kB\n"
            )
            path = f.name
        try:
            usage = read_ram_usage(path)
        finally:
            Path(path).unlink()
        self.assertEqual(usage["total_mb"], 8165608 // 1024)
        self.assertEqual(usage["used_mb"], (8165608 - 2048000) // 1024)
        self.assertAlmostEqual(usage["used_percent"], round((8165608 - 2048000) / 8165608 * 100, 1))

    def test_missing_file_returns_none(self):
        self.assertIsNone(read_ram_usage("/nonexistent/meminfo"))

    def test_metrics_response_has_ram_key(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = str(Path(tmp.name) / "dash.db")
        storage.init_db(db)
        client = TestClient(create_app(make_config(db)))
        client.post("/login", data={"password": PASSWORD})
        with patch("dashboard.app.read_ram_usage", return_value={"total_mb": 100, "used_mb": 50, "used_percent": 50.0}):
            res = client.get("/api/metrics")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["ram"]["used_percent"], 50.0)
        self.assertIn("ram_timeline", res.json())


if __name__ == "__main__":
    unittest.main()