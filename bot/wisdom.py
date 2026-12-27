"""«Мудрость» Оракула: именованные уровни на юзера — температура и тон ответов. JSON на диске, переживает рестарт."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WISDOM_PATH = ROOT / "data" / "wisdom.json"

DEFAULT_LEVEL = "сбалансированный"

WISDOM_LEVELS = {
    "игривый": {
        "temperature": 0.6,
        "tone": "Играй легче: юмор и задорные образы добавляй, но ответ всегда точный и по делу.",
    },
    "сбалансированный": {
        "temperature": 0.45,
        "tone": "",
    },
    "глубокий": {
        "temperature": 0.6,
        "tone": "Отвечай с глубиной: смотри на вопрос шире, добавляй спокойную мудрость "
        "и неожиданный ракурс, но не теряй суть и факты.",
    },
}

USER_WISDOM: dict[int, str] = {}


def load_wisdom() -> None:
    """Загружает мудрость юзеров с диска при старте."""
    if not WISDOM_PATH.exists():
        return
    try:
        payload = json.loads(WISDOM_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return
    for user_id, level in payload.items():
        if level in WISDOM_LEVELS:
            USER_WISDOM[int(user_id)] = level


def save_wisdom() -> None:
    """Сохраняет мудрость юзеров на диск."""
    payload = {str(user_id): level for user_id, level in USER_WISDOM.items()}
    WISDOM_PATH.parent.mkdir(parents=True, exist_ok=True)
    WISDOM_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def get_level(user_id: int | None) -> str:
    """Уровень юзера: сохранённый или дефолтный."""
    if user_id is None:
        return DEFAULT_LEVEL
    return USER_WISDOM.get(user_id, DEFAULT_LEVEL)


def set_level(user_id: int, level: str) -> None:
    """Ставит юзеру уровень и сохраняет на диск."""
    USER_WISDOM[user_id] = level
    save_wisdom()


def step_up(user_id: int) -> str:
    """Поднимает уровень на ступень вверх (не выше максимума), сохраняет и возвращает новый."""
    order = list(WISDOM_LEVELS)
    index = order.index(get_level(user_id))
    next_level = order[min(index + 1, len(order) - 1)]
    set_level(user_id, next_level)
    return next_level


def apply_wisdom(user_id: int | None, base_prompt: str) -> tuple[str, float]:
    """Базовый промпт + тон уровня → (промпт, температура) для llm.chat."""
    level = WISDOM_LEVELS[get_level(user_id)]
    tone = level["tone"]
    prompt = f"{base_prompt}\n{tone}" if tone else base_prompt
    return prompt, level["temperature"]


def levels_text() -> str:
    """Перечень доступных уровней для ответов команды."""
    names = " · ".join(f"/wisdom {name}" for name in WISDOM_LEVELS)
    return f"Доступные уровни: {names}."