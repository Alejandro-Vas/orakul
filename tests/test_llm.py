"""Тесты LLM-клиента: chat, потоковый chat_stream (SSE), грамматика в payload."""
import asyncio
import json
import unittest

import httpx

from orakul import llm as llm_module
from orakul.llm import LLMClient, LLMError


def sse_response(chunks: list[str]) -> httpx.Response:
    lines: list[str] = []
    for chunk in chunks:
        payload = {"choices": [{"delta": {"content": chunk}}]}
        lines.append("data: " + json.dumps(payload, ensure_ascii=False))
        lines.append("")
    lines.append("data: [DONE]")
    lines.append("")
    return httpx.Response(
        200, text="\n".join(lines), headers={"content-type": "text/event-stream"}
    )


class ChatTest(unittest.TestCase):
    def test_chat_returns_stripped_content(self):
        def handler(request):
            body = json.loads(request.content)
            self.assertFalse(body["stream"])
            return httpx.Response(200, json={"choices": [{"message": {"content": " привет "}}]})

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))
        answer = asyncio.run(client.chat([{"role": "user", "content": "hi"}]))
        self.assertEqual(answer, "привет")

    def test_chat_http_error_raises_llm_error(self):
        def handler(request):
            return httpx.Response(500, text="boom")

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))
        with self.assertRaises(LLMError):
            asyncio.run(client.chat([{"role": "user", "content": "hi"}]))

    def test_payload_carries_grammar(self):
        captured: dict = {}

        def handler(request):
            captured["body"] = json.loads(request.content)
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))
        asyncio.run(client.chat([{"role": "user", "content": "hi"}]))
        self.assertIn("grammar", captured["body"])
        self.assertIn("char", captured["body"]["grammar"])


class ChatStreamTest(unittest.TestCase):
    def test_stream_yields_deltas_until_done(self):
        def handler(request):
            body = json.loads(request.content)
            self.assertTrue(body["stream"])
            return sse_response(["прив", "ет", "!"])

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))

        async def collect():
            return [
                chunk async for chunk in client.chat_stream([{"role": "user", "content": "hi"}])
            ]

        self.assertEqual(asyncio.run(collect()), ["прив", "ет", "!"])

    def test_stream_skips_empty_deltas(self):
        lines = [
            'data: {"choices":[{"delta":{}}]}',
            "",
            'data: {"choices":[{"delta":{"content":"ок"}}]}',
            "",
            "data: [DONE]",
            "",
        ]

        def handler(request):
            return httpx.Response(200, text="\n".join(lines))

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))

        async def collect():
            return [chunk async for chunk in client.chat_stream([])]

        self.assertEqual(asyncio.run(collect()), ["ок"])

    def test_stream_http_error_raises_llm_error(self):
        def handler(request):
            return httpx.Response(503, text="unavailable")

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))

        async def collect():
            return [chunk async for chunk in client.chat_stream([])]

        with self.assertRaises(LLMError):
            asyncio.run(collect())


class ConnectRetryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.original_backoff = llm_module.CONNECT_RETRY_BACKOFF
        llm_module.CONNECT_RETRY_BACKOFF = (0.0, 0.0)

    def tearDown(self):
        llm_module.CONNECT_RETRY_BACKOFF = self.original_backoff

    async def test_chat_retries_connection_error_then_succeeds(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise httpx.ConnectError("connection refused")
            return httpx.Response(200, json={"choices": [{"message": {"content": "ок"}}]})

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))
        answer = await client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(answer, "ок")
        self.assertEqual(calls, 3)

    async def test_chat_gives_up_after_retries(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            raise httpx.ConnectError("connection refused")

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))
        with self.assertRaises(LLMError):
            await client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(calls, 3)

    async def test_chat_does_not_retry_http_status_error(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(500, text="boom")

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))
        with self.assertRaises(LLMError):
            await client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(calls, 1)

    async def test_stream_retries_connection_error_before_first_chunk(self):
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.ConnectError("connection refused")
            return sse_response(["ок"])

        client = LLMClient("http://fake", "m", transport=httpx.MockTransport(handler))
        chunks = [
            chunk async for chunk in client.chat_stream([{"role": "user", "content": "hi"}])
        ]
        self.assertEqual(chunks, ["ок"])
        self.assertEqual(calls, 2)


if __name__ == "__main__":
    unittest.main()