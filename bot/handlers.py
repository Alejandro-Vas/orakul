"""Хендлеры: команды и ответы на сообщения."""
import asyncio
import logging
import random
import re
import time
from datetime import date

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.cache import ResponseCache
from bot.formatting import clean_answer, split_for_telegram
from bot.gating import is_bot_mentioned, is_reply_to_bot
from bot.games import (
    ACTIVE_GAMES,
    DUEL_TOPICS,
    ActiveDuel,
    WhoQuestion,
    build_who_question,
)
from bot.history import (
    add_to_history,
    author_history,
    history_count,
    history_text,
    relevant_history,
)
from bot.intents import detect_intents, extract_fact, wants_reflection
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
from orakul.prompts import (
    ASK_SYSTEM,
    DUEL_PERSONAS,
    DUEL_SYSTEM,
    PREDICT_SYSTEM,
    REFLECT_SYSTEM,
    ROAST_SYSTEM,
    SUMMARY_SYSTEM,
    answer_system,
)

logger = logging.getLogger(__name__)

router = Router()

SUM_DEFAULT = 100
SUM_MAX = 1000
CACHE_TTL_SECONDS = 30.0
CONTEXT_MESSAGES = 3
STREAM_EDIT_INTERVAL = 1.5
CHAT_ACTION_INTERVAL = 4.0
STREAM_PLACEHOLDER = "🔮 Формулирую ответ…"
FEEDBACK_RATINGS = ("up", "down")
ROAST_MATERIAL_LIMIT = 20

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


def _needs_context(text: str) -> bool:
    """Сообщение понятное только с историей: анафора («это», «он», «а ты сам?»)
    или продолжение темы («а теперь», «ещё раз», «продолжи»)."""
    lowered = text.lower().replace("ё", "е")
    if any(phrase in lowered for phrase in _CONTINUATION_PHRASES):
        return True
    words = set(re.findall(r"[а-яa-z]+", lowered))
    return bool(words & _CONTEXT_MARKERS)

RESPONSE_CACHE = ResponseCache(CACHE_TTL_SECONDS)

PREDICTION_CACHE: dict[tuple[int, str], str] = {}

HELP_TEXT = (
    "🔮 Привет! Я Оракул.\n\n"
    "Что умею:\n"
    "— 📜 /sum в ответ на сообщение — суммаризация (в группе или личке);\n"
    "— 🔢 /sum — суммаризировать последние 100 сообщений, которые я видел "
    "(/sum 500 — последние 500, максимум 1000);\n"
    "— ✍️ /sum <текст> — суммаризация текста;\n"
    "— 🧘 /wisdom — моя мудрость: игривый · сбалансированный · глубокий;\n"
    "— 📌 /remember <факт> — запомню факт о тебе и вплету в ответы;\n"
    "— 🧠 /facts — что я о тебе помню; /forget — стереть всё;\n"
    "— 🔮 /predict — ироничный прогноз на день;\n"
    "— 🤔 /think <вопрос> — размышлю вслух и отвечу по сути;\n"
    "— 🔎 /ask <вопрос> — отвечу по истории этого чата;\n"
    "— 🎮 /games — игры: «кто это сказал?», roast и баттл Оракулов;\n"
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


def _facts_word(count: int) -> str:
    """Русская плюрализация: 1 факт, 2 факта, 5 фактов."""
    if count % 10 == 1 and count % 100 != 11:
        return "факт"
    if 2 <= count % 10 <= 4 and (count % 100 < 10 or count % 100 >= 20):
        return "факта"
    return "фактов"


MAX_FACTS_IN_PROMPT = 10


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


async def _answer_chunk(
    message: Message,
    chunk: str,
    attempts: int = 3,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """При 429 ждём retry_after и повторяем — flood-control Telegram уважаем, а не нарушаем."""
    for attempt in range(attempts):
        try:
            await message.answer(chunk, reply_markup=reply_markup)
            return
        except TelegramRetryAfter as exc:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(min(exc.retry_after, 30))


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


def feedback_keyboard(msg_id: int) -> InlineKeyboardMarkup:
    """Кнопки 👍/👎 под ответом: оценка уходит в таблицу feedback."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="👍", callback_data=f"fb:up:{msg_id}"),
                InlineKeyboardButton(text="👎", callback_data=f"fb:down:{msg_id}"),
            ]
        ]
    )


def _parse_feedback_data(data: str) -> tuple[str, int] | None:
    """Разбирает «fb:up:123» в («up», 123); None, если строка битая."""
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "fb":
        return None
    rating, msg_id = parts[1], parts[2]
    if rating not in FEEDBACK_RATINGS or not msg_id.isdigit():
        return None
    return rating, int(msg_id)


async def _edit_stream_preview(target: Message, text: str) -> None:
    """Правка черновика накопленным ответом: ошибки Telegram просто пропускаем."""
    preview = clean_answer(text)[-3900:]
    if not preview:
        return
    try:
        await target.edit_text(preview)
    except TelegramRetryAfter as exc:
        await asyncio.sleep(min(exc.retry_after, 5))
    except TelegramAPIError:
        pass


async def _edit_final(
    message: Message,
    target: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Финальная правка черновика; при неудаче черновик удаляется и текст уходит новым сообщением."""
    for attempt in range(3):
        try:
            await target.edit_text(text, reply_markup=reply_markup)
            return
        except TelegramRetryAfter as exc:
            if attempt == 2:
                break
            await asyncio.sleep(min(exc.retry_after, 30))
        except TelegramAPIError:
            break
    try:
        await target.delete()
    except TelegramAPIError:
        pass
    await _answer_chunk(message, text, reply_markup=reply_markup)


async def _keep_typing(message: Message) -> None:
    """Продлевает индикатор «печатает»: Telegram показывает его ~5 секунд,
    без повторов он гаснет, пока модель ещё генерирует ответ."""
    while True:
        await asyncio.sleep(CHAT_ACTION_INTERVAL)
        try:
            await message.bot.send_chat_action(
                chat_id=message.chat.id, action=ChatAction.TYPING
            )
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
    feedback: bool = False,
    thinking_notice: Message | None = None,
) -> str | None:
    """Дёргает модель и отвечает потоково: первый токен убирает заглушку
    «размышляет», затем создаётся черновик и правится по мере прихода кусков
    (не чаще раза в STREAM_EDIT_INTERVAL — лимиты правок Telegram).

    Индикатор «печатает» продляется фоновой задачей и гаснет на первом токене:
    дальше ход генерации виден в черновике, параллельный индикатор только мешает.
    Исключение — лимиты Telegram на создание черновика (429): индикатор продолжает
    гореть до готового ответа, который уходит одним сообщением без стриминга.

    duration_ms — чистое время inference; total_ms — от поступления запроса
    (постановки в очередь) до готовности ответа. Возвращает отправленный текст
    или None, если модель ответила ошибкой и ничего не успела."""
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
            return prefix + cached

    await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    typing_task = asyncio.create_task(_keep_typing(message))
    try:
        max_chars = config.max_input_chars
        if len(user_text) > max_chars:
            user_text = user_text[:max_chars] + "\n…(входной текст обрезан)"

        started = time.monotonic()
        parts: list[str] = []
        stream_target: Message | None = None
        draft_failed = False
        last_edit_at = 0.0
        stream_error: LLMError | None = None
        try:
            async for delta in llm.chat_stream(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_text},
                ],
                temperature=temperature,
            ):
                parts.append(delta)
                if stream_target is None and not draft_failed:
                    await delete_thinking_notice(thinking_notice)
                    try:
                        stream_target = await message.answer(STREAM_PLACEHOLDER)
                    except TelegramAPIError:
                        draft_failed = True
                        logger.warning(
                            "Черновик не создан (лимиты Telegram) — ответ уйдёт целиком после генерации"
                        )
                    else:
                        typing_task.cancel()
                now = time.monotonic()
                if stream_target is not None and now - last_edit_at >= STREAM_EDIT_INTERVAL:
                    last_edit_at = now
                    await _edit_stream_preview(stream_target, "".join(parts))
        except LLMError as exc:
            stream_error = exc

        if stream_error is not None and not parts:
            duration_ms = (time.monotonic() - started) * 1000
            log_message_event(
                message,
                config,
                "out",
                f"Ошибка модели: {stream_error}",
                duration_ms=duration_ms,
                status="error",
                total_ms=_elapsed_ms(queued_at),
            )
            await _answer_chunk(message, f"⚡ Модель не ответила: {stream_error}")
            return None

        duration_ms = (time.monotonic() - started) * 1000
        cleaned = clean_answer("".join(parts))
        sent = prefix + cleaned if cleaned else "Модель вернула пустой ответ."
        if author is not None and parts and cleaned:
            RESPONSE_CACHE.set(author.id, system_prompt, cache_text, cleaned)
        log_message_event(
            message,
            config,
            "out",
            sent,
            duration_ms=duration_ms,
            status="ok",
            total_ms=_elapsed_ms(queued_at),
        )
        if stream_target is not None:
            markup = feedback_keyboard(stream_target.message_id) if feedback else None
            chunks = split_for_telegram(sent)
            await _edit_final(message, stream_target, chunks[0], markup)
            for chunk in chunks[1:]:
                await _answer_chunk(message, chunk)
        else:
            await send_long(message, sent)
        return sent
    finally:
        typing_task.cancel()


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
        prefix=_summary_prefix(count),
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
        prefix=_summary_prefix(history_total),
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
    await message.answer(f"🧹 Забыл {removed} {_facts_word(removed)}. Память чиста.")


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


def games_keyboard() -> InlineKeyboardMarkup:
    """Меню /games: по одной игре в строке."""
    rows = [
        [InlineKeyboardButton(text="🕵️ Кто это сказал?", callback_data="game:who")],
        [InlineKeyboardButton(text="🔥 RoastMe", callback_data="game:roast")],
        [InlineKeyboardButton(text="⚔️ Баттл Оракулов", callback_data="game:duel")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("games", "игры"))
async def on_games(message: Message, config: Config) -> None:
    """Команда /games: меню игр — угадайка, roast и баттл."""
    log_message_event(message, config, "in", message.text or "")
    await message.answer("🎮 Игры Оракула. Выбирай:", reply_markup=games_keyboard())


def who_keyboard(question: WhoQuestion) -> InlineKeyboardMarkup:
    """Кнопки вариантов угадки: по имени в строке."""
    rows = [
        [InlineKeyboardButton(text=name, callback_data=f"who:{index}")]
        for index, name in enumerate(question.options)
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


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


async def _duel_argument(
    llm: LLMClient, persona: tuple[str, str], topic: str
) -> str | None:
    """Реплика персоны в баттле: чистый инференс без стриминга; None при ошибке модели."""
    name, style = persona
    try:
        raw = await llm.chat(
            messages=[
                {"role": "system", "content": DUEL_SYSTEM.format(persona=f"{name}. {style}")},
                {"role": "user", "content": f"Тема баттла: {topic}"},
            ],
            temperature=0.8,
            max_tokens=280,
        )
    except LLMError:
        return None
    return clean_answer(raw)


def _duel_message_text(duel: ActiveDuel) -> str:
    """Полный текст баттла: тема и аргументы обеих персон."""
    return (
        f"⚔️ Баттл: «{duel.topic}»\n\n"
        f"🎭 {duel.persona_a[0]}: {duel.argument_a}\n\n"
        f"🎭 {duel.persona_b[0]}: {duel.argument_b}"
    )


def duel_vote_keyboard() -> InlineKeyboardMarkup:
    """Кнопки голосования баттла: за каждую персону своя."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="⚔️ Левая", callback_data="vote:a"),
                InlineKeyboardButton(text="⚔️ Правая", callback_data="vote:b"),
            ]
        ]
    )


@router.callback_query(F.data == "game:duel")
async def on_duel_start(
    callback: CallbackQuery, llm: LLMClient, config: Config
) -> None:
    """Кнопка баттла: две разные персоны спорят на случайную тему, зрители голосуют.
    Пока реплики готовятся, сообщение с кнопкой редактируется по шагам —
    ожидание видно; повторный запуск баттла в том же чате отсекается."""
    message = callback.message
    if message is None:
        await callback.answer()
        return
    running = ACTIVE_GAMES.get(message.chat.id)
    if isinstance(running, ActiveDuel) and not running.argument_a:
        await callback.answer("Баттл уже на арене — реплики готовятся, жди")
        return
    persona_a, persona_b = random.sample(DUEL_PERSONAS, 2)
    duel = ActiveDuel(topic=random.choice(DUEL_TOPICS), persona_a=persona_a, persona_b=persona_b)
    ACTIVE_GAMES[message.chat.id] = duel
    await callback.answer("Персоны заклинаются…")
    try:
        await message.edit_text(
            f"⚔️ Баттл на тему: «{duel.topic}». Персоны выходят на арену…"
        )
    except TelegramAPIError:
        pass
    duel.argument_a = await _duel_argument(llm, duel.persona_a, duel.topic)
    if duel.argument_a is None:
        ACTIVE_GAMES.pop(message.chat.id, None)
        await _edit_final(message, message, "⚡ Модель не вытянула баттл — звёзды были занятые.")
        return
    try:
        await message.edit_text(
            f"⚔️ Баттл: «{duel.topic}»\n\n"
            f"🎭 {duel.persona_a[0]}: {duel.argument_a}\n\n"
            f"⏳ {duel.persona_b[0]} готовит ответ…"
        )
    except TelegramAPIError:
        pass
    duel.argument_b = await _duel_argument(llm, duel.persona_b, duel.topic)
    if duel.argument_b is None:
        ACTIVE_GAMES.pop(message.chat.id, None)
        await _edit_final(message, message, "⚡ Вторая персона сорвалась с арены — баттл не состоялся.")
        return
    await _edit_final(
        message,
        message,
        f"{_duel_message_text(duel)}\n\nКто убедительнее?",
        reply_markup=duel_vote_keyboard(),
    )


@router.callback_query(F.data.startswith("vote:"))
async def on_duel_vote(callback: CallbackQuery, config: Config) -> None:
    """Голос за персону в баттле: один голос на юзера, победы персон копятся в зачётке."""
    message = callback.message
    author = callback.from_user
    duel = ACTIVE_GAMES.get(message.chat.id) if message is not None else None
    if not isinstance(duel, ActiveDuel) or author is None or message is None:
        await callback.answer("Баттл уже завершился — вызови /games заново")
        return
    side = (callback.data or "").partition(":")[2]
    if side not in ("a", "b"):
        await callback.answer()
        return
    if author.id in duel.voted:
        await callback.answer("Ты уже голосовал в этом баттле")
        return
    duel.voted.add(author.id)
    winner = duel.persona_a if side == "a" else duel.persona_b
    total = storage.add_game_point(config.db_path, game="duel", key=winner[0])
    await callback.answer(f"Народ выбрал: {winner[0]}")
    try:
        await message.edit_text(
            f"{_duel_message_text(duel)}\n\n🏆 Народная победа: {winner[0]} "
            f"(побед в зачётке: {total}).",
            reply_markup=None,
        )
    except TelegramAPIError:
        pass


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
    if _needs_context(text):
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
    parsed = _parse_feedback_data(callback.data or "")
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