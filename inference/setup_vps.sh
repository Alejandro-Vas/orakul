#!/usr/bin/env bash
# Настройка VPS (Linux, CPU-only): собрать llama.cpp из исходников, проверить модель,
# завести пользователя сервиса. Расчёт на Debian/Ubuntu.
# Запускать из корня проекта или по пути к скрипту.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LLAMA_DIR="$ROOT/.llama.cpp"
MODEL_FILE="orakul-1.5b-q4_k_m.gguf"

echo "== Зависимости =="
sudo apt-get update
sudo apt-get install -y build-essential cmake git curl libcurl4-openssl-dev rsync python3-venv

echo "== Сборка llama.cpp =="
if [ ! -d "$LLAMA_DIR" ]; then
    git clone --depth 1 https://github.com/ggml-org/llama.cpp "$LLAMA_DIR"
fi
cmake -B "$LLAMA_DIR/build" -S "$LLAMA_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$LLAMA_DIR/build" --config Release -j "$(nproc)"

echo "== Модель =="
mkdir -p "$ROOT/models"
if [ ! -f "$ROOT/models/$MODEL_FILE" ]; then
    echo "Файла models/$MODEL_FILE нет — файнтюн-модель не выкладывается на HF."
    echo "Скопируй её с машины разработки:"
    echo "  scp models/$MODEL_FILE <user>@<vps>:/opt/orakul/models/"
    exit 1
fi

echo "== Пользователь сервиса и права =="
if ! id -u orakul >/dev/null 2>&1; then
    sudo useradd --system --no-create-home --shell /usr/sbin/nologin orakul
fi
sudo mkdir -p "$ROOT/data"
sudo chown -R orakul:orakul "$ROOT/data"
if [ -f "$ROOT/.env" ]; then
    sudo chmod 600 "$ROOT/.env"
fi

echo "== Проверка запуска модели =="
BIN="$LLAMA_DIR/build/bin/llama-server"
"$BIN" -m "$ROOT/models/$MODEL_FILE" --host 127.0.0.1 --port 8099 -c 4096 >/dev/null 2>&1 &
SERVER_PID=$!
healthy=false
for _ in $(seq 1 60); do
    if curl -sf http://127.0.0.1:8099/health >/dev/null 2>&1; then
        healthy=true
        break
    fi
    sleep 1
done
kill "$SERVER_PID" 2>/dev/null || true
if [ "$healthy" = true ]; then
    echo "llama-server ответил на /health — сборка и модель рабочие."
else
    echo "ВНИМАНИЕ: llama-server не ответил на /health за 60 с — проверь логи запуска."
fi

echo ""
echo "Готово. Установка systemd-юнитов:"
echo "  sudo cp inference/orakul-*.service /etc/systemd/system/"
echo "  sudo systemctl daemon-reload"
echo "  sudo systemctl enable --now orakul-llm orakul-dashboard orakul-bot"