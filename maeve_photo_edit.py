"""Quick picture edits by chat: "make this darker", "remove the background", "upscale 2x", "black and white",
"rotate it left", "crop it square". Everything runs on this PC with free local tools:

- light, colour, rotate, flip, crop, sharpen, blur and the like: Pillow, exactly, with no redrawing;
- background removal: rembg with the U2-Net model the 3D Studio already has (runtime/hunyuan3d);
- upscaling: Real-ESRGAN 2x/4x (runtime/models/upscalers) run with ComfyUI's Python and its spandrel package.

The original is never changed: each result is a new PNG in the profile's picture folder, under edits/.
Changing one thing inside a picture ("make the mug red") or a restyle is maeve_edits, not this.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
UPSCALERS = ROOT / "runtime/models/upscalers"
UPSCALE_MODELS = {2: "RealESRGAN_x2plus.pth", 4: "RealESRGAN_x4plus.pth"}
UPSCALE_PYTHON = ROOT / "runtime/krea2/ComfyUI_windows_portable/python_embeded/python.exe"
UPSCALE_WORKER = ROOT / "tools/photo_upscale.py"
CUTOUT_PYTHON = ROOT / "runtime/hunyuan3d/venv/Scripts/python.exe"
CUTOUT_WORKER = ROOT / "tools/photo_cutout.py"
CUTOUT_MODELS = ROOT / "runtime/hunyuan3d/models/u2net"
MAX_SIDE = 8192  # the largest side an upscale may reach
EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")


def _pil():
    try:
        import maeve_pictures

        maeve_pictures._pillow()  # Pillow lives in the AI Toolkit's packages
    except ImportError:
        pass
    from PIL import Image

    return Image


class PhotoEditError(RuntimeError):
    pass


# ---- Understanding the request

COLOURS = {"white": (255, 255, 255), "black": (0, 0, 0), "grey": (128, 128, 128), "gray": (128, 128, 128),
           "green": (0, 177, 64), "blue": (0, 71, 187), "red": (200, 16, 46), "pink": (255, 182, 193),
           "purple": (106, 13, 173), "yellow": (255, 221, 0), "beige": (232, 220, 202), "cream": (255, 248, 231)}
_C = "|".join(COLOURS)
_BG = r"(?:back ?ground|bg)"
_PIC = r"(?:it|this|that|her|him|them|the (?:picture|photo|image|pic|one))"
SMALL = re.compile(r"\b(?:slightly|a (?:little|tiny|tad|touch)(?: bit)?|a bit|a touch|somewhat|subtly|bit|tad|"
                   r"little)\b", re.I)
LARGE = re.compile(r"\b(?:a lot|lots|much|way|really|very|super|heavily|a ton|significantly|extremely|"
                   r"dramatically|tons|lot)\b", re.I)


def _level(text, start, end):
    window = text[max(0, start - 30):min(len(text), end + 15)]
    if SMALL.search(window):
        return 0.5
    if LARGE.search(window):
        return 2.0
    return 1.0


def _background(match, text):
    colour = re.search(rf"\b({_C})\b", match.group(0), re.I)
    return {"op": "background", "fill": colour.group(1).lower() if colour else None}


def _upscale(match, text):
    found = re.search(r"\b([234])\s*x\b|\bx\s*([234])\b|\bby\s+([234])\b|\b(double|two|triple|three|quadruple|four)\b|"
                      r"\b([234])\s*times\b", text, re.I)
    factor = 2
    if found:
        word = next(group for group in found.groups() if group)
        factor = {"double": 2, "two": 2, "triple": 3, "three": 3, "quadruple": 4, "four": 4}.get(word.lower()) \
            or int(word)
    return {"op": "upscale", "factor": factor}


def _rotate(match, text):
    degrees, direction = match.group("deg"), (match.group("dir") or "").lower().replace("-", "")
    if match.group("upside"):
        return {"op": "rotate", "degrees": 180}
    if not degrees and not direction and match.group("verb").lower() != "rotate":
        return None  # "turn it into black and white" is not a rotation
    angle = int(degrees) if degrees else 90
    if direction in ("around",):
        angle = 180
    clockwise = direction not in ("left", "counterclockwise", "anticlockwise", "ccw")
    return {"op": "rotate", "degrees": -angle if clockwise else angle}


def _flip(match, text):
    which = (match.group("how") or "").lower()
    return {"op": "flip", "vertical": which in ("vertically", "upside down", "top to bottom")}


def _crop(match, text):
    words = match.group(0).lower()
    found = re.search(r"(\d+)\s*[:x×/]\s*(\d+)", words)
    if found:
        ratio = (int(found.group(1)), int(found.group(2)))
    elif "portrait" in words:
        ratio = (4, 5)
    elif "widescreen" in words:
        ratio = (16, 9)
    elif "landscape" in words:
        ratio = (3, 2)
    else:
        ratio = (1, 1)
    if not all(ratio) or max(ratio) / min(ratio) > 8:
        return None
    return {"op": "crop", "ratio": list(ratio)}


def _simple(op, sign=1):
    return lambda match, text: {"op": op, "amount": sign * _level(text, match.start(), match.end())}


def _plain(op, **extra):
    return lambda match, text: {"op": op, **extra}


RULES = [
    (rf"\b(?:remove|delete|erase|cut out|get rid of|take out|take away|lose|clear|drop)\s+(?:the |its |that |this )?"
     rf"{_BG}(?:\s+(?:and|,)?\s*(?:make|put|replace)?\s*(?:it|that)?\s*(?:on|with|to)?\s*(?:a |an )?(?:plain |solid )?"
     rf"(?:{_C})(?:\s+(?:one|{_BG}))?)?"
     rf"|\b(?:{_PIC}\s+)?(?:with |on |to )?(?:a |an )?(?:transparent|no|clear|see-?through)\s+{_BG}"
     rf"|\bcut\s+(?:{_PIC}\s+)?out\b"
     rf"|\b(?:replace|swap|change|make)\s+(?:the )?{_BG}\s+(?:with |to |into )?(?:a |an )?(?:plain |solid )?(?:{_C})\b"
     rf"(?:\s+(?:one|{_BG}))?"
     rf"|\b(?:put\s+(?:{_PIC}\s+)?)?(?:on|onto)\s+(?:a |an )?(?:plain |solid )?(?:{_C})\s+{_BG}"
     rf"|\b(?:a |an )?(?:plain |solid )?(?:{_C})\s+{_BG}\s+instead\b", _background),
    (r"\b(?:[234]\s*x|x\s*[234])\s+(?:upscale|bigger|larger|res(?:olution)?)\b", _upscale),
    (r"\b(?:upscale[ds]?|up-?res|enlarge|super-?res(?:olution)?|higher[- ]res(?:olution)?|hi-?res|"
     r"(?:more|increase|boost|raise)\s+(?:the\s+)?resolution|bigger|larger|double the (?:size|resolution|res))\b"
     r"(?:\s+" + _PIC + r"?)?(?:\s*(?:by\s+|to\s+)?(?:[234]\s*x|x\s*[234]|[234]\s*times|[234]|double|two|triple|three|quadruple|four)\b)?", _upscale),
    (r"\b(?:vignette|darken(?:ed)? (?:the )?(?:edges|corners)|dark (?:edges|corners))\b", _simple("vignette")),
    (r"\b(?:invert(?:ed)?(?: the)?(?: colou?rs?)?|negative)\b", _plain("invert")),
    (r"\b(?:black\s*(?:and|&|n)\s*white|b\s*&\s*w|b/w|gr[ae]y ?scale|monochrome|no colou?rs?|colou?rless)\b",
     _plain("grayscale")),
    (r"\b(?:sepia|vintage|old-?timey|old photo)\b(?: look| tones?| style)?", _plain("sepia")),
    (r"\b(?:less|lower|reduce|decrease|lower the|reduce the|decrease the|soften the)\s+contrast\b|\bflatter\b",
     _simple("contrast", -1)),
    (r"\b(?:more|higher|increase|boost|add|up|raise)\s+(?:the\s+)?contrast\b|\bpunchier\b|\bcontrastier\b"
     r"|\bcontrast\s+(?:up|higher|boost(?:ed)?)\b", _simple("contrast")),
    (r"\b(?:less|lower|reduce)\s+(?:the\s+)?(?:saturat(?:ed|ion)|vivid|vibrant|colou?rful|colou?rs?|intense)\b"
     r"|\bdesaturate[ds]?\b|\bmuted(?: colou?rs?)?\b|\bmute the colou?rs?\b|\bwashed[- ]out\b|\bfaded\b"
     r"|\btone down the colou?rs?\b", _simple("saturation", -1)),
    (r"\b(?:more|increase|boost|raise|up)\s+(?:the\s+)?(?:saturat(?:ed|ion)|vivid|vibrant|colou?rful|colou?rs?|"
     r"vibrance)\b|\bvivid\b|\bvibrant\b|\bsaturate[ds]?\b|\bboost (?:the )?colou?rs?\b|\bcolou?rs? pop\b|"
     r"\bmake (?:the )?colou?rs? pop\b|\bpop(?:pier)?\b|\bcolou?rfull?er\b", _simple("saturation")),
    (r"\b(?:darker|darken(?:ed)?|dimmer|dim|less bright|lower (?:the )?(?:brightness|exposure)|"
     r"under-?expose[d]?|moodier)\b", _simple("brightness", -1)),
    (r"\b(?:brighter|brighten(?:ed)?|lighter|lighten(?:ed)?|less dark|more light|more bright|"
     r"(?:raise|increase|boost|up) (?:the )?(?:brightness|exposure)|over-?expose[d]?)\b", _simple("brightness")),
    (r"\b(?:warm(?:er)? (?:tones?|colou?rs?|look|tint)|warmer|warm (?:it|this|that) up|more (?:orange|golden))\b",
     _simple("warmth")),
    (r"\b(?:cool(?:er)? (?:tones?|colou?rs?|look|tint)|cooler|colder|cool (?:it|this|that) down|more blue)\b",
     _simple("warmth", -1)),
    (r"\b(?:sharpen(?:ed)?|sharper|crisper|crispen|less blurry|unblur|de-?blur)\b", _simple("sharpen")),
    (r"\b(?:blur(?:red|rier|ry)?|soft focus|dreamy)\b(?: the whole thing| it)?", _simple("blur")),
    (r"\b(?P<verb>rotate|turn|spin)\b(?:\s+" + _PIC + r")?\s*(?:by\s+)?(?:(?P<deg>90|180|270|[1-9]\d?)\s*(?:degrees?|°)?"
     r"\s*)?(?:to the\s+)?(?P<dir>left|right|clockwise|counter-?clockwise|anti-?clockwise|ccw|cw|around)?"
     r"(?P<upside>\s*upside[- ]down)?", _rotate),
    (r"\b(?:flip|mirror)(?:ped)?\b(?:\s+" + _PIC + r")?(?:\s+(?P<how>horizontally|vertically|upside down|"
     r"left to right|sideways|top to bottom))?", _flip),
    (r"\bupside[- ]down\b", lambda match, text: {"op": "rotate", "degrees": 180}),
    (r"\bcrop(?:ped)?\b(?:\s+" + _PIC + r")?(?:\s+(?:in)?to)?(?:\s+(?:a|an))?\s+(?:square|portrait|landscape|widescreen|"
     r"\d+\s*[:x×/]\s*\d+)\b(?:\s+(?:shape|ratio|aspect(?: ratio)?|format))?|\bmake (?:" + _PIC + r" )?square\b",
     _crop),
    (r"\b(?:auto[- ]?(?:enhance|fix|correct|adjust|level|colou?r)s?|enhance(?: it| this| that)?|"
     r"fix (?:the )?(?:colou?rs?|lighting|exposure|white balance)|touch (?:it |this |that )?up|"
     r"improve (?:it|this|that|the (?:colou?rs?|look|lighting))|clean (?:it |this )?up)\b", _plain("auto")),
]
RULES = [(re.compile(pattern, re.I), build) for pattern, build in RULES]

FILLER = set("""
a an the it its it's this that these those them one ones picture pictures photo photos image images pic pics
make made turn do please pls plz can could would you will maeve hey hi ok okay just and also then but now
little lot bit tad touch slightly somewhat much way really very super more less too so some of for to by in into
with on me my i i'd id want like need let's lets try give get go same version copy again thanks thank ty
x times degrees percent look tone tones colors colours color colour overall and/or bit, whole thing edit quick quickly instead as well please. shot
""".split())


def parse(text, *, strict=True):
    """The quick edits a request asks for, as a list of steps, or None when it asks for anything else.
    strict: every word must be part of an edit or filler (so "make the sky darker" is left to the AI editor)."""
    text = " ".join((text or "").split())
    if not text or len(text) > 300 or text.startswith("/"):
        return None
    steps, taken = [], []
    for pattern, build in RULES:
        for match in pattern.finditer(text):
            if any(match.start() < end and start < match.end() for start, end in taken):
                continue
            step = build(match, text)
            if step is None:
                continue
            taken.append((match.start(), match.end()))
            steps.append((match.start(), step))
    if not steps:
        return None
    if strict:
        rest = list(text)
        for start, end in taken:
            rest[start:end] = " " * (end - start)
        words = re.findall(r"[a-z0-9][a-z0-9'/&]*", "".join(rest).lower())
        if any(word not in FILLER and not re.fullmatch(r"\d+x?|x\d+", word) for word in words):
            return None
    steps.sort(key=lambda item: item[0])
    seen, ordered = set(), []
    for _, step in steps:
        key = json.dumps(step, sort_keys=True)
        if key not in seen:
            seen.add(key)
            ordered.append(step)
    # Geometry, then light and colour, then upscale, then the cutout (so the upscaler never sees transparency).
    rank = {"rotate": 0, "flip": 0, "crop": 1, "upscale": 3, "background": 4}
    return sorted(ordered, key=lambda step: rank.get(step["op"], 2))


def describe(steps):
    """Plain words for what the steps did, e.g. "made it a bit darker and removed the background"."""
    def how(step, more, less):
        amount = step.get("amount", 1)
        size = "a bit " if abs(amount) < 1 else "a lot " if abs(amount) > 1 else ""
        return f"made it {size}{more if amount > 0 else less}"

    words = []
    for step in steps:
        op = step["op"]
        if op == "brightness":
            words.append(how(step, "brighter", "darker"))
        elif op == "contrast":
            words.append(how(step, "more contrasty", "softer in contrast"))
        elif op == "saturation":
            words.append(how(step, "more vivid", "more muted"))
        elif op == "warmth":
            words.append(how(step, "warmer", "cooler"))
        elif op == "sharpen":
            words.append(how(step, "sharper", "sharper"))
        elif op == "blur":
            words.append(how(step, "blurrier", "blurrier"))
        elif op == "vignette":
            words.append("darkened the edges")
        elif op == "grayscale":
            words.append("made it black and white")
        elif op == "sepia":
            words.append("gave it a sepia look")
        elif op == "invert":
            words.append("inverted the colours")
        elif op == "auto":
            words.append("auto-enhanced the light and colour")
        elif op == "rotate":
            degrees = step["degrees"]
            words.append("turned it upside down" if abs(degrees) == 180 else
                         f"rotated it {abs(degrees)}° {'clockwise' if degrees < 0 else 'counterclockwise'}")
        elif op == "flip":
            words.append("flipped it top to bottom" if step.get("vertical") else "mirrored it left to right")
        elif op == "crop":
            width, height = step["ratio"]
            words.append("cropped it square" if width == height else f"cropped it to {width}:{height}")
        elif op == "upscale":
            words.append(f"upscaled it {step['factor']}x")
        elif op == "background":
            words.append(f"put it on a plain {step['fill']} background" if step.get("fill")
                         else "removed the background")
    for index in range(len(words) - 1, 0, -1):  # "made it darker and more vivid", not "...and made it more vivid"
        if words[index].startswith("made it ") and words[index - 1].startswith("made it "):
            words[index] = words[index][len("made it "):]
    if len(words) > 1:
        return ", ".join(words[:-1]) + " and " + words[-1]
    return words[0] if words else "left it as it was"


# ---- Doing it

def _split_alpha(image):
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        return rgba.convert("RGB"), rgba.getchannel("A")
    return image.convert("RGB"), None


def _join(rgb, alpha):
    if alpha is None:
        return rgb
    if alpha.size != rgb.size:
        alpha = alpha.resize(rgb.size)
    rgb = rgb.convert("RGBA")
    rgb.putalpha(alpha)
    return rgb


def adjust(image, step):
    """One Pillow step on a picture (any mode); returns the new picture."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

    op, amount = step["op"], float(step.get("amount", 1))
    if op == "rotate":
        degrees = int(step["degrees"]) % 360
        if degrees in (90, 180, 270):
            return image.transpose({90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180,
                                    270: Image.Transpose.ROTATE_270}[degrees])
        return image.convert("RGBA").rotate(degrees, resample=Image.Resampling.BICUBIC, expand=True)
    if op == "flip":
        return ImageOps.flip(image) if step.get("vertical") else ImageOps.mirror(image)
    if op == "crop":
        width, height = step["ratio"]
        target = width / height
        if image.width / image.height > target:
            new = round(image.height * target)
            left = (image.width - new) // 2
            return image.crop((left, 0, left + new, image.height))
        new = round(image.width / target)
        top = (image.height - new) // 2
        return image.crop((0, top, image.width, top + new))
    rgb, alpha = _split_alpha(image)
    if op == "brightness":
        rgb = ImageEnhance.Brightness(rgb).enhance(1 + 0.2 * amount if amount > 0 else max(0.15, 1 + 0.18 * amount))
    elif op == "contrast":
        rgb = ImageEnhance.Contrast(rgb).enhance(1 + 0.2 * amount if amount > 0 else max(0.2, 1 + 0.15 * amount))
    elif op == "saturation":
        rgb = ImageEnhance.Color(rgb).enhance(max(0.0, 1 + 0.3 * amount))
    elif op == "warmth":
        shift = 0.06 * amount
        red, green, blue = rgb.split()
        red = red.point(lambda v: min(255, round(v * (1 + shift))))
        blue = blue.point(lambda v: min(255, round(v * (1 - shift))))
        green = green.point(lambda v: min(255, round(v * (1 + shift / 4))))
        rgb = Image.merge("RGB", (red, green, blue))
    elif op == "sharpen":
        rgb = rgb.filter(ImageFilter.UnsharpMask(radius=max(1.5, max(rgb.size) / 1000), percent=round(60 + 60 * amount),
                                                 threshold=2))
    elif op == "blur":
        rgb = rgb.filter(ImageFilter.GaussianBlur(radius=1.6 * amount * max(1.0, max(rgb.size) / 1200)))
        if alpha is not None:
            alpha = alpha.filter(ImageFilter.GaussianBlur(radius=1.6 * amount * max(1.0, max(rgb.size) / 1200)))
    elif op == "vignette":
        small = Image.new("L", (256, 256), 0)
        ImageDraw.Draw(small).ellipse((-40, -40, 296, 296), fill=255)
        mask = small.filter(ImageFilter.GaussianBlur(48)).resize(rgb.size, Image.Resampling.BICUBIC)
        dark = ImageEnhance.Brightness(rgb).enhance(max(0.2, 1 - 0.3 * amount))
        rgb = Image.composite(rgb, dark, mask)
    elif op == "grayscale":
        rgb = ImageOps.grayscale(rgb).convert("RGB")
    elif op == "sepia":
        rgb = ImageOps.colorize(ImageOps.grayscale(rgb), black="#1c120a", white="#f7ead3", mid="#a27c55")
    elif op == "invert":
        rgb = ImageOps.invert(rgb)
    elif op == "auto":
        rgb = ImageEnhance.Color(ImageOps.autocontrast(rgb, cutoff=0.5, preserve_tone=True)).enhance(1.08)
    else:
        raise PhotoEditError(f"I don't know the edit {op!r}.")
    return _join(rgb, alpha)


def _run(command, what, timeout):
    try:
        done = subprocess.run([str(part) for part in command], capture_output=True, text=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired as error:
        raise PhotoEditError(f"{what} took too long and was stopped.") from error
    except OSError as error:
        raise PhotoEditError(f"Couldn't start {what}: {error}") from error
    if done.returncode:
        raise PhotoEditError(f"{what} failed: {(done.stderr or done.stdout).strip()[-500:]}")
    return done.stdout


def upscale(image, factor, scratch):
    """factor 2, 3 or 4 with Real-ESRGAN (3 = 4x then scaled down). Returns (picture, note)."""
    Image = _pil()
    factor = max(2, min(int(factor), 4))
    longest = max(image.size)
    if longest * factor > MAX_SIDE:
        allowed = MAX_SIDE // longest
        if allowed < 2:
            raise PhotoEditError(f"It's already {image.width}x{image.height}; upscaling it would pass "
                                 f"{MAX_SIDE} pixels on a side.")
        factor = allowed
    model = UPSCALERS / UPSCALE_MODELS[2 if factor == 2 else 4]
    if not model.is_file() or not UPSCALE_PYTHON.is_file():
        raise PhotoEditError(f"The upscaler isn't installed (needs {model.name} in {UPSCALERS}).")
    source, target = Path(scratch) / "upscale-in.png", Path(scratch) / "upscale-out.png"
    image.save(source)
    _run([UPSCALE_PYTHON, "-I", UPSCALE_WORKER, source, target, model, factor], "The upscaler", 900)
    with Image.open(target) as done:
        return done.copy(), factor


def remove_background(image, scratch, fill=None):
    Image = _pil()
    if not CUTOUT_PYTHON.is_file() or not (CUTOUT_MODELS / "u2net.onnx").is_file():
        raise PhotoEditError("Background removal needs the 3D Studio's rembg (runtime/hunyuan3d), which isn't there.")
    source, target = Path(scratch) / "cutout-in.png", Path(scratch) / "cutout-out.png"
    image.convert("RGB").save(source)
    _run([CUTOUT_PYTHON, "-I", CUTOUT_WORKER, source, target, CUTOUT_MODELS], "Background removal", 600)
    with Image.open(target) as done:
        cut = done.convert("RGBA")
    if fill:
        backdrop = Image.new("RGBA", cut.size, COLOURS.get(fill, (255, 255, 255)) + (255,))
        backdrop.alpha_composite(cut)
        cut = backdrop.convert("RGB")
    return cut


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "edit"


def apply(source_path, steps, output_root, *, status=lambda _m: None, check_cancelled=None):
    """Make the edited copy. Returns (new picture path, what was done in words). The original isn't touched."""
    Image = _pil()
    from PIL import ImageOps

    source_path = Path(source_path)
    if not source_path.is_file():
        raise PhotoEditError(f"There's no picture at {source_path}.")
    if not steps:
        raise PhotoEditError("Say what to change, like “darker”, “remove the background” or “upscale 2x”.")
    try:
        import maeve_watermark

        with Image.open(maeve_watermark.clean(source_path)) as opened:  # edit the clean original (Dec 12)
            opened.seek(0)
            image = ImageOps.exif_transpose(opened)
            image.load()
    except (OSError, ValueError) as error:
        raise PhotoEditError(f"Couldn't open {source_path.name}: {error}") from error
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if _split_alpha(image)[1] is not None else "RGB")
    done = []
    with TemporaryDirectory(prefix="maeve-photo-") as scratch:
        for step in steps:
            if check_cancelled:
                check_cancelled()
            if step["op"] == "upscale":
                status(f"Maeve is upscaling it {step.get('factor', 2)}x…")
                rgb, alpha = _split_alpha(image)
                big, factor = upscale(rgb, step.get("factor", 2), scratch)
                image = _join(big, alpha.resize(big.size, Image.Resampling.LANCZOS) if alpha is not None else None)
                step = {**step, "factor": factor}
            elif step["op"] == "background":
                status("Maeve is cutting out the background…")
                image = remove_background(image, scratch, step.get("fill"))
            else:
                status("Maeve is editing the picture…")
                image = adjust(image, step)
            done.append(step)
    what = describe(done)
    folder = Path(output_root) / "edits"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = folder / f"{_slug(source_path.stem)}-{_slug(what)}-{stamp}.png"
    number = 2
    while path.exists():
        path = folder / f"{_slug(source_path.stem)}-{_slug(what)}-{stamp}-{number}.png"
        number += 1
    image.save(path, optimize=False)
    try:
        log = folder / "edits.jsonl"
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"made": path.name, "source": str(source_path), "steps": done,
                                     "when": stamp}) + "\n")
    except OSError:
        pass
    return path, what


def reply_text(results, failures=()):
    """Maeve's chat reply for one or more edits."""
    lines = []
    if len(results) == 1:
        path, what = results[0]
        lines.append(f"Done: I {what}. The original is untouched; the new one is {path.name}.")
    elif results:
        lines.append(f"Done: I {results[0][1]} on {len(results)} pictures. The originals are untouched; the new "
                     f"ones are in {results[0][0].parent}:")
        lines += [f"- {path.name}" for path, _ in results]
    for name, error in failures:
        lines.append(f"I couldn't edit {name}: {error}")
    if results:
        lines.append("Too much or not enough? Ask again with “a bit” or “a lot”, like “a lot darker”.")
    return "\n".join(lines)


if __name__ == "__main__":  # python maeve_photo_edit.py "make it darker" picture.png [output folder]
    found = parse(sys.argv[1], strict=False)
    print(json.dumps(found))
    if found and len(sys.argv) > 2:
        print(apply(sys.argv[2], found, sys.argv[3] if len(sys.argv) > 3 else Path(sys.argv[2]).parent))
