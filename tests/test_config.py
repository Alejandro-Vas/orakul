"""Тесты конфига: значения по умолчанию и переопределение из окружения."""
import os
import unittest

from orakul.config import Config

ENV_KEYS = (
    "LLM_BASE_URL",
    "LLM_MODEL",
    "LLM_TIMEOUT",
    "MAX_INPUT_CHARS",
    "MAX_CONCURRENT_UPDATES",
    "RATE_LIMIT_SECONDS",
    "RATE_LIMIT_BURST",
    "DB_PATH",
    "DASHBOARD_PASSWORD",
    "DASHBOARD_SECRET",
    "DASHBOARD_HOST",
    "DASHBOARD_PORT",
)


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self._backup = {key: os.environ.get(key) for key in ENV_KEYS}
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        os.environ["LLM_BASE_URL"] = "http://localhost:8080"

    def tearDown(self):
        for key in ENV_KEYS:
            value = self._backup[key]
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_load_protection_defaults(self):
        config = Config.from_env()
        self.assertEqual(config.max_concurrent_updates, 4)
        self.assertEqual(config.rate_limit_seconds, 3.0)
        self.assertEqual(config.rate_limit_burst, 3)

    def test_load_protection_overrides(self):
        os.environ["MAX_CONCURRENT_UPDATES"] = "7"
        os.environ["RATE_LIMIT_SECONDS"] = "0.5"
        os.environ["RATE_LIMIT_BURST"] = "5"
        config = Config.from_env()
        self.assertEqual(config.max_concurrent_updates, 7)
        self.assertEqual(config.rate_limit_seconds, 0.5)
        self.assertEqual(config.rate_limit_burst, 5)


if __name__ == "__main__":
    unittest.main()