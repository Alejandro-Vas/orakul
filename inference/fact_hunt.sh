#!/usr/bin/env bash
# Фоновая охота за фактами о юзерах; запускать по cron: 45 3 * * * /opt/orakul/inference/fact_hunt.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$ROOT/logs"
cd "$ROOT"
"$ROOT/.venv/bin/python" -m bot.fact_hunter >> "$ROOT/logs/fact_hunt.log" 2>&1