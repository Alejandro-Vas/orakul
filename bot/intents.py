"""Распознавание действий в свободном тексте: ключевые слова — «суммаризуй», «стань мудрее»."""

SUMMARIZE_HINTS = (
    "суммариз",
    "саммари",
    "перескажи",
    "резюмируй",
    "обобщи",
    "подытожь",
    "сожми",
    "выжим",
    "реферат",
)
WISDOM_UP_HINTS = ("мудре", "глубже")


def detect_intents(text: str) -> tuple[bool, bool]:
    """Возвращает (нужно_суммаризовать, нужно_стать_мудрее) — поиск по ключевым словам, без учёта регистра."""
    lowered = text.lower()
    wants_summary = any(hint in lowered for hint in SUMMARIZE_HINTS)
    wants_wisdom = any(hint in lowered for hint in WISDOM_UP_HINTS)
    return wants_summary, wants_wisdom