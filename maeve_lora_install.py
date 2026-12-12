"""Install a downloaded LoRA for Maeve's pictures, offline, the way a Claude thread does it by hand.

Steps (same order every time):
  1. Read the file's header only (no loading): is it a LoRA or a full model, which picture model it was trained for,
     its rank, and any trigger word written in it (modelspec.trigger_phrase, kohya tag counts, ai-toolkit config).
  2. Check every layer it changes exists in Maeve's picture model (Krea 2), so it can't silently do nothing.
  3. When online (optional, skipped offline): look the file up on Civitai by its SHA256 for its real name and trigger.
  4. Copy it into ComfyUI's loras folder and check the copy's SHA256 matches.
  5. Save it as an add-on (custom/addons/<id>.json, a Yes/No switch at a fixed strength or with a slider), as a
     style (custom/styles/<id>.json), or as a character in the Character picker (custom/characters/<id>.json, the same
     place Studio Train puts trained characters, Dec 12). Studio Pictures (PC and phone) lists them at once.

Used by the Studio Pictures "Add a LoRA" drop box, chat (/lora ..., or "install the X LoRA as a yes/no at 1.0"),
and the laptop builder (custom/ is copied, and add-on files are checksum-checked).
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct

ROOT = Path(__file__).resolve().parent
ADDONS = ROOT / "custom" / "addons"
INBOX = ROOT / "downloads" / "lora-inbox"        # files dropped on Studio wait here until installed
REMOVED = ROOT / "backups" / "removed-addons"      # a removed add-on's JSON goes here (never deleted)
MODES = ("toggle", "slider", "style", "character")
LORA_MARKS = (".lora_A.", ".lora_B.", ".lora_down.", ".lora_up.", ".alpha", ".lokr_", ".hada_", ".diff", ".dora_scale")
SUFFIXES = re.compile(r"\.(lora_[AB]|lora_down|lora_up|lokr_w\d|hada_w\d_[ab]|dora_scale)(\.weight)?$|\.(alpha|diff|diff_b)$")
PREFIXES = ("base_model.model.", "diffusion_model.", "model.diffusion_model.", "lora_unet_", "lycoris_")


class LoraError(ValueError):
    pass


def _loras_dir():
    from tools import krea2_benchmark as krea

    return krea.PORTABLE / "ComfyUI/models/loras"


def _base_model():
    from tools import krea2_benchmark as krea

    return krea.PORTABLE / "ComfyUI/models/diffusion_models" / krea.MODEL


def header(path):
    """(tensor table, metadata) from a .safetensors file without reading its weights."""
    with open(path, "rb") as file:
        raw = file.read(8)
        if len(raw) != 8:
            raise LoraError("That file is empty or cut short.")
        size = struct.unpack("<Q", raw)[0]
        if not 2 <= size <= 100_000_000:
            raise LoraError("That isn't a .safetensors file (its header is wrong).")
        try:
            table = json.loads(file.read(size))
        except ValueError as error:
            raise LoraError("That .safetensors file's header can't be read; it may be damaged.") from error
    meta = table.pop("__metadata__", None) or {}
    return table, {str(k): str(v) for k, v in meta.items()}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 22), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _module(key):
    """A LoRA or model tensor name as an underscore module path: lora_unet_blocks_0_attn_wk -> blocks_0_attn_wk."""
    key = SUFFIXES.sub("", key)
    key = re.sub(r"\.(weight|bias|weight_scale|input_scale|scale_weight)$", "", key)
    for prefix in PREFIXES:
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    return key.replace(".", "_")


_BASE_MODULES = None


def base_modules():
    global _BASE_MODULES
    if _BASE_MODULES is None:
        path = _base_model()
        _BASE_MODULES = {_module(key) for key in header(path)[0]} if path.is_file() else set()
    return _BASE_MODULES


def _trigger_from_file(meta):
    """A trigger word the trainer wrote into the file, or ''."""
    for key in ("modelspec.trigger_phrase", "trigger_phrase", "ss_trigger_word", "trigger_word"):
        if meta.get(key, "").strip():
            return meta[key].strip()
    try:  # ai-toolkit keeps its whole config
        process = json.loads(meta.get("training_info") or meta.get("config") or "{}")
        process = (process.get("config") or process).get("process") or []
        for item in process if isinstance(process, list) else []:
            word = (item or {}).get("trigger_word")
            if word:
                return str(word).strip()
    except (ValueError, AttributeError, TypeError):
        pass
    try:  # kohya: a tag in (nearly) every caption is the trigger
        folders = json.loads(meta.get("ss_tag_frequency") or "{}")
        counts = {}
        for tags in folders.values():
            for tag, count in tags.items():
                counts[tag.strip()] = counts.get(tag.strip(), 0) + int(count)
        images = int(meta.get("ss_num_train_items") or 0) or max(counts.values() or [0])
        best = max(counts, key=counts.get) if counts else ""
        if best and images and counts[best] >= 0.8 * images and len(best.split()) <= 3:
            return best
    except (ValueError, AttributeError, TypeError):
        pass
    return ""


def inspect(path):
    """What a .safetensors file is. Raises LoraError for files Maeve can't use as a picture LoRA."""
    path = Path(path)
    if path.suffix.lower() != ".safetensors" or not path.is_file():
        raise LoraError(f"I need a .safetensors file; {path.name} isn't one.")
    table, meta = header(path)
    keys = list(table)
    is_lora = any(mark in key for key in keys for mark in LORA_MARKS)
    size_mb = round(path.stat().st_size / 1_048_576)
    if not is_lora:
        raise LoraError(f"{path.name} is a full model ({size_mb} MB), not a LoRA. Maeve can only add LoRAs here "
                        "(full models can't be added).")
    modules = {_module(key) for key in keys}
    base = base_modules()
    matched = len(modules & base) / len(modules) if modules and base else 0.0
    said = (meta.get("ss_base_model_version") or meta.get("modelspec.architecture") or "").lower()
    diffusers_krea = any(key.startswith(("transformer.text_fusion.", "transformer.txt_in.linear_")) for key in keys)
    joined = " ".join(keys[:200])
    if matched >= 0.9 or "krea" in said or diffusers_krea:
        family = "krea2"
    elif "self_attn" in joined and "cross_attn" in joined:
        family = "wan"
    elif "double_blocks" in joined or "single_blocks" in joined or "flux" in said:
        family = "flux"
    elif "input_blocks" in joined or "down_blocks" in joined or "sdxl" in said or "sd_xl" in said:
        family = "sd"
    else:
        family = "unknown"
    ranks = [min(info["shape"]) for key, info in table.items()
             if (".lora_A." in key or ".lora_down." in key) and len(info.get("shape", [])) == 2]
    title = meta.get("modelspec.title") or meta.get("name") or meta.get("ss_output_name") or ""
    return {"path": str(path), "file": path.name, "size_mb": size_mb, "family": family, "layers": len(modules),
            "matched": round(matched, 3), "rank": max(ranks) if ranks else None, "title": title,
            "trigger": _trigger_from_file(meta), "trainer": meta.get("software", "") and "ai-toolkit"
            or ("kohya" if meta.get("ss_network_module") else ""), "images": meta.get("ss_num_train_items", ""),
            "steps": meta.get("ss_steps") or meta.get("ss_max_train_steps") or "",
            "output_name": meta.get("ss_output_name", ""), "name": pretty_name(path.stem)}


def check_usable(info):
    if info["family"] != "krea2":
        what = {"wan": "a Wan video LoRA", "flux": "a Flux LoRA", "sd": "a Stable Diffusion/SDXL LoRA"}.get(
            info["family"], "a LoRA for a model I don't recognise")
        raise LoraError(f"{info['file']} is {what}, not a Krea 2 LoRA, so it wouldn't work with Maeve's pictures "
                        f"({int(info['matched'] * 100)}% of its layers match). It wasn't installed.")


def online_lookup(digest, timeout=8):
    """Civitai's record for this exact file ({} when offline or unknown). Never needed; only fills in names."""
    from urllib.request import Request, urlopen

    try:
        request = Request(f"https://civitai.com/api/v1/model-versions/by-hash/{digest}",
                          headers={"User-Agent": "Maeve-LoRA-installer"})
        with urlopen(request, timeout=timeout) as answer:
            data = json.loads(answer.read(4_000_000))
    except Exception:  # noqa: BLE001  offline, blocked, or not on Civitai
        return {}
    model = data.get("model") or {}
    words = [w.strip() for w in data.get("trainedWords") or [] if str(w).strip()]
    return {"name": model.get("name") or "", "base": data.get("baseModel") or "", "trained_words": words,
            "nsfw": bool(model.get("nsfw")), "text": json.dumps(data.get("images") or [])[:400_000]}


def pretty_name(stem, title=""):
    text = title or stem
    text = re.sub(r"(?i)[-_ ]*(krea[-_ ]?2|krea|lora|_?v\d+(\.\d+)*|epoch[-_ ]?\d+|step\d+|\d{6,})", " ", text)
    text = re.sub(r"[-_]+", " ", text).strip()
    return (text[:1].upper() + text[1:])[:40] if text else stem[:40]


def slug(name):
    text = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    if not text:
        raise LoraError("Give it a name with letters or numbers.")
    return text[:40]


def _builtin_ids():
    import maeve_picture_studio as studio

    return {key for key, *_ in studio.BUILTIN_ADDONS} | {"cutifier"}


def custom_addons():
    """Add-ons installed with this tool: [{id, name, file, mode, strength, trigger, title, ...}]."""
    found = []
    for path in sorted(ADDONS.glob("*.json")) if ADDONS.is_dir() else []:
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if item.get("file") and item.get("name"):
            item["id"] = path.stem
            item["mode"] = item.get("mode") if item.get("mode") in ("toggle", "slider") else "slider"
            item["strength"] = round(min(2.0, max(0.0, float(item.get("strength", 0.8)))), 2)
            found.append(item)
    return found


def _copy_in(source):
    """Copy into the loras folder (or reuse an identical copy already there). Returns (file name, sha256)."""
    folder = _loras_dir()
    folder.mkdir(parents=True, exist_ok=True)
    digest = sha256(source)
    target = folder / source.name
    if target.is_file() and target.resolve() == source.resolve():
        return target.name, digest
    number = 2
    while target.is_file() and sha256(target) != digest:  # a different file has that name: don't overwrite it
        target = folder / f"{source.stem}-{number}{source.suffix}"
        number += 1
    if not target.is_file():
        partial = target.with_suffix(".partial")
        shutil.copyfile(source, partial)
        if sha256(partial) != digest:
            partial.unlink(missing_ok=True)
            raise LoraError("The copy didn't match the original (disk problem?). Nothing was installed.")
        partial.replace(target)
    return target.name, digest


def install(source, mode="slider", name="", strength=None, trigger=None, recipe="", online=True):
    """Install a LoRA file. mode: toggle (Yes/No at a fixed strength), slider (Yes/No + strength slider) or style.
    trigger None = work it out (file, then Civitai when online); '' = none. Returns a dict with a 'message'."""
    source = Path(source)
    if mode not in MODES:
        raise LoraError("Pick toggle, slider, style or character.")
    info = inspect(source)
    check_usable(info)
    file, digest = _copy_in(source)
    found_online = online_lookup(digest) if online else {}
    if trigger is None:
        trigger = info["trigger"]
        if not trigger and found_online.get("trained_words"):
            trigger = found_online["trained_words"][0]
        word = info.get("output_name") or ""
        if not trigger and word and re.fullmatch(r"\w{6,}", word) and \
                re.search(rf"(?<!\w){re.escape(word)}(?!\w)", found_online.get("text", "")):
            trigger = word  # the creator's own sample prompts use it
    trigger = str(trigger or "").strip()[:120]
    name = (str(name).strip() or pretty_name(Path(file).stem))[:40]
    item_id = slug(name)
    if mode == "character":
        trigger = trigger or name  # like some character LoRAs: no trigger in the file, the name starts the prompt
    if strength is None:
        strength = 1.0 if mode in ("toggle", "character") else 0.8
    strength = round(min(2.0, max(0.0, float(strength))), 2)
    notes = (f"{info['trainer'] or 'unknown trainer'}, rank {info['rank']}, {info['layers']} layers "
             f"({int(info['matched'] * 100)}% match Krea 2)"
             + (f", {info['images']} training images" if info["images"] else "")
             + (f". Civitai: {found_online['name']}" if found_online.get("name") else ""))
    record = {"name": name, "file": file, "strength": strength, "trigger": trigger, "sha256": digest,
              "source": str(source), "added": datetime.now().isoformat(timespec="seconds"), "notes": notes}
    if mode == "style":
        import maeve_styles

        if maeve_styles.load(name) and (maeve_styles.load(name) or {}).get("lora") not in (None, "", file):
            raise LoraError(f"There's already a style called {name} with a different LoRA. Pick another name.")
        style = maeve_styles.load(name) or {"name": name, "examples": []}
        style.update(recipe=recipe or style.get("recipe", ""), lora=file, lora_strength=strength, trigger=trigger,
                     notes=notes, source=str(source), updated=record["added"])
        maeve_styles.save(style)
        where = "a style in every style picker (chat, Recreate, Studio, phone)"
    elif mode == "character":
        item_id = _save_character(item_id, record)
        where = "a character in Studio Pictures' Character picker (PC and phone)"
    else:
        if item_id in _builtin_ids():
            raise LoraError(f"{name} is already one of Maeve's built-in add-ons. Pick another name.")
        record.update(mode=mode, title=f"The {name} LoRA. Off unless you pick Yes."
                      + (f" Yes = {strength:.2f}." if mode == "toggle" else ""))
        ADDONS.mkdir(parents=True, exist_ok=True)
        (ADDONS / f"{item_id}.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n",
                                                encoding="utf-8")
        where = ("a Yes/No add-on (Yes = %.2f)" % strength if mode == "toggle"
                 else "a Yes/No add-on with a strength slider (starts at %.2f)" % strength)
        where += " in Studio Pictures, on the PC and the phone"
    if source.parent.resolve() == INBOX.resolve() and (_loras_dir() / file).is_file():
        source.unlink(missing_ok=True)  # the uploaded copy; the installed one stays
    message = (f"Installed {name} as {where}. "
               + (f"Trigger word: \"{trigger}\" (starts the prompt when {name} is picked). " if mode == "character"
                  else f"Trigger word: \"{trigger}\" (added to the prompt when it's on). " if trigger
                  else "No trigger word in the file, so none is added. ")
               + f"Checked: Krea 2 LoRA, {notes}.")
    return {"id": item_id, "name": name, "file": file, "mode": mode, "strength": strength, "trigger": trigger,
            "message": message}


def _save_character(item_id, record):
    """Write custom/characters/<id>.json in Studio Train's format, so all_characters() lists it like the others."""
    import maeve_lora_trainer as trainer
    import maeve_picture_studio as pictures

    for key, name, _, _ in pictures.all_characters():
        if pictures.character_file(key) == record["file"]:
            raise LoraError(f"That LoRA is already the character {name} in the picker.")
        if key == item_id:
            raise LoraError(f"There's already a character called {name}. Pick another name.")
    record = {"id": item_id, **record}
    trainer.CHARACTERS.mkdir(parents=True, exist_ok=True)
    (trainer.CHARACTERS / f"{item_id}.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n",
                                                        encoding="utf-8")
    return item_id


def remove(name_or_id):
    """Take an add-on out of the pickers (its JSON moves to backups/removed-addons; the LoRA file stays)."""
    wanted = slug(name_or_id)
    for item in custom_addons():
        if item["id"] == wanted or slug(item["name"]) == wanted:
            REMOVED.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.move(str(ADDONS / f"{item['id']}.json"), str(REMOVED / f"{item['id']}-{stamp}.json"))
            return f"Removed the {item['name']} add-on from the pickers (its LoRA file is still installed)."
    raise LoraError(f"No add-on called {name_or_id}.")


# ----- finding a file from chat words -----

STOP = {"the", "a", "an", "my", "lora", "loras", "install", "add", "please", "from", "downloads", "download", "in",
        "as", "to", "it", "this", "one", "file", "with", "yes", "no", "or", "and", "at", "being", "toggle", "slider",
        "switch", "style", "strength", "maeve", "can", "you", "new", "called", "named", "name"}


def search_folders():
    home = Path.home()
    return [home / "Downloads", home / "Desktop", INBOX, ROOT / "downloads"]


def find_file(query):
    """A .safetensors path from a full path, a file name, or words like 'direct flash' (Downloads, Desktop...)."""
    query = str(query).strip().strip('"')
    if query and Path(query).is_file():
        return Path(query)
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in STOP]
    if not words:
        raise LoraError("Which LoRA file? Give its name or path.")
    joined = "".join(words)
    best, score = None, 0
    for folder in search_folders():
        if not folder.is_dir():
            continue
        for path in folder.glob("*.safetensors"):
            flat = re.sub(r"[^a-z0-9]", "", path.stem.lower())
            points = (3 if joined in flat else 0) + sum(1 for w in words if w in flat)
            if points > score or (points == score and best and path.stat().st_mtime > best.stat().st_mtime):
                best, score = path, points
    if best is None or score < max(1, len(words) // 2 + (len(words) > 1)):
        raise LoraError(f"I couldn't find a .safetensors file matching \"{query}\" in Downloads or Desktop.")
    return best


def parse_request(text):
    """Chat words -> (file words, mode, name, strength, trigger) or None if it isn't a LoRA install request.
    'install the direct flash lora as a yes/no, yes = 1.0' / '/lora add tooncore as style name Toon Core 0.8'."""
    low = text.strip()
    if not re.search(r"(?i)^(?:(?:hey|hi|ok|okay|maeve)[,!]?\s+)*(?:(?:can|could|would|will) you\s+|please\s+)*"
                     r"(?:install|add)\b.*\blora\b|^/lora\s+add\b", low):
        return None
    mode = "style" if re.search(r"(?i)\bas (a |my )?style\b|\bstyle\b", low) else \
        "toggle" if re.search(r"(?i)yes\s*(/|or)\s*no|\btoggle\b|\bswitch\b|\bon\s*/\s*off\b|\bfixed\b", low) else "slider"
    if re.search(r"(?i)\bslider\b", low):
        mode = "slider"
    strength = None
    match = re.search(r"(?i)(?:yes\s*(?:being|=|is|at)\s*|strength\s*(?:of|=|at)?\s*|\bat\s+)([0-2](?:\.\d+)?)\b", low)
    if match:
        strength = float(match.group(1))
    name = ""
    match = re.search(r"(?i)\b(?:called|named|name)\s+\"?([^\",.;]+?)\"?(?=\s+(?:as|at|with|trigger|strength)\b|[,.;]|$)", low)
    if match:
        name = match.group(1).strip()
    trigger = None
    match = re.search(r"(?i)\btrigger(?: word)?\s*(?:is|=|:)?\s*\"?([^\",;]+?)\"?(?=\s+(?:as|at|with|name|called)\b|[,;]|$)", low)
    if match:
        trigger = "" if match.group(1).strip().lower() in ("none", "no") else match.group(1).strip()
    words = re.sub(r"(?i)^/lora\s+add\s+", "", low) if low.lower().startswith("/lora") else \
        re.sub(r"(?i)^.*?\b(?:install|add)\b", "", low, count=1)
    words = re.split(r"(?i)\b(?:as|called|named|name|trigger|with|at|yes|strength)\b|[,;]", words)[0]
    words = re.sub(r"(?i)\b(can you|please|install|add|lora|the|my|from|downloads)\b", " ", words)
    return {"query": words.strip(), "mode": mode, "name": name, "strength": strength, "trigger": trigger}


def chat(text, online=True):
    """Answer a chat request about LoRAs (install / remove / list). Returns text, or None if it isn't one."""
    line = text.strip()
    low = line.lower()
    if low in ("/lora", "/loras", "/lora list", "/addons"):
        items = custom_addons()
        if not items:
            return ("No added LoRAs yet. Drop one on Studio Pictures → \"Add a LoRA\", or say "
                    "\"install the <name> LoRA as a yes/no at 1.0\" (or as a slider, or as a style).")
        return "\n".join(f"{i['name']}: {'Yes/No at %.2f' % i['strength'] if i['mode'] == 'toggle' else 'slider, starts %.2f' % i['strength']}"
                         + (f", trigger \"{i['trigger']}\"" if i.get("trigger") else "") for i in items)
    match = re.match(r"(?i)^/lora\s+remove\s+(.+)$", line)
    if match:
        try:
            return remove(match.group(1))
        except LoraError as error:
            return str(error)
    request = parse_request(line)
    if request is None:
        return None if not low.startswith("/lora") else (
            "Use /lora add <file or words> [as toggle|slider|style] [at 1.0] [name X] [trigger word], "
            "/lora remove <name>, or /lora to list.")
    try:
        path = find_file(request["query"])
        result = install(path, mode=request["mode"], name=request["name"], strength=request["strength"],
                         trigger=request["trigger"], online=online)
    except LoraError as error:
        return str(error)
    except OSError as error:
        return f"I couldn't install it: {error}"
    return result["message"] + " Open Studio Pictures (or reopen it) to see it."
