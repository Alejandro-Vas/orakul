#!/usr/bin/env bash
# Ротация локальных nohup-логов при разрастании (>10 МБ).
# На VPS логи пишет journald — скрипт нужен для машины разработки.
# Запускать по cron: 0 4 * * 0 /путь/до/orakul/inference/rotate_logs.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MAX_BYTES=$((10 * 1024 * 1024))

# Ротируем рантайм-логи в logs/ (бот, дашборд, inference-сервера);
# артефакты файнтюна в logs/training/ не трогаем.
for log in "$ROOT"/logs/*.log; do
    [ -f "$log" ] || continue
    size=$(wc -c < "$log" | tr -d ' ')
    if [ "$size" -gt "$MAX_BYTES" ]; then
        mv "$log" "$log.1"
    fi
done