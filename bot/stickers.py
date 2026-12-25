"""Пул стикеров для ответов бота: file_id входящих стикеров, JSON на диске."""
import json
import random
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

POOL_LIMIT = 30

ROOT = Path(__file__).resolve().parents[1]
POOL_PATH = ROOT / "data" / "sticker_pool.json"

STICKER_POOL: list[str] = []


def save_pool() -> None:
    """Сохраняет пул стикеров на диск."""
    POOL_PATH.parent.mkdir(parents=True, exist_ok=True)
    POOL_PATH.write_text(json.dumps(STICKER_POOL), encoding="utf-8")


def load_pool() -> None:
    """Загружает пул стикеров с диска при старте."""
    if not POOL_PATH.exists():
        return
    try:
        payload = json.loads(POOL_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return
    STICKER_POOL.extend(str(item) for item in payload if isinstance(item, str))


def add_sticker(message: Message) -> None:
    """Запоминает file_id стикера в пуле: без дублей, в пределах POOL_LIMIT."""
    sticker = message.sticker
    if sticker is None:
        return
    file_id = sticker.file_id
    if not file_id or file_id in STICKER_POOL:
        return
    STICKER_POOL.append(file_id)
    if len(STICKER_POOL) > POOL_LIMIT:
        del STICKER_POOL[: len(STICKER_POOL) - POOL_LIMIT]
    save_pool()


def random_sticker() -> str | None:
    """Случайный file_id из пула или None, если пул пуст."""
    if not STICKER_POOL:
        return None
    return random.choice(STICKER_POOL)


PACK_CACHE: dict[str, list[str]] = {}
PACK_FAILED: set[str] = set()


async def pack_sticker_ids(bot: Bot, pack_name: str) -> list[str] | None:
    """Все file_id стикер-пака из Telegram; кеш на пак, None если пак недоступен."""
    cached = PACK_CACHE.get(pack_name)
    if cached is not None:
        return cached
    if pack_name in PACK_FAILED:
        return None
    try:
        sticker_set = await bot.get_sticker_set(pack_name)
    except TelegramAPIError:
        PACK_FAILED.add(pack_name)
        return None
    file_ids = [s.file_id for s in sticker_set.stickers if s.file_id]
    if not file_ids:
        PACK_FAILED.add(pack_name)
        return None
    PACK_CACHE[pack_name] = file_ids
    return file_ids