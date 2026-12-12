"""Saved art styles for Maeve's pictures.

A style has a name and a recipe: a precise description of the look (medium, line work, palette, lighting,
rendering) that Maeve writes by looking at example pictures. Saying the style's name with "style" in a picture
request ("Magik in my elegant Ink style") puts the recipe in place of the default "photorealistic photograph".
A style can also have its own small LoRA, trained from its examples (train_lora), which is stacked on top of
Maeve's or the user's character LoRA so faces stay theirs and the look comes from the style.

  custom/styles/<name>.json            name, recipe, examples, and the LoRA file and strength once trained
  data/styles/<name>/train             the captioned training copies of the examples (originals are never changed)
  outputs/style-training/<name>/<run>  training runs
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import base64
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import maeve_config

ROOT = Path(__file__).resolve().parent
STYLES = ROOT / "custom" / "styles"
DATA = ROOT / "data" / "styles"
RUNS = ROOT / "outputs" / "style-training"
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
MAX_EXAMPLES = 60


def slug(name):
    text = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    if not text:
        raise ValueError("Give the style a name with letters or numbers.")
    return text[:40]


def trigger(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())[:24] + "style"


def lora_file(name):
    return f"style-{slug(name)}.safetensors"


def load(name):
    path = STYLES / f"{slug(name)}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def all_styles():
    found = []
    for path in sorted(STYLES.glob("*.json")):
        try:
            found.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return found


def save(style):
    STYLES.mkdir(parents=True, exist_ok=True)
    style["updated"] = datetime.now().isoformat(timespec="seconds")
    (STYLES / f"{slug(style['name'])}.json").write_text(json.dumps(style, indent=2, ensure_ascii=False) + "\n",
                                                         encoding="utf-8")
    return style


_LOOK_WORDS = r"(?:art\s+)?(?:style|look|aesthetic|lora)"
_NO_STYLE = re.compile(r"(?i)\b(no|without (?:a|the|any)) (?:art )?style\b|\b(?:plain|real|normal) photo\b|\bphotorealistic\b")
_REDRAW = re.compile(r"(?i)\b(redo|redraw|restyle|remake|repaint|re-?draw|turn (?:this|it|them) into|make (?:this|it) look)\b")


def _name(name):
    """A pattern for a style name however it's typed: "Harbor Print", "harbor-print", "HarborPrint"."""
    parts = [re.escape(part) for part in str(name).split()]
    return r"[\s_-]*".join(parts) if parts else r"(?!x)x"


def find_in(text):
    """The saved style a picture request asks for ("in my elegant Ink style", "use the Forceball style",
    "Forceball-style", "style: Forceball", "use Forceball"), or None."""
    words = " ".join(str(text or "").lower().split())
    best = None
    for style in all_styles():
        name = _name(style["name"].lower())
        if (re.search(rf"\b{name}(?:'s)?[\s-]+{_LOOK_WORDS}\b", words)
                or re.search(rf"\b(?:style|look|aesthetic|lora)\s*(?::|called|named|of)?\s*(?:the\s+|my\s+|our\s+)?\"?{name}\b", words)
                or re.search(rf"\b(?:use|using|with|in)\s+(?:the\s+|my\s+|our\s+)?{name}\b", words)):
            if best is None or len(style["name"]) > len(best["name"]):
                best = style
    return best


def chosen(name, text=""):
    """The style picked in the window's style menu, unless this message asks for no style."""
    if not name or _NO_STYLE.search(str(text or "")):
        return None
    return load(name)


def wants_redraw(text):
    return bool(_REDRAW.search(str(text or "")))


def is_style_name(name):
    """True when a name is one of the saved styles (so it isn't looked up or drawn as a character)."""
    key = re.sub(r"[^a-z0-9]", "", str(name).lower())
    return bool(key) and any(key in (re.sub(r"[^a-z0-9]", "", s.get("name", "").lower()), s.get("trigger") or "")
                             for s in all_styles())


def strip_mention(text, style):
    """The picture description without any mention of the style's name, so the picture model only gets the style
    through its LoRA and recipe and never draws "Forceball" things into the picture."""
    if not text or not style:
        return text
    original = text
    name = _name(style["name"])
    lead = r"(?:\b(?:use|using|with|in|done in|drawn in|rendered in)\s+)?(?:(?:the|my|our|a|an)\s+)?"
    patterns = (
        rf"{lead}\bstyle\s+of\s+(?:the\s+|my\s+)?\"?{name}\"?(?:'s)?",
        rf"{lead}\"?\b{name}\"?(?:'s)?[\s-]+{_LOOK_WORDS}\b",
        rf"{lead}\b(?:style|look|aesthetic)\s*(?::|called|named)?\s*\"?{name}\b\"?",
        rf"\b{name}[\s-]+(?:inspired|themed|like)\b",
        rf"{lead}\b{name}(?:'s)?\b",
        rf"\b{re.escape(style.get('trigger') or trigger(style['name']))}\b",
    )
    for pattern in patterns:
        text = re.sub(pattern, " ", text, flags=re.I)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"([,;:])(\s*[,;:])+", r"\1", text)
    text = re.sub(r"[,;:]+(\s*[.!?])", r"\1", text)
    text = re.sub(r"\(\s*\)", " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,;:-")
    text = re.sub(r"^\s*(?:to|and|,)\s+", "", text, flags=re.I)
    text = text[:1].upper() + text[1:] if text else text
    return text or original


def pictures_in(paths):
    """Picture files from a folder or a list of files."""
    found = []
    for path in paths:
        path = Path(os.path.expandvars(str(path))).expanduser()
        if path.is_dir():
            found += sorted(p for p in path.iterdir() if p.suffix.lower() in PICTURES)
        elif path.is_file() and path.suffix.lower() in PICTURES:
            found.append(path)
    return found[:MAX_EXAMPLES]


def _encode(path, width=768):
    import maeve_selfdev

    return maeve_selfdev.encode_image(path, width)


# Praise words say nothing about how a picture looks; the model sometimes loops on them ("captivating, mesmerizing...")
_PRAISE = re.compile(r"^(?:captivating|mesmeri[sz]ing|enchanting|fascinating|intriguing|stunning|breathtaking|timeless|"
                     r"masterful|unforgettable|lasting|remarkable|exceptional|superior|outstanding|impressive|iconic|"
                     r"memorable|striking|eye-catching|attention-grabbing|visually appealing|aesthetically pleasing|"
                     r"perfect balance|harmonious|seamless|cohesive|unified|unique style|distinctive look|"
                     r"recognizable|creative vision|artistic (?:expression|flair)|emotional resonance|sensory|"
                     r"visual delight|professional finish|elegant aesthetics|sophisticated rendering)\b", re.I)


def tidy_recipe(recipe, limit=32):
    """Drop repeated phrases and empty praise from a style recipe, keeping the order of the rest."""
    kept, seen = [], set()
    for phrase in (part.strip().rstrip(".") for part in str(recipe).split(",")):
        key = phrase.casefold()
        if phrase and key not in seen and not _PRAISE.match(phrase):
            seen.add(key)
            kept.append(phrase)
    return ", ".join(kept[:limit]) + ("." if kept else "")


def write_recipe(chat, model, examples, notes=""):
    """Look at up to 6 examples and write the style recipe. chat(payload) returns the reply message."""
    picks = examples if len(examples) <= 6 else [examples[round(i * (len(examples) - 1) / 5)] for i in range(6)]
    reply = chat({
        "model": model, "think": False, "stream": False, "keep_alive": maeve_config.keep_alive(),
        "messages": [{"role": "user", "images": [_encode(p) for p in picks], "content": (
            "These pictures share one art style. Write a recipe for that style that an image generator can follow "
            "to draw ANY subject in it. Cover: the medium (e.g. 3D render, oil paint, ink, anime cel shading, "
            "photo), line work, shading and rendering, colour palette, lighting, texture and finish, level of "
            "detail and stylisation, and composition habits. Describe only the style, never the subjects, people, "
            "characters, clothing, poses or text in these pictures. One paragraph of comma-separated phrases, "
            "60 to 100 words, no names." + (f" The user's notes on the style: {notes}" if notes else ""))}],
        "options": {"num_ctx": 16384, "temperature": 0.2, "num_predict": 260},
    })
    recipe = tidy_recipe(" ".join(str((reply.get("message") or reply).get("content", "")).replace("*", "").split()))
    if len(recipe) < 40:
        raise RuntimeError("Couldn't write a recipe from those pictures.")
    return recipe, [str(p) for p in picks]


def create(chat, model, name, paths, notes=""):
    examples = pictures_in(paths)
    if len(examples) < 2:
        raise ValueError("Give at least 2 example pictures (a folder or files) for the style.")
    recipe, looked_at = write_recipe(chat, model, examples, notes)
    old = load(name) or {}
    return save({**old, "name": str(name).strip(), "recipe": recipe, "notes": notes,
                 "examples": [str(p) for p in examples], "looked_at": looked_at})


def summary():
    styles = all_styles()
    if not styles:
        return "No saved styles yet."
    return "\n".join(f"- {s['name']}: {s['recipe'][:160]}…" + (
        f" (has its own LoRA, strength {s.get('lora_strength', 0.8)})" if s.get("lora") else
        " (uses the LoRAs of the user's saved picture preset)" if s.get("preset") else "") for s in styles)


# ----- style LoRA training -----

def caption(chat, model, picture, word):
    """A training caption: the trigger word, then what is in the picture (not its style), so the LoRA learns the
    style as what the trigger word adds."""
    reply = chat({
        "model": model, "think": False, "stream": False, "keep_alive": maeve_config.keep_alive(),
        "messages": [{"role": "user", "images": [_encode(picture, 640)], "content": (
            "Describe what this picture shows in one sentence of at most 30 words: the subject, what they are "
            "doing or wearing, and the setting. Don't describe the art style, medium, colours or lighting.")}],
        "options": {"num_ctx": 8192, "temperature": 0.2, "num_predict": 80},
    })
    text = " ".join(str((reply.get("message") or reply).get("content", "")).split()).strip(" .")
    return f"{word}, {text}" if text else word


def prepare_dataset(chat, model, name, paths, status=None):
    import maeve_pictures

    maeve_pictures._pillow()
    from PIL import Image, ImageOps

    examples = pictures_in(paths)
    if len(examples) < 10:
        raise ValueError(f"A style LoRA needs at least 10 example pictures; found {len(examples)}.")
    train = DATA / slug(name) / "train"
    if train.exists():
        shutil.rmtree(train)
    train.mkdir(parents=True)
    word = trigger(name)
    manifest = []
    for index, source in enumerate(examples):
        if status:
            status(f"Captioning example {index + 1} of {len(examples)}…")
        target = train / f"{index:03d}.jpg"
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            image.save(target, format="JPEG", quality=95, subsampling=0)
        text = caption(chat, model, target, word)
        target.with_suffix(".txt").write_text(text + "\n", encoding="utf-8")
        manifest.append({"source": str(source), "image": target.name, "caption": text})
    (train.parent / "manifest.json").write_text(json.dumps({"style": name, "trigger": word, "examples": manifest},
                                                           indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return train, len(examples)


def train_lora(name, dataset, steps, status=None, cancelled=lambda: False):
    """Train the style LoRA with the local AI Toolkit (same recipe as the character LoRAs) and install it."""
    import sys

    sys.path.insert(0, str(ROOT / "tools"))
    from krea2_benchmark import PORTABLE, read_adapter_step
    from krea2_pilot import RUNTIME, config

    import maeve

    run = RUNS / slug(name) / datetime.now().strftime("%Y%m%d-%H%M%S")
    run.mkdir(parents=True)
    label = "style_" + slug(name).replace("-", "_")
    recipe = config(run, dataset, "convrot8", 0.4, steps, max(steps // 3, 1), name=label)
    recipe["config"]["process"][0]["trigger_word"] = trigger(name)
    job = run / "training.json"
    job.write_text(json.dumps(recipe, indent=2) + "\n", encoding="utf-8")
    cache = RUNTIME / "cache"
    for directory in ("hf", "tmp", "triton", "inductor"):
        (cache / directory).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HF_HOME=str(cache / "hf"), HF_HUB_OFFLINE="1", HF_DATASETS_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", TEMP=str(cache / "tmp"), TMP=str(cache / "tmp"),
               TRITON_CACHE_DIR=str(cache / "triton"), TORCHINDUCTOR_CACHE_DIR=str(cache / "inductor"),
               SEED="42", PYTHONUTF8="1")
    maeve.release_ollama_gpu()
    start = time.monotonic()
    with (run / "training.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([str(RUNTIME / "python/python.exe"), "-u", "-B", "run.py", str(job)],
                                   cwd=RUNTIME / "toolkit", env=env, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            while process.poll() is None:
                if cancelled():
                    process.terminate()
                    process.wait(timeout=30)
                    raise RuntimeError("Training was stopped.")
                if status:
                    status(f"Training the {name} style LoRA ({int(time.monotonic() - start) // 60} min so far)…")
                time.sleep(5)
        finally:
            if process.poll() is None:
                process.terminate()
    checkpoint = run / label / f"{label}.safetensors"
    if process.returncode or not checkpoint.is_file():
        tail = (run / "training.log").read_text(encoding="utf-8", errors="replace")[-1500:]
        raise RuntimeError(f"Training failed (exit {process.returncode}). End of {run / 'training.log'}:\n{tail}")
    with checkpoint.open("rb") as file:
        if read_adapter_step(file) != steps:
            raise RuntimeError(f"Training stopped before step {steps}. See {run / 'training.log'}")
    installed = PORTABLE / "ComfyUI/models/loras" / lora_file(name)
    shutil.copyfile(checkpoint, installed)
    style = load(name) or {"name": name, "recipe": ""}
    style.update(lora=lora_file(name), lora_strength=style.get("lora_strength", 0.8), trigger=trigger(name),
                 trained={"run": str(run), "steps": steps, "minutes": round((time.monotonic() - start) / 60, 1)})
    save(style)
    return installed, round((time.monotonic() - start) / 60, 1)
