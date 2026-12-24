"""Конфигурация бота из переменных окружения (.env)."""
import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    bot_token: str | None
    llm_base_url: str
    llm_model: str
    llm_timeout: float
    max_input_chars: int

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        if not os.environ.get("LLM_BASE_URL"):
            raise SystemExit("Не задано в .env: LLM_BASE_URL. См. .env.example")
        return cls(
            bot_token=os.environ.get("BOT_TOKEN"),
            llm_base_url=os.environ["LLM_BASE_URL"].rstrip("/"),
            llm_model=os.environ.get("LLM_MODEL", "qwen2.5-1.5b-instruct"),
            llm_timeout=float(os.environ.get("LLM_TIMEOUT", "180")),
            max_input_chars=int(os.environ.get("MAX_INPUT_CHARS", "8000")),
        )