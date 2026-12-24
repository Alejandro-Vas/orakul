"""Тесты гейтинга: is_reply_to_bot, is_bot_mentioned."""
import unittest
from types import SimpleNamespace

from bot.gating import is_bot_mentioned, is_reply_to_bot


def make_message(text=None, reply_to=None, author_id=None):
    author = SimpleNamespace(id=author_id) if author_id is not None else None
    return SimpleNamespace(text=text, reply_to_message=reply_to, from_user=author)


class IsReplyToBotTest(unittest.TestCase):
    def test_reply_to_bot_message(self):
        bot_msg = make_message(text="ответ бота", author_id=99)
        msg = make_message(reply_to=bot_msg)
        self.assertTrue(is_reply_to_bot(msg, me_id=99))

    def test_reply_to_other_user(self):
        other_msg = make_message(text="чужое", author_id=7)
        msg = make_message(reply_to=other_msg)
        self.assertFalse(is_reply_to_bot(msg, me_id=99))

    def test_no_reply(self):
        msg = make_message(text="просто текст")
        self.assertFalse(is_reply_to_bot(msg, me_id=99))


class IsBotMentionedTest(unittest.TestCase):
    def test_mention_in_text(self):
        msg = make_message(text="эй @orakul_ai_pro_bot, ответь")
        self.assertTrue(is_bot_mentioned(msg, me_username="orakul_ai_pro_bot"))

    def test_no_mention(self):
        msg = make_message(text="обычное сообщение")
        self.assertFalse(is_bot_mentioned(msg, me_username="orakul_ai_pro_bot"))

    def test_no_text(self):
        msg = make_message(text=None)
        self.assertFalse(is_bot_mentioned(msg, me_username="orakul_ai_pro_bot"))


if __name__ == "__main__":
    unittest.main()