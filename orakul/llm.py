"""Async-клиент OpenAI-совместимого API (llama.cpp server / Ollama)."""
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import httpx

GRAMMAR_PATH = Path(__file__).resolve().parent / "grammar.gbnf"


class LLMError(Exception):
    """Модель недоступна или вернула ошибку."""


def _load_grammar() -> str | None:
    if not GRAMMAR_PATH.exists():
        return None
    return GRAMMAR_PATH.read_text(encoding="utf-8")


class LLMClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 180.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._base_url = base_url
        self._model = model
        self._timeout = timeout
        self._transport = transport
        self._grammar = _load_grammar()

    def _payload(
        self,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        frequency_penalty: float,
        presence_penalty: float,
        stream: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "frequency_penalty": frequency_penalty,
            "presence_penalty": presence_penalty,
            "stream": stream,
        }
        if self._grammar:
            payload["grammar"] = self._grammar
        return payload

    async def chat(
        self,
        messages: list[dict],
        temperature: float = 0.3,
        max_tokens: int = 512,
        frequency_penalty: float = 0.3,
        presence_penalty: float = 0.2,
    ) -> str:
        """Один запрос chat/completions, возвращает текст ответа.

        Штрафы за повторы снимают расползание малых моделей: петли
        одинаковых токенов и многословие на длинных запросах.
        """
        payload = self._payload(
            messages, temperature, max_tokens, frequency_penalty, presence_penalty, False
        )
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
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

    async def chat_stream(
        self,
        messages: list[dict],
        temperature: float = 0.3,
        max_tokens: int = 512,
        frequency_penalty: float = 0.3,
        presence_penalty: float = 0.2,
    ) -> AsyncGenerator[str, None]:
        """Потоковый chat/completions: выдаёт куски текста ответа по мере генерации."""
        payload = self._payload(
            messages, temperature, max_tokens, frequency_penalty, presence_penalty, True
        )
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                async with client.stream(
                    "POST", f"{self._base_url}/v1/chat/completions", json=payload
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        chunk = line[len("data:"):].strip()
                        if chunk == "[DONE]":
                            return
                        try:
                            delta = json.loads(chunk)["choices"][0].get("delta", {})
                        except (ValueError, KeyError, IndexError, TypeError):
                            continue
                        content = delta.get("content")
                        if content:
                            yield content
        except httpx.HTTPError as exc:
            raise LLMError(f"Сервер инференса не ответил: {exc}") from exc