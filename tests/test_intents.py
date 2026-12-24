"""Тесты распознавания намерений в свободном тексте."""
import unittest

from bot.intents import detect_intents


class DetectIntentsTest(unittest.TestCase):
    def test_plain_question_has_no_intents(self):
        self.assertEqual(detect_intents("какая погода за окном"), (False, False))

    def test_summarize_request(self):
        self.assertEqual(detect_intents("суммаризуй это"), (True, False))

    def test_summarize_synonyms(self):
        self.assertEqual(detect_intents("перескажи чат"), (True, False))
        self.assertEqual(detect_intents("саммари переписки"), (True, False))
        self.assertEqual(detect_intents("резюмируй текст"), (True, False))

    def test_summarize_more_synonyms(self):
        self.assertEqual(detect_intents("суммаризируй диалог"), (True, False))
        self.assertEqual(detect_intents("обобщи диалог"), (True, False))
        self.assertEqual(detect_intents("подытожь переписку"), (True, False))
        self.assertEqual(detect_intents("сожми текст"), (True, False))
        self.assertEqual(detect_intents("сделай выжимку"), (True, False))
        self.assertEqual(detect_intents("напиши реферат"), (True, False))

    def test_wisdom_request(self):
        self.assertEqual(detect_intents("стань мудрее"), (False, True))

    def test_wisdom_synonym_deeper(self):
        self.assertEqual(detect_intents("отвечай глубже"), (False, True))

    def test_combined_request(self):
        self.assertEqual(detect_intents("суммаризовать и стать мудрее"), (True, True))

    def test_case_insensitive(self):
        self.assertEqual(detect_intents("СУММАРИЗУЙ!"), (True, False))

    def test_empty_text(self):
        self.assertEqual(detect_intents(""), (False, False))


if __name__ == "__main__":
    unittest.main()