"""Тесты ResponseCache: TTL, ключи по юзеру и промпту, нормализация."""
import time
import unittest

from bot.cache import ResponseCache


class ResponseCacheTest(unittest.TestCase):
    def test_hit_within_ttl(self):
        cache = ResponseCache(ttl_seconds=30.0)
        cache.set(1, "sys", "привет", "ответ")
        self.assertEqual(cache.get(1, "sys", "привет"), "ответ")

    def test_miss_after_ttl(self):
        cache = ResponseCache(ttl_seconds=0.05)
        cache.set(1, "sys", "привет", "ответ")
        time.sleep(0.1)
        self.assertIsNone(cache.get(1, "sys", "привет"))

    def test_different_user_misses(self):
        cache = ResponseCache(ttl_seconds=30.0)
        cache.set(1, "sys", "привет", "ответ")
        self.assertIsNone(cache.get(2, "sys", "привет"))

    def test_different_prompt_misses(self):
        cache = ResponseCache(ttl_seconds=30.0)
        cache.set(1, "answer", "текст", "ответ")
        self.assertIsNone(cache.get(1, "summary", "текст"))

    def test_normalize_case_and_spaces(self):
        cache = ResponseCache(ttl_seconds=30.0)
        cache.set(1, "sys", "  Привет\n  мир  ", "ответ")
        self.assertEqual(cache.get(1, "sys", "привет   мир"), "ответ")

    def test_set_overwrites(self):
        cache = ResponseCache(ttl_seconds=30.0)
        cache.set(1, "sys", "запрос", "старый")
        cache.set(1, "sys", "запрос", "новый")
        self.assertEqual(cache.get(1, "sys", "запрос"), "новый")

    def test_expired_entries_purged_on_set(self):
        cache = ResponseCache(ttl_seconds=0.05)
        cache.set(1, "sys", "старый", "ответ")
        time.sleep(0.1)
        cache.set(2, "sys", "новый", "ответ")
        self.assertEqual(len(cache._store), 1)

    def test_clear(self):
        cache = ResponseCache(ttl_seconds=30.0)
        cache.set(1, "sys", "запрос", "ответ")
        cache.clear()
        self.assertIsNone(cache.get(1, "sys", "запрос"))


if __name__ == "__main__":
    unittest.main()