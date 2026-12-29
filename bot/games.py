"""Игровая логика /games: угадайка «кто это сказал», темы баттла, активные игры по чатам."""
import random
from dataclasses import dataclass, field

from bot.history import CHAT_HISTORY

WHO_SCAN_LIMIT = 500
WHO_MIN_LINES = 10
WHO_MAX_OPTIONS = 4

DUEL_TOPICS = (
    "шаурма — это еда или образ жизни",
    "кот или барон: кто выше",
    "понедельник — враг или козёл отпущения",
    "чесночный хлеб в борще: грех или традиция",
    "дача — место силы или приговор",
    "кто прав: тот, кто опоздал, или тот, кто ждёт",
    "микроволновка — портал в другой мир",
    "шашлык на углях или на газе: вопрос чести",
)

ACTIVE_GAMES: dict[int, "WhoQuestion | ActiveDuel"] = {}


@dataclass
class WhoQuestion:
    """Вопрос угадки: цитата из истории, автор и перемешанные варианты-имена."""

    author: str
    text: str
    options: list[str]
    correct_index: int


@dataclass
class ActiveDuel:
    """Активный баттл чата: тема, две персоны, их аргументы и уже проголосовавшие."""

    topic: str
    persona_a: tuple[str, str]
    persona_b: tuple[str, str]
    argument_a: str = ""
    argument_b: str = ""
    voted: set[int] = field(default_factory=set)


def parse_author_line(line: str) -> tuple[str, str] | None:
    """Разбирает строку истории «Имя: текст» на автора и текст; None, если не формат."""
    author, sep, text = line.partition(":")
    if not sep or not author.strip() or not text.strip():
        return None
    return author.strip(), text.strip()


def build_who_question(
    chat_id: int, rng: random.Random | None = None
) -> WhoQuestion | None:
    """Вопрос «кто это сказал»: случайная цитата из истории чата и имена-варианты
    вместе с верным автором. None, если строк мало или в чате писал один автор."""
    rng = rng or random
    lines = list(CHAT_HISTORY.get(chat_id, []))[-WHO_SCAN_LIMIT:]
    parsed = [pair for pair in (parse_author_line(line) for line in lines) if pair]
    if len(parsed) < WHO_MIN_LINES:
        return None
    authors = sorted({author for author, _ in parsed})
    if len(authors) < 2:
        return None
    author, text = rng.choice(parsed)
    others = [name for name in authors if name != author]
    option_count = min(WHO_MAX_OPTIONS, len(authors))
    options = [author, *rng.sample(others, option_count - 1)]
    rng.shuffle(options)
    return WhoQuestion(
        author=author,
        text=text,
        options=options,
        correct_index=options.index(author),
    )