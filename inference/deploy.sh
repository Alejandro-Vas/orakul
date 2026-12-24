#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

sudo "$ROOT/inference/backup.sh"

if [ ! -x "$ROOT/.venv/bin/python" ]; then
    python3 -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/pip" install -q -r "$ROOT/requirements.txt"

sudo systemctl restart orakul-bot orakul-dashboard

set -a
source "$ROOT/.env"
set +a
DASH_PORT="${DASHBOARD_PORT:-8090}"
LLM_URL="${LLM_BASE_URL:-http://127.0.0.1:8080}"

check() {
    local url="$1"
    for _ in $(seq 1 30); do
        if curl -sf "$url" >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    echo "FAIL: $url не ответил за 30 секунд"
    exit 1
}

sleep 3
check "http://127.0.0.1:${DASH_PORT}/healthz"
check "${LLM_URL%/}/health"

echo "Деплой завершён: дашборд и модель живы."