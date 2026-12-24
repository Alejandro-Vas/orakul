#!/usr/bin/env bash
# Ротация локальных nohup-логов при разрастании (>10 МБ).
# На VPS логи пишет journald — скрипт нужен для машины разработки.
# Запускать по cron: 0 4 * * 0 /путь/до/orakul/inference/rotate_logs.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MAX_BYTES=$((10 * 1024 * 1024))

for log in "$ROOT/bot.log" "$ROOT/dashboard.log" "$ROOT/llama-server.log"; do
    [ -f "$log" ] || continue
    size=$(wc -c < "$log" | tr -d ' ')
    if [ "$size" -gt "$MAX_BYTES" ]; then
        mv "$log" "$log.1"
    fi
done