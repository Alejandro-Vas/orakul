"""Экспорт файнтюна в GGUF для llama-server.

Цепочка: базовая модель + LoRA-адаптеры -> merge -> GGUF (f16) -> квант Q4_K_M.

Запуск:
    .venv/bin/python export_gguf.py                    # 0.5B, дефолтные пути
    .venv/bin/python export_gguf.py --model-size 1.5B

Результат: models/orakul-<size>-q4_k_m.gguf
"""
import argparse
import shutil
import subprocess
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

from finetune import MODEL_IDS

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out_lora"
MODELS = ROOT / "models"
LLAMA_CPP = ROOT / ".llama.cpp"
CONVERTER = LLAMA_CPP / "convert_hf_to_gguf.py"


def merge_lora(model_id, lora_dir):
    base = AutoModelForCausalLM.from_pretrained(model_id)
    base = base.to(torch.float32)
    merged = PeftModel.from_pretrained(base, lora_dir)
    merged = merged.merge_and_unload()
    return merged


def save_merged(merged, tokenizer, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(out_dir, safe_serialization=True)
    tokenizer.save_pretrained(out_dir)


def convert_to_gguf(model_dir, gguf_path):
    MODELS.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(ROOT / ".venv" / "bin" / "python"),
        str(CONVERTER),
        str(model_dir),
        "--outtype", "f16",
        "--outfile", str(gguf_path),
    ]
    subprocess.run(cmd, cwd=LLAMA_CPP, check=True)


def quantize(gguf_path, quant_path):
    quantize_bin = shutil.which("llama-quantize")
    if quantize_bin is None:
        raise SystemExit("llama-quantize не найден в PATH (brew install llama.cpp)")
    cmd = [quantize_bin, str(gguf_path), str(quant_path), "Q4_K_M"]
    subprocess.run(cmd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Экспорт LoRA в GGUF")
    parser.add_argument("--model-size", choices=sorted(MODEL_IDS), default="0.5B")
    parser.add_argument("--lora-dir", default=str(OUT / "lora_adapters"))
    args = parser.parse_args()

    lora_dir = Path(args.lora_dir)
    if not lora_dir.exists():
        raise SystemExit(f"Нет адаптеров: {lora_dir} (сначала запусти finetune.py)")

    model_id = MODEL_IDS[args.model_size]
    size_label = args.model_size.lower()
    merged_dir = OUT / "merged_hf"
    f16_path = MODELS / f"orakul-{size_label}-f16.gguf"
    quant_path = MODELS / f"orakul-{size_label}-q4_k_m.gguf"

    print(f"merge {model_id} + {lora_dir} ...", flush=True)
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    merged = merge_lora(model_id, lora_dir)
    save_merged(merged, tokenizer, merged_dir)
    print(f"merged HF -> {merged_dir}", flush=True)

    print(f"конвертация в GGUF (f16) -> {f16_path}", flush=True)
    convert_to_gguf(merged_dir, f16_path)

    print(f"квантование Q4_K_M -> {quant_path}", flush=True)
    quantize(f16_path, quant_path)

    size_mb = quant_path.stat().st_size / 1024 / 1024
    print(f"готово -> {quant_path} ({size_mb:.0f} МБ)", flush=True)


if __name__ == "__main__":
    main()
