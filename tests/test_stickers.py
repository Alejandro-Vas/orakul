"""Тесты стикеров: пул (сбор, дедуп, лимит) и ответ случайным из того же пака."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from aiogram.exceptions import TelegramAPIError
from aiogram.methods import GetStickerSet

from bot import stickers
from bot.handlers import on_sticker

PACK_ERROR = TelegramAPIError(GetStickerSet(name="funpack"), "fake error")


def make_sticker(file_id: str, pack_name: str | None):
    sticker_set = None if pack_name is None else SimpleNamespace(name=pack_name)
    return SimpleNamespace(file_id=file_id, set=sticker_set)


def make_pack_stickers(*file_ids: str):
    return [SimpleNamespace(file_id=f) for f in file_ids]


class FakeBot:
    def __init__(self, packs: dict | None = None, error: Exception | None = None):
        self.packs = packs or {}
        self.error = error
        self.get_calls: list[str] = []

    async def get_sticker_set(self, name: str):
        self.get_calls.append(name)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(stickers=self.packs[name])


class StickerPoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_path = stickers.POOL_PATH
        stickers.POOL_PATH = Path(self.tmp.name) / "sticker_pool.json"
        stickers.STICKER_POOL.clear()
        stickers.PACK_CACHE.clear()
        stickers.PACK_FAILED.clear()

    def tearDown(self):
        stickers.POOL_PATH = self.orig_path
        stickers.STICKER_POOL.clear()
        stickers.PACK_CACHE.clear()
        stickers.PACK_FAILED.clear()
        self.tmp.cleanup()

    def test_add_deduplicates(self):
        stickers.add_sticker(SimpleNamespace(sticker=make_sticker("a", "p")))
        stickers.add_sticker(SimpleNamespace(sticker=make_sticker("a", "p")))
        stickers.add_sticker(SimpleNamespace(sticker=make_sticker("b", "p")))
        self.assertEqual(stickers.STICKER_POOL, ["a", "b"])

    def test_add_caps_pool_and_drops_oldest(self):
        stickers.add_sticker(SimpleNamespace(sticker=make_sticker("old", "p")))
        for i in range(stickers.POOL_LIMIT + 5):
            stickers.add_sticker(SimpleNamespace(sticker=make_sticker(f"id{i}", "p")))
        self.assertEqual(len(stickers.STICKER_POOL), stickers.POOL_LIMIT)
        self.assertNotIn("old", stickers.STICKER_POOL)

    def test_message_without_sticker_ignored(self):
        stickers.add_sticker(SimpleNamespace(sticker=None))
        self.assertEqual(stickers.STICKER_POOL, [])

    def test_random_sticker_empty_then_nonempty(self):
        self.assertIsNone(stickers.random_sticker())
        stickers.add_sticker(SimpleNamespace(sticker=make_sticker("x", "p")))
        self.assertEqual(stickers.random_sticker(), "x")

    def test_save_load_roundtrip(self):
        stickers.add_sticker(SimpleNamespace(sticker=make_sticker("a", "p")))
        stickers.add_sticker(SimpleNamespace(sticker=make_sticker("b", "p")))
        stickers.STICKER_POOL.clear()
        stickers.load_pool()
        self.assertEqual(stickers.STICKER_POOL, ["a", "b"])

    def test_pack_ids_cached_per_pack(self):
        bot = FakeBot(packs={"funpack": make_pack_stickers("p1", "p2")})
        first = asyncio.run(stickers.pack_sticker_ids(bot, "funpack"))
        second = asyncio.run(stickers.pack_sticker_ids(bot, "funpack"))
        self.assertEqual(first, ["p1", "p2"])
        self.assertEqual(second, ["p1", "p2"])
        self.assertEqual(bot.get_calls, ["funpack"])

    def test_pack_error_is_cached_as_failed(self):
        bot = FakeBot(error=PACK_ERROR)
        self.assertIsNone(asyncio.run(stickers.pack_sticker_ids(bot, "funpack")))
        self.assertIsNone(asyncio.run(stickers.pack_sticker_ids(bot, "funpack")))
        self.assertEqual(bot.get_calls, ["funpack"])


class StickerHandlerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_path = stickers.POOL_PATH
        stickers.POOL_PATH = Path(self.tmp.name) / "sticker_pool.json"
        stickers.STICKER_POOL.clear()
        stickers.PACK_CACHE.clear()
        stickers.PACK_FAILED.clear()

    def tearDown(self):
        stickers.POOL_PATH = self.orig_path
        stickers.STICKER_POOL.clear()
        stickers.PACK_CACHE.clear()
        stickers.PACK_FAILED.clear()
        self.tmp.cleanup()

    def make_sticker_message(self, file_id: str, pack_name: str | None = "funpack"):
        sent = []

        async def answer_sticker(sticker):
            sent.append(sticker)

        message = SimpleNamespace(
            sticker=make_sticker(file_id, pack_name), answer_sticker=answer_sticker
        )
        return message, sent

    def test_reply_from_same_pack(self):
        bot = FakeBot(packs={"funpack": make_pack_stickers("p1", "p2", "p3")})
        message, sent = self.make_sticker_message("p2")
        asyncio.run(on_sticker(message, bot))
        self.assertEqual(len(sent), 1)
        self.assertIn(sent[0], ["p1", "p2", "p3"])
        self.assertEqual(bot.get_calls, ["funpack"])

    def test_first_sticker_answered_from_whole_pack(self):
        bot = FakeBot(packs={"funpack": make_pack_stickers("p1", "p2", "p3")})
        message, sent = self.make_sticker_message("p1")
        asyncio.run(on_sticker(message, bot))
        self.assertEqual(len(stickers.STICKER_POOL), 1)
        self.assertIn(sent[0], ["p1", "p2", "p3"])

    def test_pack_fetched_once_for_two_stickers(self):
        bot = FakeBot(packs={"funpack": make_pack_stickers("p1", "p2")})
        message1, _sent1 = self.make_sticker_message("p1")
        message2, _sent2 = self.make_sticker_message("p2")
        asyncio.run(on_sticker(message1, bot))
        asyncio.run(on_sticker(message2, bot))
        self.assertEqual(bot.get_calls, ["funpack"])

    def test_pack_error_falls_back_to_pool(self):
        bot = FakeBot(error=PACK_ERROR)
        message, sent = self.make_sticker_message("first")
        asyncio.run(on_sticker(message, bot))
        self.assertEqual(sent, ["first"])

    def test_sticker_without_pack_falls_back_to_pool(self):
        bot = FakeBot()
        message, sent = self.make_sticker_message("lonely", pack_name=None)
        asyncio.run(on_sticker(message, bot))
        self.assertEqual(sent, ["lonely"])
        self.assertEqual(bot.get_calls, [])


if __name__ == "__main__":
    unittest.main()