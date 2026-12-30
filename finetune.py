"""LoRA-файнтюн Qwen на датасете data/train.jsonl (локальный запуск, MPS/CPU).

Запуск:
    .venv/bin/python finetune.py                     # 1.5B, 2 эпохи (дефолт)
    .venv/bin/python finetune.py --epochs 3 --lr 1e-4

Адаптеры сохраняются в out_lora/lora_adapters/.
"""
import argparse
import json
import time
from pathlib import Path

import torch
from peft import LoraConfig, TaskType, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainerCallback, TrainingArguments

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out_lora"

MODEL_IDS = {
    "1.5B": "Qwen/Qwen2.5-1.5B-Instruct",
    "4B": "Qwen/Qwen3.5-4B",
}


def build_labels(tokens, prompt_len, pad_id):
    labels = []
    for i, tok in enumerate(tokens):
        is_prompt_token = i < prompt_len
        is_pad_token = tok == pad_id
        should_mask = is_prompt_token or is_pad_token
        labels.append(-100 if should_mask else tok)
    return labels


def build_example(messages, tokenizer, max_len):
    prompt_messages = messages[:-1]
    prompt_text = tokenizer.apply_chat_template(
        prompt_messages, tokenize=False, add_generation_prompt=True
    )
    full_text = tokenizer.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=False
    )

    prompt_len = len(tokenizer(prompt_text)["input_ids"])
    enc = tokenizer(full_text, truncation=True, max_length=max_len, padding="max_length")

    pad_id = tokenizer.pad_token_id
    enc["labels"] = build_labels(enc["input_ids"], prompt_len, pad_id)
    return enc


class ProgressLogger(TrainerCallback):
    """Печатает прогресс обучения с оценкой оставшихся шагов и времени."""

    def on_train_begin(self, args, state, control, **_kwargs):
        self._start = time.time()
        self._start_step = state.global_step

    def on_log(self, args, state, control, logs=None, **_kwargs):
        if not logs or "loss" not in logs:
            return
        steps_done = state.global_step - self._start_step
        remaining = state.max_steps - state.global_step
        line = (
            f"[шаг {state.global_step}/{state.max_steps}] "
            f"loss={float(logs['loss']):.3f} | эпоха {state.epoch:.2f} | "
            f"осталось {remaining} шагов"
        )
        if steps_done > 0:
            speed = (time.time() - self._start) / steps_done
            eta_min = speed * remaining / 60
            line += f" | темп {speed:.0f} с/шаг | ETA {eta_min:.0f} мин"
        print(line, flush=True)

    def on_train_end(self, args, state, control, **_kwargs):
        print("обучение завершено", flush=True)


def load_base_model(model_id):
    model = AutoModelForCausalLM.from_pretrained(model_id)
    return model.to(torch.bfloat16)


def find_latest_checkpoint(output_dir):
    checkpoints = list(Path(output_dir).glob("checkpoint-*"))
    if not checkpoints:
        return None

    def step_of(path):
        return int(path.name.rsplit("-", 1)[-1])

    latest = max(checkpoints, key=step_of)
    return str(latest)


def main() -> None:
    parser = argparse.ArgumentParser(description="LoRA-файнтюн Qwen")
    parser.add_argument("--model-size", choices=sorted(MODEL_IDS), default="1.5B")
    parser.add_argument("--data", default=str(ROOT / "data" / "train.jsonl"))
    parser.add_argument("--epochs", type=float, default=2.0)
    parser.add_argument("--lr", type=float, default=1.5e-4)
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--accum", type=int, default=8)
    parser.add_argument("--max-len", type=int, default=1024)
    args = parser.parse_args()

    rows = [
        json.loads(ln)
        for ln in Path(args.data).read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    print(f"примеров: {len(rows)}", flush=True)

    model_id = MODEL_IDS[args.model_size]
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = load_base_model(model_id)

    lora_config = LoraConfig(
        task_type=TaskType.CAUSAL_LM,
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
    )
    model = get_peft_model(model, lora_config)
    model.print_trainable_parameters()

    examples = [build_example(row["messages"], tokenizer, args.max_len) for row in rows]

    mps_available = torch.backends.mps.is_available()
    device = "mps" if mps_available else "cpu"
    print(f"устройство: {device}", flush=True)

    training_args = TrainingArguments(
        output_dir=str(OUT),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.accum,
        learning_rate=args.lr,
        logging_steps=1,
        save_strategy="steps",
        save_steps=10,
        save_total_limit=3,
        gradient_checkpointing=args.model_size == "1.5B",
        disable_tqdm=True,
    )

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=examples,
        processing_class=tokenizer,
        callbacks=[ProgressLogger()],
    )

    resume_path = find_latest_checkpoint(OUT)
    if resume_path:
        print(f"продолжаем с чекпоинта: {resume_path}", flush=True)
    print("начинаем обучение...", flush=True)
    trainer.train(resume_from_checkpoint=resume_path)

    model.save_pretrained(OUT / "lora_adapters")
    tokenizer.save_pretrained(OUT / "lora_adapters")
    print(f"готово -> {OUT / 'lora_adapters'}", flush=True)


if __name__ == "__main__":
    main()