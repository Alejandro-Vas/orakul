#!/usr/bin/env bash
# Watchdog: проверяет модель, дашборд и бота; упавшие сервисы перезапускает.
# При полном успехе пингует WATCHDOG_PING_URL (healthchecks.io push-проверка):
# пропуск пингов — тревога во внешнем мониторинге. Пустой URL — только локально.
# Запуск: systemd-таймер orakul-watchdog.timer (каждую минуту).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

set -a
source "$ROOT/.env"
set +a

DASH_PORT="${DASHBOARD_PORT:-8090}"
LLM_URL="${LLM_BASE_URL:-http://127.0.0.1:8080}"

failed=""

check_service() {
    local name="$1"
    if ! systemctl is-active --quiet "$name"; then
        echo "$(date -Is) $name не active — перезапускаю"
        systemctl restart "$name" || failed="$failed $name"
    fi
}

check_url() {
    local name="$1" url="$2"
    if ! curl -sf --max-time 10 "$url" >/dev/null 2>&1; then
        echo "$(date -Is) $name не отвечает на $url"
        failed="$failed $name"
    fi
}

check_service orakul-llm
check_service orakul-dashboard
check_service orakul-bot

check_url orakul-llm "${LLM_URL%/}/health"
check_url orakul-dashboard "http://127.0.0.1:${DASH_PORT}/healthz"

if [ -n "$failed" ]; then
    echo "$(date -Is) ПРОБЛЕМЫ:$failed — пинг не отправлен, мониторинг поднимет тревогу"
    exit 1
fi

if [ -n "${WATCHDOG_PING_URL:-}" ]; then
    curl -sf --max-time 10 "$WATCHDOG_PING_URL" >/dev/null \
        || echo "$(date -Is) пинг healthchecks не прошёл"
fi
echo "$(date -Is) всё живо"