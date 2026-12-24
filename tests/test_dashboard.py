"""Тесты дашборда: авторизация, сессия, API логов."""
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from dashboard.app import create_app
from orakul import storage
from orakul.config import Config

PASSWORD = "test-password"
SECRET = "test-secret"


def make_config(db_path: str) -> Config:
    return Config(
        bot_token=None,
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
    )


class DashboardTest(unittest.TestCase):
    def setUp(self):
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

    def test_logout_clears_session(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/logout", follow_redirects=False)
        self.assertEqual(res.status_code, 303)

        res = self.client.get("/api/logs")
        self.assertEqual(res.status_code, 401)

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
        self.assertIn("top_users", data)

    def test_api_metrics_window_param(self):
        self.client.post("/login", data={"password": PASSWORD})
        res = self.client.get("/api/metrics?minutes=15")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["window_minutes"], 15)
        self.assertEqual(data["bucket_seconds"], 60)


if __name__ == "__main__":
    unittest.main()