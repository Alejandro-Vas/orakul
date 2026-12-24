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

    def test_keeps_inline_label_content(self):
        self.assertEqual(
            clean_answer("Голова как трамплин: режим"), "Голова как трамплин: режим"
        )

    def test_collapses_blank_lines(self):
        self.assertEqual(clean_answer("a\n\n\n\nb"), "a\n\nb")

    def test_empty_and_none(self):
        self.assertEqual(clean_answer(""), "")
        self.assertIsNone(clean_answer(None))


if __name__ == "__main__":
    unittest.main()