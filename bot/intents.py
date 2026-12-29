"""Распознавание действий в свободном тексте: ключевые слова — «суммаризуй», «стань мудрее», «запомни»."""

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
WISDOM_UP_HINTS = (
    "стань мудре",
    "стань мудр",
    "станешь мудре",
    "стать мудре",
    "стало мудре",
    "становись мудре",
    "сделай мудре",
    "сделай глубже",
    "будь мудре",
    "добавь мудрост",
    "больше мудрост",
    "копай глубже",
    "стань глубже",
    "отвечай глубже",
    "говори глубже",
    "углуби",
)
REMEMBER_HINTS = (
    "запомни-ка",
    "запомни ка",
    "запомни",
    "запиши-ка",
    "запиши ка",
    "запиши",
)


def _normalize(text: str) -> str:
    """lower + ё→е: люди печатают «е» вместо «ё»; позиции символов сохраняются."""
    return text.lower().replace("ё", "е")


def _find_remember_hint(lowered: str) -> tuple[int, str] | None:
    """Первая позиция хинта, за которым не идёт буква: «запиши» — да, «запишите» — нет."""
    for hint in REMEMBER_HINTS:
        start = 0
        while (pos := lowered.find(hint, start)) != -1:
            end = pos + len(hint)
            if end >= len(lowered) or not lowered[end].isalpha():
                return pos, hint
            start = pos + 1
    return None


def detect_intents(text: str) -> tuple[bool, bool, bool]:
    """Возвращает (нужно_суммаризовать, нужно_стать_мудрее, нужно_запомнить) — поиск по ключевым словам, без учёта регистра."""
    lowered = _normalize(text)
    wants_summary = any(hint in lowered for hint in SUMMARIZE_HINTS)
    wants_wisdom = any(hint in lowered for hint in WISDOM_UP_HINTS)
    wants_remember = _find_remember_hint(lowered) is not None
    return wants_summary, wants_wisdom, wants_remember


def extract_fact(text: str) -> str | None:
    """Достаёт факт из текста с хинтом «запомни X»; None, если факта нет или он пуст."""
    found = _find_remember_hint(_normalize(text))
    if found is None:
        return None
    pos, hint = found
    fact = text[pos + len(hint):].lstrip("-,: \t").strip()
    if fact.lower().startswith("что"):
        fact = fact[3:].lstrip(",: \t").strip()
    return fact or None


EXPLICIT_REFLECT_HINTS = ("подумай", "подумать", "размышля", "поразмысл", "задумайся")
DEEP_REFLECT_HINTS = (
    "в чем смысл",
    "смысл жизни",
    "смысл бытия",
    "зачем",
    "судьба",
    "бытие",
    "счастье",
    "смерть",
    "душа",
    "карма",
    "предназначение",
    "вселенная",
    "почему так",
)
FACTUAL_MARKERS = ("сколько", "какой", "какая", "какие", "когда", "кто", "где")


def wants_reflection(text: str) -> bool:
    """Нужно ли размышлять вслух: явная просьба «подумай» или глубокий вопрос без фактических маркеров."""
    lowered = _normalize(text)
    if any(hint in lowered for hint in EXPLICIT_REFLECT_HINTS):
        return True
    if any(marker in lowered for marker in FACTUAL_MARKERS):
        return False
    return any(hint in lowered for hint in DEEP_REFLECT_HINTS)