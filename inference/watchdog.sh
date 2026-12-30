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
LLM_SWAP_MB="${ORAKUL_LLM_SWAP_MB:-2500}"
GUARD_COOLDOWN_MIN="${ORAKUL_GUARD_COOLDOWN_MIN:-30}"
SWAP_GUARD_STAMP="$ROOT/logs/.llm_swap_guard"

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

check_llm_swap() {
    local pid swap_kb now last
    pid=$(systemctl show -p MainPID --value orakul-llm 2>/dev/null)
    [ -n "$pid" ] && [ "$pid" != "0" ] || return 0
    swap_kb=$(awk '/^VmSwap:/{print $2}' "/proc/$pid/status" 2>/dev/null)
    [ -n "$swap_kb" ] || return 0
    if [ "$swap_kb" -le $((LLM_SWAP_MB * 1024)) ]; then
        return 0
    fi
    now=$(date +%s)
    last=$(cat "$SWAP_GUARD_STAMP" 2>/dev/null || echo 0)
    if [ $((now - last)) -lt $((GUARD_COOLDOWN_MIN * 60)) ]; then
        echo "$(date -Is) orakul-llm swap $((swap_kb / 1024)) МБ > ${LLM_SWAP_MB} МБ, cooldown — не перезапускаю"
        return 0
    fi
    echo "$(date -Is) orakul-llm swap $((swap_kb / 1024)) МБ > ${LLM_SWAP_MB} МБ — перезапускаю модель"
    mkdir -p "$ROOT/logs"
    echo "$now" > "$SWAP_GUARD_STAMP"
    systemctl restart orakul-llm || failed="$failed orakul-llm(swap)"
}

check_service orakul-llm
check_service orakul-dashboard
check_service orakul-bot
check_llm_swap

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