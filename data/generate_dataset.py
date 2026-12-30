"""Генерация датасета для файнтюна Оракула через учителя (vLLM OpenAI-совместимый API).

Запуск:
    .venv/bin/python data/generate_dataset.py --mode golden --count 10
    .venv/bin/python data/generate_dataset.py --mode full --count 600

Конфиг (env или .env проекта):
    TEACHER_BASE_URL, TEACHER_MODEL, TEACHER_API_KEY (опционально)

Результат:
    golden: data/golden_examples.json
    full:   data/raw_full.jsonl, data/train.jsonl, data/holdout.jsonl
"""
import argparse
import json
import os
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from orakul.prompts import ANSWER_SYSTEM, SUMMARY_SYSTEM
from bot.formatting import clean_answer

load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
SEED = 42
TEACHER_WORKERS = 8
SECRETS_DIR = Path.home() / ".config" / "opencode" / "secrets"

MIN_CYRILLIC_CHARS = 20
ANSWER_MAX_TOKENS = 1200
SUMMARY_MAX_TOKENS = 600
ANSWER_TEMPERATURE = 0.85
SUMMARY_TEMPERATURE = 0.5
DIALOGUE_TEMPERATURE = 0.9
MIN_ANSWER_CHARS = 30
MAX_ANSWER_CHARS = 500
MIN_SUMMARY_CHARS = 40
MIN_DIALOGUE_CHARS = 100

QUESTIONS_BY_CATEGORY = {
    "бытовые": [
        "Как дела?",
        "Что делаешь?",
        "Какие планы на вечер?",
        "Расскажи о себе",
    ],
    "технические": [
        "Что такое рекурсия?",
        "Зачем нужен Docker?",
        "Почему Wi-Fi такой медленный?",
        "Объясни нейросети на пальцах",
        "Чем отличается RAM от SSD?",
        "Почему компьютер зависает?",
        "Что такое API?",
        "Почему перезагрузка роутера помогает?",
    ],
    "абсурдные": [
        "Почему огурцы не боятся водопроводчика?",
        "Сколько весит тишина в пустой комнате?",
        "Можно ли сварить суп из прошлых вторников?",
        "Если кот съел домашку, кто виноват?",
        "Правда ли, что носки исчезают в стиральной машине из-за параллельной вселенной?",
        "Как научить голубя писать код?",
    ],
    "философские": [
        "В чём смысл жизни?",
        "Существует ли свободная воля или всё предрешено?",
        "Если дерево упало в лесу и никто не слышал, оно вообще упало?",
        "Что лучше: пицца или борщ?",
    ],
    "практические": [
        "Как выучить английский за месяц?",
        "Что подарить маме на день рождения?",
        "Рецепт настоящего борща?",
        "Как перестать откладывать дела на завтра?",
        "Как попросить у начальника повышение?",
        "Что делать, если дедлайн был вчера?",
        "Как начать бегать по утрам?",
        "Стоит ли покупать биткоин?",
    ],
}

DIALOGUE_TOPICS = [
    "перенос созвона",
    "сорванный дедлайн",
    "подписание договора",
    "планы на обед",
    "совместная поездка",
    "оплата фриланс-проекта",
    "ремонт в офисе",
    "корпоратив в пятницу",
    "потерянный пропуск",
    "заказ пиццы в офис",
    "планёрка по проекту",
    "отпуск и передача дел",
    "новый подрядчик",
    "парковка для сотрудников",
    "покупка кофемашины",
    "переезд в новый офис",
    "спор о выборе ресторана",
    "утечка данных на созвоне",
    "заказ канцелярии",
    "день рождения коллеги",
    "табель и advanced-отчёт",
    "компьютер не запускается",
    "клиент просит скидку",
    "командировка в другой город",
    "обсуждение зарплаты",
    "планшан по релизу",
    "смена графика дежурств",
    "аренда переговорки",
    "подписка на сервисы",
    "обучение нового сотрудника",
]

DIALOGUE_PROMPT = (
    "Придумай реалистичный бытовой диалог на русском языке между двумя коллегами "
    "на тему: {topic}. "
    "Формат: каждая реплика с новой строки, «Имя: реплика». 4–8 реплик. "
    "Имена русские (Аня, Сергей, Марина, Олег, Дима). "
    "Конкретика (точное время, суммы, даты) — только если естественно для темы, "
    "не перегружай диалог цифрами. "
    "Только диалог, без пояснений."
)

QUESTION_GEN_PROMPT = (
    "Придумай {n} разных коротких вопросов на русском языке, без нумерации, "
    "по одному на строку. Разнообразь категории: бытовые, технические, абсурдные, "
    "философские, практические. Только вопросы, ничего больше."
)

DIALOGUE_SYSTEM = "Ты — сценарист реалистичных диалогов. Отвечай только на русском языке."
QUESTION_SYSTEM = "Ты — генератор вопросов. Отвечай только на русском языке."
TOPIC_SYSTEM = "Ты — генератор тем для диалогов. Отвечай только на русском языке."

TOPIC_GEN_PROMPT = (
    "Придумай {n} разных коротких бытовых или рабочих тем-номинальных формулировок "
    "для диалога двух коллег на русском языке, в духе: «перенос созвона», "
    "«сорванный дедлайн», «заказ пиццы в офис», «покупка кофемашины». "
    "Без нумерации, по одной на строку. Только темы, ничего больше."
)

CYRILLIC_PATTERN = re.compile("[а-яёА-ЯЁ]")
LATIN_LETTER_PATTERN = re.compile("[a-zA-Z]")
LATIN_TOKEN_PATTERN = re.compile("[A-Za-z][A-Za-z-]*")
CJK_PATTERN = re.compile("[\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")
TIME_PATTERN = re.compile(r"\b\d{1,2}:\d{2}\b")
PROPER_NOUN_PATTERN = re.compile(r"\b[А-ЯЁ][а-яё]{2,}\b")
SPEAKER_PATTERN = re.compile(r"(?:^|\n)\s*([А-ЯЁ][а-яё]+)\s*:")
NUMBERING_PATTERN = re.compile(r"^\s*(?:\d+[.\)]|[-•*])\s*")

ALLOWED_LATIN_TOKENS = {
    "RAM", "SSD", "API", "DOCKER", "HTML", "PYTHON", "PM", "VPN", "WI-FI",
    "USB", "HTTP", "HTTPS", "SQL", "JSON", "URL", "IP", "CPU", "GPU", "OK",
    "ID", "IT", "AI", "ML", "CSS", "JS", "LLM", "NLP", "GUI", "CLI",
    "NVME", "SSH", "TLS", "SSL", "DNS", "DHCP", "NAT", "MAC", "ROM", "BIOS",
    "UEFI", "SDK", "IDE", "REST", "SOAP", "XML", "YAML", "CSV", "PDF",
    "GIT", "COMMIT", "PUSH", "PULL", "MERGE", "BRANCH", "STACK", "OVERFLOW",
    "DEPLOY", "DEBUG", "REFACTOR", "CACHE", "BACKEND", "FRONTEND",
    "APPLICATION", "PROGRAMMING", "INTERFACE", "PROTOCOL", "SERVER", "CLIENT",
    "DATABASE", "TABLE", "QUERY", "CODE", "BUG", "SPACE", "ENTER", "ESC",
    "TAB", "CTRL", "ALT", "DELETE", "TASK", "PROCESS", "THREAD", "MEMORY",
    "DISK", "FILE", "FOLDER", "LINK", "SITE", "WEB", "EMAIL", "LOGIN",
    "PASSWORD", "TOKEN", "KEY", "USER", "ADMIN", "UPDATE", "VERSION",
    "RELEASE", "BUILD", "TEST", "FRAMEWORK", "LIBRARY", "MODULE", "PACKAGE",
    "SCRIPT", "FUNCTION", "VARIABLE", "ARRAY", "OBJECT", "CLASS", "METHOD",
    "REDDIT", "SPA", "VS", "FAQ", "SMS", "CHAT", "FORUM", "ONLINE", "OFFLINE",
    "VIDEO", "AUDIO", "STREAM", "POST", "LIKE", "SHARE", "COMMENT", "LINKS",
}


def all_questions():
    return [question for group in QUESTIONS_BY_CATEGORY.values() for question in group]


def is_russian(text):
    cyrillic_count = len(CYRILLIC_PATTERN.findall(text))
    latin_count = len(LATIN_LETTER_PATTERN.findall(text))
    enough_cyrillic = cyrillic_count >= MIN_CYRILLIC_CHARS
    cyrillic_dominates = cyrillic_count >= latin_count * 2
    return enough_cyrillic and cyrillic_dominates


def has_foreign_scripts(text):
    return bool(CJK_PATTERN.search(text))


def stray_latin_tokens(text):
    tokens = LATIN_TOKEN_PATTERN.findall(text)
    stray = []
    for token in tokens:
        is_single_char = len(token) == 1
        is_allowed = token.upper() in ALLOWED_LATIN_TOKENS
        if not is_single_char and not is_allowed:
            stray.append(token)
    return stray


def is_clean_russian(text):
    is_russian_enough = is_russian(text)
    no_foreign_scripts = not has_foreign_scripts(text)
    no_stray_latin = not stray_latin_tokens(text)
    return is_russian_enough and no_foreign_scripts and no_stray_latin


def extract_times(text):
    return set(TIME_PATTERN.findall(text))


def facts_ok(source, summary):
    source_times = extract_times(source)
    summary_times = extract_times(summary)
    return source_times <= summary_times


def speaker_names(dialogue):
    return {name.lower() for name in SPEAKER_PATTERN.findall(dialogue)}


def corrupted_person_names(dialogue, summary):
    speakers = speaker_names(dialogue)
    summary_names = {name.lower() for name in PROPER_NOUN_PATTERN.findall(summary)}
    corrupted = []
    for name in summary_names:
        is_person_candidate = any(
            len(name) >= 3 and len(speaker) >= 3 and name[:3] == speaker[:3]
            for speaker in speakers
        )
        if not is_person_candidate:
            continue
        is_consistent = any(
            name in speaker
            or speaker in name
            or (len(name) >= 4 and len(speaker) >= 4 and name[:4] == speaker[:4])
            for speaker in speakers
        )
        if not is_consistent:
            corrupted.append(name)
    return corrupted


def is_truncated(finish_reason):
    return finish_reason == "length"


def answer_ok(answer, finish):
    """Ответ персоны: короткий, чистый русский, без ярлыков и markdown-структуры."""
    if is_truncated(finish) or not is_clean_russian(answer):
        return False
    if not (MIN_ANSWER_CHARS <= len(answer) <= MAX_ANSWER_CHARS):
        return False
    if clean_answer(answer) != answer.strip():
        return False
    return True


def load_teacher_key():
    key = os.environ.get("TEACHER_API_KEY")
    if key:
        return key
    key_file = os.environ.get("TEACHER_KEY_FILE", "vllm-api-key")
    path = SECRETS_DIR / key_file
    if path.exists():
        return path.read_text().strip()
    raise SystemExit(
        "Нет ключа учителя: задай TEACHER_API_KEY в .env "
        f"или положи ключ в {path}"
    )


class Teacher:
    def __init__(self, base_url, model, key):
        self._model = model
        self._client = httpx.Client(
            base_url=base_url,
            timeout=180.0,
            headers={"Authorization": f"Bearer {key}"},
        )

    def chat(self, system, user, temperature=0.8, max_tokens=700):
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        try:
            response = self._client.post("/chat/completions", json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError:
            payload.pop("chat_template_kwargs", None)
            response = self._client.post("/chat/completions", json=payload)
            response.raise_for_status()
        choice = response.json()["choices"][0]
        content = (choice["message"].get("content") or "").strip()
        finish_reason = choice.get("finish_reason", "stop")
        return content, finish_reason


def make_teacher():
    base_url = os.environ.get("TEACHER_BASE_URL")
    model = os.environ.get("TEACHER_MODEL")
    if not base_url or not model:
        raise SystemExit("Задай TEACHER_BASE_URL и TEACHER_MODEL в .env")
    return Teacher(base_url, model, load_teacher_key())


def build_question_pool(teacher, required):
    questions = all_questions()
    while len(questions) < required:
        batch, _ = teacher.chat(
            QUESTION_SYSTEM, QUESTION_GEN_PROMPT.format(n=30), temperature=1.0
        )
        for line in batch.splitlines():
            question = NUMBERING_PATTERN.sub("", line.strip()).strip()
            is_new = question and question not in questions
            if is_new:
                questions.append(question)
    return questions


def build_topic_pool(teacher, required):
    topics = list(DIALOGUE_TOPICS)
    max_rounds = 30
    for _ in range(max_rounds):
        is_enough = len(topics) >= required
        if is_enough:
            break
        batch, _ = teacher.chat(
            TOPIC_SYSTEM, TOPIC_GEN_PROMPT.format(n=30), temperature=1.0
        )
        for line in batch.splitlines():
            topic = NUMBERING_PATTERN.sub("", line.strip()).strip()
            is_new = topic and topic not in topics
            if is_new:
                topics.append(topic)
    return topics


def generate_golden(teacher, count):
    questions = all_questions()
    if count > len(questions):
        raise SystemExit(f"Для golden максимум {len(questions)} примеров (банк вопросов)")
    rng = random.Random(SEED)
    examples = []

    for i, question in enumerate(rng.sample(questions, count), 1):
        answer, finish = teacher.chat(
            ANSWER_SYSTEM, question, temperature=ANSWER_TEMPERATURE, max_tokens=ANSWER_MAX_TOKENS
        )
        truncated = is_truncated(finish)
        clean = is_clean_russian(answer)
        flag = "" if not truncated and clean else "  [!проблема]"
        examples.append({"type": "answer", "question": question, "answer": answer})
        print(f"[{i}/{count}] ответ: {question[:50]}{flag}", flush=True)

    for i in range(count):
        topic = DIALOGUE_TOPICS[i % len(DIALOGUE_TOPICS)]
        dialogue, _ = teacher.chat(
            DIALOGUE_SYSTEM, DIALOGUE_PROMPT.format(topic=topic), temperature=DIALOGUE_TEMPERATURE
        )
        summary, finish = teacher.chat(
            SUMMARY_SYSTEM, dialogue, temperature=SUMMARY_TEMPERATURE, max_tokens=SUMMARY_MAX_TOKENS
        )
        ok = (
            is_clean_russian(summary)
            and facts_ok(dialogue, summary)
            and not corrupted_person_names(dialogue, summary)
            and not is_truncated(finish)
        )
        examples.append(
            {
                "type": "summarize",
                "topic": topic,
                "dialogue": dialogue,
                "summary": summary,
                "facts_ok": ok,
            }
        )
        print(f"[{i + 1}/{count}] саммари: {topic} ({'ок' if ok else 'ПРОБЛЕМА'})", flush=True)

    out = DATA / "golden_examples.json"
    out.write_text(json.dumps(examples, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nГотово: {out} ({len(examples)} примеров на вычитку)")


def generate_answers(teacher, rng, target, existing):
    questions = build_question_pool(teacher, int(target * 3))
    used = {row["question"] for row in existing}
    fresh = [question for question in questions if question not in used]
    rng.shuffle(fresh)
    selected = fresh[: int(target * 2.5)]

    accepted = []
    done = 0
    with ThreadPoolExecutor(max_workers=TEACHER_WORKERS) as pool:
        futures = {
            pool.submit(
                teacher.chat, ANSWER_SYSTEM, question, ANSWER_TEMPERATURE, ANSWER_MAX_TOKENS
            ): question
            for question in selected
        }
        for future in as_completed(futures):
            question = futures[future]
            done += 1
            try:
                answer, finish = future.result()
            except Exception as exc:
                print(f"ошибка ответа ({question[:30]}): {exc}", flush=True)
                continue
            if not answer_ok(answer, finish):
                continue
            accepted.append({"type": "answer", "question": question, "answer": answer})
            if done % 20 == 0:
                print(f"ответы: {len(accepted)}/{target} (обработано {done})", flush=True)
            if len(accepted) >= target:
                break
    return accepted[:target]


def make_summary_task(teacher, topic):
    dialogue, _ = teacher.chat(
        DIALOGUE_SYSTEM, DIALOGUE_PROMPT.format(topic=topic), temperature=DIALOGUE_TEMPERATURE
    )
    dialogue_is_valid = is_clean_russian(dialogue) and len(dialogue) >= MIN_DIALOGUE_CHARS
    if not dialogue_is_valid:
        return None
    summary, finish = teacher.chat(
        SUMMARY_SYSTEM, dialogue, temperature=SUMMARY_TEMPERATURE, max_tokens=SUMMARY_MAX_TOKENS
    )
    truncated = is_truncated(finish)
    clean = is_clean_russian(summary)
    long_enough = len(summary) >= MIN_SUMMARY_CHARS
    facts_match = facts_ok(dialogue, summary)
    names_ok = not corrupted_person_names(dialogue, summary)
    if truncated or not clean or not long_enough or not facts_match or not names_ok:
        return None
    return {"type": "summarize", "topic": topic, "dialogue": dialogue, "summary": summary}


def generate_summaries(teacher, rng, target, existing):
    topics = build_topic_pool(teacher, int(target * 3.5))
    used = {row["topic"] for row in existing}
    fresh = [topic for topic in topics if topic not in used]
    rng.shuffle(fresh)
    selected = fresh[: int(target * 2.2)]

    accepted = []
    done = 0
    with ThreadPoolExecutor(max_workers=TEACHER_WORKERS) as pool:
        futures = {
            pool.submit(make_summary_task, teacher, topic): topic for topic in selected
        }
        for future in as_completed(futures):
            topic = futures[future]
            done += 1
            try:
                row = future.result()
            except Exception as exc:
                print(f"ошибка саммари ({topic}): {exc}", flush=True)
                continue
            if row is None:
                continue
            accepted.append(row)
            if done % 10 == 0:
                print(f"саммари: {len(accepted)}/{target} (обработано {done})", flush=True)
            if len(accepted) >= target:
                break
    return accepted[:target]


def load_rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def to_sharegpt(row):
    if row["type"] == "answer":
        system, user, assistant = ANSWER_SYSTEM, row["question"], row["answer"]
    else:
        system, user, assistant = SUMMARY_SYSTEM, row["dialogue"], row["summary"]
    return {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "assistant", "content": assistant},
        ]
    }


def split_dataset(rows):
    rng = random.Random(SEED + 1)
    items = list(rows)
    rng.shuffle(items)
    holdout_n = max(1, int(len(items) * 0.15))
    holdout, train = items[:holdout_n], items[holdout_n:]

    def write_jsonl(path, part):
        lines = [json.dumps(to_sharegpt(row), ensure_ascii=False) for row in part]
        path.write_text("\n".join(lines), encoding="utf-8")

    write_jsonl(DATA / "train.jsonl", train)
    write_jsonl(DATA / "holdout.jsonl", holdout)
    print(f"train: {len(train)} примеров, holdout: {holdout_n}")


def generate_full(teacher, count):
    DATA.mkdir(exist_ok=True)
    rng = random.Random(SEED)
    raw_path = DATA / "raw_full.jsonl"

    rows = load_rows(raw_path)
    answers = [row for row in rows if row["type"] == "answer"]
    summaries = [row for row in rows if row["type"] == "summarize"]
    answers_target = int(count * 0.6)
    summaries_target = count - answers_target
    need_answers = max(0, answers_target - len(answers))
    need_summaries = max(0, summaries_target - len(summaries))
    print(
        f"уже есть: {len(answers)} ответов, {len(summaries)} саммари; "
        f"нужно добрать: {need_answers} + {need_summaries}",
        flush=True,
    )

    new_rows = []
    if need_answers:
        new_rows.extend(generate_answers(teacher, rng, need_answers, answers))
    if need_summaries:
        new_rows.extend(generate_summaries(teacher, rng, need_summaries, summaries))

    with raw_path.open("a", encoding="utf-8") as raw:
        for row in new_rows:
            raw.write(json.dumps(row, ensure_ascii=False) + "\n")

    split_dataset(load_rows(raw_path))


def main():
    parser = argparse.ArgumentParser(description="Генерация датасета через учителя")
    parser.add_argument("--mode", choices=["golden", "full"], default="golden")
    parser.add_argument("--count", type=int, default=10, help="число примеров")
    args = parser.parse_args()

    teacher = make_teacher()
    if args.mode == "golden":
        generate_golden(teacher, args.count)
    else:
        generate_full(teacher, args.count)


if __name__ == "__main__":
    main()