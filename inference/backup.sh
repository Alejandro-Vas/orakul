#!/usr/bin/env bash
# Бэкап базы логов и истории чатов с ротацией (хранится последние 7 копий).
# Запускать по cron: 15 3 * * * /opt/orakul/inference/backup.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKUP_DIR="$ROOT/data/backups"
PYTHON="$ROOT/.venv/bin/python"
STAMP="$(date +%Y%m%d-%H%M%S)"
KEEP=7

mkdir -p "$BACKUP_DIR"
"$PYTHON" - "$ROOT/data/bot.db" "$BACKUP_DIR/bot-$STAMP.db" <<'PYEOF'
import sqlite3
import sys

source, target = sys.argv[1], sys.argv[2]
src = sqlite3.connect(source)
dst = sqlite3.connect(target)
with dst:
    src.backup(dst)
src.close()
dst.close()
PYEOF
if [ -f "$ROOT/data/chat_history.json" ]; then
    cp "$ROOT/data/chat_history.json" "$BACKUP_DIR/chat_history-$STAMP.json"
fi
ls -1t "$BACKUP_DIR"/bot-*.db | tail -n +$((KEEP + 1)) | xargs -r rm --
ls -1t "$BACKUP_DIR"/chat_history-*.json | tail -n +$((KEEP + 1)) | xargs -r rm --
echo "Бэкап готов: $BACKUP_DIR (bot-$STAMP.db)"