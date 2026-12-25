"""Тесты пула стикеров: сбор, дедуп, лимит, сохранение и ответ хендлера."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bot import stickers
from bot.handlers import on_sticker


def make_message(file_id: str | None):
    sticker = None if file_id is None else SimpleNamespace(file_id=file_id)
    return SimpleNamespace(sticker=sticker)


class StickerPoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_path = stickers.POOL_PATH
        stickers.POOL_PATH = Path(self.tmp.name) / "sticker_pool.json"
        stickers.STICKER_POOL.clear()

    def tearDown(self):
        stickers.POOL_PATH = self.orig_path
        stickers.STICKER_POOL.clear()
        self.tmp.cleanup()

    def test_add_deduplicates(self):
        stickers.add_sticker(make_message("a"))
        stickers.add_sticker(make_message("a"))
        stickers.add_sticker(make_message("b"))
        self.assertEqual(stickers.STICKER_POOL, ["a", "b"])

    def test_add_caps_pool_and_drops_oldest(self):
        stickers.add_sticker(make_message("old"))
        for i in range(stickers.POOL_LIMIT + 5):
            stickers.add_sticker(make_message(f"id{i}"))
        self.assertEqual(len(stickers.STICKER_POOL), stickers.POOL_LIMIT)
        self.assertNotIn("old", stickers.STICKER_POOL)

    def test_message_without_sticker_ignored(self):
        stickers.add_sticker(make_message(None))
        self.assertEqual(stickers.STICKER_POOL, [])

    def test_random_sticker_empty_then_nonempty(self):
        self.assertIsNone(stickers.random_sticker())
        stickers.add_sticker(make_message("x"))
        self.assertEqual(stickers.random_sticker(), "x")

    def test_save_load_roundtrip(self):
        stickers.add_sticker(make_message("a"))
        stickers.add_sticker(make_message("b"))
        stickers.STICKER_POOL.clear()
        stickers.load_pool()
        self.assertEqual(stickers.STICKER_POOL, ["a", "b"])


class StickerHandlerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_path = stickers.POOL_PATH
        stickers.POOL_PATH = Path(self.tmp.name) / "sticker_pool.json"
        stickers.STICKER_POOL.clear()

    def tearDown(self):
        stickers.POOL_PATH = self.orig_path
        stickers.STICKER_POOL.clear()
        self.tmp.cleanup()

    def make_sticker_message(self, file_id: str):
        sent = []

        async def answer_sticker(sticker):
            sent.append(sticker)

        message = SimpleNamespace(
            sticker=SimpleNamespace(file_id=file_id), answer_sticker=answer_sticker
        )
        return message, sent

    def test_first_sticker_is_collected_and_answered_with_itself(self):
        message, sent = self.make_sticker_message("first")
        asyncio.run(on_sticker(message))
        self.assertIn("first", stickers.STICKER_POOL)
        self.assertEqual(sent, ["first"])

    def test_second_sticker_answered_with_pool_member(self):
        message, _sent = self.make_sticker_message("first")
        asyncio.run(on_sticker(message))
        message2, sent2 = self.make_sticker_message("second")
        asyncio.run(on_sticker(message2))
        self.assertEqual(len(sent2), 1)
        self.assertIn(sent2[0], ["first", "second"])


if __name__ == "__main__":
    unittest.main()