"""Чистые текстовые хелперы: анафоры, плюрализация и блоки для промпта. Без aiogram."""
import random
import re

SUMMARY_INTROS = (
    "🔮 Саммари чата от Оракула",
    "📜 Саммари сообщений от Оракула",
    "✨ Выжимка чата от Оракула",
)

MAX_FACTS_IN_PROMPT = 10

_CONTEXT_MARKERS = frozenset((
    "это", "этом", "этой", "этих", "этот", "эта", "эти",
    "он", "она", "оно", "они", "его", "ее", "их",
    "ним", "ней", "них", "нему",
    "там", "тут", "тогда",
    "сам", "сама", "сами", "само",
    "себя", "себе",
    "такой", "такая", "такие", "таким", "такую",
))

_CONTINUATION_PHRASES = (
    "а теперь", "и теперь", "теперь",
    "еще раз", "давай еще", "дай еще", "придумай еще", "сделай еще",
    "напиши еще", "сгенерируй еще", "и еще",
    "продолжи", "повтори", "давай дальше",
    "то же самое", "тоже самое", "то же", "тоже", "так же",
    "аналогично", "как выше", "как в прошлый раз", "в прошлый раз",
    "по аналогии", "в том же духе", "в таком же духе",
    "в том же стиле", "в таком же стиле", "в том же формате",
)


def needs_context(text: str) -> bool:
    """Сообщение понятное только с историей: анафора («это», «он», «а ты сам?»)
    или продолжение темы («а теперь», «ещё раз», «продолжи»)."""
    lowered = text.lower().replace("ё", "е")
    if any(phrase in lowered for phrase in _CONTINUATION_PHRASES):
        return True
    words = set(re.findall(r"[а-яa-z]+", lowered))
    return bool(words & _CONTEXT_MARKERS)


def messages_word(count: int) -> str:
    """Русская плюрализация: 1 сообщение, 2 сообщения, 5 сообщений."""
    if count % 10 == 1 and count % 100 != 11:
        return "сообщение"
    if 2 <= count % 10 <= 4 and (count % 100 < 10 or count % 100 >= 20):
        return "сообщения"
    return "сообщений"


def summary_prefix(count: int | None) -> str:
    """Интро суммаризации: понятно, что это саммари; число сообщений — если известно."""
    intro = random.choice(SUMMARY_INTROS)
    if count is None:
        return f"{intro}:\n\n"
    return f"{intro} — {count} {messages_word(count)}:\n\n"


def facts_word(count: int) -> str:
    """Русская плюрализация: 1 факт, 2 факта, 5 фактов."""
    if count % 10 == 1 and count % 100 != 11:
        return "факт"
    if 2 <= count % 10 <= 4 and (count % 100 < 10 or count % 100 >= 20):
        return "факта"
    return "фактов"


def facts_block(facts: list[str]) -> str:
    """Блок фактов о собеседнике для системного промпта; пустая строка, если фактов нет."""
    if not facts:
        return ""
    lines = "\n".join(f"- {fact}" for fact in facts[:MAX_FACTS_IN_PROMPT])
    return (
        "\n\nЧто ты знаешь о собеседнике:\n"
        f"{lines}\n"
        "Упоминай факт в ответе только если он уместен к теме; "
        "иначе не напоминай о нём и не перечисляй всё подряд."
    )