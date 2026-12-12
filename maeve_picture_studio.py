"""Maeve Studio's Pictures tab: a full-control picture maker on the same pipeline as Maeve's chat pictures.

Chat stays "ask and Maeve does the rest". Here the user sets everything himself: text to image, image to image (with a
strength and an optional "keep the pose" depth map), inpainting with a painted mask, sizes (presets or exact pixels,
through maeve_sizes so very wide or big pictures are extended and detailed rather than stretched), seed, steps,
guidance, sampler, scheduler, a negative prompt, a style, extra LoRAs stacked with their own strengths, and a batch of
up to 8. Finished pictures can be upscaled (Real-ESRGAN, maeve_photo_edit) or get Maeve's face and hair touch-up
(maeve_reference_touchup), each as a new job so nothing is overwritten.

Everything runs through Krea 2 in the local ComfyUI (tools/krea2_benchmark), offline. Jobs are folders in
outputs/picture-studio and run on the studio's queue (maeve_studio3d), which holds Maeve's GPU slot.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import json
import math
from pathlib import Path
import secrets
import shutil
import time

ROOT = Path(__file__).resolve().parent
HOME = ROOT / "outputs/picture-studio"
MODES = ("text", "image", "inpaint", "edit", "upscale", "touchup")
EDIT_NODES = "comfyui-krea2edit"  # custom_nodes/comfyui-krea2edit v2.0.0 (Apache-2.0), loaded only for edits
EDIT_LORAS = {"general": "krea2_general_edit_v2.safetensors", "identity": "krea2_identity_edit_v2.safetensors"}
TEXTFUSION = ("TextFusionV1.safetensors", "TextFusionV2.safetensors", "TextFusionV3.safetensors")  # always at 1.0
EDIT_PIXELS = 1_572_864  # edits are drawn at up to 1.5 MP (the edit LoRAs are trained at 2 MP or less)
MAX_COUNT = 8
EACH = ("character", "textfusion")  # "Generate each" (Dec 10, the user): one picture per choice of that option
SAMPLERS = ("euler", "euler_ancestral", "heun", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "dpmpp_3m_sde", "uni_pc",
            "res_multistep", "lcm", "ddim", "deis", "er_sde")
SCHEDULERS = ("simple", "normal", "karras", "exponential", "sgm_uniform", "beta", "ddim_uniform")
TURBO = {"steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}  # what chat pictures always use
PRESETS = [  # (label, width, height); the page shows these as buttons
    ("Square", 1024, 1024), ("Portrait 4:5", 1024, 1280), ("Portrait 2:3", 896, 1344), ("Landscape 3:2", 1344, 896),
    ("Wide 16:9", 1344, 768), ("Phone 9:16", 768, 1344), ("Cinema 21:9", 1536, 656),
    ("1080p", 1920, 1080), ("Phone wallpaper", 1080, 2400), ("1440p", 2560, 1440), ("4K", 3840, 2160),
    ("Ultrawide", 3440, 1440),
]


LORA_NAMES = {}  # friendlier labels

# The "Character" picker (Dec 9, the user): one character LoRA at a time, its trigger word first in the prompt.
# (id, name, LoRA file in ComfyUI's loras folder, trigger word). Maeve's file is maeve.IMAGE_ADAPTER and she keeps
# her full identity handling (jaegerchar + her look from MAEVE_IDENTITY.md), exactly as before.
CHARACTERS = (
    ("maeve", "Maeve", None, "jaegerchar"),
)
# Characters with more than one look (Dec 9, the user): a small toggle under the picker, the first look is the default.
# (look id, label, trigger words that start the prompt, words in the prompt that become the trigger)


def all_characters():
    """CHARACTERS plus the ones Maeve trained herself (Studio Train / chat "/train", custom/characters/*.json, Dec 11).
    Same tuple shape as CHARACTERS."""
    builtin = {key for key, *_ in CHARACTERS}
    try:
        import maeve_lora_trainer

        trained = maeve_lora_trainer.custom_characters()
    except Exception:  # noqa: BLE001  (a broken file must never hide the built-in characters)
        trained = []
    return CHARACTERS + tuple((item["id"], item["name"], item["file"], item.get("trigger") or item["name"])
                              for item in trained if item["id"] not in builtin)


LOOKS = {}


def _look(character, look=""):
    """(look id, trigger words, aliases) of a character's look; unknown or no look: its first look or its plain trigger."""
    looks = LOOKS.get(character, ())
    for key, _, trigger, aliases in looks:
        if key == look:
            return key, trigger, aliases
    if looks:
        key, _, trigger, aliases = looks[0]
        return key, trigger, aliases
    return "", next((t for key, _, _, t in all_characters() if key == character), ""), ()


def with_trigger(text, character, look=""):
    """The prompt with a non-Maeve character's trigger words first, the look's aliases turned into its trigger word.

    Words of the trigger the user already wrote at the very start are not repeated: with "arx, Aria",
    "Aria in a forest" becomes "arx, Aria in a forest" (never "Aria, Aria ...")."""
    import re

    if not character or character == "maeve":
        return text
    _, trigger, aliases = _look(character, look)
    if not trigger:
        return text
    for alias in aliases:
        text = re.sub(rf"(?<!\w){re.escape(alias)}(?!\w)", trigger, text, flags=re.IGNORECASE)
    parts = [part.strip() for part in trigger.split(",") if part.strip()]
    for index, part in enumerate(parts):
        if re.match(rf"{re.escape(part)}(?!\w)", text, flags=re.IGNORECASE):
            return ", ".join(parts[:index] + [text])
    return f"{trigger}, {text}"


ICONS = ROOT / "assets/studio3d/characters"  # <id>.png, only once the user approves a portrait
CUTIFIER = "_not_installed_.safetensors"  # a Yes/No switch with its own strength, off unless picked
# More add-ons installed "just like Cutifier" (Dec 9, the user): each its own Yes/No switch (No by default) with a
# 0-1.5 strength slider. (id, label, LoRA file, default strength, trigger words put in the prompt when on, tooltip).
# Neither file names a recommended strength or a trigger word (natural-language captions), so 0.8 and none.
BUILTIN_ADDONS = ()


def all_addons():
    """The built-in add-ons plus every LoRA added with maeve_lora_install (custom/addons/*.json, Dec 10): Studio's
    "Add a LoRA" drop box or chat ("install the X LoRA as a yes/no at 1.0"). Same tuple shape as BUILTIN_ADDONS."""
    import maeve_lora_install

    builtin = {key for key, *_ in BUILTIN_ADDONS}
    return BUILTIN_ADDONS + tuple(
        (item["id"], item["name"], item["file"], item["strength"], item.get("trigger") or "",
         item.get("title") or f"The {item['name']} LoRA. Off unless you pick Yes.")
        for item in maeve_lora_install.custom_addons() if item["id"] not in builtin)


def fixed_addons():
    """Added add-ons that are a plain Yes/No at one strength (no slider): {id: strength}."""
    import maeve_lora_install

    return {item["id"]: item["strength"] for item in maeve_lora_install.custom_addons() if item["mode"] == "toggle"}


def addons():
    """The add-on switches whose LoRA is installed, for the page."""
    folder = _loras_dir()
    fixed = fixed_addons()
    builtin = {key for key, *_ in BUILTIN_ADDONS}
    return [{"id": key, "name": name, "strength": strength, "trigger": trigger, "title": title,
             "fixed": key in fixed, "added": key not in builtin}
            for key, name, file, strength, trigger, title in all_addons() if (folder / file).is_file()]


def addon_triggers(text, settings):
    """The prompt with the trigger words of the add-ons that are on (none of today's need one), not repeated."""
    import re

    on = (settings or {}).get("addons") or {}
    for key, _, _, _, trigger, _ in all_addons():
        if trigger and (on.get(key) or {}).get("on") and not re.search(
                rf"(?<!\w){re.escape(trigger)}(?!\w)", text, flags=re.IGNORECASE):
            text = f"{text}, {trigger}"
    return text


def character_file(character_id):
    """The LoRA file of a character id ('' or unknown: None)."""
    import maeve

    for key, _, file, _ in all_characters():
        if key == character_id:
            return file or maeve.IMAGE_ADAPTER
    return None


def characters():
    """The picker's characters that are installed, each with its icon (once approved) and trigger word."""
    folder = _loras_dir()
    found = []
    for key, name, _, trigger in all_characters():
        if (folder / character_file(key)).is_file():
            icon = ICONS / f"{key}.png"
            found.append({"id": key, "name": name, "trigger": _look(key)[1] or trigger,
                          "looks": [{"id": look, "label": label, "trigger": words}
                                    for look, label, words, _ in LOOKS.get(key, ())],
                          "icon": f"characters/{key}.png?v={int(icon.stat().st_mtime)}" if icon.is_file() else ""})
    return found


# ----- a character's portrait icon (Dec 12, the user: drop a character LoRA, approve or retry its icon) -----

ICON_CANDIDATES = ROOT / "outputs/character-icons"  # every drawn and approved icon is kept here (never deleted)
PORTRAIT_SEED = 424242  # the first seed tools/character_portraits.py used for every approved icon; retries are random


def portrait_job(character, retry=False):
    """Queue a square head-and-shoulders portrait of a character, drawn the way the picker's other icons were
    (tools/character_portraits.py: The user's Mix with the character, its trigger word first). Returns the job."""
    from tools.character_portraits import SCENE

    found = next((item for item in characters() if item["id"] == character), None)
    if found is None:
        raise ValueError("That character isn't installed.")
    mix = next((item for item in presets() if item["name"] == "The user's Mix"), {})
    settings = {**mix, "character": character, "look": "", "character_strength": 1.0, "width": 1024, "height": 1024,
                "count": 1, "each": "", "seed": secrets.randbits(32) if retry else PORTRAIT_SEED}
    job = new_job(mode="text", prompt=SCENE, settings=settings, name=f"{found['name']} icon")
    job.save(icon_for=character)
    return job


def approve_icon(job_id, picture=""):
    """Use a finished portrait job's picture as the character's picker icon (192 px, like the others). The old icon,
    if any, is archived in outputs/character-icons/replaced-<date>; the full-size picture is kept beside it."""
    import maeve_studio3d as studio
    from datetime import datetime

    job = studio.find(job_id)
    character = (job.data.get("icon_for") if job is not None else "") or ""
    if job is None or job.kind != "picture" or not character:
        raise ValueError("That isn't a character portrait.")
    pictures = job.data.get("pictures") or []
    name = Path(picture).name if picture else (pictures[0] if pictures else "")
    if name not in pictures or not (job.folder / name).is_file():
        raise ValueError("That portrait isn't finished yet.")
    if not any(item["id"] == character for item in characters()):
        raise ValueError("That character isn't installed any more.")
    Image, _, ImageOps = _pil()
    ICONS.mkdir(parents=True, exist_ok=True)
    ICON_CANDIDATES.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = ICONS / f"{character}.png"
    if target.is_file():
        old = ICON_CANDIDATES / f"replaced-{stamp[:8]}"
        old.mkdir(exist_ok=True)
        shutil.copyfile(target, old / f"{character}-{stamp}.png")
    import maeve_watermark

    clean = maeve_watermark.clean(job.folder / name)  # icons use the picture without the watermark
    shutil.copyfile(clean, ICON_CANDIDATES / f"{character}-approved-{stamp}.png")
    with Image.open(clean) as opened:
        ImageOps.fit(opened.convert("RGB"), (192, 192), Image.Resampling.LANCZOS).save(target)
    job.save(icon_approved=stamp)
    return {"character": character, "icon": f"characters/{character}.png?v={int(target.stat().st_mtime)}"}


def _pil():
    import maeve_pictures

    maeve_pictures._pillow()
    from PIL import Image, ImageFilter, ImageOps

    return Image, ImageFilter, ImageOps


def _loras_dir():
    from tools import krea2_benchmark as krea

    return krea.PORTABLE / "ComfyUI/models/loras"


def installed():
    from tools import krea2_benchmark as krea

    return all((krea.PORTABLE / "ComfyUI/models" / relative).is_file() for relative in krea.KREA_MODELS)


def options():
    """What the page offers: styles, LoRAs, samplers, schedulers and size presets."""
    import maeve
    import maeve_styles
    from tools import krea2_benchmark as krea

    styles = [{"name": style["name"], "lora": style.get("lora") or "", "strength": float(style.get("lora_strength", 0.8))}
              for style in maeve_styles.all_styles() if style.get("name")]
    named = {style["lora"]: style["name"] for style in styles if style["lora"]}
    hidden = {krea.DEPTH_CONTROL, maeve.IMAGE_ADAPTER, maeve.PARTNER_ADAPTER, *EDIT_LORAS.values(), *TEXTFUSION,
              CUTIFIER, *(file for _, _, file, _ in all_characters() if file), *(addon[2] for addon in all_addons())}
    folder = _loras_dir()
    loras = [{"file": path.name, "label": named.get(path.name, LORA_NAMES.get(path.name, path.stem.replace("_", " ")))}
             for path in sorted(folder.glob("*.safetensors")) if path.name not in hidden] if folder.is_dir() else []
    return {"styles": styles, "loras": loras, "samplers": SAMPLERS, "schedulers": SCHEDULERS, "turbo": TURBO,
            "sizes": [{"label": label, "width": w, "height": h} for label, w, h in PRESETS],
            "depth": (folder / krea.DEPTH_CONTROL).is_file(), "max_count": MAX_COUNT, "presets": presets(),
            "edit": edit_ready(), "characters": characters(), "cutifier": (folder / CUTIFIER).is_file(), "addons": addons(),
            "textfusion": [{"file": name, "label": f"V{index + 1}"} for index, name in enumerate(TEXTFUSION)
                           if (folder / name).is_file()]}


def edit_ready():
    from tools import krea2_benchmark as krea

    nodes = krea.PORTABLE / "ComfyUI/custom_nodes" / EDIT_NODES / "__init__.py"
    return {kind: nodes.is_file() and (_loras_dir() / name).is_file() for kind, name in EDIT_LORAS.items()}


# ----- presets -----

PRESETS_FILE = ROOT / "custom/picture-presets.json"
PRESET_KEYS = ("character", "look", "character_strength", "cutifier", "cutifier_strength", "addons", "maeve", "maeve_strength", "style", "loras", "textfusion", "width", "height", "count", "steps", "cfg", "sampler",
               "scheduler", "negative")


def presets():
    try:
        found = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in found if isinstance(item, dict) and item.get("name")]


def save_preset(name, raw):
    """Save (or replace) a named preset of the panel's settings. The file is backed up first."""
    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise ValueError("Give the preset a name.")
    settings = clean_settings(raw)
    preset = {"name": name, **{key: settings[key] for key in PRESET_KEYS}}
    preset["loras"] = [{"file": file, "strength": strength} for file, strength in settings["loras"]]
    found = [item for item in presets() if item["name"].casefold() != name.casefold()]
    _write_presets(found + [preset])
    return preset


def delete_preset(name):
    """Take a preset off the list. It is kept in custom/picture-presets-removed.json, never lost."""
    found = presets()
    gone = [item for item in found if item["name"] == name]
    if not gone:
        raise ValueError("That preset isn't there.")
    archive = PRESETS_FILE.with_name("picture-presets-removed.json")
    try:
        kept = json.loads(archive.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = []
    archive.write_text(json.dumps(kept + gone, indent=2) + "\n", encoding="utf-8")
    _write_presets([item for item in found if item["name"] != name])


def _write_presets(items):
    PRESETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if PRESETS_FILE.is_file():
        shutil.copyfile(PRESETS_FILE, PRESETS_FILE.with_suffix(".json.bak"))
    PRESETS_FILE.write_text(json.dumps(items, indent=2) + "\n", encoding="utf-8")


# ----- making a job -----

def _number(value, low, high, default, kind=float):
    try:
        return max(low, min(high, kind(value)))
    except (TypeError, ValueError):
        return default


def clean_settings(raw):
    """The settings a picture job keeps, checked and clamped (the page can't send anything odd)."""
    import maeve_styles

    raw = raw or {}
    style = maeve_styles.load(str(raw.get("style") or "")) if raw.get("style") else None
    folder = _loras_dir()
    # One character at a time. Older settings only had "maeve": true/false.
    known = {key for key, *_ in all_characters()}
    character = raw.get("character") if "character" in raw else ("maeve" if raw.get("maeve") else "")
    character = character if character in known and (folder / character_file(character)).is_file() else ""
    look = _look(character, str(raw.get("look") or ""))[0] if character else ""
    character_strength = raw.get("character_strength", raw.get("maeve_strength"))
    character_strength = round(_number(character_strength, 0.0, 2.0, 1.0), 2)
    cutifier = bool(raw.get("cutifier", False))
    cutifier_strength = round(_number(raw.get("cutifier_strength"), 0.0, 1.5, 0.5), 2)
    character_files = {file for file in (character_file(key) for key in known)}
    asked = raw.get("addons") if isinstance(raw.get("addons"), dict) else {}
    addon_set = {}
    fixed = fixed_addons()
    builtin = {key for key, *_ in BUILTIN_ADDONS}
    top = lambda key: 1.5 if key in builtin else 2.0  # added LoRAs' sliders go to 2.0
    for key, _, file, default, _, _ in all_addons():
        item = asked.get(key) if isinstance(asked.get(key), dict) else {}
        addon_set[key] = {"on": bool(item.get("on", False)),
                          "strength": fixed.get(key, round(_number(item.get("strength"), 0.0, top(key), default), 2))}
    addon_files = {file: key for key, _, file, *_ in all_addons()}
    loras = []
    for item in (raw.get("loras") or [])[:6]:
        name = Path(str((item or {}).get("file") or "")).name
        if name == CUTIFIER:  # an older preset stacked Cutifier as a plain LoRA: it is the switch now
            cutifier, cutifier_strength = True, round(_number(item.get("strength"), 0.0, 1.5, 0.5), 2)
            continue
        if name in character_files:  # characters come only from the picker
            continue
        if name in addon_files:  # an add-on stacked as a plain LoRA: it is its switch
            addon_set[addon_files[name]] = {"on": True, "strength": fixed.get(
                addon_files[name], round(_number(item.get("strength"), 0.0, top(addon_files[name]), 0.8), 2))}
            continue
        if name.endswith(".safetensors") and (folder / name).is_file() and name not in [n for n, _ in loras]:
            loras.append((name, round(_number(item.get("strength"), -2.0, 2.0, 0.8), 2)))
    cutifier = cutifier and (folder / CUTIFIER).is_file()
    for key, _, file, *_ in all_addons():
        addon_set[key]["on"] = addon_set[key]["on"] and (folder / file).is_file()
    seed = raw.get("seed")
    seed = None if seed in (None, "", -1, "-1") else int(_number(seed, 0, 2 ** 32 - 1, 0, int))
    sampler = raw.get("sampler") if raw.get("sampler") in SAMPLERS else TURBO["sampler"]
    scheduler = raw.get("scheduler") if raw.get("scheduler") in SCHEDULERS else TURBO["scheduler"]
    return {
        "character": character,
        "look": look,
        "character_strength": character_strength,
        "maeve": character == "maeve",  # kept: touch-up, tags and older readers look at it
        "maeve_strength": character_strength,
        "cutifier": cutifier,
        "cutifier_strength": cutifier_strength,
        "addons": addon_set,
        "style": style["name"] if style else "",
        "loras": loras,
        "width": int(_number(raw.get("width"), 256, 8192, 1024, int)),
        "height": int(_number(raw.get("height"), 256, 8192, 1024, int)),
        "match_input": bool(raw.get("match_input", True)),
        "count": int(_number(raw.get("count"), 1, MAX_COUNT, 1, int)),
        "seed": seed,
        "steps": int(_number(raw.get("steps"), 1, 60, TURBO["steps"], int)),
        "cfg": round(_number(raw.get("cfg"), 1.0, 12.0, TURBO["cfg"]), 2),
        "sampler": sampler,
        "scheduler": scheduler,
        "negative": str(raw.get("negative") or "").strip(),  # no length limit (Dec 10)
        "strength": round(_number(raw.get("strength"), 0.05, 1.0, 0.6), 2),
        "keep_pose": bool(raw.get("keep_pose", False)),
        "pose_strength": round(_number(raw.get("pose_strength"), 0.1, 1.0, 0.6), 2),
        "factor": int(_number(raw.get("factor"), 2, 4, 2, int)),
        "textfusion": raw.get("textfusion") if raw.get("textfusion") in TEXTFUSION
        and (folder / raw["textfusion"]).is_file() else "",
        "edit_kind": raw.get("edit_kind") if raw.get("edit_kind") in EDIT_LORAS else "general",
        "edit_strength": round(_number(raw.get("edit_strength"), 0.3, 1.5, 1.0), 2),
        "ref_boost": round(_number(raw.get("ref_boost"), 0.5, 3.0, 1.0), 2),
        "grounding": int(_number(raw.get("grounding"), 384, 1536, 768, int)),
        "each": raw.get("each") if raw.get("each") in EACH else "",
    }


def new_job(*, mode, prompt="", settings=None, image_bytes=None, mask_bytes=None, source=None, picture="",
            name="", scene_bytes=None):
    """A Pictures job. mode text, image (image_bytes), inpaint (image_bytes + mask_bytes, white = redraw), or
    upscale / touchup of one finished picture (source: a picture job id, picture: its file name)."""
    import maeve_studio3d as studio

    if mode not in MODES:
        raise ValueError("Unknown picture mode.")
    settings = clean_settings(settings)
    prompt = str(prompt or "").strip()  # no length limit (Dec 10): Krea 2 in ComfyUI encodes the whole prompt
    if mode in ("text", "inpaint", "edit") and not prompt:
        raise ValueError({"text": "Describe the picture.", "inpaint": "Describe what goes in the painted area.",
                          "edit": "Say what to change."}[mode])
    if mode == "edit" and not edit_ready()[settings["edit_kind"]]:
        raise ValueError("The edit add-on or its LoRA isn't installed.")
    if mode in ("image", "inpaint", "edit") and not image_bytes:
        raise ValueError("Drop in a picture to start from.")
    if mode == "inpaint" and not mask_bytes:
        raise ValueError("Paint over the part to redraw first.")
    original = None
    if mode in ("upscale", "touchup"):
        original = studio.find(source)
        if original is None or original.kind != "picture" or not (original.folder / Path(picture).name).is_file():
            raise ValueError("Pick a finished picture first.")
        picture = Path(picture).name
        base = original.data.get("settings", {})
        settings.update({key: base[key] for key in ("maeve", "style", "loras", "character", "character_strength",
                                                    "maeve_strength", "cutifier", "cutifier_strength", "addons") if key in base})
        prompt = original.data.get("prompt", "")
        what = "upscaled" if mode == "upscale" else "touched up"
        name = name or f"{original.data['title'][:60]} ({what})"
        settings["count"], settings["each"] = 1, ""
    title = (name or prompt or "Picture").strip()[:80]
    folder = studio._new_folder("picture", title)
    try:
        if image_bytes:
            studio._picture(image_bytes, folder / "input.png")
        if mask_bytes:
            studio._picture(mask_bytes, folder / "mask.png")
        if scene_bytes and mode == "edit" and settings["edit_kind"] == "identity":
            studio._picture(scene_bytes, folder / "scene.png")
        if original is not None:
            import maeve_watermark

            shutil.copyfile(maeve_watermark.clean(original.folder / picture), folder / "input.png")
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    extra = {"source": original.id, "source_picture": picture} if original is not None else {}
    job = studio._start(folder, "picture", title, mode=mode, prompt=prompt, settings=settings, pictures=[], **extra)
    job.save(tags=studio.auto_tags("picture", title, prompt, settings["style"], settings.get("character", "")))
    return job


def again(job):
    """The same settings once more (a fixed seed stays fixed)."""
    data = job.data
    read = lambda name: (job.folder / name).read_bytes() if (job.folder / name).is_file() else None
    if data["mode"] in ("upscale", "touchup"):
        return new_job(mode=data["mode"], settings=data["settings"], source=data.get("source"),
                       picture=data.get("source_picture", ""), name=data["title"])
    return new_job(mode=data["mode"], prompt=data.get("prompt", ""), settings=data["settings"],
                   image_bytes=read("input.png"), mask_bytes=read("mask.png"), scene_bytes=read("scene.png"),
                   name=data["title"])


# ----- making the pictures -----

def variants(settings):
    """[(label, settings)], one per picture. "Generate each" (settings["each"], Dec 10, the user) makes one picture per
    choice of that option, everything else kept: every installed character (in picker order, each in its first look
    unless it is the one picked), or TextFusion Off, V1, V2, V3. Otherwise the job's settings once per count, no labels."""
    each = settings.get("each", "")
    if each == "character":
        found = [(item["name"], {**settings, "character": item["id"], "maeve": item["id"] == "maeve",
                                 "look": _look(item["id"], settings.get("look", "") if item["id"] == settings.get(
                                     "character") else "")[0]}) for item in characters()]
        if found:
            return found
    if each == "textfusion":
        folder = _loras_dir()
        found = [(f"TextFusion V{index + 1}", {**settings, "textfusion": name}) for index, name in enumerate(TEXTFUSION)
                 if (folder / name).is_file()]
        if found:
            return [("TextFusion off", {**settings, "textfusion": ""})] + found
    return [("", settings)] * settings["count"]


def _seed(first, index, label):
    """Every picture of a "Generate each" run shares one seed, so only the option changes; copies count up."""
    return first % 2 ** 32 if label else (first + index) % 2 ** 32


def _write_prompts(job, plan):
    lines = [f"[{label}] {prompt}" if label else prompt for label, prompt in plan]
    (job.folder / "prompt.txt").write_text("\n\n".join(dict.fromkeys(lines)) + "\n", encoding="utf-8")


def _prompt(job, style, settings=None):
    import maeve

    settings = settings or job.data["settings"]
    return addon_triggers(character_prompt(job.data["prompt"], style,
                                           settings.get("character", "maeve" if settings["maeve"] else ""),
                                           settings.get("look", "")), settings)


def character_prompt(scene, style, character, look=""):
    """Maeve keeps her own identity prompt; any other character gets its (look's) trigger words at the very start."""
    import maeve

    if character == "maeve":
        return maeve.image_prompt(scene, style=style, use_maeve_identity=True)
    text = maeve.image_prompt(scene, style=style, use_maeve_identity=False)
    return with_trigger(text, character, look)


def _character(settings):
    """(LoRA file, strength) of the job's character, or (None, 1.0) with no character."""
    character = settings.get("character", "maeve" if settings.get("maeve") else "")
    file = character_file(character) if character else None
    return file, float(settings.get("character_strength", settings.get("maeve_strength", 1.0)))


def _adapters(settings, style):
    import maeve

    adapters = list(maeve.style_adapters(style))
    for name, strength in settings["loras"]:
        if name not in [file for file, _ in adapters]:
            adapters.append((name, float(strength)))
    if settings.get("cutifier") and CUTIFIER not in [file for file, _ in adapters]:
        adapters.append((CUTIFIER, float(settings.get("cutifier_strength", 0.5))))
    on = settings.get("addons") or {}
    for key, _, file, default, _, _ in all_addons():
        if (on.get(key) or {}).get("on") and file not in [name for name, _ in adapters]:
            adapters.append((file, float(on[key].get("strength", default))))
    if settings.get("textfusion") and settings["textfusion"] not in [file for file, _ in adapters]:
        adapters.append((settings["textfusion"], 1.0))  # prompt following; made to be used at 1.0 only
    return tuple(adapters)


def _target(settings, input_size=None):
    import maeve_sizes

    if input_size and settings["match_input"]:
        width, height = input_size
        scale = min(1.0, math.sqrt(maeve_sizes.MAX_PIXELS / (width * height)))
        width, height = max(256, int(width * scale)), max(256, int(height * scale))
    else:
        width, height = settings["width"], settings["height"]
    ratio = width / height
    if not 1 / maeve_sizes.MAX_RATIO <= ratio <= maeve_sizes.MAX_RATIO:
        raise ValueError(f"Keep the shape within {maeve_sizes.MAX_RATIO:g}:1.")
    return maeve_sizes.Target(width, height, ratio, f"{width} x {height}")


def _thumb(job, path):
    Image, _, ImageOps = _pil()
    with Image.open(path) as picture:
        ImageOps.fit(picture.convert("RGB"), (384, 384), Image.Resampling.LANCZOS).save(job.folder / "thumb.png")


def make(job, update, cancelled):
    """Run a Pictures job (called by maeve_studio3d.run_job, which holds the GPU). Returns job.json changes.
    Every finished picture then gets the user's watermark (maeve_watermark, Dec 12; on/off in Customize)."""
    done = None
    try:
        done = _make(job, update, cancelled)
        return done
    finally:
        _watermark(job, done)


def _watermark(job, done):
    try:
        import maeve_watermark

        if not maeve_watermark.enabled():
            return
        for name in (done or {}).get("pictures") or job.data.get("pictures") or ():
            maeve_watermark.mark_picture(job.folder / name)
    except Exception as error:  # never fail a finished job over its watermark
        print(f"Studio watermark skipped: {error}")


def _make(job, update, cancelled):
    def check():
        if cancelled():
            raise RuntimeError("Stopped.")

    mode = job.data["mode"]
    if mode == "upscale":
        return _upscale(job, update, check)
    if mode == "touchup":
        return _touch_up(job, update, check)
    if mode == "inpaint":
        return _inpaint(job, update, check)
    if mode == "edit":
        return _edit(job, update, check)
    return _draw(job, update, check)


def _draw(job, update, check):
    import maeve
    import maeve_edits
    import maeve_sizes
    import maeve_styles
    from tools import krea2_benchmark as krea

    Image, _, ImageOps = _pil()
    settings = job.data["settings"]
    style = maeve_styles.load(settings["style"]) if settings["style"] else None
    plan = [(label, _prompt(job, style, each), _adapters(each, style), *_character(each))
            for label, each in variants(settings)]
    source = job.folder / "input.png" if job.data["mode"] == "image" else None
    input_size = None
    if source is not None:
        with Image.open(source) as opened:
            input_size = opened.size
    size_plan = maeve_sizes.plan(_target(settings, input_size))
    base = size_plan.base
    sampling = {key: settings[key] for key in ("steps", "cfg", "sampler", "scheduler", "negative")}
    first_seed = settings["seed"] if settings["seed"] is not None else secrets.randbits(32)
    count = len(plan)
    work = job.folder / ".work"
    work.mkdir(exist_ok=True)
    _write_prompts(job, [(label, prompt) for label, prompt, *_ in plan])
    inputs = work / "inputs"
    inputs.mkdir(exist_ok=True)
    options = {}
    nodes = ()
    if source is not None:
        with Image.open(source) as opened:
            ImageOps.fit(opened.convert("RGB"), base, Image.Resampling.LANCZOS).save(inputs / "source.png")
        options.update(source_image="source.png", denoise=settings["strength"])
        if settings["keep_pose"]:
            update(stage="Mapping the pose and layout", progress=4)
            with Image.open(inputs / "source.png") as canvas:
                maeve_edits.depth_map(canvas.convert("RGB"), inputs)  # writes inputs/depth.png
            shutil.copyfile(inputs / "depth.png", job.folder / "depth.png")
            options.update(depth_image="depth.png", depth_strength=settings["pose_strength"])
            nodes = (krea.DEPTH_NODES,)
    seeds, pictures, labels = [], [], []
    needs_sizing = size_plan.widen or size_plan.refine or (size_plan.target.width, size_plan.target.height) != base
    span = 80 if needs_sizing else 92
    update(stage="Starting the picture engine", progress=6)
    maeve.release_ollama_gpu()
    with krea.local_comfy(work, input_directory=inputs, custom_nodes=nodes, check_cancelled=check) as (server, _, _):
        for index, (label, prompt, adapters, adapter, adapter_strength) in enumerate(plan):
            seed = _seed(first_seed, index, label)
            update(stage=f"Drawing {label} ({index + 1} of {count})" if label else
                   f"Drawing picture {index + 1} of {count}" if count > 1 else "Drawing",
                   progress=int(8 + span * index / count))
            result = krea.render(server, work, seed, prompt, adapter, label=f"picture-{index + 1}", strength=adapter_strength,
                                 size=base, extra_adapters=adapters, sampling=sampling, check_cancelled=check,
                                 **options)
            drawn = job.folder / f"picture-{index + 1}.png"
            (work / result["image"]).replace(drawn)
            seeds.append(seed)
            pictures.append(drawn.name)
            labels.append(label)
            if index == 0:
                _thumb(job, drawn)
            job.save(pictures=list(pictures), seeds=list(seeds), labels=list(labels))
            update(progress=int(8 + span * (index + 1) / count))
    if needs_sizing:
        for index, name in enumerate(pictures):
            _, prompt, adapters, adapter, _ = plan[index]
            check()
            update(stage=f"Sizing picture {index + 1} to {size_plan.target.width} × {size_plan.target.height}",
                   progress=int(88 + 10 * index / count))
            folder = work / f"size-{index + 1}"
            folder.mkdir(exist_ok=True)
            shutil.copyfile(job.folder / name, folder / "picture.png")
            maeve_sizes.finish(folder / "picture.png", size_plan, prompt=prompt, adapter=adapter,
                               extra_adapters=adapters, check_cancelled=check)
            shutil.copyfile(folder / "picture.png", job.folder / name)
    _thumb(job, job.folder / pictures[0])
    return {"pictures": pictures, "seeds": seeds, "labels": labels,
            "size": [size_plan.target.width, size_plan.target.height]}


def _inpaint(job, update, check):
    import maeve
    import maeve_styles
    from tools import krea2_benchmark as krea

    Image, ImageFilter, ImageOps = _pil()
    settings = job.data["settings"]
    style = maeve_styles.load(settings["style"]) if settings["style"] else None
    plan = [(label, _prompt(job, style, each), _adapters(each, style), *_character(each))
            for label, each in variants(settings)]
    with Image.open(job.folder / "input.png") as opened:
        original = opened.convert("RGB")
    with Image.open(job.folder / "mask.png") as opened:
        mask = opened.convert("L").resize(original.size, Image.Resampling.LANCZOS)
    if not mask.getbbox():
        raise ValueError("The painted area is empty. Paint over the part to redraw.")
    scale = math.sqrt(1024 * 1024 / (original.width * original.height))
    size = (max(256, round(original.width * scale / 16) * 16), max(256, round(original.height * scale / 16) * 16))
    work = job.folder / ".work"
    inputs = work / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    original.resize(size, Image.Resampling.LANCZOS).save(inputs / "source.png")
    grown = mask.filter(ImageFilter.MaxFilter(9)).resize(size, Image.Resampling.LANCZOS)
    grown.point(lambda value: 255 if value > 40 else 0).convert("RGB").save(inputs / "mask.png")
    _write_prompts(job, [(label, prompt) for label, prompt, *_ in plan])
    sampling = {key: settings[key] for key in ("steps", "cfg", "sampler", "scheduler", "negative")}
    first_seed = settings["seed"] if settings["seed"] is not None else secrets.randbits(32)
    count = len(plan)
    # Pasted back at full size through a soft edge, so everything outside the painted area keeps every pixel.
    soft = mask.point(lambda value: 255 if value > 40 else 0).filter(ImageFilter.MaxFilter(5)) \
        .filter(ImageFilter.GaussianBlur(max(2, round(max(original.size) / 300))))
    seeds, pictures, labels = [], [], []
    update(stage="Starting the picture engine", progress=6)
    maeve.release_ollama_gpu()
    with krea.local_comfy(work, input_directory=inputs, check_cancelled=check) as (server, _, _):
        for index, (label, prompt, adapters, adapter, adapter_strength) in enumerate(plan):
            seed = _seed(first_seed, index, label)
            update(stage=f"Redrawing {label} ({index + 1} of {count})" if label else
                   f"Redrawing {index + 1} of {count}" if count > 1 else "Redrawing the painted area",
                   progress=int(8 + 88 * index / count))
            result = krea.render(server, work, seed, prompt, adapter, label=f"inpaint-{index + 1}", strength=adapter_strength,
                                 size=size, source_image="source.png", mask_image="mask.png",
                                 denoise=max(settings["strength"], 0.5), extra_adapters=adapters, sampling=sampling,
                                 check_cancelled=check)
            with Image.open(work / result["image"]) as drawn:
                redrawn = drawn.convert("RGB").resize(original.size, Image.Resampling.LANCZOS)
            final = Image.composite(redrawn, original, soft)
            name = f"picture-{index + 1}.png"
            final.save(job.folder / name)
            seeds.append(seed)
            pictures.append(name)
            labels.append(label)
            if index == 0:
                _thumb(job, job.folder / name)
            job.save(pictures=list(pictures), seeds=list(seeds), labels=list(labels))
    return {"pictures": pictures, "seeds": seeds, "labels": labels, "size": list(original.size)}


def _upscale(job, update, check):
    import maeve_photo_edit

    Image, _, _ = _pil()
    factor = job.data["settings"]["factor"]
    update(stage=f"Upscaling {factor}×", progress=10)
    scratch = job.folder / ".work"
    scratch.mkdir(exist_ok=True)
    with Image.open(job.folder / "input.png") as opened:
        bigger, used = maeve_photo_edit.upscale(opened.convert("RGB"), factor, scratch)
    check()
    bigger.save(job.folder / "picture-1.png")
    _thumb(job, job.folder / "picture-1.png")
    return {"pictures": ["picture-1.png"], "seeds": [], "size": list(bigger.size), "factor": used}


def _touch_up(job, update, check):
    import maeve
    import maeve_reference_touchup
    import maeve_styles

    settings = job.data["settings"]
    style = maeve_styles.load(settings["style"]) if settings["style"] else None
    work = job.folder / ".work"
    work.mkdir(exist_ok=True)
    photo = work / "picture.png"
    shutil.copyfile(job.folder / "input.png", photo)
    update(stage="Checking Maeve's face and hair", progress=10)
    with maeve.local_ollama():
        maeve_reference_touchup.touch_up(photo, secrets.randbits(32), style=style, check_cancelled=check,
                                         status=lambda text: update(stage=text.rstrip("…")))
        maeve.release_ollama_gpu()
    record = work / "touchup.json"
    applied = json.loads(record.read_text(encoding="utf-8")).get("applied", False) if record.is_file() else False
    shutil.copyfile(photo, job.folder / "picture-1.png")
    _thumb(job, job.folder / "picture-1.png")
    return {"pictures": ["picture-1.png"], "seeds": [], "touched": bool(applied),
            "note": "" if applied else "Her face and hair already looked right, so the picture is unchanged."}


def edit_graph(seed, prompt, size, *, kind, settings, adapters=(), scene=False):
    """A Krea 2 edit workflow (conradlocke's Krea2Edit nodes): the source picture goes in both as VAE reference tokens
    (its look) and into the Qwen3-VL encoder with the instruction (what's where). With scene, the scene picture is the
    first reference and the person (source) the second, placed beside the canvas so they can be restaged."""
    from tools import krea2_benchmark as krea

    person = "person.png" if scene else "source.png"
    nodes = {
        "1": ("UNETLoader", {"unet_name": krea.MODEL, "weight_dtype": "default"}),
        "2": ("CLIPLoader", {"clip_name": krea.ENCODER, "type": "krea2", "device": "default"}),
        "3": ("VAELoader", {"vae_name": krea.VAE}),
        "4": ("LoraLoaderModelOnly", {"model": ["1", 0], "lora_name": EDIT_LORAS[kind],
                                      "strength_model": settings["edit_strength"]}),
        "6": ("EmptyLatentImage", {"width": size[0], "height": size[1], "batch_size": 1}),
        "11": ("LoadImage", {"image": "source.png" if not scene else "scene.png"}),
        "13": ("VAEEncode", {"pixels": ["11", 0], "vae": ["3", 0]}),
    }
    model = ["4", 0]
    for index, (name, strength) in enumerate(adapters):
        key = str(20 + index)
        nodes[key] = ("LoraLoaderModelOnly", {"model": model, "lora_name": name, "strength_model": strength})
        model = [key, 0]
    patch = {"model": model, "source_latent": ["13", 0], "vae": ["3", 0], "source_image": ["11", 0],
             "target_latent": ["6", 0], "fit_mode": "fit", "ref_boost": settings["ref_boost"]}
    encode = {"clip": ["2", 0], "prompt": prompt, "image": ["11", 0], "grounding_px": settings["grounding"]}
    if scene:
        nodes["12"] = ("LoadImage", {"image": person})
        nodes["14"] = ("VAEEncode", {"pixels": ["12", 0], "vae": ["3", 0]})
        patch.update(source_latent_b=["14", 0], source_image_b=["12", 0], ref_position="beside (right of target)",
                     ref_position_a="aligned (trained)")
        encode["image_b"] = ["12", 0]
    nodes["15"] = ("Krea2EditModelPatch", patch)
    nodes["16"] = ("Krea2EditGroundedEncode", encode)
    if settings["cfg"] > 1:
        nodes["17"] = ("Krea2EditGroundedEncode", {**encode, "prompt": settings["negative"]})
    else:
        nodes["17"] = ("ConditioningZeroOut", {"conditioning": ["16", 0]})
    nodes["7"] = ("KSampler", {"model": ["15", 0], "positive": ["16", 0], "negative": ["17", 0],
                               "latent_image": ["6", 0], "seed": seed, "steps": settings["steps"],
                               "cfg": settings["cfg"], "sampler_name": settings["sampler"],
                               "scheduler": settings["scheduler"], "denoise": 1.0})
    nodes["8"] = ("VAEDecode", {"samples": ["7", 0], "vae": ["3", 0]})
    nodes["9"] = ("SaveImage", {"images": ["8", 0], "filename_prefix": f"maeve-edit-{seed}"})
    return {key: {"class_type": name, "inputs": inputs} for key, (name, inputs) in nodes.items()}


def _run_workflow(server, output, workflow, label, check):
    """Queue a workflow on the local ComfyUI and wait for its one picture (like krea2_benchmark.render)."""
    from tools import krea2_benchmark as krea

    (output / f"workflow-{label}.json").write_text(json.dumps(workflow, indent=2), encoding="utf-8")
    check()
    job = krea.request("/prompt", {"prompt": workflow})["prompt_id"]
    started = time.perf_counter()
    while time.perf_counter() - started < 900:
        check()
        if server.poll() is not None:
            raise RuntimeError(f"The picture engine stopped (code {server.returncode}). See comfyui.log.")
        history = krea.request(f"/history/{job}").get(job)
        if history:
            if history["status"]["status_str"] != "success":
                raise RuntimeError(json.dumps(history["status"]["messages"])[-800:])
            images = history["outputs"]["9"]["images"]
            return output / images[0]["filename"]
        time.sleep(0.4)
    raise TimeoutError("The edit took more than fifteen minutes.")


def _edit(job, update, check):
    import maeve
    import maeve_styles
    from tools import krea2_benchmark as krea

    Image, _, ImageOps = _pil()
    settings = job.data["settings"]
    kind = settings["edit_kind"]
    scene = (job.folder / "scene.png").is_file()
    style = maeve_styles.load(settings["style"]) if settings["style"] else None
    base_prompt = job.data["prompt"]
    if style:
        base_prompt = f"{base_prompt.rstrip('.')}. Style: {maeve.style_look(style)}."
    plan = []
    for label, each in variants(settings):
        adapters = list(_adapters(each, style))
        adapter, adapter_strength = _character(each)
        if adapter:
            adapters.insert(0, (adapter, adapter_strength))
        plan.append((label, addon_triggers(with_trigger(base_prompt, each.get("character", "")), each), adapters))
    canvas_from = job.folder / ("scene.png" if scene else "input.png")
    with Image.open(canvas_from) as opened:
        width, height = opened.size
    if not settings["match_input"]:
        width, height = settings["width"], settings["height"]
    scale = math.sqrt(min(1.0, EDIT_PIXELS / (width * height))) if settings["match_input"] else \
        math.sqrt(EDIT_PIXELS / (width * height)) if width * height > EDIT_PIXELS else 1.0
    size = (max(256, round(width * scale / 16) * 16), max(256, round(height * scale / 16) * 16))
    work = job.folder / ".work"
    inputs = work / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    for name, target in (("input.png", "person.png" if scene else "source.png"), ("scene.png", "scene.png")):
        if (job.folder / name).is_file():
            with Image.open(job.folder / name) as opened:
                ImageOps.exif_transpose(opened).convert("RGB").save(inputs / target)
    _write_prompts(job, [(label, prompt) for label, prompt, _ in plan])
    first_seed = settings["seed"] if settings["seed"] is not None else secrets.randbits(32)
    count = len(plan)
    seeds, pictures, labels = [], [], []
    update(stage="Starting the picture engine", progress=6)
    maeve.release_ollama_gpu()
    with krea.local_comfy(work, input_directory=inputs, custom_nodes=(EDIT_NODES,), check_cancelled=check) as \
            (server, _, _):
        for index, (label, prompt, adapters) in enumerate(plan):
            seed = _seed(first_seed, index, label)
            update(stage=f"Editing {label} ({index + 1} of {count})" if label else
                   f"Editing {index + 1} of {count}" if count > 1 else "Making the edit",
                   progress=int(8 + 88 * index / count))
            workflow = edit_graph(seed, prompt, size, kind=kind, settings=settings, adapters=tuple(adapters),
                                  scene=scene)
            made = _run_workflow(server, work, workflow, f"edit-{index + 1}", check)
            name = f"picture-{index + 1}.png"
            made.replace(job.folder / name)
            seeds.append(seed)
            pictures.append(name)
            labels.append(label)
            if index == 0:
                _thumb(job, job.folder / name)
            job.save(pictures=list(pictures), seeds=list(seeds), labels=list(labels))
    return {"pictures": pictures, "seeds": seeds, "labels": labels, "size": list(size)}
