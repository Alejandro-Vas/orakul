"""Точка входа: конфигурация, команды бота, long polling."""
import asyncio

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

from bot.handlers import router
from bot.history import load_history
from bot.middleware import ChatQueueMiddleware
from bot.stickers import load_pool
from bot.wisdom import load_wisdom
from orakul import storage
from orakul.config import Config
from orakul.llm import LLMClient


async def main() -> None:
    config = Config.from_env()
    if not config.bot_token:
        raise SystemExit(
            "Для Telegram-бота нужен BOT_TOKEN в .env. "
            "Для локальной отладки без бота: .venv/bin/python cli.py"
        )

    load_history()
    load_wisdom()
    load_pool()
    storage.init_db(config.db_path)
    bot = Bot(token=config.bot_token)
    me = await bot.get_me()
    dp = Dispatcher()
    dp.message.middleware(
        ChatQueueMiddleware(
            max_concurrent=config.max_concurrent_updates,
            rate_limit_seconds=config.rate_limit_seconds,
            rate_limit_burst=config.rate_limit_burst,
        )
    )
    dp.workflow_data.update(
        {
            "config": config,
            "me_id": me.id,
            "me_username": me.username,
            "llm": LLMClient(
                base_url=config.llm_base_url,
                model=config.llm_model,
                timeout=config.llm_timeout,
            ),
        }
    )
    dp.include_router(router)

    await bot.set_my_commands(
        [
            BotCommand(command="start", description="что умею"),
            BotCommand(command="sum", description="суммаризировать сообщение или текст"),
            BotCommand(command="wisdom", description="моя мудрость: игривый / сбалансированный / глубокий"),
            BotCommand(command="remember", description="запомнить факт о тебе (или /запомни)"),
            BotCommand(command="facts", description="что Оракул помнит (или /факты)"),
            BotCommand(command="forget", description="стереть память о тебе (или /забыть)"),
            BotCommand(command="predict", description="предсказание на день (или /предсказание)"),
            BotCommand(command="think", description="размышления вслух (или /подумай)"),
            BotCommand(command="ask", description="ответ по истории чата (или /спроси)"),
            BotCommand(command="games", description="игры: угадайка, roast, баттл (или /игры)"),
            BotCommand(command="help", description="помощь"),
        ]
    )

    await dp.start_polling(
        bot,
        tasks_concurrency_limit=config.max_concurrent_updates,
    )


if __name__ == "__main__":
    asyncio.run(main())