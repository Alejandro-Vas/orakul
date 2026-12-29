"""Тесты /games: логика угадки, зачётная книжка game_scores, коллбэки игр."""
import asyncio
import random
import sqlite3
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

from bot import history
from bot.games import (
    ACTIVE_GAMES,
    DUEL_TOPICS,
    WHO_MIN_LINES,
    ActiveDuel,
    build_who_question,
    parse_author_line,
)
from bot.handlers import (
    RESPONSE_CACHE,
    games_keyboard,
    on_duel_start,
    on_duel_vote,
    on_games,
    on_roast,
    on_who_start,
    on_who_vote,
)
from orakul import storage
from orakul.config import Config
from orakul.llm import LLMError
from orakul.prompts import DUEL_PERSONAS
from tests.test_ask_llm import FakeBot, FakeLLM, FakeStreamMessage


def make_config(db_path: str) -> Config:
    return Config(
        bot_token=None,
        llm_base_url="http://127.0.0.1:9999",
        llm_model="test-model",
        llm_timeout=1.0,
        max_input_chars=10000,
        max_concurrent_updates=4,
        rate_limit_seconds=0,
        rate_limit_burst=3,
        db_path=db_path,
        dashboard_password=None,
        dashboard_secret=None,
        dashboard_host="127.0.0.1",
        dashboard_port=8090,
    )


def read_points(db_path: str, game: str, key: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT points FROM game_scores WHERE game = ? AND key = ?",
            (game, key),
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


class GameMessage:
    def __init__(
        self,
        chat_id=1,
        chat_type="supergroup",
        text=None,
        reply_to=None,
        author_id=42,
        full_name="Александр В",
    ):
        self.bot = FakeBot()
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.from_user = SimpleNamespace(id=author_id, username="vasin", full_name=full_name)
        self.text = text
        self.message_id = 100
        self.reply_to_message = reply_to
        self.answers = []
        self.edited = None
        self.last_reply_markup = None
        self._next_id = 200

    async def answer(self, text, reply_markup=None):
        self.answers.append(text)
        self.last_reply_markup = reply_markup
        self._next_id += 1
        return FakeStreamMessage(self, self._next_id)

    async def edit_text(self, text, reply_markup=None):
        self.edited = text
        self.last_reply_markup = reply_markup


class GameCallback:
    def __init__(self, data, message=None, user_id=42, full_name="Александр В"):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, username="vasin", full_name=full_name)
        self.message = message if message is not None else GameMessage()
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append(text)


def group_history_lines():
    authors = ("Александр В", "Евгений", "Ксения")
    return deque(
        [f"{authors[i % 3]}: сообщение номер {i}" for i in range(WHO_MIN_LINES + 2)],
        maxlen=history.HISTORY_LIMIT,
    )


class ParseAuthorLineTest(unittest.TestCase):
    def test_parses_name_and_text(self):
        self.assertEqual(parse_author_line("Вася: привет"), ("Вася", "привет"))

    def test_without_colon_is_none(self):
        self.assertIsNone(parse_author_line("просто текст"))

    def test_empty_author_or_text_is_none(self):
        self.assertIsNone(parse_author_line(": текст"))
        self.assertIsNone(parse_author_line("Вася:"))


class BuildWhoQuestionTest(unittest.TestCase):
    def setUp(self):
        history.CHAT_HISTORY.clear()

    def tearDown(self):
        history.CHAT_HISTORY.clear()

    def test_too_few_lines_is_none(self):
        history.CHAT_HISTORY[1] = deque(
            [f"Автор {i}: текст {i}" for i in range(2)], maxlen=history.HISTORY_LIMIT
        )
        self.assertIsNone(build_who_question(1))

    def test_single_author_is_none(self):
        history.CHAT_HISTORY[1] = deque(
            [f"Единственный: текст {i}" for i in range(WHO_MIN_LINES)],
            maxlen=history.HISTORY_LIMIT,
        )
        self.assertIsNone(build_who_question(1))

    def test_question_options_are_consistent(self):
        history.CHAT_HISTORY[1] = group_history_lines()
        question = build_who_question(1, rng=random.Random(7))
        self.assertIsNotNone(question)
        self.assertIn(question.author, question.options)
        self.assertEqual(len(set(question.options)), len(question.options))
        self.assertLessEqual(len(question.options), 4)
        self.assertGreaterEqual(len(question.options), 2)
        self.assertEqual(question.options[question.correct_index], question.author)

    def test_two_authors_give_two_options(self):
        history.CHAT_HISTORY[1] = deque(
            [f"{'Александр В' if i % 2 else 'Евгений'}: текст {i}" for i in range(WHO_MIN_LINES)],
            maxlen=history.HISTORY_LIMIT,
        )
        question = build_who_question(1, rng=random.Random(1))
        self.assertEqual(len(question.options), 2)
        self.assertEqual(question.options[question.correct_index], question.author)

    def test_quote_comes_from_history(self):
        history.CHAT_HISTORY[1] = group_history_lines()
        texts = {line.split(": ", 1)[1] for line in history.CHAT_HISTORY[1]}
        question = build_who_question(1, rng=random.Random(3))
        self.assertIn(question.text, texts)


class GameScoresStorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "games.db")
        storage.init_db(self.db)

    def test_points_accumulate(self):
        self.assertEqual(storage.add_game_point(self.db, game="who", key="42"), 1)
        self.assertEqual(storage.add_game_point(self.db, game="who", key="42"), 2)

    def test_games_are_isolated(self):
        storage.add_game_point(self.db, game="who", key="42")
        self.assertEqual(storage.add_game_point(self.db, game="duel", key="Кот"), 1)
        self.assertEqual(read_points(self.db, "who", "42"), 1)


class GamesMenuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "menu.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)

    def test_menu_offers_three_games(self):
        message = GameMessage(text="/games")
        asyncio.run(on_games(message, self.config))
        buttons = [
            button.callback_data
            for row in message.last_reply_markup.inline_keyboard
            for button in row
        ]
        self.assertEqual(buttons, ["game:who", "game:roast", "game:duel"])

    def test_keyboard_builds_rows(self):
        markup = games_keyboard()
        self.assertEqual(len(markup.inline_keyboard), 3)


class WhoGameTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "who.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        history.CHAT_HISTORY[1] = group_history_lines()
        ACTIVE_GAMES.clear()
        RESPONSE_CACHE.clear()

    def tearDown(self):
        ACTIVE_GAMES.clear()
        RESPONSE_CACHE.clear()
        history.CHAT_HISTORY.clear()

    def test_start_posts_question_with_buttons(self):
        callback = GameCallback("game:who")
        asyncio.run(on_who_start(callback, self.config))
        self.assertIn(1, ACTIVE_GAMES)
        self.assertIn("Кто это сказал", callback.message.edited)
        buttons = [
            button.callback_data
            for row in callback.message.last_reply_markup.inline_keyboard
            for button in row
        ]
        self.assertTrue(all(data.startswith("who:") for data in buttons))

    def test_start_without_history_toasts(self):
        history.CHAT_HISTORY.clear()
        callback = GameCallback("game:who")
        asyncio.run(on_who_start(callback, self.config))
        self.assertIn("угадывать", callback.answers[0])
        self.assertEqual(len(ACTIVE_GAMES), 0)

    def test_correct_vote_awards_point_and_reveals(self):
        start = GameCallback("game:who")
        asyncio.run(on_who_start(start, self.config))
        question = ACTIVE_GAMES[1]
        callback = GameCallback(
            f"who:{question.correct_index}",
            message=GameMessage(),
            user_id=77,
            full_name="Евгений",
        )
        asyncio.run(on_who_vote(callback, self.config))
        self.assertIn("Верно", callback.answers[0])
        self.assertIn("Верно", callback.message.edited)
        self.assertEqual(read_points(self.db, "who", "77"), 1)
        self.assertEqual(len(ACTIVE_GAMES), 0)

    def test_wrong_vote_reveals_author_without_point(self):
        start = GameCallback("game:who")
        asyncio.run(on_who_start(start, self.config))
        question = ACTIVE_GAMES[1]
        wrong = (question.correct_index + 1) % len(question.options)
        callback = GameCallback(f"who:{wrong}")
        asyncio.run(on_who_vote(callback, self.config))
        self.assertIn("Мимо", callback.answers[0])
        self.assertIn(question.author, callback.message.edited)
        self.assertEqual(read_points(self.db, "who", "42"), 0)

    def test_vote_on_stale_question_toasts(self):
        callback = GameCallback("who:0")
        asyncio.run(on_who_vote(callback, self.config))
        self.assertIn("устарел", callback.answers[0])


class RoastTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "roast.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        history.CHAT_HISTORY[1] = deque(
            ["Александр В: я генерал", "Евгений: ага", "Александр В: запомни"],
            maxlen=history.HISTORY_LIMIT,
        )
        ACTIVE_GAMES.clear()
        RESPONSE_CACHE.clear()

    def tearDown(self):
        ACTIVE_GAMES.clear()
        RESPONSE_CACHE.clear()
        history.CHAT_HISTORY.clear()

    def test_roast_uses_facts_and_messages(self):
        storage.add_user_fact(self.db, user_id=42, fact="считает себя генералом")
        callback = GameCallback("game:roast")
        llm = FakeLLM(answer="Жарко было.")
        asyncio.run(on_roast(callback, llm, self.config, me_id=7))
        self.assertIn("считает себя генералом", llm.last_system_content)
        self.assertIn("я генерал", llm.last_user_content)
        self.assertIn("Жарко было", callback.message.edited)

    def test_roast_without_material_toasts(self):
        history.CHAT_HISTORY[1] = deque(
            ["Другой человек: привет"], maxlen=history.HISTORY_LIMIT
        )
        callback = GameCallback("game:roast")
        llm = FakeLLM(answer="не должно вызваться")
        asyncio.run(on_roast(callback, llm, self.config, me_id=7))
        self.assertIn("Жечь некого", callback.answers[0])
        self.assertEqual(llm.calls, 0)

    def test_reply_roasts_message_author(self):
        storage.add_user_fact(self.db, user_id=99, fact="любит борщ")
        replied = SimpleNamespace(
            from_user=SimpleNamespace(id=99, username="evgeniibv", full_name="Евгений")
        )
        callback = GameCallback("game:roast", message=GameMessage(reply_to=replied))
        llm = FakeLLM(answer="борщ ответит")
        asyncio.run(on_roast(callback, llm, self.config, me_id=7))
        self.assertIn("любит борщ", llm.last_system_content)

    def test_reply_to_bot_roasts_tapper(self):
        bot_message = SimpleNamespace(
            from_user=SimpleNamespace(id=7, username="orakul_bot", full_name="Оракул")
        )
        callback = GameCallback("game:roast", message=GameMessage(reply_to=bot_message))
        llm = FakeLLM(answer="сам себя жгу")
        asyncio.run(on_roast(callback, llm, self.config, me_id=7))
        self.assertIn("я генерал", llm.last_user_content)


class DuelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "duel.db")
        storage.init_db(self.db)
        self.config = make_config(self.db)
        ACTIVE_GAMES.clear()
        RESPONSE_CACHE.clear()

    def tearDown(self):
        ACTIVE_GAMES.clear()
        RESPONSE_CACHE.clear()

    def test_start_pits_two_personas(self):
        callback = GameCallback("game:duel")
        llm = FakeLLM(answer="аргумент")
        asyncio.run(on_duel_start(callback, llm, self.config))
        duel = ACTIVE_GAMES[1]
        self.assertIsInstance(duel, ActiveDuel)
        self.assertNotEqual(duel.persona_a, duel.persona_b)
        self.assertIn(duel.topic, DUEL_TOPICS)
        self.assertEqual(llm.calls, 2)
        battle = callback.message.edited
        self.assertIn("Баттл", battle)
        self.assertIn(duel.persona_a[0], battle)
        self.assertIn(duel.persona_b[0], battle)
        votes = [
            button.callback_data
            for row in callback.message.last_reply_markup.inline_keyboard
            for button in row
        ]
        self.assertEqual(votes, ["vote:a", "vote:b"])

    def test_start_shows_first_argument_while_waiting(self):
        callback = GameCallback("game:duel")
        llm = FakeLLM(answer="первая реплика")
        asyncio.run(on_duel_start(callback, llm, self.config))
        duel = ACTIVE_GAMES[1]
        self.assertIn(duel.persona_a[0], callback.message.edited)

    def test_second_press_blocked_while_duel_running(self):
        ACTIVE_GAMES[1] = ActiveDuel(
            topic="тема", persona_a=DUEL_PERSONAS[0], persona_b=DUEL_PERSONAS[1]
        )
        callback = GameCallback("game:duel")
        llm = FakeLLM(answer="арг")
        asyncio.run(on_duel_start(callback, llm, self.config))
        self.assertIn("уже на арене", callback.answers[0])
        self.assertEqual(llm.calls, 0)

    def test_model_error_sends_fallback(self):
        callback = GameCallback("game:duel")
        llm = FakeLLM(error=LLMError("туманы кончились"))
        asyncio.run(on_duel_start(callback, llm, self.config))
        self.assertIn("не вытянула", callback.message.edited)
        self.assertEqual(len(ACTIVE_GAMES), 0)

    def test_vote_awards_persona_point(self):
        start = GameCallback("game:duel")
        asyncio.run(on_duel_start(start, FakeLLM(answer="арг"), self.config))
        duel = ACTIVE_GAMES[1]
        vote_message = start.message
        callback = GameCallback("vote:a", message=vote_message)
        asyncio.run(on_duel_vote(callback, self.config))
        self.assertIn("Народ выбрал", callback.answers[0])
        self.assertIn("Народная победа", vote_message.edited)
        self.assertEqual(read_points(self.db, "duel", duel.persona_a[0]), 1)

    def test_vote_once_per_user(self):
        start = GameCallback("game:duel")
        asyncio.run(on_duel_start(start, FakeLLM(answer="арг"), self.config))
        duel = ACTIVE_GAMES[1]
        asyncio.run(on_duel_vote(GameCallback("vote:a", message=start.message), self.config))
        second = GameCallback("vote:b", message=start.message, user_id=42)
        asyncio.run(on_duel_vote(second, self.config))
        self.assertIn("уже голосовал", second.answers[0])
        self.assertEqual(read_points(self.db, "duel", duel.persona_a[0]), 1)
        self.assertEqual(read_points(self.db, "duel", duel.persona_b[0]), 0)

    def test_vote_on_finished_duel_toasts(self):
        callback = GameCallback("vote:a")
        asyncio.run(on_duel_vote(callback, self.config))
        self.assertIn("завершился", callback.answers[0])

    def test_personas_have_names_and_styles(self):
        for name, style in DUEL_PERSONAS:
            self.assertTrue(name)
            self.assertTrue(style)


if __name__ == "__main__":
    unittest.main()