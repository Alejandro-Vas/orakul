"""Кеш ответов в памяти: тот же пользователь и запрос в пределах TTL — тот же ответ."""
import hashlib
import time


def normalize(text: str) -> str:
    """Ключ запроса не должен зависеть от регистра и лишних пробелов."""
    return " ".join(text.split()).lower()


def _prompt_hash(system_prompt: str) -> str:
    """Системный промпт занимает ~2 КБ: в ключ кладём хеш, а не сам текст."""
    return hashlib.sha256(system_prompt.encode()).hexdigest()


class ResponseCache:
    def __init__(self, ttl_seconds: float):
        self._ttl = ttl_seconds
        self._store: dict[tuple[int, str, str], tuple[float, str]] = {}

    def get(self, user_id: int, system_prompt: str, text: str) -> str | None:
        key = (user_id, _prompt_hash(system_prompt), normalize(text))
        item = self._store.get(key)
        if item is None:
            return None
        expires_at, answer = item
        if time.monotonic() >= expires_at:
            del self._store[key]
            return None
        return answer

    def set(self, user_id: int, system_prompt: str, text: str, answer: str) -> None:
        self._purge_expired()
        key = (user_id, _prompt_hash(system_prompt), normalize(text))
        self._store[key] = (time.monotonic() + self._ttl, answer)

    def _purge_expired(self) -> None:
        """Истёкшие записи вытесняются при каждой постановке: кеш не растёт бесконечно."""
        now = time.monotonic()
        self._store = {
            key: item for key, item in self._store.items() if item[0] > now
        }

    def clear(self) -> None:
        self._store.clear()