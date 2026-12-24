#!/usr/bin/env bash
# Настройка VPS (Linux, CPU-only): собрать llama.cpp из исходников и скачать модель.
# Расчёт на Debian/Ubuntu. Запускать из корня проекта или по пути к скрипту.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LLAMA_DIR="$ROOT/.llama.cpp"
MODEL_FILE="qwen2.5-1.5b-instruct-q4_k_m.gguf"
MODEL_URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/${MODEL_FILE}"

echo "== Зависимости =="
sudo apt-get update
sudo apt-get install -y build-essential cmake git curl libcurl4-openssl-dev

echo "== Сборка llama.cpp =="
if [ ! -d "$LLAMA_DIR" ]; then
    git clone --depth 1 https://github.com/ggml-org/llama.cpp "$LLAMA_DIR"
fi
cmake -B "$LLAMA_DIR/build" -S "$LLAMA_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$LLAMA_DIR/build" --config Release -j "$(nproc)"

echo "== Модель =="
mkdir -p "$ROOT/models"
if [ ! -f "$ROOT/models/$MODEL_FILE" ]; then
    curl -L --fail -o "$ROOT/models/$MODEL_FILE.part" "$MODEL_URL"
    mv "$ROOT/models/$MODEL_FILE.part" "$ROOT/models/$MODEL_FILE"
fi

BIN="$LLAMA_DIR/build/bin/llama-server"
echo ""
echo "Готово. Ручной запуск:"
echo "  $BIN -m $ROOT/models/$MODEL_FILE --host 127.0.0.1 --port 8080 -c 8192 --parallel 4"
echo "Или через systemd: см. inference/orakul-llm.service (поправить пути под свой каталог)."