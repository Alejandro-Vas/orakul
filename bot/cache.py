"""Кеш ответов в памяти: тот же пользователь и запрос в пределах TTL — тот же ответ."""
import time


def normalize(text: str) -> str:
    """Ключ запроса не должен зависеть от регистра и лишних пробелов."""
    return " ".join(text.split()).lower()


class ResponseCache:
    def __init__(self, ttl_seconds: float):
        self._ttl = ttl_seconds
        self._store: dict[tuple[int, str, str], tuple[float, str]] = {}

    def get(self, user_id: int, system_prompt: str, text: str) -> str | None:
        key = (user_id, system_prompt, normalize(text))
        item = self._store.get(key)
        if item is None:
            return None
        expires_at, answer = item
        if time.monotonic() >= expires_at:
            del self._store[key]
            return None
        return answer

    def set(self, user_id: int, system_prompt: str, text: str, answer: str) -> None:
        key = (user_id, system_prompt, normalize(text))
        self._store[key] = (time.monotonic() + self._ttl, answer)

    def clear(self) -> None:
        self._store.clear()