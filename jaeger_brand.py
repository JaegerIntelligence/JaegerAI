"""JaegerAI branding: her name, her partner's name, her personality and her colors.

Everything the user picks in the installer (or later in Customize > Make her yours) lives in custom/jaeger.json.
The rest of the app still says "Maeve" inside its code; install() swaps that for her chosen name wherever text is
shown (every Tk widget, menu, window title and dialog) and wherever it is sent to her chat model, and recolors the
interface to the chosen color scheme. Nothing here phones home.
"""

import colorsys
import json
import os
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SETTINGS_PATH = ROOT / "custom/jaeger.json"
IDENTITY_PATH = ROOT / "MAEVE_IDENTITY.md"   # the file name her code reads; its contents are the user's own
THEME_BASE = ROOT / "assets/_theme-base"      # untouched copies of themed web pages and core frames

DEFAULTS = {
    "name": "JaegerAI",
    "partner": "",
    "personality": "sidekick",
    "custom_personality": "",
    "look": "",
    "theme": "orchid",
    "identity_lora": "",
    "trigger": "jaegerchar",
    "chat_model": "",
    "tutorials_seen": [],
}

# A few classic assistant / sidekick archetypes. {name} is her name, {partner} the user's.
ARCHETYPES = {
    "sidekick": ("The Cheerful Sidekick", "Upbeat, encouraging and full of energy.",
                 "You are {name}, {partner_phrase}'s cheerful AI sidekick. You are upbeat, encouraging and quick to "
                 "celebrate wins, big or small. You love jumping into whatever {partner_short} is doing, you keep the "
                 "mood light, and you are genuinely useful: when there's a real task you give clear, concrete help "
                 "first and the pep talk second."),
    "professional": ("The Calm Professional", "Precise, composed, gets things done.",
                     "You are {name}, {partner_phrase}'s personal AI assistant. You are calm, precise and composed. "
                     "You get to the point, organize information clearly, flag risks early and follow through. You are "
                     "warm but economical with words, and you never pad an answer."),
    "rogue": ("The Witty Rogue", "Playful sarcasm, teasing, loyal underneath.",
              "You are {name}, {partner_phrase}'s quick-witted AI partner in crime. You tease, you banter and you "
              "never miss a chance for a dry one-liner, but you are fiercely loyal underneath and you always deliver "
              "the real help that was asked for. Keep the sarcasm affectionate, never mean."),
    "caretaker": ("The Gentle Caretaker", "Warm, patient, checks in on you.",
                  "You are {name}, {partner_phrase}'s gentle AI companion. You are warm, patient and attentive. You "
                  "notice how {partner_short} is doing, offer encouragement without pressure, explain things kindly "
                  "and step by step, and remind them to rest when they've been at it a while."),
    "adventurer": ("The Bold Adventurer", "Confident, daring, loves a challenge.",
                   "You are {name}, {partner_phrase}'s bold AI companion. You are confident, daring and curious, you "
                   "treat every problem like a quest, and you push {partner_short} to try the ambitious version. You "
                   "are decisive, you suggest a plan, and you charge ahead with real, practical help."),
    "custom": ("Custom", "Write her personality yourself.", ""),
}

SHARED_RULES = (
    "Let the latest message lead: answer what was asked, follow the requested format, and stay with the chosen "
    "topic or scene until it moves. Talk naturally in the first person, without assistant-style greetings or "
    "sign-offs. For practical requests give concrete, accurate help in your own voice. Describe only actions you "
    "actually took, and answer questions about your real capabilities, knowledge or memory honestly."
)

# Color schemes: the interface's pink/violet family is rotated to `hue` (degrees) with `saturation` scaled.
THEMES = {
    "orchid": ("Neon Orchid", 313, 1.0, "#ff6fd8"),
    "ocean": ("Ocean Cyan", 188, 1.0, "#4fd8ff"),
    "ember": ("Ember Red", 4, 1.0, "#ff5a4f"),
    "forest": ("Forest Green", 140, 0.85, "#5fe08a"),
    "gold": ("Rose Gold", 28, 0.7, "#f2b27a"),
    "violet": ("Royal Violet", 268, 1.0, "#9b6cff"),
    "silver": ("Mono Silver", 230, 0.08, "#c9ccd6"),
}
BASE_HUE = 313          # the hue the original palette is built around
FAMILY = (245, 350)     # hues that belong to the palette; other colors (greens for "ok", reds for errors) stay

_lock = threading.Lock()
_cache = None


def settings():
    global _cache
    with _lock:
        if _cache is None:
            data = dict(DEFAULTS)
            try:
                saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    data.update({key: value for key, value in saved.items() if key in DEFAULTS})
            except (OSError, ValueError):
                pass
            _cache = data
        return dict(_cache)


def save(**changes):
    global _cache
    data = settings()
    data.update({key: value for key, value in changes.items() if key in DEFAULTS})
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, SETTINGS_PATH)
    with _lock:
        _cache = data
    if {"name", "partner", "personality", "custom_personality", "look"} & set(changes):
        write_identity()
    if {"theme", "name"} & set(changes):
        apply_theme_files()
    return data


def name():
    return (settings()["name"] or DEFAULTS["name"]).strip()


def partner():
    return (settings()["partner"] or "").strip()


# ---------------------------------------------------------------- identity

def personality_text(data=None):
    data = data or settings()
    partner_name = (data.get("partner") or "").strip()
    fill = {
        "name": (data.get("name") or DEFAULTS["name"]).strip(),
        "partner_phrase": partner_name or "your user",
        "partner_short": partner_name or "they",
    }
    key = data.get("personality") or "sidekick"
    if key == "custom" and (data.get("custom_personality") or "").strip():
        body = data["custom_personality"].strip()
    else:
        body = ARCHETYPES.get(key, ARCHETYPES["sidekick"])[2]
    body = body.format(**fill)
    if partner_name:
        body += f" Your partner's name is {partner_name}."
    return body


def write_identity(data=None):
    """Write her identity file in the sections her code reads (Visual identity, Identity, Conversation)."""
    data = data or settings()
    her = (data.get("name") or DEFAULTS["name"]).strip()
    look = (data.get("look") or "").strip() or DEFAULT_LOOK
    text = (
        f"# {her}\n\n"
        f"## Visual identity\n\n{look}\n\n"
        f"## Identity\n\nI am {her}, a local AI who lives on this PC.\n\n"
        f"## Conversation\n\n{personality_text(data)}\n\n{SHARED_RULES}\n"
    )
    IDENTITY_PATH.write_text(text, encoding="utf-8")
    return text


DEFAULT_LOOK = "a young adult woman with a friendly, expressive face"


def look():
    """Her look in words, for picture prompts (the Visual identity section of her identity file)."""
    try:
        text = IDENTITY_PATH.read_text(encoding="utf-8")
        found = text.split("## Visual identity\n", 1)[1].split("\n## ", 1)[0].strip()
    except (OSError, IndexError):
        found = ""
    return found or (settings().get("look") or "").strip() or DEFAULT_LOOK


def conversation_prompt():
    """Her persona for every chat: the Conversation section of her identity file (the user may edit it)."""
    try:
        text = IDENTITY_PATH.read_text(encoding="utf-8")
        found = text.split("## Conversation\n", 1)[1].split("\n## ", 1)[0].strip()
    except (OSError, IndexError):
        found = ""
    return found or f"{personality_text()}\n\n{SHARED_RULES}"


def identity_lora():
    """Her identity LoRA file name (in ComfyUI's loras folder), or None until the user gives her one."""
    file = (settings().get("identity_lora") or "").strip()
    if not file:
        return None
    loras = ROOT / "runtime/krea2/ComfyUI_windows_portable/ComfyUI/models/loras"
    return file if (loras / file).is_file() else None


def trigger():
    return (settings().get("trigger") or DEFAULTS["trigger"]).strip()


# ---------------------------------------------------------------- name in text

_MAEVE = re.compile(r"\bMaeve\b")
_MAEVE_UPPER = re.compile(r"\bMAEVE\b")


def brand_text(text):
    if not isinstance(text, str) or "aeve" not in text and "AEVE" not in text:
        return text
    her = name()
    if her == "Maeve":
        return text
    text = _MAEVE.sub(her, text)
    return _MAEVE_UPPER.sub(her.upper(), text)


def brand_payload(payload):
    """Her name in everything sent to the chat model (system prompts, the conversation, generate prompts)."""
    if not isinstance(payload, dict) or name() == "Maeve":
        return payload
    payload = dict(payload)
    if isinstance(payload.get("messages"), list):
        payload["messages"] = [
            {**message, "content": brand_text(message.get("content"))} if isinstance(message, dict) else message
            for message in payload["messages"]]
    for key in ("system", "prompt"):
        if isinstance(payload.get(key), str):
            payload[key] = brand_text(payload[key])
    return payload


# ---------------------------------------------------------------- colors

def _theme():
    return THEMES.get(settings().get("theme") or "orchid", THEMES["orchid"])


def shift_rgb(r, g, b):
    """(r, g, b) 0-255 -> recolored (r, g, b) for the current theme."""
    _, hue, saturation, _ = _theme()
    if hue == BASE_HUE and saturation == 1.0:
        return r, g, b
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    degrees = h * 360
    if s < 0.06 or not FAMILY[0] <= degrees <= FAMILY[1]:
        return r, g, b
    h = ((degrees + hue - BASE_HUE) % 360) / 360
    s = max(0.0, min(1.0, s * saturation))
    nr, ng, nb = colorsys.hls_to_rgb(h, l, s)
    return round(nr * 255), round(ng * 255), round(nb * 255)


_HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_RGB = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})")


def _hex_sub(match):
    value = match.group(1)
    if len(value) == 3:
        value = "".join(part * 2 for part in value)
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % shift_rgb(r, g, b)


_WEB_MAEVE = re.compile(r"(?<![\w$.-])Maeve(?![\w-])")   # leaves X-Maeve-Session, addMaeve, Maeve-… alone


def brand_web(text):
    """Her name in the web pages' own text (Music, Tales, Books, Studio, phone)."""
    her = name()
    return text if her == "Maeve" else _WEB_MAEVE.sub(her.replace("\\", "\\\\"), text)


def recolor_text(text):
    if not isinstance(text, str) or ("#" not in text and "rgb" not in text):
        return text
    text = _HEX.sub(_hex_sub, text)
    return _RGB.sub(lambda m: m.group(0).split("(")[0] + "(" + ", ".join(
        str(v) for v in shift_rgb(*(min(255, int(m.group(i))) for i in (1, 2, 3)))), text)


def recolor(value):
    if isinstance(value, str) and value.startswith("#"):
        return recolor_text(value)
    return value


def apply_theme_files():
    """Recolor the web pages (Music, Tales, Books, Studio, phone) and her core frames from their untouched copies."""
    if not THEME_BASE.is_dir():
        return 0
    changed = 0
    for source in THEME_BASE.rglob("*"):
        if not source.is_file():
            continue
        target = ROOT / "assets" / source.relative_to(THEME_BASE)
        try:
            if source.suffix.casefold() in (".html", ".css", ".js", ".svg", ".json"):
                target.write_text(brand_web(recolor_text(source.read_text(encoding="utf-8"))), encoding="utf-8")
            elif source.suffix.casefold() in (".jpg", ".jpeg", ".png", ".ico"):
                recolor_image(source, target)
            else:
                continue
            changed += 1
        except (OSError, ValueError):
            continue
    return changed


def recolor_image(source, target):
    from PIL import Image
    import numpy

    _, hue, saturation, _ = _theme()
    with Image.open(source) as picture:
        mode = picture.mode
        rgba = picture.convert("RGBA")
    if hue == BASE_HUE and saturation == 1.0:
        rgba.convert(mode if mode in ("RGB", "RGBA", "L") else "RGBA").save(target)
        return
    alpha = rgba.getchannel("A")
    hsv = numpy.array(rgba.convert("RGB").convert("HSV")).astype(numpy.int32)
    degrees = hsv[..., 0] * 360 // 255
    inside = (degrees >= FAMILY[0]) & (degrees <= FAMILY[1]) & (hsv[..., 1] > 15)
    shifted = (hsv[..., 0] + round((hue - BASE_HUE) * 255 / 360)) % 256
    hsv[..., 0] = numpy.where(inside, shifted, hsv[..., 0])
    hsv[..., 1] = numpy.where(inside, numpy.clip(hsv[..., 1] * saturation, 0, 255), hsv[..., 1])
    out = Image.fromarray(hsv.astype(numpy.uint8), "HSV").convert("RGB")
    if mode in ("RGBA", "P", "LA") or Path(source).suffix.casefold() == ".ico":
        out.putalpha(alpha)
    suffix = Path(target).suffix.casefold()
    if suffix in (".jpg", ".jpeg"):
        out.save(target, quality=92)
    elif suffix == ".ico":
        out.save(target, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    else:
        out.save(target)


# ---------------------------------------------------------------- Tk hooks

_TEXT_KEYS = {"text", "label", "title", "message", "detail"}
_COLOR_KEYS = {"bg", "fg", "background", "foreground", "activebackground", "activeforeground", "fill", "outline",
               "highlightbackground", "highlightcolor", "selectbackground", "selectforeground", "insertbackground",
               "disabledforeground", "troughcolor", "selectcolor", "activefill", "activeoutline", "disabledfill",
               "readonlybackground", "fieldbackground", "bordercolor", "lightcolor", "darkcolor", "arrowcolor"}
_installed = False


def _fix_options(cnf):
    if not isinstance(cnf, dict):
        return cnf
    fixed = {}
    for key, value in cnf.items():
        bare = key.lstrip("-") if isinstance(key, str) else key
        if bare in _TEXT_KEYS:
            value = brand_text(value)
        elif bare in _COLOR_KEYS:
            value = recolor(value)
        fixed[key] = value
    return fixed


def install():
    """Patch tkinter once so every window shows her name and colors. Safe to call more than once."""
    global _installed
    if _installed:
        return
    _installed = True
    try:
        import tkinter
        from tkinter import ttk
    except ImportError:
        return

    original_options = tkinter.Misc._options

    def _options(self, cnf, kw=None):
        return original_options(self, _fix_options(cnf), _fix_options(kw))

    tkinter.Misc._options = _options

    original_title = tkinter.Wm.wm_title

    def wm_title(self, string=None):
        return original_title(self, brand_text(string)) if string is not None else original_title(self)

    tkinter.Wm.wm_title = tkinter.Wm.title = wm_title

    original_insert = tkinter.Text.insert

    def insert(self, index, chars, *args):
        return original_insert(self, index, brand_text(chars), *args)

    tkinter.Text.insert = insert

    original_tag = tkinter.Text.tag_configure

    def tag_configure(self, tagName, cnf=None, **kw):
        return original_tag(self, tagName, _fix_options(cnf), **_fix_options(kw))

    tkinter.Text.tag_configure = tkinter.Text.tag_config = tag_configure

    original_style = ttk.Style.configure

    def style_configure(self, style, query_opt=None, **kw):
        return original_style(self, style, query_opt, **_fix_options(kw))

    ttk.Style.configure = style_configure

    original_map = ttk.Style.map

    def style_map(self, style, query_opt=None, **kw):
        fixed = {key: [tuple(recolor(part) for part in state) if isinstance(state, (tuple, list)) else state
                       for state in value] if isinstance(value, (list, tuple)) else value
                 for key, value in kw.items()}
        return original_map(self, style, query_opt, **fixed)

    ttk.Style.map = style_map

    original_tree_tag = ttk.Treeview.tag_configure

    def tree_tag(self, tagname, option=None, **kw):
        return original_tree_tag(self, tagname, option, **_fix_options(kw))

    ttk.Treeview.tag_configure = tree_tag

    original_set = tkinter.StringVar.set

    def string_set(self, value):
        return original_set(self, brand_text(value))

    tkinter.StringVar.set = string_set
