"""Гейтинг ответов в группе: упоминание бота или ответ на его сообщение."""
from aiogram.types import Message


def is_reply_to_bot(message: Message, me_id: int) -> bool:
    """Ответ именно на сообщение бота."""
    replied = message.reply_to_message
    has_reply = replied is not None
    has_author = has_reply and replied.from_user is not None
    if not has_author:
        return False
    return replied.from_user.id == me_id


def is_bot_mentioned(message: Message, me_username: str) -> bool:
    """Есть ли в тексте упоминание @username бота."""
    text = message.text
    if text is None:
        return False
    return f"@{me_username}" in text.lower()