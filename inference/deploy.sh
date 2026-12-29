#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

sudo "$ROOT/inference/backup.sh"

CRON_LINE="15 3 * * * $ROOT/inference/backup.sh"
if ! crontab -l 2>/dev/null | grep -Fq "inference/backup.sh"; then
    (crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
    echo "Cron-бэкап установлен: $CRON_LINE"
fi

HUNT_CRON_LINE="0 * * * * $ROOT/inference/fact_hunt.sh"
if ! crontab -l 2>/dev/null | grep -Fxq "$HUNT_CRON_LINE"; then
    (crontab -l 2>/dev/null | grep -Fv "inference/fact_hunt.sh"; echo "$HUNT_CRON_LINE") | crontab -
    echo "Cron-охоты за фактами: $HUNT_CRON_LINE"
fi

if [ ! -x "$ROOT/.venv/bin/python" ]; then
    python3 -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/pip" install -q -r "$ROOT/requirements.txt"

LLM_SERVICE=/etc/systemd/system/orakul-llm.service
if ! cmp -s "$ROOT/inference/orakul-llm.service" "$LLM_SERVICE"; then
    sudo cp "$ROOT/inference/orakul-llm.service" "$LLM_SERVICE"
    sudo systemctl daemon-reload
    sudo systemctl restart orakul-llm
    echo "orakul-llm.service обновлён и перезапущен"
fi

for unit in orakul-bot orakul-dashboard; do
    DEST=/etc/systemd/system/$unit.service
    if ! cmp -s "$ROOT/inference/$unit.service" "$DEST"; then
        sudo cp "$ROOT/inference/$unit.service" "$DEST"
        sudo systemctl daemon-reload
        echo "$unit.service обновлён"
    fi
done

for watchdog_unit in orakul-watchdog.service orakul-watchdog.timer; do
    if ! cmp -s "$ROOT/inference/$watchdog_unit" "/etc/systemd/system/$watchdog_unit"; then
        sudo cp "$ROOT/inference/$watchdog_unit" "/etc/systemd/system/$watchdog_unit"
        sudo systemctl daemon-reload
        echo "$watchdog_unit установлен"
    fi
done
sudo systemctl enable --now orakul-watchdog.timer

sudo systemctl restart orakul-bot orakul-dashboard

set -a
source "$ROOT/.env"
set +a
DASH_PORT="${DASHBOARD_PORT:-8090}"
LLM_URL="${LLM_BASE_URL:-http://127.0.0.1:8080}"

check() {
    local url="$1"
    local tries="${2:-30}"
    for _ in $(seq 1 "$tries"); do
        if curl -sf "$url" >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    echo "FAIL: $url не ответил за $tries секунд"
    exit 1
}

sleep 3
check "http://127.0.0.1:${DASH_PORT}/healthz"
check "${LLM_URL%/}/health" 90

echo "Деплой завершён: дашборд и модель живы."