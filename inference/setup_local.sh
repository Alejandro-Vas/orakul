#!/usr/bin/env bash
# Скачать GGUF-модель для локального тестирования (~1.1 ГБ, один раз).
set -euo pipefail

MODEL_FILE="qwen2.5-1.5b-instruct-q4_k_m.gguf"
URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/${MODEL_FILE}"
DEST_DIR="$(cd "$(dirname "$0")/.." && pwd)/models"

mkdir -p "$DEST_DIR"
echo "Скачиваю ${MODEL_FILE} ..."
curl -L --fail -o "${DEST_DIR}/${MODEL_FILE}.part" "$URL"
mv "${DEST_DIR}/${MODEL_FILE}.part" "${DEST_DIR}/${MODEL_FILE}"
echo "Готово: ${DEST_DIR}/${MODEL_FILE}"