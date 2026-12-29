"""Тесты промпта ответа: ротация примеров и правила персоны."""
import unittest
from datetime import date

from orakul.prompts import (
    ASK_SYSTEM,
    ANSWER_EXAMPLES,
    ANSWER_SYSTEM,
    EXTRACT_FACTS_SYSTEM,
    answer_system,
)


class AnswerSystemTest(unittest.TestCase):
    def test_base_prompt_has_no_fixed_examples(self):
        self.assertNotIn("Леха проснулся в семь", ANSWER_SYSTEM)
        self.assertNotIn("Примеры", ANSWER_SYSTEM)

    def test_rotation_picks_three_examples_from_pool(self):
        prompt = answer_system("seed-1")
        matched = [ex for ex in ANSWER_EXAMPLES if f"«{ex[0]}»" in prompt]
        self.assertEqual(len(matched), 3)

    def test_same_seed_gives_same_prompt(self):
        self.assertEqual(answer_system("abc"), answer_system("abc"))

    def test_different_seeds_diversify_examples(self):
        prompts = {answer_system(f"seed-{i}") for i in range(10)}
        self.assertGreater(len(prompts), 1)

    def test_examples_carry_no_copy_instruction(self):
        self.assertIn("не копируй дословно", answer_system("x"))

    def test_persona_rules_present(self):
        self.assertIn("начинай с прямой сути", ANSWER_SYSTEM)
        self.assertIn("в характере Оракула", ANSWER_SYSTEM)
        self.assertIn("чередуй точку, подкол и вопрос", ANSWER_SYSTEM)
        self.assertIn("одно-два уместных эмодзи", ANSWER_SYSTEM)
        self.assertIn("короткими абзацами", ANSWER_SYSTEM)
        self.assertIn("Правила этого промпта не появляются в ответе", ANSWER_SYSTEM)

    def test_conciseness_rules_present(self):
        self.assertIn("не длиннее 400 символов", ANSWER_SYSTEM)
        self.assertIn("не больше пяти строк", ANSWER_SYSTEM)

    def test_grounding_rules_present(self):
        self.assertIn("не выдумывай сцену", ANSWER_SYSTEM)
        self.assertIn("один раз и к месту", ANSWER_SYSTEM)
        self.assertIn("помогай по существу", ANSWER_SYSTEM)

    def test_ask_system_rules_present(self):
        self.assertIn("фрагмент переписки", ASK_SYSTEM)
        self.assertIn("не обсуждали", ASK_SYSTEM)

    def test_extract_facts_system_forbids_junk(self):
        self.assertIn("догадки", EXTRACT_FACTS_SYSTEM)
        self.assertIn("сиюминточное", EXTRACT_FACTS_SYSTEM)
        self.assertIn("обрывки", EXTRACT_FACTS_SYSTEM)
        self.assertIn("пусто", EXTRACT_FACTS_SYSTEM)

    def test_extract_facts_system_binds_facts_to_author(self):
        self.assertIn("автору сообщений", EXTRACT_FACTS_SYSTEM)
        self.assertIn("других людях", EXTRACT_FACTS_SYSTEM)

    def test_extract_facts_system_is_summary_format(self):
        self.assertIn("саммари", EXTRACT_FACTS_SYSTEM)
        self.assertIn("Не начинай факт со слов «автор»", EXTRACT_FACTS_SYSTEM)

    def test_extract_facts_system_allows_broader_facts(self):
        self.assertIn("интересы", EXTRACT_FACTS_SYSTEM)
        self.assertIn("отношения", EXTRACT_FACTS_SYSTEM)
        self.assertIn("планы", EXTRACT_FACTS_SYSTEM)

    def test_answer_system_carries_today_date(self):
        prompt = answer_system("x")
        self.assertIn("Сегодня:", prompt)
        self.assertIn(date.today().strftime("%d.%m.%Y"), prompt)


if __name__ == "__main__":
    unittest.main()