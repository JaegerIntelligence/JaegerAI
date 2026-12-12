"""Maeve's LoRA trainer (Dec 11, the user): drop in pictures, name it, and Maeve trains a Krea 2 LoRA offline.

Studio's Train tab (and chat: "/train Lyra from C:\\pics\\lyra", "train a lora of Lyra from my Lyra folder") makes a
"training" job in outputs/lora-training/<job>. The job runs in the Studio queue like any other:

  1. Captions. JoyCaption Pre-Alpha (runtime/models/joycaption-pre-alpha, Dec 12: The user picked it after a
     side-by-side test) writes a detailed caption of every picture, then Maeve's own chat model trims each one, text
     only, into the training caption after the trigger word. A character's captions leave out who it is (face, hair,
     body) so the trigger word learns that; a style's captions leave out the look (medium, colours, lighting) so the
     trigger learns that. Artist names and signatures are always taken out. Without JoyCaption (or if it fails on
     a picture), Maeve looks at the picture herself and writes one sentence, as before.
  2. Training. The local AI Toolkit (runtime/krea2-training, its own Python, offline) trains a rank 16 LoRA on the
     Krea 2 RAW model with the same recipe as Maeve's own identity LoRA (512 px, ConvRot INT8, adamw8bit, 1e-4).
     "pc" keeps 60% of the model on the GPU (16 GB cards); "low" offloads all of it to RAM (8 GB laptop GPUs).
  3. Install. The LoRA is copied into ComfyUI's loras folder and shows up at once: a character in Studio Pictures'
     Character picker (custom/characters/<id>.json), a style in every style picker (custom/styles), or an add-on
     switch (custom/addons, through maeve_lora_install). Checkpoints from part-way through stay in the job folder.
  4. Test pictures. Two pictures with the new LoRA are queued in Studio Pictures right after.

Nothing here needs the internet; only free, local tools are used.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parent
HOME = ROOT / "outputs" / "lora-training"          # Studio job folders (kind "training")
CHARACTERS = ROOT / "custom" / "characters"        # trained characters for the Character picker
RUNTIME = ROOT / "runtime" / "krea2-training"
KINDS = ("character", "style", "addon")
KIND_WORDS = {"character": "character", "style": "style", "addon": "add-on"}
LEVELS = {"quick": 500, "normal": 1000, "strong": 1800}   # steps; Maeve's own identity LoRA is a 1000-step run
PRESETS = {  # how much of the 26 GB model stays on the GPU while it trains
    "pc": {"label": "This PC (16 GB GPU)", "offload": 0.4, "te_offload": 0.0, "seconds_per_step": 1.6},
    "low": {"label": "Low VRAM (8 GB laptop GPU)", "offload": 1.0, "te_offload": 1.0, "seconds_per_step": 5.0},
}
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
MIN_PICTURES, MAX_PICTURES = 5, 80
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PROGRESS = re.compile(r"(\d+)/(\d+) \[([\d:]+)<([\d:?]+)")


class TrainError(ValueError):
    pass


# ----- small helpers -----

def slug(name):
    text = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:40]
    if not text:
        raise TrainError("Give it a name with letters or numbers.")
    return text


def default_trigger(name, kind):
    """A rare word the LoRA learns: 'Lyra Moon' -> lyramoonchar / lyramoonstyle / lyramoonlora."""
    base = re.sub(r"[^a-z0-9]", "", str(name).lower())[:20] or "my"
    return base + {"character": "char", "style": "style", "addon": "lora"}[kind]


def gpu_memory_gb():
    try:
        done = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        return round(int(done.stdout.split()[0]) / 1024, 1)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def auto_preset():
    gb = gpu_memory_gb()
    return "pc" if gb and gb >= 14 else "low"


def ready():
    models = RUNTIME / "models"
    return ((RUNTIME / "python/python.exe").is_file() and (RUNTIME / "toolkit/run.py").is_file()
            and (models / "krea2_raw_bf16.safetensors").is_file() and (models / "qwen3-vl").is_dir()
            and (models / "qwen-image").is_dir())


def options():
    """What the Train tab offers."""
    return {"ready": ready(), "kinds": [{"id": k, "label": KIND_WORDS[k].capitalize()} for k in KINDS],
            "levels": [{"id": k, "steps": v} for k, v in LEVELS.items()],
            "presets": [{"id": k, "label": v["label"], "seconds_per_step": v["seconds_per_step"]}
                        for k, v in PRESETS.items()],
            "auto": auto_preset(), "gpu_gb": gpu_memory_gb(), "min": MIN_PICTURES, "max": MAX_PICTURES}


def estimate_minutes(steps, preset):
    return round(steps * PRESETS[preset]["seconds_per_step"] / 60 + 6)   # + loading, captions and caching


def _pillow():
    import maeve_pictures

    maeve_pictures._pillow()
    from PIL import Image, ImageOps

    return Image, ImageOps


def _save_picture(raw, target, longest=1600):
    """Any picture (bytes or a path) -> an upright RGB JPEG no bigger than longest px."""
    Image, ImageOps = _pillow()
    try:
        with Image.open(io.BytesIO(raw) if isinstance(raw, (bytes, bytearray)) else raw) as original:
            image = ImageOps.exif_transpose(original).convert("RGB")
    except (OSError, ValueError) as error:
        raise TrainError("One of the pictures couldn't be read. Use PNG, JPG or WEBP.") from error
    if min(image.size) < 256:
        raise TrainError("One of the pictures is smaller than 256 px; use bigger ones.")
    image.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    image.save(target, format="JPEG", quality=95, subsampling=0)
    return image


def _preview(image, target, size=192):
    Image, ImageOps = _pillow()
    ImageOps.fit(image, (size, size), Image.Resampling.LANCZOS).save(target, format="PNG")


def pictures_in(paths):
    found = []
    for path in paths:
        path = Path(os.path.expandvars(str(path).strip().strip('"'))).expanduser()
        if path.is_dir():
            found += sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in PICTURES)
        elif path.is_file() and path.suffix.lower() in PICTURES:
            found.append(path)
    return found


# ----- making a job -----

def new_job(*, name, kind="character", pictures=(), level="normal", preset="auto", trigger="", notes="",
            strength=None):
    """A Studio training job. pictures: picture bytes or file paths (at least MIN_PICTURES)."""
    import maeve_studio3d as studio

    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise TrainError("Give the LoRA a name (the character's name, or the style's).")
    slug(name)
    if kind not in KINDS:
        raise TrainError("Pick Character, Style or Add-on.")
    if level not in LEVELS:
        raise TrainError("Pick Quick, Normal or Strong.")
    preset = auto_preset() if preset in (None, "", "auto") else preset
    if preset not in PRESETS:
        raise TrainError("Pick This PC or Low VRAM.")
    pictures = list(pictures or ())
    if len(pictures) < MIN_PICTURES:
        raise TrainError(f"Give at least {MIN_PICTURES} pictures (15 to 30 is best); got {len(pictures)}.")
    if len(pictures) > MAX_PICTURES:
        raise TrainError(f"Use at most {MAX_PICTURES} pictures; got {len(pictures)}.")
    trigger = re.sub(r"[^\w -]", "", str(trigger or "")).strip()[:40] or default_trigger(name, kind)
    if strength in (None, ""):
        strength = 1.0 if kind == "character" else 0.8
    strength = round(min(2.0, max(0.1, float(strength))), 2)
    steps = LEVELS[level]
    folder = studio._new_folder("training", f"{name} LoRA")
    try:
        dataset = folder / "dataset"
        dataset.mkdir()
        for index, raw in enumerate(pictures):
            image = _save_picture(raw, dataset / f"{index:03d}.jpg")
            _preview(image, folder / f"pic-{index:03d}.png")
            if index == 0:
                _preview(image, folder / "thumb.png", 384)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    job = studio._start(folder, "training", f"{name} LoRA", name=name, train_kind=kind, level=level, steps=steps,
                        preset=preset, trigger=trigger, notes=str(notes or "").strip()[:400], strength=strength,
                        count=len(pictures), estimate=estimate_minutes(steps, preset),
                        prompt=f"{KIND_WORDS[kind]} {name} {trigger}")
    job.save(tags=["training", KIND_WORDS[kind], name.lower(), trigger.lower()])
    return job


def again(job):
    """Train the same pictures once more (as a new job)."""
    d = job.data
    pictures = sorted((job.folder / "dataset").glob("*.jpg"))
    return new_job(name=d["name"], kind=d["train_kind"], pictures=pictures, level=d["level"], preset=d["preset"],
                   trigger=d["trigger"], notes=d.get("notes", ""), strength=d.get("strength"))


# ----- 1. captions -----

CAPTION_ASK = {
    "character": ("Describe this picture in one sentence of at most 35 words for an image generator: what the "
                  "person or character is wearing, their pose and expression, the framing (close-up, half body, "
                  "full body) and the setting. Do NOT describe who they are: no name, face, hair, eye colour, skin, "
                  "body shape or age."),
    "style": ("Describe what this picture shows in one sentence of at most 30 words: the subject, what they are doing "
              "or wearing, and the setting. Don't describe the art style, medium, colours or lighting."),
    "addon": ("Describe this picture in one sentence of at most 35 words for an image generator: the subject, pose, "
              "clothing, framing and setting."),
}


def caption(chat, model, picture, kind, trigger, notes=""):
    import maeve_config
    import maeve_selfdev

    ask = CAPTION_ASK[kind] + (f" The user's notes about these pictures: {notes}" if notes else "")
    reply = chat({
        "model": model, "think": False, "stream": False, "keep_alive": maeve_config.keep_alive(),
        "messages": [{"role": "user", "images": [maeve_selfdev.encode_image(picture, 640)], "content": ask}],
        "options": {"num_ctx": 8192, "temperature": 0.2, "num_predict": 90},
    })
    text = " ".join(str((reply.get("message") or reply).get("content", "")).replace("*", "").split()).strip(" .\"")
    return f"{trigger}, {text}" if text else trigger


# JoyCaption writes the detailed caption; Maeve's chat model then trims it (text only) for the kind of LoRA.
JOYCAPTION = ROOT / "runtime" / "models" / "joycaption-pre-alpha"
JOYCAPTION_SCRIPT = ROOT / "tools" / "joycaption.py"
TRIM_LEAVE_OUT = {
    "character": ("who the person is. Call them only \"a woman\", \"a man\" or \"a person\": no name, species or race "
                  "(no elf, demon, anime girl). Say nothing about their face, eyes or eye colour (glowing eyes too), "
                  "hair, skin colour, ears, body type, height, or breast, chest or hip size. Keep their pose, "
                  "expression, clothing, jewellery, what they are doing, everything around them, and the art style "
                  "and lighting"),
    "style": ("the look of the picture: art style, medium (painting, photo, render), brushwork, colours, colour "
              "grading, lighting and mood words. Keep who and what is in it, the pose, the action, the clothing and "
              "the setting"),
    "addon": "nothing about the content; keep it all",
}
TRIM_ASK = ("Here is a detailed caption of a training picture:\n\n{text}\n\nRewrite it as one training caption for "
            "an image generator, at most {words} words, in plain direct phrases (no \"this image shows\"). Leave out completely, "
            "even in passing: {leave_out}. Always leave out artist names, signatures, watermarks and website names. Keep explicit "
            "content as plainly worded as the original. Do not add anything that is not in the caption.{notes} "
            "Reply with only the caption.")
TRIM_WORDS = 80


def joycaption_ready():
    return (RUNTIME / "python/python.exe").is_file() and JOYCAPTION_SCRIPT.is_file() and (
        (JOYCAPTION / "space/wpkklhc6/image_adapter.pt").is_file() and (JOYCAPTION / "siglip/config.json").is_file()
        and (JOYCAPTION / "llama31-8b/config.json").is_file())


def joycaption_all(job, pictures, update, cancelled):
    """{picture name: JoyCaption caption} from one run of tools/joycaption.py (loads the models once)."""
    work = job.folder / "joycaption"
    work.mkdir(exist_ok=True)
    (work / "pictures.json").write_text(json.dumps([str(p) for p in pictures]), encoding="utf-8")
    out = work / "captions.json"
    out.unlink(missing_ok=True)
    log = (work / "log.txt").open("w", encoding="utf-8")
    process = subprocess.Popen([str(RUNTIME / "python/python.exe"), "-I", str(JOYCAPTION_SCRIPT),
                                str(work / "pictures.json"), str(out)], stdout=subprocess.PIPE, stderr=log,
                               text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    try:
        update(stage="JoyCaption is loading", progress=3)
        for line in process.stdout:
            if cancelled():
                raise RuntimeError("Stopped.")
            found = re.match(r"caption (\d+)/(\d+)", line)
            if found:
                done, total = int(found.group(1)), int(found.group(2))
                update(stage=f"JoyCaption: picture {done} of {total}", progress=3 + int(6 * done / max(total, 1)))
        process.wait()
    finally:
        if process.poll() is None:
            process.kill()
        log.close()
    try:
        found = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {Path(path).name: text for path, text in found.items() if str(text).strip()}


# Dec 12 test on six of the user's pictures: JoyCaption left out the sex act in 3 of 6 (a partner or penis at the
# edge of the frame), so Maeve also looks at each picture and answers a few short questions (asked one at a time,
# like Generate prompt's questions, which her model answers far better than one long description).
CHECK_QUESTIONS = (   # pose and camera questions were tried too and added more mistakes than they fixed
    ("people", "How many people or characters are in this picture, counting anyone only partly in the frame (just a "
               "hand, arm, leg or penis at the edge)? Answer with the number, then say what part of each is "
               "visible.", None),
    ("act", "Is a sexual act happening? If yes, name only the act in a few plain words (vaginal sex, anal sex, "
            "oral sex, cum on the face, titfuck, handjob, groping, fingering, masturbation and so on). If not, say "
            "no.", None),
)


def check_facts(chat, model, picture):
    """{key: answer} from Maeve looking at the picture herself; empty if her model can't answer."""
    import maeve_prompt_writer as writer

    try:
        encoded = writer.encode_view(picture)
    except Exception:  # noqa: BLE001  (an unreadable picture just gets no checked facts)
        return {}
    facts = {}
    for key, question, choices in CHECK_QUESTIONS:
        try:
            reply = json.loads(chat(writer.question_payload(model, encoded, question, choices))["message"]["content"])
        except Exception:  # noqa: BLE001  (a missing fact just isn't passed on)
            continue
        answer = " - ".join(str(reply.get(k, "")).strip() for k in ("answer", "detail") if reply.get(k))
        if answer:
            facts[key] = answer
    return facts


def trim(chat, model, text, kind, trigger, notes="", facts=None):
    """Maeve's chat model turns a JoyCaption caption into this LoRA's caption (text only, no picture)."""
    import maeve_config

    if facts:
        text += ("\n\nChecked separately by looking at the picture: add a partner or sex act named here that the caption "
                 "missed, in a few words, but keep the caption's own pose and who is where, invent nothing about how they "
                 "touch, and don't write a head count or \"no sex act\": "
                 + "; ".join(f"{key}: {value}" for key, value in facts.items()))
    ask = TRIM_ASK.format(text=text, words=TRIM_WORDS, leave_out=TRIM_LEAVE_OUT[kind],
                          notes=f" The user's notes about these pictures: {notes}" if notes else "")
    reply = chat({
        "model": model, "think": False, "stream": False, "keep_alive": maeve_config.keep_alive(),
        "messages": [{"role": "user", "content": ask}],
        "options": {"num_ctx": 4096, "temperature": 0.2, "num_predict": 200},
    })
    out = " ".join(str((reply.get("message") or reply).get("content", "")).replace("*", "").split()).strip(" .\"")
    if not out:
        raise ValueError("empty trim")
    return f"{trigger}, {out}"


def write_captions(job, update, cancelled):
    import maeve

    pictures = sorted((job.folder / "dataset").glob("*.jpg"))
    d = job.data
    detailed = {}
    if joycaption_ready():
        maeve.release_ollama_gpu()   # JoyCaption needs about 10 GB of VRAM
        try:
            detailed = joycaption_all(job, pictures, update, cancelled)
        except RuntimeError:
            raise
        except Exception as error:  # noqa: BLE001  (Maeve's own captions are the fallback)
            job.save(joycaption_error=str(error)[:200])
    captions, sources, all_facts = [], [], {}
    with maeve.local_ollama():
        chat = lambda payload: maeve.request("/api/chat", payload, timeout=300)
        for index, picture in enumerate(pictures):
            if cancelled():
                raise RuntimeError("Stopped.")
            update(stage=f"Writing caption {index + 1} of {len(pictures)}",
                   progress=9 + int(3 * index / max(len(pictures), 1)))
            text, source = None, "trigger"
            if picture.name in detailed:
                try:
                    facts = check_facts(chat, maeve.MODEL, picture)
                    text, source = trim(chat, maeve.MODEL, detailed[picture.name], d["train_kind"], d["trigger"],
                                        d.get("notes", ""), facts), "joycaption"
                    all_facts[picture.name] = facts
                except Exception:  # noqa: BLE001  (falls back to Maeve looking at the picture herself)
                    text = None
            if text is None:
                try:
                    text, source = caption(chat, maeve.MODEL, picture, d["train_kind"], d["trigger"],
                                           d.get("notes", "")), "maeve"
                except Exception:  # noqa: BLE001  (one bad caption must not stop the training; the trigger works)
                    text = d["trigger"]
            picture.with_suffix(".txt").write_text(text + "\n", encoding="utf-8")
            captions.append(text)
            sources.append(source)
    maeve.release_ollama_gpu()
    job.save(captions=captions, caption_sources=sources, caption_facts=all_facts)
    return captions


# ----- 2. training -----

def config(job, run):
    """The AI Toolkit job, built on tools/krea2_pilot.config (the recipe of Maeve's own identity LoRA)."""
    import sys

    if str(ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(ROOT / "tools"))  # krea2_pilot imports krea2_benchmark by its bare name
    from krea2_pilot import config as base_config

    d = job.data
    preset = PRESETS[d["preset"]]
    steps = int(d["steps"])
    label = "maeve_trained_" + slug(d["name"]).replace("-", "_")
    recipe = base_config(run, job.folder / "dataset", "convrot8", preset["offload"], steps, max(steps // 4, 1),
                         name=label)
    process = recipe["config"]["process"][0]
    process["trigger_word"] = d["trigger"]
    process["save"]["max_step_saves_to_keep"] = 4  # the quarter-way checkpoints stay for comparing
    process["model"]["layer_offloading_text_encoder_percent"] = preset["te_offload"]
    return recipe, label


def _clock(text):
    seconds = 0
    for part in str(text).split(":"):
        if not part.isdigit():
            return None
        seconds = seconds * 60 + int(part)
    return seconds


def read_progress(log):
    """(step, total, seconds left or None) from the end of AI Toolkit's log, or None before training starts."""
    try:
        with open(log, "rb") as file:
            file.seek(0, 2)
            file.seek(max(0, file.tell() - 6000))
            tail = file.read().decode("utf-8", "replace")
    except OSError:
        return None
    found = PROGRESS.findall(tail.replace("\r", "\n"))
    if not found:
        return None
    step, total, _, left = found[-1]
    return int(step), int(total), _clock(left)


def train(job, update, cancelled):
    import maeve
    from tools.krea2_benchmark import read_adapter_step

    run = job.folder / "run"
    if run.exists():
        shutil.rmtree(run)
    run.mkdir()
    recipe, label = config(job, run)
    (run / "training.json").write_text(json.dumps(recipe, indent=2) + "\n", encoding="utf-8")
    cache = RUNTIME / "cache"
    for directory in ("hf", "tmp", "triton", "inductor"):
        (cache / directory).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HF_HOME=str(cache / "hf"), HF_HUB_OFFLINE="1", HF_DATASETS_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1", TEMP=str(cache / "tmp"), TMP=str(cache / "tmp"),
               TRITON_CACHE_DIR=str(cache / "triton"), TORCHINDUCTOR_CACHE_DIR=str(cache / "inductor"),
               SEED="42", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env.pop("PYTHONPATH", None)
    maeve.release_ollama_gpu()
    steps = int(job.data["steps"])
    log_path = run / "training.log"
    update(stage="Loading the picture model for training (a few minutes)", progress=13)
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([str(RUNTIME / "python/python.exe"), "-u", "-B", "run.py", str(run / "training.json")],
                                   cwd=RUNTIME / "toolkit", env=env, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=NO_WINDOW)
        try:
            last = None
            while process.poll() is None:
                if cancelled():
                    process.terminate()
                    try:
                        process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    raise RuntimeError("Stopped.")
                seen = read_progress(log_path)
                if seen and seen != last and seen[1] == steps:   # skip the caching bars (12/12, 36/36...)
                    last = seen
                    step, total, left = seen
                    eta = f", about {max(1, round(left / 60))} min left" if left else ""
                    update(stage=f"Training step {step} of {total}{eta}", progress=15 + int(78 * step / max(total, 1)),
                           step=step)
                time.sleep(4)
        finally:
            if process.poll() is None:
                process.kill()
    final = run / label / f"{label}.safetensors"
    if process.returncode or not final.is_file():
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
        hint = (" It ran out of graphics memory: try the Low VRAM setting." if "out of memory" in tail.lower() else "")
        raise RuntimeError(f"Training stopped (exit {process.returncode}).{hint} End of run/training.log:\n{tail}")
    with final.open("rb") as file:
        if read_adapter_step(file) != steps:
            raise RuntimeError(f"Training stopped before step {steps}. See run/training.log in the job folder.")
    checkpoints = sorted(p.name for p in (run / label).glob(f"{label}_*.safetensors"))
    return final, round((time.monotonic() - started) / 60, 1), checkpoints


# ----- 3. install -----

def _loras_dir():
    from tools import krea2_benchmark as krea

    return krea.PORTABLE / "ComfyUI/models/loras"


def custom_characters():
    found = []
    for path in sorted(CHARACTERS.glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if item.get("id") and item.get("file") and item.get("name"):
            found.append(item)
    return found


def _free_file(stem):
    folder = _loras_dir()
    name, number = f"{stem}.safetensors", 2
    while (folder / name).exists():
        name, number = f"{stem}_v{number}.safetensors", number + 1
    return name


def install(job, final):
    """Copy the LoRA in and list it where it belongs. Returns (file, where, picture settings for a test)."""
    import maeve_lora_install as lora

    d = job.data
    kind, name, trigger, strength = d["train_kind"], d["name"], d["trigger"], float(d["strength"])
    file = _free_file(f"{slug(name).replace('-', '_')}_krea2_trained")
    target = _loras_dir() / file
    shutil.copyfile(final, target)
    if lora.sha256(target) != lora.sha256(final):
        target.unlink(missing_ok=True)
        raise RuntimeError("The copied LoRA doesn't match the trained one; nothing was installed.")
    trained = {"job": job.id, "steps": d["steps"], "pictures": d["count"], "preset": d["preset"],
               "when": datetime.now().isoformat(timespec="seconds")}
    if kind == "character":
        import maeve_picture_studio as pictures

        builtin = {key for key, *_ in pictures.CHARACTERS}
        item_id = slug(name)
        if item_id in builtin:
            item_id = f"{item_id}-trained"
        CHARACTERS.mkdir(parents=True, exist_ok=True)
        old = CHARACTERS / f"{item_id}.json"
        if old.is_file():  # a retrain replaces the picker entry; the old LoRA file stays in the loras folder
            backup = ROOT / "backups" / "replaced-characters"
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(old, backup / f"{item_id}-{datetime.now():%Y%m%d-%H%M%S}.json")
        old.write_text(json.dumps({"id": item_id, "name": name, "file": file, "trigger": trigger, "strength": strength,
                                   "trained": trained}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return file, "a character in Studio Pictures' Character picker", {
            "character": item_id, "character_strength": strength}
    if kind == "style":
        import maeve_styles

        style = maeve_styles.load(name) or {"name": name, "examples": [], "recipe": ""}
        if not style.get("recipe"):
            style["recipe"] = d.get("notes") or ""
        style.update(lora=file, lora_strength=strength, trigger=trigger, trained=trained)
        maeve_styles.save(style)
        return file, "a style in every style picker (chat, Recreate, Studio, phone)", {"style": style["name"]}
    item = lora.install(target, mode="slider", name=name, strength=strength, trigger=trigger, online=False)
    return file, "an add-on switch with a strength slider in Studio Pictures", {
        "addons": {item["id"]: {"on": True, "strength": strength}}}


TEST_PROMPTS = {
    "character": ("a candid portrait photo, soft window light, looking at the camera",
                  "a full body photo standing on a city street at dusk"),
    "style": ("a lighthouse on a rocky cliff at sunset", "a woman reading a book in a cosy cafe"),
    "addon": ("a portrait photo, soft window light", "a full body photo in a park"),
}


def queue_tests(job, settings):
    """Two test pictures with the new LoRA, queued in Studio Pictures (same seed for both)."""
    import maeve_picture_studio as pictures
    import maeve_studio3d as studio

    made = []
    for index, prompt in enumerate(TEST_PROMPTS[job.data["train_kind"]]):
        test = pictures.new_job(mode="text", prompt=prompt, name=f"{job.data['name']} test {index + 1}",
                                settings={**settings, "width": 896, "height": 1152, "seed": 424242})
        studio.SERVICE.submit(test)
        made.append(test.id)
    return made


# ----- the whole job -----

def make(job, update, cancelled):
    """Run by the Studio worker (maeve_studio3d.run_job), with the GPU slot held."""
    if not ready():
        raise RuntimeError("The Krea 2 trainer isn't installed (runtime/krea2-training).")
    write_captions(job, update, cancelled)
    final, minutes, checkpoints = train(job, update, cancelled)
    update(stage="Installing the LoRA", progress=95)
    file, where, settings = install(job, final)
    tests = []
    try:
        tests = queue_tests(job, settings)
    except Exception as error:  # noqa: BLE001  (the LoRA is installed either way)
        job.save(test_error=str(error)[:200])
    return {"lora_file": file, "installed_as": where, "minutes": minutes, "checkpoints": checkpoints,
            "tests": tests, "message": f"Installed {file} as {where}. Trigger word: {job.data['trigger']}."}


# ----- chat -----

_ASK = re.compile(r"(?i)^(?:(?:hey|hi|ok|okay|maeve)[,!]?\s+)*(?:(?:can|could|would|will) you\s+|please\s+)*"
                  r"(?:train\b.*\blora\b|(?:make|teach)\s+(?:me\s+)?(?:a|an|new|my)?\s*(?:new\s+)?(?:character\s+|style\s+)?"
                  r"lora\s+(?:of|for|on|called|named|from)\b)|^/train\b")


def parse_request(text):
    """'/train Lyra from C:\\pics\\lyra as character strong' / 'train a lora of Lyra from my lyra folder' -> dict."""
    line = " ".join(str(text).split())
    if not _ASK.search(line):
        return None
    if re.fullmatch(r"(?i)/train(?:ing)?\s*(?:list|status)?", line):
        return {"list": True}
    match = re.search(r"(?i)\bfrom\s+(?:the\s+|my\s+)?(\"[^\"]+\"|[A-Za-z]:\\[^,;]+?|\S.*?)"
                      r"(?=\s+(?:as|quick|normal|strong|trigger|on|with|low|strength|called|named)\b|[,;]|$)", line)
    source = match.group(1).strip().strip('"') if match else ""
    kind = "style" if re.search(r"(?i)\bstyle\b", line) else "addon" if re.search(r"(?i)\badd-?on\b|\bconcept\b", line) \
        else "character"
    level = next((w for w in LEVELS if re.search(rf"(?i)\b{w}\b", line)), "normal")
    preset = "low" if re.search(r"(?i)\blow[- ]?vram\b|\blaptop\b", line) else "auto"
    trigger = ""
    found = re.search(r"(?i)\btrigger(?: word)?\s*(?:is|=|:)?\s*\"?([\w-]+)", line)
    if found:
        trigger = found.group(1)
    name = ""
    found = re.search(r"(?i)^/train\s+(.+?)(?=\s+from\b|$)", line) or \
        re.search(r"(?i)\b(?:called|named)\s+\"?(.+?)\"?(?=\s+(?:from|as|using|with|quick|normal|strong)\b|[,;.]|$)", line) or \
        re.search(r"(?i)\blora\s+(?:of|for|on)\s+(.+?)(?=\s+(?:from|as|using|with)\b|[,;.]|$)", line) or \
        re.search(r"(?i)\btrain\s+(?:a|an|my|the)?\s*(\w+(?:\s\w+)?)\s+(?:style\s+|character\s+)?lora\b", line)
    if found:
        name = re.sub(r"(?i)^(?:a|an|the|my)\s+", "", found.group(1)).strip().strip('"')
        name = re.sub(r"(?i)\s+(?:style|character|add-?on)$", "", name)
    return {"name": name, "source": source, "kind": kind, "level": level, "preset": preset, "trigger": trigger}


def _find_folder(words):
    """A picture folder from a path or words ('lyra' -> Pictures/Lyra, Downloads/lyra refs...)."""
    path = Path(os.path.expandvars(words)).expanduser()
    if path.is_dir():
        return path
    wanted = [w for w in re.findall(r"[a-z0-9]+", words.lower()) if w not in ("folder", "pictures", "pics", "photos")]
    if not wanted:
        return None
    home = Path.home()
    best, score = None, 0
    for base in (home / "Pictures", home / "Downloads", home / "Desktop", ROOT / "downloads"):
        if not base.is_dir():
            continue
        for folder in [base] + [p for p in base.iterdir() if p.is_dir()]:
            flat = re.sub(r"[^a-z0-9]", "", folder.name.lower())
            points = sum(1 for w in wanted if w in flat)
            if points > score:
                best, score = folder, points
    return best


def summary():
    import maeve_studio3d as studio

    jobs = [job for job in studio.all_jobs("training")][:8]
    if not jobs:
        return ("No LoRA training yet. Open Studio > Train and drop in 15 to 30 pictures, or say "
                "\"/train Lyra from C:\\path\\to\\pictures\" (add \"as style\" or \"strong\").")
    lines = []
    for job in jobs:
        d = job.data
        state = {"done": f"done, installed as {d.get('lora_file', '?')}", "failed": f"didn't finish ({d.get('error', '')[:80]})"}
        lines.append(f"- {d.get('name')} ({KIND_WORDS.get(d.get('train_kind'), '')}): "
                     + state.get(d.get("state"), d.get("stage") or d.get("state")))
    return "\n".join(lines)


def chat(text):
    """Start a training from chat. Returns the reply text, or None when it isn't a training request."""
    request = parse_request(text)
    if request is None:
        return None
    if request.get("list"):
        return summary()
    if not request["name"] or not request["source"]:
        return ("Tell me the name and where the pictures are, like \"/train Lyra from C:\\Users\\you\\Pictures\\Lyra\" "
                "(add \"as style\" or \"as add-on\", and quick, normal or strong). Or open Studio > Train and drop them in.")
    folder = _find_folder(request["source"])
    if folder is None:
        return f"I couldn't find a picture folder matching \"{request['source']}\". Give me its full path."
    found = pictures_in([folder])
    try:
        job = new_job(name=request["name"], kind=request["kind"], pictures=found, level=request["level"],
                      preset=request["preset"], trigger=request["trigger"])
    except TrainError as error:
        return f"{error} (looked in {folder})"
    import maeve_studio3d as studio

    studio.SERVICE.start()
    studio.SERVICE.submit(job)
    d = job.data
    return (f"Started training {d['name']} as a {KIND_WORDS[d['train_kind']]} LoRA from {d['count']} pictures in "
            f"{folder} ({d['level']}, {d['steps']} steps, {PRESETS[d['preset']]['label']}). It takes about "
            f"{d['estimate']} minutes, and the GPU is busy until it's done, so my picture-making waits. Trigger word: "
            f"{d['trigger']}. Watch it in Studio > Train; when it's done it installs itself and two test pictures "
            "show up in Studio Pictures.")
