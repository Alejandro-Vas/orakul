"""Локальный чат для отладки модели без Telegram.

Запуск:
    .venv/bin/python cli.py          # температура по умолчанию 0.7
    .venv/bin/python cli.py 1.5      # сразу задать температуру

Команды:
    /sum <текст>    — суммаризация (без аргумента — строки до пустой)
    /temp [число]   — температура (0.1–2.0), алиас /t
    exit / quit     — завершить
"""
import asyncio
import sys
import time

from orakul.config import Config
from orakul.llm import LLMClient, LLMError
from orakul.prompts import SUMMARY_SYSTEM, answer_system

BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[91m"
CYAN = "\033[96m"
GREEN = "\033[92m"
RESET = "\033[0m"

EXIT_WORDS = {"exit", "quit"}
HELP_WORDS = {"help", "/"}
TEMP_MIN, TEMP_MAX = 0.1, 2.0
DEFAULT_TEMP = 0.7


def show_help() -> None:
    print(
        f"{DIM}Команды: /sum <текст> — суммаризация · "
        f"/temp [число] — температура · help · exit{RESET}"
    )


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…(входной текст обрезан)"


async def ask(llm: LLMClient, system: str, user_text: str, temperature: float) -> None:
    started = time.time()
    try:
        answer = await llm.chat(
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_text},
            ],
            temperature=temperature,
        )
    except LLMError as exc:
        print(f"{RED}Модель не ответила: {exc}{RESET}")
        return
    elapsed = time.time() - started
    print(f"{GREEN}{BOLD}Оракул: {RESET}{answer}{DIM}  ({elapsed:.1f}с){RESET}")


async def main() -> None:
    config = Config.from_env()
    llm = LLMClient(config.llm_base_url, config.llm_model, config.llm_timeout)

    temperature = DEFAULT_TEMP
    if len(sys.argv) > 1:
        try:
            temperature = min(TEMP_MAX, max(TEMP_MIN, float(sys.argv[1])))
        except ValueError:
            print(f"{RED}Не понял температуру «{sys.argv[1]}», беру {DEFAULT_TEMP}.{RESET}")

    print(f"{BOLD}Локальный чат Оракула{RESET} {DIM}(сервер: {config.llm_base_url}){RESET}")
    show_help()

    while True:
        try:
            line = input(f"{CYAN}{BOLD}Ты: {RESET}").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not line:
            continue

        if line.lower() in EXIT_WORDS:
            break

        if line.lower() in HELP_WORDS:
            show_help()
            continue

        if line in ("/temp", "/t"):
            print(f"{DIM}Температура: {temperature:.1f}{RESET}")
            continue

        if line.startswith(("/temp ", "/t ")):
            arg = line.split(" ", 1)[1].strip()
            try:
                temperature = min(TEMP_MAX, max(TEMP_MIN, float(arg)))
            except ValueError:
                print(f"{RED}Не понял число «{arg}». Например: /temp 1.5{RESET}")
                continue
            print(f"{DIM}Температура: {temperature:.1f}{RESET}")
            continue

        if line.startswith("/sum"):
            _, _, source = line.partition(" ")
            source = source.strip()
            if not source:
                print(f"{DIM}Введи текст для суммаризации (пустая строка — конец):{RESET}")
                lines: list[str] = []
                while True:
                    try:
                        part = input()
                    except EOFError:
                        break
                    if not part.strip():
                        break
                    lines.append(part)
                source = "\n".join(lines).strip()
            if not source:
                print(f"{RED}Не нашёл текст для суммаризации.{RESET}")
                continue
            # Для фактовой задачи фиксирован низкая температура — стабильнее язык и факты
            await ask(llm, SUMMARY_SYSTEM, truncate(source, config.max_input_chars), 0.3)
            continue

        if line.startswith("/"):
            print(f"{RED}Не знаю команду «{line}».{RESET}")
            show_help()
            continue

        await ask(llm, answer_system(line), truncate(line, config.max_input_chars), temperature)

    print(f"{GREEN}Пока!{RESET}")


if __name__ == "__main__":
    asyncio.run(main())