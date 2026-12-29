"""Хендлеры: команды и ответы на сообщения."""
import random
from datetime import date

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from bot.answer_flow import ask_llm, log_message_event, pop_retry_request
from bot.gating import is_bot_mentioned, is_reply_to_bot
from bot.games import ACTIVE_GAMES, WhoQuestion, build_who_question
from bot.history import (
    add_to_history,
    author_history,
    history_count,
    history_text,
    relevant_history,
)
from bot.intents import detect_intents, extract_fact, wants_reflection
from bot.stickers import add_sticker, pack_sticker_ids, random_sticker
from bot.telegram_ui import (
    HELP_TEXT,
    games_keyboard,
    parse_feedback_data,
    quick_replies,
    wisdom_keyboard,
    who_keyboard,
)
from bot.text_utils import facts_block, facts_word, needs_context, summary_prefix
from bot.wisdom import (
    WISDOM_LEVELS,
    apply_wisdom,
    get_level,
    levels_text,
    set_level,
    step_up,
)
from orakul import storage
from orakul.config import Config
from orakul.llm import LLMClient
from orakul.prompts import (
    ASK_SYSTEM,
    PREDICT_SYSTEM,
    REFLECT_SYSTEM,
    ROAST_SYSTEM,
    SUMMARY_SYSTEM,
    answer_system,
)

router = Router()

SUM_DEFAULT = 100
SUM_MAX = 1000
CONTEXT_MESSAGES = 3
ROAST_MATERIAL_LIMIT = 20

PREDICTION_CACHE: dict[tuple[int, str], str] = {}


def parse_sum_command(message: Message) -> tuple[str | None, int | None]:
    """Разбирает /sum: возвращает (текст для суммаризации, число сообщений из аргумента)."""
    replied = message.reply_to_message
    if replied is not None and replied.text:
        return replied.text, None

    text = message.text or ""
    _, _, args = text.partition(" ")
    args = args.strip()
    is_count = args.isdigit()
    if is_count:
        count = max(1, min(int(args), SUM_MAX))
        return None, count
    return (args or None), None


@router.message(CommandStart())
async def on_start(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    is_private = message.chat.type == "private"
    await message.answer(HELP_TEXT, reply_markup=quick_replies() if is_private else None)


@router.message(Command("help"))
async def on_help(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    await message.answer(HELP_TEXT)


def _summary_source(message: Message, me_id: int | None = None) -> tuple[str | None, int | None]:
    """Источник для «суммаризуй» из свободного текста: ответ на сообщение или история чата (с числом сообщений).

    Ответ на сообщение самого бота — это вызов бота, а не цель суммаризации:
    в этом случае берём историю чата."""
    replied = message.reply_to_message
    if replied is not None and replied.text:
        is_bot_reply = (
            me_id is not None
            and replied.from_user is not None
            and replied.from_user.id == me_id
        )
        if not is_bot_reply:
            return replied.text, None
    return (
        history_text(message.chat.id, SUM_DEFAULT),
        history_count(message.chat.id, SUM_DEFAULT),
    )


async def apply_intents(
    message: Message,
    llm: LLMClient,
    config: Config,
    wants_summary: bool,
    wants_wisdom: bool,
    wants_remember: bool = False,
    me_id: int | None = None,
    queued_at: float | None = None,
    thinking_notice: Message | None = None,
) -> None:
    """Выполняет распознанные действия: запомнить факт, поднять мудрость и/или суммаризовать."""
    author = message.from_user
    if wants_remember and author is not None:
        fact = extract_fact(message.text or "")
        if fact:
            storage.add_user_fact(config.db_path, user_id=author.id, fact=fact)
            await message.answer(f"📌 Запомнил: «{fact}». Вплету, когда будет к месту.")
        else:
            await message.answer("✍️ Что запомнить? Напиши: запомни <факт>.")
    if wants_wisdom and author is not None:
        level = step_up(author.id)
        await message.answer(f"🧘 Моя мудрость: {level}. Применяю к ответам.")
    if not wants_summary:
        return
    source, count = _summary_source(message, me_id)
    if source is None:
        await message.answer(
            "🤔 Не нашёл, что суммаризировать: ответь на сообщение или напиши "
            "в чат, где я копю историю."
        )
        return
    await ask_llm(
        message,
        llm,
        config,
        SUMMARY_SYSTEM,
        source,
        queued_at=queued_at,
        prefix=summary_prefix(count),
        thinking_notice=thinking_notice,
    )


@router.message(Command("wisdom"))
async def on_wisdom(message: Message, config: Config) -> None:
    """Показывает текущий уровень мудрости с кнопками выбора или ставит уровень: /wisdom [уровень]."""
    log_message_event(message, config, "in", message.text or "")
    author = message.from_user
    if author is None:
        await message.answer(levels_text())
        return
    _, _, args = (message.text or "").partition(" ")
    level = args.strip().lower()
    if level == "":
        current = get_level(author.id)
        await message.answer(
            f"🔮 Моя мудрость: {current}.\nВыбери уровень:",
            reply_markup=wisdom_keyboard(),
        )
        return
    if level not in WISDOM_LEVELS:
        await message.answer(f"⚡ Такой мудрости не знаю: «{level}».\n{levels_text()}")
        return
    set_level(author.id, level)
    await message.answer(f"✨ Моя мудрость: {level}. Ответы изменятся со следующего вопроса.")


@router.callback_query(F.data.startswith("wisdom:"))
async def on_wisdom_callback(callback: CallbackQuery) -> None:
    """Кнопка выбора мудрости: ставит уровень и обновляет сообщение с кнопками."""
    level = (callback.data or "").partition(":")[2]
    if level not in WISDOM_LEVELS:
        await callback.answer("Такой мудрости нет")
        return
    set_level(callback.from_user.id, level)
    await callback.answer()
    if callback.message is not None:
        await callback.message.edit_text(
            f"✨ Моя мудрость: {level}. Ответы изменятся со следующего вопроса.",
            reply_markup=wisdom_keyboard(),
        )


@router.message(Command("sum"))
async def on_summarize(
    message: Message,
    llm: LLMClient,
    config: Config,
    queued_at: float | None = None,
    thinking_notice: Message | None = None,
) -> None:
    log_message_event(message, config, "in", message.text or "")
    source, count = parse_sum_command(message)
    history_total = None
    if source is None:
        limit = count if count is not None else SUM_DEFAULT
        source = history_text(message.chat.id, limit)
        if source is not None:
            history_total = history_count(message.chat.id, limit)
    if source is None:
        await message.answer(
            "🤔 Не нашёл, что суммаризировать.\n"
            "Ответь на сообщение командой /sum, передай текст: /sum <текст>,\n"
            "или /sum — возьму последние 100 сообщений истории (/sum 500 — последние 500, максимум 1000)."
        )
        return
    await ask_llm(
        message,
        llm,
        config,
        SUMMARY_SYSTEM,
        source,
        queued_at=queued_at,
        prefix=summary_prefix(history_total),
        thinking_notice=thinking_notice,
    )


@router.message(Command("запомни", "remember"))
async def on_remember(message: Message, config: Config) -> None:
    """Команда /запомни <факт>: сохраняет факт о юзере в память."""
    log_message_event(message, config, "in", message.text or "")
    author = message.from_user
    if author is None:
        await message.answer("🤔 Анонимов я не запоминаю — напиши из лички.")
        return
    _, _, args = (message.text or "").partition(" ")
    fact = args.strip()
    if not fact:
        await message.answer(
            "✍️ Формат: /запомни <факт> — например: /запомни не люблю понедельники."
        )
        return
    storage.add_user_fact(config.db_path, user_id=author.id, fact=fact)
    await message.answer(f"📌 Запомнил: «{fact}». Вплету, когда будет к месту.")


@router.message(Command("факты", "facts"))
async def on_facts(message: Message, config: Config) -> None:
    """Команда /факты: список фактов о юзере, которые Оракул помнит."""
    log_message_event(message, config, "in", message.text or "")
    author = message.from_user
    if author is None:
        await message.answer("🤔 У анонимов памяти нет.")
        return
    facts = storage.get_user_facts(config.db_path, author.id)
    if not facts:
        await message.answer("🧠 Пусто. Добавь факт: /запомни <факт>.")
        return
    lines = "\n".join(f"{i}. {fact}" for i, fact in enumerate(facts, 1))
    await message.answer(f"📌 Я помню о тебе:\n{lines}\n\nСтереть: /забыть")


@router.message(Command("забыть", "forget"))
async def on_forget(message: Message, config: Config) -> None:
    """Команда /забыть: стирает все факты о юзере."""
    log_message_event(message, config, "in", message.text or "")
    author = message.from_user
    if author is None:
        await message.answer("🤔 Анонимов я и не запоминал.")
        return
    removed = storage.clear_user_facts(config.db_path, author.id)
    if removed == 0:
        await message.answer("🧠 Стирать нечего — память о тебе пуста.")
        return
    await message.answer(f"🧹 Забыл {removed} {facts_word(removed)}. Память чиста.")


@router.message(Command("предсказание", "predict"))
async def on_predict(
    message: Message,
    llm: LLMClient,
    config: Config,
    queued_at: float | None = None,
    thinking_notice: Message | None = None,
) -> None:
    """Команда /предсказание: одно ироничное предсказание на день; в тот же день — из кэша."""
    log_message_event(message, config, "in", message.text or "")
    author = message.from_user
    if author is None:
        await message.answer("🔮 Анонимам предсказания не сулят — напиши из лички.")
        return
    cache_key = (author.id, date.today().isoformat())
    cached = PREDICTION_CACHE.get(cache_key)
    if cached is not None:
        await message.answer(cached)
        return
    facts = storage.get_user_facts(config.db_path, author.id)
    sent = await ask_llm(
        message,
        llm,
        config,
        PREDICT_SYSTEM + facts_block(facts),
        "Предскажи на сегодня.",
        queued_at=queued_at,
        temperature=0.7,
        thinking_notice=thinking_notice,
    )
    if sent is not None:
        PREDICTION_CACHE[cache_key] = sent


@router.message(Command("подумай", "think"))
async def on_think(
    message: Message,
    llm: LLMClient,
    config: Config,
    queued_at: float | None = None,
    thinking_notice: Message | None = None,
) -> None:
    """Команда /подумай <вопрос>: размышляет вслух и отвечает по сути."""
    log_message_event(message, config, "in", message.text or "")
    _, _, args = (message.text or "").partition(" ")
    question = args.strip()
    if not question:
        await message.answer("🤔 Над чем размышлять? Формат: /подумай <вопрос>.")
        return
    author = message.from_user
    author_id = author.id if author is not None else None
    system_prompt, temperature = apply_wisdom(author_id, REFLECT_SYSTEM)
    if author_id is not None:
        system_prompt += facts_block(storage.get_user_facts(config.db_path, author_id))
    await ask_llm(
        message,
        llm,
        config,
        system_prompt,
        question,
        queued_at=queued_at,
        temperature=max(temperature, 0.5),
        thinking_notice=thinking_notice,
    )


@router.message(Command("ask", "спроси"))
async def on_ask(
    message: Message,
    llm: LLMClient,
    config: Config,
    queued_at: float | None = None,
    thinking_notice: Message | None = None,
) -> None:
    """Команда /ask <вопрос>: отвечает на вопрос по истории этого чата."""
    log_message_event(message, config, "in", message.text or "")
    _, _, args = (message.text or "").partition(" ")
    question = args.strip()
    if not question:
        await message.answer("🤔 Что спросить? Формат: /ask <вопрос>.")
        return
    fragment = relevant_history(message.chat.id, question)
    if fragment is None:
        await message.answer(
            "🤔 В этом чате истории пока нет — я начну копить её с новых сообщений."
        )
        return
    await ask_llm(
        message,
        llm,
        config,
        ASK_SYSTEM,
        f"Фрагмент переписки:\n{fragment}\n\nВопрос: {question}",
        queued_at=queued_at,
        thinking_notice=thinking_notice,
    )


@router.message(Command("games", "игры"))
async def on_games(message: Message, config: Config) -> None:
    """Команда /games: меню игр — угадайка и roast."""
    log_message_event(message, config, "in", message.text or "")
    await message.answer("🎮 Игры Оракула. Выбирай:", reply_markup=games_keyboard())


@router.callback_query(F.data == "game:who")
async def on_who_start(callback: CallbackQuery, config: Config) -> None:
    """Кнопка угадки: вопрос из истории чата с кнопками-именами."""
    message = callback.message
    if message is None:
        await callback.answer()
        return
    question = build_who_question(message.chat.id)
    if question is None:
        await callback.answer(
            "Пока не из чего угадывать: в чате мало истории или писал один автор"
        )
        return
    ACTIVE_GAMES[message.chat.id] = question
    await callback.answer()
    await message.edit_text(
        f"🕵️ Кто это сказал?\n\n«{question.text}»\n\nВыбирай автора:",
        reply_markup=who_keyboard(question),
    )


@router.callback_query(F.data.startswith("who:"))
async def on_who_vote(callback: CallbackQuery, config: Config) -> None:
    """Голос угадки: проверяет автора, начисляет очко верному тапавшему и раскрывает ответ."""
    message = callback.message
    author = callback.from_user
    question = ACTIVE_GAMES.get(message.chat.id) if message is not None else None
    if not isinstance(question, WhoQuestion) or author is None:
        await callback.answer("Вопрос устарел — вызови /games заново")
        return
    index_text = (callback.data or "").partition(":")[2]
    if not index_text.isdigit() or int(index_text) >= len(question.options):
        await callback.answer()
        return
    chosen = question.options[int(index_text)]
    correct = chosen == question.author
    ACTIVE_GAMES.pop(message.chat.id, None)
    if correct:
        total = storage.add_game_point(config.db_path, game="who", key=str(author.id))
        await callback.answer(f"Верно! Твой счёт: {total}")
        result = f"✅ Верно! Это «{question.author}»."
    else:
        await callback.answer(f"Мимо! Автор — «{question.author}»")
        result = f"❌ Мимо! Это был «{question.author}»."
    try:
        await message.edit_text(f"{result}\n\n«{question.text}»", reply_markup=None)
    except TelegramAPIError:
        pass


@router.callback_query(F.data == "game:roast")
async def on_roast(
    callback: CallbackQuery, llm: LLMClient, config: Config, me_id: int
) -> None:
    """Кнопка RoastMe: жжёт тапавшего по фактам и истории; ответ на сообщение — автор сообщения."""
    message = callback.message
    if message is None:
        await callback.answer()
        return
    replied = message.reply_to_message
    target = replied.from_user if replied is not None else None
    if target is None or target.id == me_id:
        target = callback.from_user
    facts = storage.get_user_facts(config.db_path, target.id)
    material = author_history(
        message.chat.id, target.full_name, ROAST_MATERIAL_LIMIT
    )
    if not facts and material is None:
        await callback.answer(
            "Жечь некого: ни фактов, ни сообщений в этой истории нет"
        )
        return
    await callback.answer("Разжигаю пламя…")
    await ask_llm(
        message,
        llm,
        config,
        ROAST_SYSTEM + facts_block(facts),
        "Сожги этого собеседника."
        if material is None
        else f"Сообщения жертвы:\n{material}",
        temperature=0.8,
    )


@router.message(F.text & ~F.text.startswith("/"))
async def on_plain_text(
    message: Message,
    llm: LLMClient,
    config: Config,
    me_id: int,
    me_username: str,
    queued_at: float | None = None,
    thinking_notice: Message | None = None,
) -> None:
    """Свободный текст: пишем в БД; в историю — если не распознано действие. Отвечаем в личке, в группе — по упоминанию или на ответ. История инъектируется в промпт (и в личке, и в группе) только если сообщение непонятно без контекста (анафоры): самодостаточные вопросы уходят модели без истории, чтобы она не примешивала её к ответу."""
    text = message.text or ""
    wants_summary, wants_wisdom, wants_remember = detect_intents(text)
    has_intents = wants_summary or wants_wisdom or wants_remember
    if not has_intents:
        add_to_history(message)
    log_message_event(message, config, "in", text)
    is_private = message.chat.type == "private"
    is_reply = is_reply_to_bot(message, me_id)
    is_mention = is_bot_mentioned(message, me_username)
    should_reply = is_private or is_reply or is_mention
    if not should_reply:
        return
    if has_intents:
        await apply_intents(
            message, llm, config, wants_summary, wants_wisdom, wants_remember,
            me_id=me_id, queued_at=queued_at, thinking_notice=thinking_notice,
        )
        return
    author = message.from_user
    author_id = author.id if author is not None else None
    reflect = wants_reflection(text)
    base_prompt = REFLECT_SYSTEM if reflect else answer_system(text)
    system_prompt, temperature = apply_wisdom(author_id, base_prompt)
    if reflect:
        temperature = max(temperature, 0.5)
    if author_id is not None:
        system_prompt += facts_block(storage.get_user_facts(config.db_path, author_id))
    user_text = text
    if needs_context(text):
        context = history_text(message.chat.id, CONTEXT_MESSAGES)
        if context:
            user_text = (
                f"Предыдущие сообщения в чате:\n{context}\n\n"
                "Ответь на последнее сообщение; предыдущие сообщения "
                "используй только чтобы понять его смысл."
            )
    await ask_llm(
        message, llm, config, system_prompt, user_text, queued_at=queued_at,
        temperature=temperature, feedback=True, thinking_notice=thinking_notice,
    )


@router.callback_query(F.data.startswith("fb:"))
async def on_feedback(callback: CallbackQuery, config: Config) -> None:
    """Кнопка 👍/👎: сохраняет оценку ответа вместе с текстом и убирает кнопки."""
    parsed = parse_feedback_data(callback.data or "")
    author = callback.from_user
    message = callback.message
    if parsed is None or author is None or message is None:
        await callback.answer()
        return
    rating, msg_id = parsed
    added = storage.add_feedback(
        config.db_path,
        user_id=author.id,
        chat_id=message.chat.id,
        msg_id=msg_id,
        rating=rating,
        answer_text=message.text or "",
    )
    if added is None:
        await callback.answer("Твоя оценка этого ответа уже учтена")
    else:
        await callback.answer("Записал — учту")
    try:
        await message.edit_reply_markup()
    except TelegramAPIError:
        pass


@router.callback_query(F.data == "retry")
async def on_retry(callback: CallbackQuery, llm: LLMClient, config: Config) -> None:
    """Кнопка «Повторить» под ошибкой модели: переотвечает на последний упавший запрос чата."""
    message = callback.message
    if message is None:
        await callback.answer()
        return
    request = pop_retry_request(message.chat.id)
    if request is None:
        await callback.answer("Повтор недоступен — напиши вопрос заново")
        return
    await callback.answer()
    await ask_llm(
        message,
        llm,
        config,
        request.system_prompt,
        request.user_text,
        temperature=request.temperature,
        prefix=request.prefix,
        feedback=True,
    )


@router.message(F.sticker)
async def on_sticker(message: Message, bot: Bot) -> None:
    """Стикер: запоминаем file_id в пул; отвечаем случайным из этого же пака,
    если пак недоступен — случайным из накопленного пула."""
    add_sticker(message)
    sticker = message.sticker
    pack_name = sticker.set_name if sticker is not None else None
    if pack_name:
        pack_ids = await pack_sticker_ids(bot, pack_name)
        if pack_ids:
            await message.answer_sticker(random.choice(pack_ids))
            return
    sticker_id = random_sticker()
    if sticker_id is not None:
        await message.answer_sticker(sticker_id)