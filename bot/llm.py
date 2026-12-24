"""Async-клиент OpenAI-совместимого API (llama.cpp server / Ollama)."""
import httpx


class LLMError(Exception):
    """Модель недоступна или вернула ошибку."""


class LLMClient:
    def __init__(self, base_url: str, model: str, timeout: float = 180.0):
        self._base_url = base_url
        self._model = model
        self._timeout = timeout

    async def chat(
        self,
        messages: list[dict],
        temperature: float = 0.3,
        max_tokens: int = 512,
        top_k: int = 40,
        frequency_penalty: float = 0.3,
        presence_penalty: float = 0.2,
    ) -> str:
        """Один запрос chat/completions, возвращает текст ответа.

        top_k и penalties — защита от дегенеративных петель повторов,
        которые замечены у малых моделей на абстрактных промптах.
        """
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "top_k": top_k,
            "frequency_penalty": frequency_penalty,
            "presence_penalty": presence_penalty,
            "stream": False,
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    f"{self._base_url}/v1/chat/completions", json=payload
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMError(f"Сервер инференса не ответил: {exc}") from exc

        data = response.json()
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError) as exc:
            raise LLMError(f"Неожиданный формат ответа: {data}") from exc