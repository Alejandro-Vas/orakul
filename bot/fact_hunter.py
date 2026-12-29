"""Фоновая охота за фактами: устойчивые факты о юзере из его собственных сообщений.

Запускается по cron раз в час (inference/fact_hunt.sh) или вручную:
.venv/bin/python -m bot.fact_hunter. Час пропускается, если бот не простаивал
FACT_HUNT_IDLE_MINUTES; берутся юзеры, писавшие с прошлого сбора (метка
last_hunt_ts в таблице meta). Флаг EXTRACT_FACTS в .env — выключатель.
"""
import asyncio
import re
import sqlite3
import time

from orakul import storage
from orakul.config import Config
from orakul.llm import LLMClient
from orakul.prompts import EXTRACT_FACTS_SYSTEM

MESSAGE_WINDOW = 150
FACTS_CAP = 30
ACTIVE_USERS_LIMIT = 50

_EMPTY_ANSWERS = frozenset(("пусто", "нет", "none", "nil"))
_LINE_MARKER_RE = re.compile(r"^\s*(?:[-–—•]|\d+[.)])\s+")
_THIRD_PERSON_RE = re.compile(r"^(?:автор|пользователь)\b", re.IGNORECASE)


def _strip_marker(line: str) -> str:
    return _LINE_MARKER_RE.sub("", line).strip()


def _is_duplicate(fact: str, others: list[str]) -> bool:
    lowered = fact.lower()
    for other in others:
        other_lowered = other.lower()
        if lowered == other_lowered:
            return True
        shorter, longer = sorted((lowered, other_lowered), key=len)
        if len(shorter) >= 6 and shorter in longer:
            return True
    return False


def parse_facts(raw: str, known: list[str]) -> list[str]:
    """Строки ответа модели в список новых фактов: без маркеров, пустых и дублей."""
    result: list[str] = []
    for line in raw.splitlines():
        fact = _strip_marker(line)
        if not fact or fact.lower() in _EMPTY_ANSWERS:
            continue
        if _THIRD_PERSON_RE.match(fact):
            continue
        if _is_duplicate(fact, known) or _is_duplicate(fact, result):
            continue
        result.append(fact)
    return result


def collect_messages(db_path: str, user_id: int, limit: int = MESSAGE_WINDOW) -> str:
    """Последние входящие сообщения юзера (старые сверху), пустые отброшены."""
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT text FROM events WHERE direction = 'in' AND user_id = ? "
            "AND text IS NOT NULL AND length(text) > 0 ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    finally:
        conn.close()
    return "\n".join(reversed([row[0] for row in rows]))


def active_user_ids(db_path: str, limit: int = ACTIVE_USERS_LIMIT) -> list[int]:
    """Юзеры со свежей активностью: от последнего сообщения к ранним."""
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT user_id FROM events WHERE direction = 'in' AND user_id IS NOT NULL "
            "GROUP BY user_id ORDER BY MAX(id) DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    return [row[0] for row in rows]


def bot_is_idle(db_path: str, idle_minutes: int) -> bool:
    """Бот простаивает: последнее входящее сообщение было не меньше idle_minutes назад."""
    last = storage.last_incoming_ts(db_path)
    if last is None:
        return True
    return (time.time() - last) >= idle_minutes * 60


def candidate_user_ids(db_path: str, limit: int = ACTIVE_USERS_LIMIT) -> list[int]:
    """Юзеры для охоты: писавшие с прошлого сбора; при первом сборе — все активные."""
    last_hunt = storage.get_last_hunt_ts(db_path)
    if last_hunt is None:
        return active_user_ids(db_path, limit)
    return storage.users_incoming_since(db_path, last_hunt, limit)


async def hunt_user(llm: LLMClient, db_path: str, user_id: int) -> list[str]:
    """Один юзер: собрать сообщения, спросить модель, записать новые факты."""
    known = storage.get_user_facts(db_path, user_id)
    if len(known) >= FACTS_CAP:
        return []
    messages = collect_messages(db_path, user_id)
    if not messages:
        return []
    known_block = "\n".join(f"- {fact}" for fact in known) if known else "(нет)"
    raw = await llm.chat(
        messages=[
            {"role": "system", "content": EXTRACT_FACTS_SYSTEM},
            {
                "role": "user",
                "content": f"Известные факты:\n{known_block}\n\nСообщения:\n{messages}",
            },
        ],
        temperature=0.1,
        max_tokens=400,
    )
    new_facts = parse_facts(raw, known)
    for fact in new_facts:
        storage.add_user_fact(db_path, user_id=user_id, fact=fact)
    return new_facts


async def hunt_all(config: Config, all_users: bool = False) -> dict[int, list[str]]:
    """Последовательно по юзерам — слоты не отъедаем пачкой.

    По умолчанию — только писавшие с прошлого сбора; all_users=True (кнопка
    дашборда) — все активные юзеры, независимо от прошлых сборов.
    """
    llm = LLMClient(
        base_url=config.llm_base_url,
        model=config.llm_model,
        timeout=config.llm_timeout,
    )
    user_ids = (
        active_user_ids(config.db_path) if all_users
        else candidate_user_ids(config.db_path)
    )
    results: dict[int, list[str]] = {}
    for user_id in user_ids:
        results[user_id] = await hunt_user(llm, config.db_path, user_id)
    storage.set_last_hunt_ts(config.db_path, time.time())
    return results


def main() -> None:
    config = Config.from_env()
    if not config.extract_facts:
        print("EXTRACT_FACTS выключен — охота за фактами пропущена")
        return
    if not bot_is_idle(config.db_path, config.fact_hunt_idle_minutes):
        print(
            f"Бот не простаивал {config.fact_hunt_idle_minutes} мин — "
            "охота за фактами пропущена"
        )
        return
    results = asyncio.run(hunt_all(config))
    for user_id, facts in results.items():
        if facts:
            print(f"user {user_id}: +{len(facts)} новых фактов")
            for fact in facts:
                print(f"  - {fact}")
    total = sum(len(facts) for facts in results.values())
    print(f"Юзеров просмотрено: {len(results)}, новых фактов: {total}")


if __name__ == "__main__":
    main()