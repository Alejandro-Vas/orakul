# orakul

Эксперимент: телеграм-бот «Оракул» на собственной малой модели.
Тестируется локально, потом уезжает на недорогой VPS (CPU-only, несколько одновременных запросов).

Задачи-кандидаты: суммаризация переписки, ответы по делу. Персону и поведение задаёт промпт (`orakul/prompts.py`) — стиль можно менять без переобучения.

## Модель

| Роль | Модель | Размер (GGUF Q4_K_M) | RAM |
| --- | --- | --- | --- |
| Основная | `Qwen/Qwen2.5-1.5B-Instruct` | ~1.1 ГБ | ~2 ГБ |

Почему Qwen2.5: лучшая русская среди ≤2B, 32k контекст (хватает для кусков чатов),
Apache 2.0, официально выкладываются в GGUF. На 4 vCPU даёт ~10–20 tok/s — для бота достаточно.
Альтернативы на потом: Qwen3-0.6B/1.7B (новее, но thinking-режим болтливее), Llama-3.2-1B (слабее по-русски).

## Архитектура

```
Telegram ⇄ bot (aiogram 3, polling) ──HTTP──> llama.cpp server (OpenAI-совместимый API)
                      │
                      └─ пишет события ─> SQLite (data/bot.db) <─ читает ─ dashboard (FastAPI :8090, пароль)
```

- Бот и инференс — отдельные процессы; бот ходит в `/v1/chat/completions`.
- Бот логирует каждое сообщение/ответ в SQLite; дашборд читает этот лог (отдельный процесс, пароль).
- Локально и на VPS один и тот же код: меняется только `LLM_BASE_URL` в `.env`.
- llama.cpp: `--parallel 4` — слоты под одновременные запросы; `-c 8192` — контекст.
- Защита от перегрузки: одновременно обрабатывается не более `MAX_CONCURRENT_UPDATES`
  сообщений (излишек ждёт в очереди, FIFO), юзер пишет не чаще одного сообщения
  в `RATE_LIMIT_SECONDS` — спамер не забьёт очередь.
- llama-server бинарник без авторизации → на VPS слушает `127.0.0.1`, наружу не торчит.

## Структура

Общее ядро `orakul/` (конфиг, промпты, LLM-клиент, хранилище) используют оба сервиса:
телеграм-бот `bot/` и веб-дашборд `dashboard/`.

| Файл | Назначение |
| --- | --- |
| `cli.py` | локальный чат без Telegram: вопросы, `/sum`, `/temp` |
| `data/generate_dataset.py` | генерация датасета через учителя (vLLM API, :130) |
| `finetune.py` | LoRA-файнтюн Qwen2.5, локально (MPS/CPU) |
| `export_gguf.py` | merge LoRA → GGUF (f16) → квант Q4_K_M для llama-server |
| `orakul/config.py` | конфиг из `.env` |
| `orakul/llm.py` | async-клиент OpenAI-совместимого API |
| `orakul/prompts.py` | системные промпты (суммаризация / ответ по делу) |
| `orakul/storage.py` | SQLite-хранилище событий бота (лог для дашборда) |
| `bot/main.py` | точка входа бота: polling, регистрация команд |
| `bot/handlers.py` | `/start`, `/help`, `/sum`, ответы в личке |
| `bot/history.py` | персистентная история чатов (JSON, переживает рестарт) |
| `bot/formatting.py` | очистка ответа модели, разбивка под лимит Telegram |
| `bot/gating.py` | решение «отвечать ли»: упоминание или ответ на сообщение бота |
| `dashboard/app.py` | веб-дашборд: FastAPI, страницы и API логов |
| `dashboard/auth.py` | пароль и сессионный доступ дашборда |
| `dashboard/templates/` | HTML дашборда (вход, вкладки «Логи» и «Метрики») |
| `dashboard/static/` | общий CSS дашборда |
| `tests/` | unittest: хендлеры, история, форматирование, storage, дашборд |
| `inference/setup_local.sh` | скачать GGUF-модель локально |
| `inference/run_local.sh` | запустить llama-server локально |
| `inference/setup_vps.sh` | собрать llama.cpp + скачать модель на VPS |
| `inference/*.service` | systemd-юниты для VPS |
| `data/` | датасеты (позже) |

## Запуск локально

```bash
# 0. окружение
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt

# 1. модель (~1.1 ГБ, один раз)
./inference/setup_local.sh

# 2. сервер инференса (нужен llama.cpp: brew install llama.cpp)
./inference/run_local.sh          # -> http://localhost:8080

# 3. конфиг
cp .env.example .env              # BOT_TOKEN можно оставить пустым (нужен только для бота)

# 4. локальный чат — отладка модели без Telegram
.venv/bin/python cli.py           # вопросы, /sum <текст>, /temp [число]

# 5. телеграм-бот (когда будет токен)
.venv/bin/python -m bot.main

# 6. веб-дашборд с логами (нужен DASHBOARD_PASSWORD/DASHBOARD_SECRET в .env)
.venv/bin/python -m dashboard           # -> http://127.0.0.1:8090
```

В группе: у @BotFather выключить Group Privacy (`/setprivacy` → Disable), иначе бот
не увидит сообщения для суммаризации (но команды и ответы на свои сообщения получит всегда).

## Веб-дашборд (админка)

Отдельный процесс (FastAPI + uvicorn), две вкладки с переключателем сверху:

- **Логи** — события бота: кто и что написал, какой ответ дал (фильтр по юзеру: имя,
  `@username` или id; автообновление каждые 3 с).
- **Метрики** — за 24 ч: трафик по часам (график), время ответа модели avg/p95/max,
  ошибки, топ юзеров (автообновление каждые 10 с).

```bash
# пароль и секрет для входа (один раз, дописать в .env):
.venv/bin/python -c "import secrets;print('DASHBOARD_PASSWORD='+secrets.token_urlsafe(18))"
.venv/bin/python -c "import secrets;print('DASHBOARD_SECRET='+secrets.token_urlsafe(32))"

.venv/bin/python -m dashboard           # http://127.0.0.1:8090
```

- Вход по паролю (`DASHBOARD_PASSWORD`), сессия — подписанная cookie (`DASHBOARD_SECRET`).
- Лог пишется ботом в SQLite (`DB_PATH`, по умолчанию `data/bot.db`); дашборд только читает.
- Каждый ответ модели пишется с длительностью (`duration_ms`) и статусом (`ok`/`error`) —
  на них строится панель времени ответа; ошибки видны и в логах (красный бейдж).
- По умолчанию слушает `127.0.0.1` (наружу не торчит). Для доступа извне — поставь
  `DASHBOARD_HOST=0.0.0.0` и спрячь за reverse-proxy с HTTPS; без прокси наружу не выставлять.
- Эндпоинты: `GET /` (логи), `GET /metrics` (метрики), `GET /api/logs?user=&limit=`,
  `GET /api/metrics?hours=`, `POST /login`, `GET /logout`, `GET /healthz`.

## Деплой на VPS

```bash
# на VPS (Debian/Ubuntu):
./inference/setup_vps.sh                       # соберёт llama.cpp, скачает модель
sudo cp inference/orakul-*.service /etc/systemd/system/
sudo systemctl enable --now orakul-llm orakul-bot
```

На VPS бот и модель живут в `/opt/orakul` (поправить пути в `*.service`).
`.env` на VPS: `LLM_BASE_URL=http://127.0.0.1:8080`.

## Как тренировать: роадмап

**Главный принцип: не начинать с обучения.** Сначала замерить, где промпт-only реально слабый.

### Фаза 0 — baseline без обучения
- Промпт + пара few-shot примеров в `orakul/prompts.py`.
- Собрать 20–50 тест-кейсов: реальные куски чатов + эталонные саммари руками.
- Оценить вручную по шкале 1–5: достоверность (ничего не выдумано), полнота (суть передана), длина.
- Записать результаты — это точка отсчёта.

### Фаза 1 — данные
- Скрипт `data/generate_dataset.py`, учитель — vLLM API `:130` (qwen3.8-27b,
  reasoning-модель; генерация с `enable_thinking=False` — быстрее и без пустых ответов).
- Два типа примеров: вопрос→ответ (юмор + факты) и чат→саммари
  (синтетические диалоги; автофильтры: русский язык, длина, все времена источника в саммари).
- Golden-набор (`--mode golden`) — ручная вычитка, затем полный (`--mode full --count 600`).
- Реальные групповые чаты можно добавить источником позже (экспорт → анонимизация).
- Holdout 10–15% отложить, не обучаться на нём.
- Формат (sharegpt-JSONL, готов для Llama-Factory / axolotl / unsloth):

```json
{"messages": [
  {"role": "system", "content": "<SUMMARY_SYSTEM>"},
  {"role": "user", "content": "<кусок переписки>"},
  {"role": "assistant", "content": "<саммари>"}
]}
```

- Holdout 10–15% отложить, не обучаться на нём.

### Фаза 2 — файнтюн (LoRA)
- Скрипт `finetune.py`, локально: MacBook Pro M2 Pro / 16 ГБ → `Qwen2.5-1.5B-Instruct`
  (bf16, MPS, gradient checkpointing).
- Гиперпараметры: `r=16`, `alpha=32`, `lr=1.5e-4`, 2–3 эпохи, `max_len=1024`,
  batch 1 × accumulation 8.
- Если locally затянется — альтернатива: Colab/Kaggle (бесплатный T4) или аренда GPU.

### Фаза 3 — оценка
- Файнтюн против baseline на holdout: та же ручная шкала + опционально LLM-judge.
- Грубые метрики (ROUGE-L, BART-score) — только как ориентир, не замена человеку.
- Решение: обучение осталось или откатились на промпт.

### Фаза 4 — деплой обученной модели
- `export_gguf.py`: merge LoRA в базу → GGUF (f16) → квант Q4_K_M → на VPS →
  restart `orakul-llm`. Код бота не меняется. Конвертер берётся из клона llama.cpp
  (`.llama.cpp/`, в .gitignore).

## Решения и допущения

- Polling, не webhook: один код для локальной разработки и VPS, никакой публичной адресации.
- Суммаризация — первая фича (самая измеримая); архитектура task-agnostic, вторая фича —
  ответы по делу (уже есть в личке).
- Персона — с юмором; стиль крутится промптом (`orakul/prompts.py`) без обучения.
  В модель стиль «зашивается» файнтюном на данных, написанных в этом стиле.
- Модель на VPS своя (эксперимент), внешний API используется только как учитель для данных.
- Учитель генерации данных: vLLM API `:130` (qwen3.8-27b); файнтюн локально (M2 Pro, 16 ГБ),
  модель 1.5B. Внешнее железо не используется — только completions.