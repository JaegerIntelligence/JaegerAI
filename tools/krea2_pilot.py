"""Prepare a reference dataset and train a Maeve LoRA on Krea 2 RAW."""

import argparse
import csv
from datetime import datetime
from hashlib import file_digest, sha256 as hash_bytes
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from krea2_benchmark import read_adapter_step, sample_memory

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime/krea2-training"
WORK = ROOT / "outputs/krea2-pilot"
NAME = "jaeger_krea2_pilot"
HELD_OUT = {
    "Confident Freckled Portrait by the Window.png",
    "elegant Gamer in Pink Glow.png",
    "elegant Library Portrait by Candlelight.png",
}
ADDITIONAL_CAPTIONS = {
    "elegant Gamer in Pink Glow.png": (
        "jaegerchar, seated three-quarter portrait of an adult woman in a pink-lit gaming room, "
        "head tilted and smiling softly, wearing an off-shoulder a black evening dress, "
        "fishnet stockings and silver jewelry, shelves and a monitor behind her"
    ),
}


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def prepare_dataset(reference_list=None, all_references=False):
    originals = {sha256(p): p for p in sorted((ROOT / "References").glob("*.png"))}
    source = ROOT / "ai-toolkit/datasets/maeve_character_v1"
    training = {sha256(p): p for p in sorted(source.glob("*.png"))}
    if len(originals) != 39 or len(training) != 38 or not training.keys() <= originals.keys():
        raise ValueError("The reference or captioned training set differs from the verified inventory.")
    selected = {original.name for original in originals.values()} - HELD_OUT
    dataset_root = WORK / "dataset"
    if all_references:
        selected = {original.name for original in originals.values()}
        dataset_root = WORK / "dataset-all-39"
    if reference_list is not None:
        selected_names = [line.strip() for line in reference_list.read_text(encoding="utf-8-sig").splitlines()
                          if line.strip()]
        selected = set(selected_names)
        if len(selected) != len(selected_names) or len(selected) != 19:
            raise ValueError("The reference list must contain 19 unique original PNG filenames.")
        unknown = selected - {original.name for original in originals.values()}
        if unknown:
            raise ValueError(f"Unknown reference files: {', '.join(sorted(unknown))}")
        split_id = hash_bytes("\n".join(sorted(selected)).encode()).hexdigest()[:12]
        dataset_root = WORK / f"dataset-{split_id}"
    train_dir = dataset_root / "train"
    train_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for digest, original in originals.items():
        row = {"reference": original.name, "sha256": digest, "split": "held-out"}
        if original.name in selected:
            image = training.get(digest, original)
            caption = image.with_suffix(".txt")
            if digest in training:
                caption_text = caption.read_text(encoding="utf-8-sig")
            else:
                caption_text = ADDITIONAL_CAPTIONS[original.name]
            if not caption_text.startswith("jaegerchar,"):
                raise ValueError(f"Unexpected trigger in {caption.name}")
            shutil.copyfile(image, train_dir / image.name)
            (train_dir / caption.name).write_text(caption_text, encoding="utf-8")
            row.update(split="train", image=image.name, caption=caption.name)
        elif reference_list is not None:
            row["split"] = "outside-selection"
        manifest.append(row)
    expected = {row["image"] for row in manifest if row["split"] == "train"}
    if len(expected) != len(selected) or expected != {p.name for p in train_dir.glob("*.png")}:
        raise ValueError("The training directory does not match the selected references.")
    (dataset_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return train_dir


def config(run, dataset, qtype, offload, steps=80, save_every=40, name=NAME):
    models = RUNTIME / "models"
    return {
        "job": "extension",
        "config": {
            "name": name,
            "process": [{
                "type": "diffusion_trainer",
                "training_folder": str(run),
                "sqlite_db_path": str(run / "training.db"),
                "device": "cuda:0",
                "trigger_word": "jaegerchar",
                "performance_log_every": 10,
                "network": {"type": "lora", "linear": 16, "linear_alpha": 16},
                "save": {
                    "dtype": "bf16", "save_every": save_every,
                    "max_step_saves_to_keep": 2,
                },
                "datasets": [{
                    "folder_path": str(dataset), "caption_ext": "txt", "resolution": [512],
                    "cache_latents_to_disk": True, "caption_dropout_rate": 0.0,
                }],
                "train": {
                    "steps": steps, "batch_size": 1, "dtype": "bf16", "lr": 0.0001,
                    "optimizer": "adamw8bit", "noise_scheduler": "flowmatch",
                    "timestep_type": "linear", "gradient_checkpointing": True,
                    "train_text_encoder": False, "cache_text_embeddings": True,
                    "disable_sampling": True,
                },
                "model": {
                    "arch": "krea2",
                    "name_or_path": str(models / "krea2_raw_bf16.safetensors"),
                    "quantize": True, "qtype": qtype,
                    "quantize_te": True, "qtype_te": "qfloat8",
                    "low_vram": True, "layer_offloading": True,
                    "layer_offloading_transformer_percent": offload,
                    "layer_offloading_text_encoder_percent": 0.0,
                    "model_kwargs": {
                        "text_encoder_path": str(models / "qwen3-vl"),
                        "vae_path": str(models / "qwen-image"),
                    },
                },
                "sample": {"sampler": "flowmatch", "samples": []},
            }],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-only", action="store_true")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--reference-list", type=Path, help="UTF-8 file with the exact 19 original filenames.")
    selection.add_argument("--all-references", action="store_true", help="Train on all 39 approved originals.")
    parser.add_argument("--steps", type=int, default=80)
    parser.add_argument("--save-every", type=int, default=40)
    parser.add_argument("--resume-from", type=Path, help="Continue a completed run in a fresh output folder.")
    parser.add_argument("--qtype", choices=("convrot8", "qfloat8"), default="convrot8")
    parser.add_argument("--offload", type=float, default=0.4)
    args = parser.parse_args()
    if not 0.0 <= args.offload <= 1.0:
        parser.error("--offload must be between 0 and 1")
    if args.steps < 1 or not 1 <= args.save_every <= args.steps:
        parser.error("--save-every and --steps must be positive, with --save-every no greater than --steps")
    if args.resume_from and args.prepare_only:
        parser.error("--resume-from requires training")
    dataset = prepare_dataset(args.reference_list, args.all_references)
    print(f"Prepared {len(list(dataset.glob('*.png')))} captioned images in {dataset}", flush=True)
    if args.prepare_only:
        return

    models = RUNTIME / "models"
    weights = models / "krea2_raw_bf16.safetensors"
    if not weights.is_file() or weights.stat().st_size != 26_283_332_608:
        raise SystemExit("The complete Krea 2 RAW transformer must be present before training.")
    for relative in (
        "qwen3-vl/model.safetensors.index.json",
        "qwen3-vl/model-00001-of-00002.safetensors",
        "qwen3-vl/model-00002-of-00002.safetensors",
        "qwen-image/vae/diffusion_pytorch_model.safetensors",
    ):
        if not (models / relative).is_file():
            raise SystemExit(f"Missing training dependency: {models / relative}")

    run = WORK / datetime.now().strftime("%Y%m%d-%H%M%S")
    run.mkdir(parents=True)
    job = run / "pilot.json"
    name = "jaeger_krea2_v1" if args.all_references else NAME
    settings = config(run, dataset, args.qtype, args.offload, args.steps, args.save_every, name=name)
    if args.resume_from:
        prior = json.loads((args.resume_from / "pilot.json").read_text(encoding="utf-8"))["config"]
        current_process = settings["config"]["process"][0]
        prior_process = prior["process"][0]
        prior_steps = prior_process["train"]["steps"]
        if prior["name"] != name or args.steps <= prior_steps:
            raise SystemExit("Resume requires the same job name and a higher target step.")
        stable_keys = ("datasets", "network", "model", "trigger_word", "device")
        if any(prior_process[key] != current_process[key] for key in stable_keys):
            raise SystemExit("Resume requires the same dataset, network, model, trigger, and device.")
        previous_dir = args.resume_from / name
        checkpoint = previous_dir / f"{name}.safetensors"
        optimizer = previous_dir / "optimizer.pt"
        if not checkpoint.is_file() or not optimizer.is_file():
            raise SystemExit("Resume requires the completed adapter and optimizer state.")
        with checkpoint.open("rb") as file:
            if read_adapter_step(file) != prior_steps:
                raise SystemExit("The resume checkpoint is from an incomplete run.")
        state_dir = run / name
        state_dir.mkdir()
        for source in (checkpoint, optimizer):
            shutil.copyfile(source, state_dir / source.name)
        print(f"Copied the completed step-{prior_steps} adapter and optimizer into the new run.", flush=True)
    job.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    cache = RUNTIME / "cache"
    for directory in ("hf", "tmp", "triton", "inductor"):
        (cache / directory).mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ, HF_HOME=str(cache / "hf"), HF_HUB_OFFLINE="1",
        HF_DATASETS_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
        TEMP=str(cache / "tmp"), TMP=str(cache / "tmp"),
        TRITON_CACHE_DIR=str(cache / "triton"), TORCHINDUCTOR_CACHE_DIR=str(cache / "inductor"),
        SEED="42", PYTHONUTF8="1",
    )
    print(f"Training run: {run}", flush=True)
    command = [str(RUNTIME / "python/python.exe"), "-u", "-B", "run.py", str(job)]
    with (run / "training.log").open("w", encoding="utf-8") as log, (
        run / "memory.csv"
    ).open("w", newline="", encoding="utf-8") as samples:
        writer = csv.DictWriter(samples, fieldnames=("seconds", "gpu_used_mib", "system_ram_used_mib"))
        writer.writeheader()
        start = time.monotonic()
        process = subprocess.Popen(command, cwd=RUNTIME / "toolkit", env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                writer.writerow({"seconds": round(time.monotonic() - start, 2), **sample_memory()})
                samples.flush()
                time.sleep(1)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
    if process.returncode:
        raise SystemExit(f"AI Toolkit exited with code {process.returncode}. See {run / 'training.log'}")
    checkpoint = run / name / f"{name}.safetensors"
    if not checkpoint.is_file():
        raise SystemExit(f"Training exited without the expected adapter at {checkpoint}")
    with checkpoint.open("rb") as file:
        if read_adapter_step(file) != args.steps:
            raise SystemExit(f"Training ended before the requested step {args.steps}. See {run / 'training.log'}")
    print(f"Trained adapter: {checkpoint}", flush=True)


if __name__ == "__main__":
    main()
