"""Хендлеры: команды и ответы на сообщения."""
import asyncio
import random
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.cache import ResponseCache
from bot.formatting import clean_answer, split_for_telegram
from bot.gating import is_bot_mentioned, is_reply_to_bot
from bot.history import add_to_history, history_count, history_text
from bot.intents import detect_intents
from bot.stickers import add_sticker, pack_sticker_ids, random_sticker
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
from orakul.llm import LLMClient, LLMError
from orakul.prompts import ANSWER_SYSTEM, SUMMARY_SYSTEM

router = Router()

SUM_DEFAULT = 100
SUM_MAX = 1000
CACHE_TTL_SECONDS = 30.0
CONTEXT_MESSAGES = 5

RESPONSE_CACHE = ResponseCache(CACHE_TTL_SECONDS)

HELP_TEXT = (
    "🔮 Привет! Я Оракул.\n\n"
    "Что умею:\n"
    "— 📜 /sum в ответ на сообщение — суммаризация (в группе или личке);\n"
    "— 🔢 /sum — суммаризировать последние 100 сообщений, которые я видел "
    "(/sum 500 — последние 500, максимум 1000);\n"
    "— ✍️ /sum <текст> — суммаризация текста;\n"
    "— 🧘 /wisdom — моя мудрость: игривый · сбалансированный · глубокий;\n"
    "— 💬 в личке просто напиши вопрос — отвечу по делу.\n\n"
    "👥 В группе коплю историю; отвечаю, если меня упомянули или ответили на моё сообщение."
)

THINKING_NOTICES = (
    "🔮 Оракул размышляет над сутью вопроса — ответ уже формулируется…",
    "👂 Оракул внемлет твоим словам: ответ рождается прямо сейчас…",
    "✨ Оракул сверяется со звёздами и логами — ответ почти готов…",
    "⚖️ Оракул взвешивает ответ, как чашу судьбы — сейчас решится…",
    "👁️ Оракул вглядывается в истину сквозь пелену данных — ответ проглядывает…",
    "🎱 Шар судьбы задумался глубже обычного — ответ уже витает в эфире…",
    "🌀 Оракул перемешивает токены, как шейкер — ответ наливается…",
    "📡 Оракул ловит вдохновение с нейросетевых небес — ответ спускается…",
    "🧠 Нейроны шевелятся, логи шумят — Оракул куёт ответ…",
    "☕ Оракул глотает кофе и думает ещё старательнее — ответ не за горами…",
    "🛸 Друзья с другой планеты шлют ответ — уже в пути…",
    "📚 Оракул листает все книги мира — страница с ответом почти найдена…",
    "💫 Вселенная загружает ответ… прогресс не скажу…",
    "🥁 Барабанная дробь! Оракул почти нашёл гениальный ответ…",
    "🔭 Оракул наводит телескоп на суть вопроса — ответ уже в фокусе…",
    "🧘 Оракул в потоке. Не прерывать: ответ вот-вот…",
    "⚙️ Железо греется, смысл рождается — ответ уже здесь…",
    "🐚 Оракул слушает ракушку — та несёт ответ из глубин…",
    "🌩️ Оракул поджидает молнию озарения — ответ вспыхнет скоро…",
    "🎩 Оракул достаёт из шляпы ответ… но по частям…",
    "🪄 Оракул взмахивает палочкой по токенам — ответ колдуется…",
    "🌙 Оракул спросил Луну — та обещала ответ к рассвету…",
    "🧮 Оракул считает на абаксе — ответ почти вычислен…",
    "🎣 Оракул рыбачит в озере бессознательного — уже клёет ответ…",
    "🚀 Ответ уже на орбите — осталось притянуть…",
    "🫖 Оракул заваривает чай для мыслей — ответ заварится скоро…",
    "📯 Оракул трубит в рог вдохновения — ответ уже слышен в эхе…",
    "🦉 Сова Оракула примостилась и добывает ответ до глубины души…",
    "🌋 Вулкан озарения просыпается — ответ вот-вот извергнется…",
    "🎻 Оракул настраивает струны смысла — ответ вот-вот зазвучит…",
    "🐢 Мудрость приходит к терпеливым — ответ уже идёт к тебе…",
    "🔋 Оракул подзаряжается от созерцания вопроса — ответ тоже заряжается…",
    "🏗️ Оракул строит мост от вопроса к ответу — последний пролёт уложен…",
    "🧳 Оракул аккуратно упаковывает смыслы — ответ уже в коробке…",
    "🥷 Токены крадутся к ответу бесшумно…",
    "🧿 Оракул бережёт ответ от сглаза — уже почти созрел…",
    "🕯️ Оракул зажигает свечу вдохновения — ответ проступает в черновике…",
    "🐌 Ответ ползёт со скоростью своей мечты… не торопи его…",
    "📻 Оракул настраивает волну смысла — ответ пробивается сквозь шипение…",
    "🧊 Оракул замораживает мысль — ответ подадут свежайшим…",
    "🎪 Шапито мыслей открыто — фокус «ответ» вот-вот выйдет на арену…",
    "🫧 Оракул раздувает пузыри смысла — в самом большом таится ответ…",
    "🗺️ Оракул чертит карту к ответу — тропа почти проложена…",
    "🧲 Оракул притягивает нужные слова — ответ почти собран из них…",
    "🎢 Ответ катится с горки логики — держитесь, впереди петля…",
    "🥟 Оракул лепит пельмени… то есть токены для ответа — всё по технологии…",
    "🌵 Мысль прорастает в пустыне неизвестности — из ростка вырастет ответ…",
    "🎠 Карусель смыслов мчится — карета с ответом вот-вот появится…",
    "🧫 Оракул выращивает колонию мыслей — ответ уже дозревает…",
    "📜 Оракул разворачивает новый свиток — ответ скоро проявится между строк…",
    "🐙 Осьминог мыслей сплёл все щупальца — ответ вот-вот будет готов…",
    "🌈 После дождя вопросов растёт радуга ответа — кончики уже видны…",
    "🛗 Оракул едет служебным лифтом за ответом — уже почти доехал…",
    "🎯 Оракул целится в точку истины — ответ вот-вот поразит цель…",
    "🧩 Пазл ответа почти собран — не хватает детали и немного веры…",
    "🚇 Поезд ответа прибывает — берегитесь щели между платформой и реальностью…",
    "🍕 Оракул печёт пиццу из параметров — ответ уже пахнет готовностью…",
    "🌌 Оракул складывает пространство-время — ответ вот-вот поместится…",
    "🎺 Оркестр логики играет — фанфары ответа вот-вот зазвучат…",
    "🐜 Колонна токенов тащит ответ — груз в пределах инструкции…",
    "🧁 Оракул украшает ответ кремом — вишенка на торте ещё в пути…",
    "📦 Коробка с ответом прибыла — штамп «вскрыть после проверки»…",
    "🌊 Оракул серфит по волне контекста — ответ уже на доске…",
    "🕰️ Оракул перематывает контекст — лучшая формулировка ответа почти найдена…",
    "🎨 Оракул пишет ответ маслами — контуры проступают, вот-вот закончит…",
    "🚂 Локомотив смысла тянет состав с ответом — последний вагон почти здесь…",
    "🎈 Шар с ответом отпустили в небо — он уже приземляется…",
    "🪁 Ветер таскает ответ по облакам — уже держит его за хвост…",
    "🛶 Оракул гребёт к острову ответа — берег уже виден…",
    "🦩 Фламинго принёс ответ в клюве — бережно, без помятостей…",
    "🌰 Орешек смысла расколот — ядро с ответом уже видно…",
    "🥥 Оракул колотет кокн смысла — ответ доносится изнутри…",
    "🍩 Пончик ответа почти готов — начинка на месте, глазурь сохнет…",
    "🪐 Сигнал с орбиты ответа пойман — дешифровка идёт полным ходом…",
    "🧭 Компас смысла указал на ответ — курс проложен, доберёмся скоро…",
    "⏳ Песочные часы смысла сыпятся — последняя песчинка несёт ответ…",
    "🎡 Карусель мыслей вращается — лихим конем уже везёт ответ…",
    "🦭 Тюлень-почтальон принёс ответ из ледяной воды — уже отряхивается…",
    "🐝 Пчела смысла собрала нектар — мёд с ответом уже в сотах…",
    "🌱 Зерно смысла прорастает — росток с ответом тянется вверх…",
    "🪶 Перо смысла дописывает строки — черновик ответа почти готов…",
    "🛰️ Спутник заснял ответ с орбиты — кадры придут через миг…",
    "🌻 Подсолнух развернулся к солнцу смысла — семечка с ответом проклюнулась…",
    "🪙 Оракул подбросил монету смысла — она приземлится с ответом…",
    "🎩 Из шляпы фокуса вот-вот выпрыгнет кролик с ответом…",
    "🪝 Крючок смысла зацепил ответ — тянем наверх, не спеша…",
    "📣 Гербальд смысла трубит: ответ уже у ворот…",
    "🦎 Геккон смысла вылизал стекло пророчества — ответ проступает чётко…",
    "🦑 Калимар смысла затемняет воду вокруг ответа — но ответ пробивается…",
    "🐳 Кит смысла фыркает фонтаном — в фонтане ответ виден бликом…",
    "🌾 Колос смысла наклонился — зерно с ответом уже созрело…",
    "🥜 Арахис смысла разгрызен — внутри орешка спрятан ответ…",
    "🧀 Сыр смысла дырится — в самых крупных дырках прячется ответ…",
    "🥐 Круассан смысла слоится — между пластами лежит ответ…",
    "🍜 Лапша смысла варится — ответ размягчается и вот-вот будет готов…",
    "🧉 Матэ смысла залито — через гурок ответ подадут горячим…",
    "🍧 Щербет смысла остывает — ответ подадут замороженным…",
    "🎐 Колокольчик смысла звенит над ответом — последний аккорд вот-вот…",
    "🛷 Сани смысла летят с горы — ответ в кузове, держится…",
    "🛵 Курьер смысла мчит ответ — уже у двери, готовься…",
)

SUMMARY_INTROS = (
    "🔮 Саммари чата от Оракула",
    "📜 Саммари сообщений от Оракула",
    "✨ Выжимка чата от Оракула",
)


def _messages_word(count: int) -> str:
    """Русская плюрализация: 1 сообщение, 2 сообщения, 5 сообщений."""
    if count % 10 == 1 and count % 100 != 11:
        return "сообщение"
    if 2 <= count % 10 <= 4 and (count % 100 < 10 or count % 100 >= 20):
        return "сообщения"
    return "сообщений"


def _summary_prefix(count: int | None) -> str:
    """Интро суммаризации: понятно, что это саммари, плюс число сообщений; пусто, если числа нет."""
    if count is None:
        return ""
    return f"{random.choice(SUMMARY_INTROS)} — {count} {_messages_word(count)}:\n\n"


def log_message_event(
    message: Message,
    config: Config,
    direction: str,
    text: str,
    duration_ms: float | None = None,
    status: str | None = None,
    total_ms: float | None = None,
) -> None:
    """Пишет событие сообщения в лог бота (SQLite): direction — in или out."""
    author = message.from_user
    author_id = author.id if author else None
    author_username = author.username if author else None
    author_full_name = author.full_name if author else None
    storage.log_event(
        config.db_path,
        direction=direction,
        chat_id=message.chat.id,
        text=text,
        user_id=author_id,
        username=author_username,
        full_name=author_full_name,
        chat_type=message.chat.type,
        duration_ms=duration_ms,
        status=status,
        msg_id=message.message_id,
        total_ms=total_ms,
    )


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


async def _answer_chunk(message: Message, chunk: str, attempts: int = 3) -> None:
    """При 429 ждём retry_after и повторяем — flood-control Telegram уважаем, а не нарушаем."""
    for attempt in range(attempts):
        try:
            await message.answer(chunk)
            return
        except TelegramRetryAfter as exc:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(min(exc.retry_after, 10))


async def send_long(message: Message, text: str) -> None:
    for chunk in split_for_telegram(text):
        await _answer_chunk(message, chunk)


def _elapsed_ms(since: float | None) -> float | None:
    if since is None:
        return None
    return (time.time() - since) * 1000


async def send_thinking_notice(message: Message, bot: Bot) -> Message | None:
    """Шлёт заглушку ответом на сообщение, чтобы юзер не ждал в тишине.

    Каждая фраза сама по себе обещает ответ (а не просто шутит). Вызывается
    middleware сразу при постановке сообщения в очередь — до инференса."""
    try:
        return await bot.send_message(
            chat_id=message.chat.id,
            text=random.choice(THINKING_NOTICES),
            reply_to_message_id=message.message_id,
        )
    except TelegramAPIError:
        return None


async def delete_thinking_notice(notice: Message | None) -> None:
    """Удаляет заглушку: ответ уже отправлен, юзеру она больше не нужна."""
    if notice is None:
        return
    try:
        await notice.delete()
    except TelegramAPIError:
        pass


async def ask_llm(
    message: Message,
    llm: LLMClient,
    config: Config,
    system_prompt: str,
    user_text: str,
    queued_at: float | None = None,
    temperature: float = 0.3,
    prefix: str = "",
) -> None:
    """Показывает «печатает», дёргает модель, логирует ответ с длительностью и отвечает.

    Заглушку «Оракул размышляет» отправляет и удаляет middleware — до и после
    вызова этого хендлера, поэтому здесь её нет.

    duration_ms — чистое время inference; total_ms — от поступления запроса
    (постановки в очередь) до готовности ответа."""
    author = message.from_user
    cache_text = user_text
    if author is not None:
        cached = RESPONSE_CACHE.get(author.id, system_prompt, cache_text)
        if cached is not None:
            log_message_event(
                message,
                config,
                "out",
                prefix + cached,
                duration_ms=0.0,
                status="ok",
                total_ms=_elapsed_ms(queued_at),
            )
            await send_long(message, prefix + cached)
            return

    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)

    max_chars = config.max_input_chars
    if len(user_text) > max_chars:
        user_text = user_text[:max_chars] + "\n…(входной текст обрезан)"

    started = time.monotonic()
    try:
        answer = await llm.chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ],
            temperature=temperature,
        )
    except LLMError as exc:
        duration_ms = (time.monotonic() - started) * 1000
        log_message_event(
            message,
            config,
            "out",
            f"Ошибка модели: {exc}",
            duration_ms=duration_ms,
            status="error",
            total_ms=_elapsed_ms(queued_at),
        )
        await _answer_chunk(message, f"⚡ Модель не ответила: {exc}")
        return

    duration_ms = (time.monotonic() - started) * 1000
    cleaned = clean_answer(answer)
    if author is not None and cleaned:
        RESPONSE_CACHE.set(author.id, system_prompt, cache_text, cleaned)
    sent = prefix + cleaned if cleaned else "Модель вернула пустой ответ."
    log_message_event(
        message,
        config,
        "out",
        sent,
        duration_ms=duration_ms,
        status="ok",
        total_ms=_elapsed_ms(queued_at),
    )
    await send_long(message, sent)


@router.message(CommandStart())
async def on_start(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    await message.answer(HELP_TEXT)


@router.message(Command("help"))
async def on_help(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    await message.answer(HELP_TEXT)


def wisdom_keyboard() -> InlineKeyboardMarkup:
    """Кнопки выбора уровня мудрости: по строке на уровень."""
    rows = [
        [InlineKeyboardButton(text=name, callback_data=f"wisdom:{name}")]
        for name in WISDOM_LEVELS
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
    me_id: int | None = None,
    queued_at: float | None = None,
) -> None:
    """Выполняет распознанные действия: поднять мудрость и/или суммаризовать."""
    author = message.from_user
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
        prefix=_summary_prefix(count),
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
        prefix=_summary_prefix(history_total),
    )


@router.message(F.text & ~F.text.startswith("/"))
async def on_plain_text(
    message: Message,
    llm: LLMClient,
    config: Config,
    me_id: int,
    me_username: str,
    queued_at: float | None = None,
) -> None:
    """Свободный текст: пишем в БД; в историю — если не распознано действие. Отвечаем в личке, в группе — по упоминанию или на ответ. В группе модели даётся история чата (CONTEXT_MESSAGES) как контекст."""
    text = message.text or ""
    wants_summary, wants_wisdom = detect_intents(text)
    has_intents = wants_summary or wants_wisdom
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
            message, llm, config, wants_summary, wants_wisdom,
            me_id=me_id, queued_at=queued_at,
        )
        return
    author = message.from_user
    author_id = author.id if author is not None else None
    system_prompt, temperature = apply_wisdom(author_id, ANSWER_SYSTEM)
    user_text = text
    if not is_private:
        context = history_text(message.chat.id, CONTEXT_MESSAGES)
        if context:
            user_text = (
                "Небольшой фон — последние сообщения в чате "
                "(последняя строка — текущее сообщение):\n"
                f"{context}\n\n"
                "Ответь на текущее сообщение, учитывая фон выше."
            )
    await ask_llm(
        message, llm, config, system_prompt, user_text, queued_at=queued_at, temperature=temperature
    )


@router.message(F.sticker)
async def on_sticker(message: Message, bot: Bot) -> None:
    """Стикер: запоминаем file_id в пул; отвечаем случайным из этого же пака,
    если пак недоступен — случайным из накопленного пула."""
    add_sticker(message)
    sticker = message.sticker
    pack = sticker.set if sticker is not None else None
    pack_name = pack.name if pack is not None else None
    if pack_name:
        pack_ids = await pack_sticker_ids(bot, pack_name)
        if pack_ids:
            await message.answer_sticker(random.choice(pack_ids))
            return
    sticker_id = random_sticker()
    if sticker_id is not None:
        await message.answer_sticker(sticker_id)