"""Хендлеры: команды и ответы на сообщения."""
import random
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from bot.formatting import clean_answer, split_for_telegram
from bot.gating import is_bot_mentioned, is_reply_to_bot
from bot.history import add_to_history, history_text
from orakul import storage
from orakul.config import Config
from orakul.llm import LLMClient, LLMError
from orakul.prompts import ANSWER_SYSTEM, SUMMARY_SYSTEM

router = Router()

SUM_DEFAULT = 100
SUM_MAX = 1000

HELP_TEXT = (
    "🔮 Привет! Я Оракул.\n\n"
    "Что умею:\n"
    "— 📜 /sum в ответ на сообщение — суммаризация (в группе или личке);\n"
    "— 🔢 /sum — суммаризировать последние 100 сообщений, которые я видел "
    "(/sum 500 — последние 500, максимум 1000);\n"
    "— ✍️ /sum <текст> — суммаризация текста;\n"
    "— 💬 в личке просто напиши вопрос — отвечу по делу.\n\n"
    "👥 В группе коплю историю; отвечаю, если меня упомянули или ответили на моё сообщение."
)

ANSWER_PROMISES = (
    "⏳ Оракул скоро даст ответ!",
    "⏳ Оракул думает — ответ вот-вот!",
    "⏳ Ответ уже формулируется, секунду…",
    "⏳ Оракул почти готов — ответ близко!",
)

THINKING_NOTICES = (
    "🔮 Оракул размышляет над сутью вопроса…",
    "👂 Оракул внемлет всей сутью твоих слов…",
    "✨ Оракул сверяется со звёздами и логами…",
    "⚖️ Оракул взвешивает ответ, как чашу судьбы…",
    "👁️ Оракул вглядывается в истину сквозь пелену данных…",
    "🎱 Шар судьбы задумался глубже обычного…",
    "🌀 Оракул перемешивает токены, как шейкер…",
    "📡 Оракул ловит вдохновение с нейросетевых небес…",
    "🧠 Нейроны шевелятся, логи шумят — Оракул думает…",
    "☕ Оракул глотает кофе и думает ещё старательнее…",
    "🛸 Друзья с другой планеты шлют ответ — уже в пути…",
    "📚 Оракул листает все книги мира и загибает углы…",
    "💫 Вселенная загружает ответ… прогресс не скажу…",
    "🥁 Барабанная дробь! Оракул ищет гениальную мысль…",
    "🔭 Оракул наводит телескоп на саму суть вопроса…",
    "🧘 Оракул в потоке. Пожалуйста, не прерывать поток…",
    "⚙️ Железо греется, смысл рождается…",
    "🐚 Оракул слушает ракушку — ракушка молчит и думает…",
    "🌩️ Оракул поджидает молнию озарения…",
    "🎩 Оракул достаёт из шляпы всё и сразу… но по частям…",
    "🪄 Оракул взмахивает палочкой по токенам…",
    "🌙 Оракул спрашивает Луну, но та тоже думает…",
    "🧮 Оракул считает на абаксе — быстрее не выходит…",
    "🎣 Оракул рыбачит в озере бессознательного…",
    "🚀 Ответ уже на орбите — осталось притянуть…",
    "🫖 Оракул заваривает чай для мыслей…",
    "📯 Оракул трубит в рог вдохновения — эхо ещё в пути…",
    "🦉 Сова Оракула примостилась и задумалась до глубины души…",
    "🌋 Вулкан озарения просыпается… потихоньку…",
    "🎻 Оракул настраивает струны смысла…",
    "🐢 Мудрость приходит к терпеливым. Ты ждёшь правильно…",
    "🔋 Оракул подзаряжается от созерцания вопроса…",
    "🏗️ Оракул строит мост от вопроса к ответу…",
    "🧳 Оракул аккуратно упаковывает смыслы…",
    "🥷 Токены крадутся к ответу бесшумно…",
    "🧿 Оракул бережёт ответ от сглаза — уже почти созрел…",
    "🕯️ Оракул зажигает свечу вдохновения — черновик мерцает…",
    "🐌 Ответ ползёт со скоростью своей мечты… не торопи его…",
    "📻 Оракул настраивает волну смысла — пока только шипит…",
    "🧊 Оракул замораживает мысль, чтобы свежее было…",
    "🎪 Шапито мыслей открыто — фокус «ответ» репетируется за кулисами…",
    "🫧 Оракул раздувает пузыри смысла — самый большой ещё растёт…",
    "🗺️ Оракул чертит карту к ответу — часть дорог пока без имён…",
    "🧲 Оракул притягивает нужные слова с углов датацентра…",
    "🎢 Ответ катится с горки логики — держитесь, впереди петля…",
    "🥟 Оракул лепит пельмени… то есть токены — всё по технологии…",
    "🌵 Мысль прорастает в пустыне неизвестности — росток уже виден…",
    "🎠 Карусель смыслов мчится — карета ответа вот-вот превратится…",
    "🧫 Оракул выращивает колонию мыслей в чашке контекста…",
    "📜 Оракул разворачивает новый свиток — чернила ещё сохнут…",
    "🐙 Осьминог мыслей сплёл все щупальца в черновик ответа…",
    "🌈 После дождя вопросов растёт радуга ответа — кончики уже видны…",
    "🛗 Оракул едет служебным лифтом на этаж озарения — застрял между этажами…",
    "🎯 Оракул целится в точку истины — рука ещё дрожит от нетерпения…",
    "🧩 Пазл ответа почти собран — не хватает детали и немного веры…",
    "🚇 Поезд ответа прибывает — берегитесь щели между платформой и реальностью…",
    "🍕 Оракул печёт пиццу из параметров — уже пахнет, но горячо ещё…",
    "🌌 Оракул складывает пространство-время, чтобы ответ поместился…",
    "🎺 Оркестр логики выступает — фанфары для вывода ещё репетируются…",
    "🐜 Колонна токенов тащит смысл — груз в пределах инструкции…",
    "🧁 Оракул украшает ответ кремом — вишенка на торте ещё в пути…",
    "📦 Коробка с ответом прибыла — штамп «вскрыть после проверки»…",
    "🌊 Оракул серфит по волне контекста — ответ уже на доске…",
    "🕰️ Оракул перематывает контекст назад — ищет лучшую формулировку…",
    "🎨 Оракул пишет ответ маслами — контуры проступают, палитра дрожит…",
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


async def send_long(message: Message, text: str) -> None:
    for chunk in split_for_telegram(text):
        await message.answer(chunk)


def _elapsed_ms(since: float | None) -> float | None:
    if since is None:
        return None
    return (time.time() - since) * 1000


async def send_thinking_notice(message: Message, bot: Bot) -> Message | None:
    """Шлёт заглушку ответом на сообщение, чтобы юзер не ждал в тишине.

    Первая строка прямо обещает ответ (статус «скоро будет»), вторая — случайная
    шуточная строка. Вызывается middleware сразу при постановке в очередь."""
    try:
        text = f"{random.choice(ANSWER_PROMISES)}\n{random.choice(THINKING_NOTICES)}"
        return await bot.send_message(
            chat_id=message.chat.id,
            text=text,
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
) -> None:
    """Показывает «печатает», дёргает модель, логирует ответ с длительностью и отвечает.

    Заглушку «Оракул размышляет» отправляет и удаляет middleware — до и после
    вызова этого хендлера, поэтому здесь её нет.

    duration_ms — чистое время inference; total_ms — от поступления запроса
    (постановки в очередь) до готовности ответа."""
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
            ]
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
        await message.answer(f"⚡ Модель не ответила: {exc}")
        return

    duration_ms = (time.monotonic() - started) * 1000
    cleaned = clean_answer(answer)
    log_message_event(
        message,
        config,
        "out",
        cleaned or "",
        duration_ms=duration_ms,
        status="ok",
        total_ms=_elapsed_ms(queued_at),
    )
    await send_long(message, cleaned or "Модель вернула пустой ответ.")


@router.message(CommandStart())
async def on_start(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    await message.answer(HELP_TEXT)


@router.message(Command("help"))
async def on_help(message: Message, config: Config) -> None:
    log_message_event(message, config, "in", message.text or "")
    await message.answer(HELP_TEXT)


@router.message(Command("sum"))
async def on_summarize(
    message: Message,
    llm: LLMClient,
    config: Config,
    queued_at: float | None = None,
) -> None:
    log_message_event(message, config, "in", message.text or "")
    source, count = parse_sum_command(message)
    if source is None:
        limit = count if count is not None else SUM_DEFAULT
        source = history_text(message.chat.id, limit)
    if source is None:
        await message.answer(
            "🤔 Не нашёл, что суммаризировать.\n"
            "Ответь на сообщение командой /sum, передай текст: /sum <текст>,\n"
            "или /sum — возьму последние 100 сообщений истории (/sum 500 — последние 500, максимум 1000)."
        )
        return
    await ask_llm(message, llm, config, SUMMARY_SYSTEM, source, queued_at=queued_at)


@router.message(F.text & ~F.text.startswith("/"))
async def on_plain_text(
    message: Message,
    llm: LLMClient,
    config: Config,
    me_id: int,
    me_username: str,
    queued_at: float | None = None,
) -> None:
    """Свободный текст: пишем в БД и историю; отвечаем в личке, в группе — по упоминанию или на ответ."""
    add_to_history(message)
    log_message_event(message, config, "in", message.text or "")
    is_private = message.chat.type == "private"
    is_reply = is_reply_to_bot(message, me_id)
    is_mention = is_bot_mentioned(message, me_username)
    should_reply = is_private or is_reply or is_mention
    if not should_reply:
        return
    await ask_llm(
        message, llm, config, ANSWER_SYSTEM, message.text or "", queued_at=queued_at
    )