"""Тесты форматирования: clean_answer."""
import unittest

from bot.formatting import clean_answer


class CleanAnswerTest(unittest.TestCase):
    def test_strips_bold_markers(self):
        self.assertEqual(clean_answer("**bold** text"), "bold text")

    def test_strips_bullet_markers(self):
        self.assertEqual(clean_answer("*   item"), "item")
        self.assertEqual(clean_answer("- item"), "item")
        self.assertEqual(clean_answer("• item"), "item")

    def test_strips_numbered_markers(self):
        self.assertEqual(clean_answer("1. item"), "item")
        self.assertEqual(clean_answer("2) item"), "item")

    def test_strips_section_labels(self):
        self.assertEqual(clean_answer("Итог: вывод"), "вывод")
        self.assertEqual(clean_answer("Вывод: факт"), "факт")
        self.assertEqual(clean_answer("Тезисы: пункты"), "пункты")

    def test_strips_meta_labels(self):
        self.assertEqual(clean_answer("Суть: ответ.\nКорень: глубже."), "ответ.\nглубже.")
        self.assertEqual(clean_answer("Вердикт: готово"), "готово")

    def test_strips_label_with_prefix_and_suffix(self):
        self.assertEqual(clean_answer("Точная суть вопроса: ясно"), "ясно")
        self.assertEqual(clean_answer("Шутка за чашкой кофе: смешно"), "смешно")
        self.assertEqual(clean_answer("Ситуация в айти: сложная"), "сложная")

    def test_strips_meta_phrases(self):
        self.assertEqual(clean_answer("Вот тебе ответ на твой вопрос: четыре"), "четыре")
        self.assertEqual(clean_answer("Если ты спросил: да"), "да")
        self.assertEqual(clean_answer("Вот твой ответ: шесть"), "шесть")

    def test_keeps_inline_label_content(self):
        self.assertEqual(
            clean_answer("Голова как трамплин: режим"), "Голова как трамплин: режим"
        )

    def test_strips_mid_sentence_labels(self):
        self.assertEqual(
            clean_answer("Пей кофе. Вердикт: утро началось."), "Пей кофе. утро началось."
        )
        self.assertEqual(
            clean_answer("Жизнь сложна. Мой совет: не бойся."), "Жизнь сложна. не бойся."
        )
        self.assertEqual(clean_answer("Что делать? Ответ: жить."), "Что делать? жить.")

    def test_keeps_reflection_arrow_format(self):
        text = "🤔 Размышляю: думаем.\n→ Ответ: да."
        self.assertEqual(clean_answer(text), text)

    def test_collapses_blank_lines(self):
        self.assertEqual(clean_answer("a\n\n\n\nb"), "a\n\nb")

    def test_empty_and_none(self):
        self.assertEqual(clean_answer(""), "")
        self.assertIsNone(clean_answer(None))


if __name__ == "__main__":
    unittest.main()