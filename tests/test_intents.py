"""Тесты распознавания намерений в свободном тексте."""
import asyncio
import unittest
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.filters.command import Command
from aiogram.types import Chat, Message, User

from bot.intents import detect_intents, extract_fact, wants_reflection


class DetectIntentsTest(unittest.TestCase):
    def test_plain_question_has_no_intents(self):
        self.assertEqual(detect_intents("какая погода за окном"), (False, False, False))

    def test_summarize_request(self):
        self.assertEqual(detect_intents("суммаризуй это"), (True, False, False))

    def test_summarize_synonyms(self):
        self.assertEqual(detect_intents("перескажи чат"), (True, False, False))
        self.assertEqual(detect_intents("саммари переписки"), (True, False, False))
        self.assertEqual(detect_intents("резюмируй текст"), (True, False, False))

    def test_summarize_more_synonyms(self):
        self.assertEqual(detect_intents("суммаризируй диалог"), (True, False, False))
        self.assertEqual(detect_intents("обобщи диалог"), (True, False, False))
        self.assertEqual(detect_intents("подытожь переписку"), (True, False, False))
        self.assertEqual(detect_intents("сожми текст"), (True, False, False))
        self.assertEqual(detect_intents("сделай выжимку"), (True, False, False))
        self.assertEqual(detect_intents("напиши реферат"), (True, False, False))

    def test_wisdom_request(self):
        self.assertEqual(detect_intents("стань мудрее"), (False, True, False))

    def test_wisdom_synonym_deeper(self):
        self.assertEqual(detect_intents("отвечай глубже"), (False, True, False))

    def test_wisdom_no_false_positive_on_sage_nouns(self):
        self.assertEqual(detect_intents("расскажи про мудреца"), (False, False, False))
        self.assertEqual(detect_intents("что думают мудрецы"), (False, False, False))

    def test_wisdom_request_forms(self):
        self.assertEqual(detect_intents("копай глубже"), (False, True, False))
        self.assertEqual(detect_intents("добавь мудрости"), (False, True, False))

    def test_remember_request(self):
        self.assertEqual(detect_intents("запомни, что я не люблю понедельники"), (False, False, True))

    def test_remember_synonyms(self):
        self.assertEqual(detect_intents("запиши: мой цвет — синий"), (False, False, True))
        self.assertEqual(detect_intents("запомни-ка, что завтра экзамен"), (False, False, True))

    def test_remember_not_triggered_by_inflected_forms(self):
        self.assertEqual(detect_intents("запишите это"), (False, False, False))
        self.assertEqual(detect_intents("не запоминай меня"), (False, False, False))

    def test_combined_request(self):
        self.assertEqual(detect_intents("суммаризовать и стать мудрее"), (True, True, False))

    def test_case_insensitive(self):
        self.assertEqual(detect_intents("СУММАРИЗУЙ!"), (True, False, False))
        self.assertEqual(detect_intents("ЗАПОМНИ кофе"), (False, False, True))

    def test_empty_text(self):
        self.assertEqual(detect_intents(""), (False, False, False))


class ExtractFactTest(unittest.TestCase):
    def test_plain_hint(self):
        self.assertEqual(extract_fact("запомни кофе"), "кофе")

    def test_hint_with_comma_and_chto(self):
        self.assertEqual(extract_fact("запомни, что я не люблю понедельники"), "я не люблю понедельники")

    def test_hint_with_colon(self):
        self.assertEqual(extract_fact("запиши: мой любимый цвет — синий"), "мой любимый цвет — синий")

    def test_hint_kа_variant(self):
        self.assertEqual(extract_fact("запомни-ка, что завтра экзамен"), "завтра экзамен")

    def test_case_insensitive_hint(self):
        self.assertEqual(extract_fact("Запомни чай"), "чай")

    def test_empty_fact_returns_none(self):
        self.assertIsNone(extract_fact("запомни"))
        self.assertIsNone(extract_fact("запомни, что"))

    def test_no_hint_returns_none(self):
        self.assertIsNone(extract_fact("просто текст без подсказки"))

    def test_inflected_form_returns_none(self):
        self.assertIsNone(extract_fact("запишите это"))


class WantsReflectionTest(unittest.TestCase):
    def test_explicit_hint_always_reflects(self):
        self.assertTrue(wants_reflection("подумай о чём спросить"))
        self.assertTrue(wants_reflection("размышляй красиво"))
        self.assertTrue(wants_reflection("поразмышляй вслух"))

    def test_explicit_hint_beats_factual_marker(self):
        self.assertTrue(wants_reflection("подумай, сколько это стоит"))

    def test_deep_question_reflects(self):
        self.assertTrue(wants_reflection("в чём смысл жизни"))
        self.assertTrue(wants_reflection("что сулит судьба"))
        self.assertTrue(wants_reflection("зачем мне этот код"))

    def test_factual_marker_blocks_reflection(self):
        self.assertFalse(wants_reflection("сколько весит вселенная"))
        self.assertFalse(wants_reflection("когда появилась душа"))

    def test_plain_question_does_not_reflect(self):
        self.assertFalse(wants_reflection("как дела"))
        self.assertFalse(wants_reflection("какая погода за окном"))
        self.assertFalse(wants_reflection("2+2*2"))

    def test_e_instead_of_je_reflects(self):
        self.assertTrue(wants_reflection("в чем смысл жизни"))
        self.assertTrue(wants_reflection("В ЧЕМ СМЫСЛ ЖИЗНИ"))

    def test_empty_text(self):
        self.assertFalse(wants_reflection(""))


class CyrillicCommandFilterTest(unittest.TestCase):
    """Русские slash-команды должны роутиться фильтром aiogram наравне с латинскими."""

    def _message(self, text: str) -> Message:
        return Message(
            message_id=1,
            date=datetime.now(timezone.utc),
            chat=Chat(id=1, type="private"),
            from_user=User(id=42, is_bot=False, first_name="Test"),
            text=text,
        )

    def test_filter_routes_cyrillic_command(self):
        bot = Bot(token="123456:TEST-AaBbCdEf")
        router_filter = Command("запомни", "remember")
        result = asyncio.run(router_filter(self._message("/запомни кофе"), bot))
        self.assertIsInstance(result, dict)
        self.assertEqual(result["command"].command, "запомни")

    def test_filter_routes_latin_command(self):
        bot = Bot(token="123456:TEST-AaBbCdEf")
        router_filter = Command("facts", "факты")
        result = asyncio.run(router_filter(self._message("/facts"), bot))
        self.assertIsInstance(result, dict)
        self.assertEqual(result["command"].command, "facts")

    def test_filter_rejects_unknown_command(self):
        bot = Bot(token="123456:TEST-AaBbCdEf")
        router_filter = Command("remember")
        self.assertFalse(asyncio.run(router_filter(self._message("/некоманда"), bot)))


if __name__ == "__main__":
    unittest.main()