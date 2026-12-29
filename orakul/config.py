"""Конфигурация из переменных окружения (.env)."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Config:
    bot_token: str | None
    llm_base_url: str
    llm_model: str
    llm_timeout: float
    max_input_chars: int
    max_concurrent_updates: int
    rate_limit_seconds: float
    rate_limit_burst: int
    db_path: str
    dashboard_password: str | None
    dashboard_secret: str | None
    dashboard_host: str
    dashboard_port: int
    extract_facts: bool = False
    fact_hunt_idle_minutes: int = 10

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        if not os.environ.get("LLM_BASE_URL"):
            raise SystemExit("Не задано в .env: LLM_BASE_URL. См. .env.example")
        return cls(
            bot_token=os.environ.get("BOT_TOKEN"),
            llm_base_url=os.environ["LLM_BASE_URL"].rstrip("/"),
            llm_model=os.environ.get("LLM_MODEL", "qwen3.5-4b"),
            llm_timeout=float(os.environ.get("LLM_TIMEOUT", "180")),
            max_input_chars=int(os.environ.get("MAX_INPUT_CHARS", "8000")),
            max_concurrent_updates=int(os.environ.get("MAX_CONCURRENT_UPDATES", "4")),
            rate_limit_seconds=float(os.environ.get("RATE_LIMIT_SECONDS", "3")),
            rate_limit_burst=int(os.environ.get("RATE_LIMIT_BURST", "3")),
            db_path=os.environ.get("DB_PATH", str(ROOT / "data" / "bot.db")),
            dashboard_password=os.environ.get("DASHBOARD_PASSWORD"),
            dashboard_secret=os.environ.get("DASHBOARD_SECRET"),
            dashboard_host=os.environ.get("DASHBOARD_HOST", "127.0.0.1"),
            dashboard_port=int(os.environ.get("DASHBOARD_PORT", "8090")),
            extract_facts=os.environ.get("EXTRACT_FACTS", "0").strip().lower()
            in ("1", "on", "true", "yes"),
            fact_hunt_idle_minutes=int(os.environ.get("FACT_HUNT_IDLE_MINUTES", "10")),
        )