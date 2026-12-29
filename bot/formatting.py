"""Форматирование ответов: очистка от markdown-структуры и разбивка под лимит Telegram."""
import re

TELEGRAM_MESSAGE_LIMIT = 4096

BULLET_RE = re.compile(r"^[*\-•–]\s+")
NUMBERED_RE = re.compile(r"^\d+[.)]\s+")
SECTION_LABEL_RE = re.compile(
    r"^(вывод|итог|тезисы|заключение|резюме|подытог)\s*:?\s*",
    re.IGNORECASE,
)
META_LABEL_RE = re.compile(
    r"^(?:(?:точная|точное|абсурдная|абсурдный|короткая|коротко|итоговая|итоговый|ваша|мой|твой)\s+)?"
    r"(?:суть|корень|вердикт|контекст|шутка|абсурд\w*|совет\w*|ответ\w*|вопрос\w*|"
    r"проверк\w*|ситуаци\w*|короче|итог\w*|вывод\w*|тезис\w*|заключени\w*|резюме|подытог\w*|"
    r"план\s+действий|последнее\s+слово|личная\s+жизнь|история|физика|климат|питание)"
    r"(?:\s+\S+){0,3}\s*:\s*",
    re.IGNORECASE,
)
META_PHRASE_RE = re.compile(
    r"^(?:вот тебе ответ на твой вопрос|вот твой ответ|вот что происходит|если ты спросил(?:ишь)?)\s*:\s*",
    re.IGNORECASE,
)
MID_META_LABEL_RE = re.compile(
    r"(?<=[.!?…])\s+(?:(?:точная|точное|короткая|коротко|итоговая|итоговый|ваша|мой|твой)\s+)?"
    r"(?:суть|корень|вердикт|контекст|шутка|абсурд\w*|совет\w*|ответ\w*|вопрос\w*|"
    r"проверк\w*|ситуаци\w*|короче|итог\w*|вывод\w*|тезис\w*|заключени\w*|резюме|подытог\w*)\s*:\s*",
    re.IGNORECASE,
)


def clean_answer(text: str) -> str:
    """Убирает из ответа модели markdown-разметку и служебную структуру разделов."""
    if not text:
        return text
    text = text.replace("**", "").replace("__", "")
    lines = []
    for raw in text.split("\n"):
        line = raw.strip()
        line = BULLET_RE.sub("", line)
        line = NUMBERED_RE.sub("", line)
        line = SECTION_LABEL_RE.sub("", line)
        line = META_PHRASE_RE.sub("", line)
        line = META_LABEL_RE.sub("", line)
        line = MID_META_LABEL_RE.sub(" ", line)
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_for_telegram(text: str) -> list[str]:
    """Режет длинный текст на куски под лимит Telegram (4096 символов)."""
    chunks: list[str] = []
    while len(text) > TELEGRAM_MESSAGE_LIMIT:
        cut = text.rfind("\n", 0, TELEGRAM_MESSAGE_LIMIT)
        if cut <= 0:
            cut = TELEGRAM_MESSAGE_LIMIT
        chunks.append(text[:cut])
        text = text[cut:].lstrip()
    if text:
        chunks.append(text)
    return chunks or [""]