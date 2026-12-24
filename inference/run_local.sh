#!/usr/bin/env bash
# Запустить OpenAI-совместимый сервер инференса локально.
# Нужен llama.cpp: brew install llama.cpp (macOS) или сборка из исходников.
set -euo pipefail

MODEL="$(cd "$(dirname "$0")/.." && pwd)/models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
PORT="${PORT:-8080}"

if [ ! -f "$MODEL" ]; then
    echo "Модель не найдена. Сначала: ./inference/setup_local.sh"
    exit 1
fi

if ! command -v llama-server >/dev/null 2>&1; then
    echo "llama-server не найден. macOS: brew install llama.cpp"
    exit 1
fi

echo "Сервер: http://127.0.0.1:${PORT} (Ctrl+C — остановить)"
exec llama-server -m "$MODEL" --host 127.0.0.1 --port "$PORT" -c 8192 --parallel 2