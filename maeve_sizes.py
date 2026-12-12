"""Exact picture sizes: "make me a 2500 x 625 wallpaper", "a 4K wallpaper", "a phone wallpaper", "in 21:9".

Krea draws best near one megapixel and at moderate shapes, so a picture is never drawn at the asked pixels directly:

1. plan() picks a model-friendly base size (multiples of 16, about 1 MP) with the same shape as the request. Shapes
   wider than MAX_DRAW_RATIO (about 21:9) are drawn at that ratio first, so the subject isn't squeezed or repeated.
2. finish() widens (or heightens) that picture to the full shape by drawing new scenery at the sides with a soft
   mask (outpainting), so nothing is stretched or cropped away.
3. When the asked size is much bigger than what was drawn, it's enlarged and redrawn lightly at up to REFINE_PIXELS
   so the detail holds up (a "hires" pass with the same model and adapters).
4. The result is scaled to the exact pixels. Any tiny shape difference left from rounding to multiples of 16 is
   trimmed evenly from the edges (a few pixels at most), never stretched.

reshape() does steps 2 to 4 for a picture that already exists ("make this one 2500x625").
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re

BASE_PIXELS = 1024 * 1024  # what Krea draws the main picture at
MAX_DRAW_RATIO = 2.4  # widest (or tallest) shape drawn in one go; wider shapes are extended at the sides
OUTPAINT_PIXELS = 2_400_000  # most pixels a widening pass works on at once (16 GB VRAM)
REFINE_PIXELS = 2_359_296  # 1536 x 1536: most pixels the detail pass redraws at
REFINE_DENOISE = 0.32  # how freely the detail pass redraws the enlarged picture
REFINE_WHEN = 1.25  # run the detail pass when the asked size has this many times more pixels than what was drawn
MIN_SIDE = 64
MAX_SIDE = 8192
MAX_PIXELS = 4096 * 4096
MAX_RATIO = 8.0
OVERLAP = 72  # pixels at the drawn picture's edge that are redrawn fully, so cut-off things get finished once
FEATHER = 28  # then a short fade into the untouched picture (a long fade ghosts two versions on top of each other)
BLEND_DENOISE = 0.2  # a light redraw of the whole widened picture so the joins don't show

_NUM = r"(\d{1,2}(?:[,.]\d{3})|\d{2,5})"
_PX = r"\s*(?:px|pixels?)?"
SIZE = re.compile(rf"(?<![\w.,]){_NUM}{_PX}\s*(?:x|×|by|\*)\s*{_NUM}{_PX}(?![\w.,]?\d)", re.I)
SHAPES = ("1:1", "4:3", "3:4", "3:2", "2:3", "5:4", "4:5", "16:9", "9:16", "16:10", "10:16", "21:9", "9:21",
          "2:1", "1:2", "3:1", "1:3", "4:1", "1:4", "5:1", "1:5")
RATIO = re.compile(r"(?<![\w.:])(" + "|".join(SHAPES) + r")(?![\w:])")
RATIO_CONTEXT = re.compile(r"\b(?:aspect|ratio|format|shape|wallpaper|banner|picture|image|photo|pic|widescreen)\b",
                           re.I)
TALL = re.compile(r"\b(?:portrait (?:mode|orientation)|vertical|tall|phone|mobile|lock ?screen|story|stories|"
                  r"reels?|tiktok|shorts)\b", re.I)

# (pattern, (width, height), name) – first match wins, so the specific ones come first.
PRESETS = [
    (r"\b(?:8k)\b", (7680, 4320), "8K"),
    (r"\bsuper[- ]?ultra[- ]?wide\b|\b32\s*:\s*9\b", (5120, 1440), "super ultrawide"),
    (r"\bultra[- ]?wide\b", (3440, 1440), "ultrawide"),
    (r"\b(?:4k|uhd|2160p)\b", (3840, 2160), "4K"),
    (r"\b(?:1440p|qhd|2k)\b", (2560, 1440), "1440p"),
    (r"\b(?:1080p|full ?hd|fhd)\b", (1920, 1080), "1080p"),
    (r"\b(?:720p)\b", (1280, 720), "720p"),
    (r"\byou ?tube (?:channel )?(?:banner|header|art)\b", (2560, 1440), "YouTube banner"),
    (r"\byou ?tube thumbnail\b|\bthumbnail\b", (1280, 720), "YouTube thumbnail"),
    (r"\b(?:twitter|x) (?:header|banner)\b", (1500, 500), "X header"),
    (r"\bdiscord banner\b", (960, 540), "Discord banner"),
    (r"\bsteam (?:background|artwork|banner)\b", (1920, 1080), "Steam background"),
    (r"\b(?:instagram|ig|tiktok) (?:story|stories|reel)\b|\b(?:tiktok|reels?|shorts) (?:cover|video|background)\b",
     (1080, 1920), "story"),
    (r"\b(?:instagram|ig) post\b|\bprofile (?:pic|picture|photo)\b|\bpfp\b|\bavatar\b", (1080, 1080), "square post"),
    (r"\b(?:phone|mobile|iphone|android|lock ?screen|home ?screen)\b[^.!?\n]{0,25}\b(?:wallpaper|background)\b|"
     r"\b(?:wallpaper|background)\b[^.!?\n]{0,15}\bfor (?:my |a )?(?:phone|iphone|android)\b", (1080, 2400), "phone wallpaper"),
    (r"\b(?:desktop|pc|computer|monitor|laptop) (?:wallpaper|background)\b|\bwallpaper\b", (1920, 1080), "desktop wallpaper"),
]
PRESETS = [(re.compile(pattern, re.I), size, name) for pattern, size, name in PRESETS]


@dataclass(frozen=True)
class Target:
    width: int | None  # None for a shape-only request ("in 21:9")
    height: int | None
    ratio: float
    name: str = ""

    @property
    def exact(self):
        return self.width is not None

    def describe(self):
        if self.exact:
            return f"{self.width:,} × {self.height:,}"
        return f"a {self.name} shape"


@dataclass(frozen=True)
class Plan:
    target: Target
    base: tuple  # what Krea draws first
    canvas: tuple  # after widening (the same as base when no widening is needed)
    refine: tuple | None  # the detail pass size, if any

    @property
    def widen(self):
        return self.canvas != self.base


class SizeError(ValueError):
    pass


HOW_TO_ASK = ("Give the size as width x height in pixels (like 2500x625), a shape like 16:9 or 21:9, or a name like "
              "4K, 1080p, ultrawide, phone wallpaper, desktop wallpaper, X header or YouTube banner.")


def image_size(path):
    Image, _, _ = _pil()
    with Image.open(path) as image:
        return image.size


def _int(text):
    return int(text.replace(",", "").replace(".", ""))


def _check(width, height):
    if min(width, height) < MIN_SIDE:
        raise SizeError(f"I can make pictures from {MIN_SIDE} pixels a side; {width} × {height} is too small.")
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise SizeError(f"{width:,} × {height:,} is bigger than I can make on this PC (up to {MAX_SIDE:,} pixels a "
                        f"side and {MAX_PIXELS / 1e6:.1f} megapixels, like 4096 × 4096 or 3840 × 2160).")
    if max(width, height) / min(width, height) > MAX_RATIO:
        raise SizeError(f"{width:,} × {height:,} is a very extreme shape; I can go up to {MAX_RATIO:g}:1.")
    return width, height


def find(text):
    """The size or shape asked for in a message, or None. Raises SizeError for a size that can't be made."""
    text = text or ""
    match = SIZE.search(text)
    if match:
        width, height = _check(_int(match.group(1)), _int(match.group(2)))
        return Target(width, height, width / height)
    for pattern, (width, height), name in PRESETS:
        if pattern.search(text):
            if name == "desktop wallpaper":
                try:  # his real screen size, not a generic 1080p
                    import maeve_wallpaper

                    width, height = maeve_wallpaper.main_screen_size() or (width, height)
                except Exception:
                    pass
            if TALL.search(text) and width > height and name not in {"phone wallpaper", "story"}:
                width, height = height, width  # "a vertical 4K wallpaper"
            if width * height > MAX_PIXELS:
                raise SizeError(f"{name} is bigger than I can make on this PC; I can do up to 4K (3840 × 2160).")
            return Target(width, height, width / height, name)
    match = RATIO.search(text)
    if match and RATIO_CONTEXT.search(text):
        a, b = (int(n) for n in match.group(1).split(":"))
        return Target(None, None, a / b, match.group(1))
    return None


PICTURE_WORDS = re.compile(r"\b(?:wallpapers?|backgrounds?|banners?|headers?|thumbnails?|posters?|covers?|"
                           r"cover art|album art|pfp|avatar|splash|desktop art|lock ?screen)\b", re.I)


def wants_picture(text):
    """A message that asks for something like a wallpaper or banner at a size counts as a picture request."""
    try:
        return find(text) is not None and bool(PICTURE_WORDS.search(text or ""))
    except SizeError:
        return bool(PICTURE_WORDS.search(text or ""))


def strip(scene):
    """Take pixel sizes out of the scene so the picture model doesn't try to draw the numbers."""
    scene = SIZE.sub(" ", scene or "")
    scene = re.sub(r"\b(?:at|in|with)? ?(?:a )?(?:resolution|size) of\s*(?:,|\.)?", " ", scene, flags=re.I)
    scene = re.sub(r"\b\d{2,5}\s*(?:px|pixels?)\b", " ", scene, flags=re.I)
    scene = re.sub(r"\s+([,.])", r"\1", scene)
    scene = re.sub(r"([,.])(?:\s*,)+", r"\1", scene)
    return re.sub(r"\s{2,}", " ", scene).strip(" ,")


def _round16(value):
    return max(256, int(round(value / 16)) * 16)


def _dims(ratio, pixels):
    width = math.sqrt(pixels * ratio)
    return _round16(width), _round16(width / ratio)


def _clamp(ratio):
    return max(1 / MAX_DRAW_RATIO, min(MAX_DRAW_RATIO, ratio))


def _widened(base, ratio):
    width, height = base
    if ratio >= width / height:
        return _round16(height * ratio), height
    return width, _round16(width / ratio)


def plan(target):
    ratio = target.ratio
    draw_ratio = _clamp(ratio)
    pixels = BASE_PIXELS
    base = _dims(draw_ratio, pixels)
    canvas = _widened(base, ratio) if draw_ratio != ratio else base
    while canvas[0] * canvas[1] > OUTPAINT_PIXELS and pixels > 400_000:
        pixels *= 0.9
        base = _dims(draw_ratio, pixels)
        canvas = _widened(base, ratio)
    refine = None
    if target.exact:
        wanted = target.width * target.height
        drawn = canvas[0] * canvas[1]
        if wanted > drawn * REFINE_WHEN and drawn < REFINE_PIXELS * 0.9:
            refine = _dims(ratio, min(wanted, REFINE_PIXELS))
            if refine[0] < canvas[0] or refine[1] < canvas[1]:
                refine = None
    return Plan(target, base, canvas, refine)


def plan_for_picture(size, target):
    """Plan for an existing picture: it is the base, widened to the target's shape and sized from there."""
    width, height = size
    ratio = target.ratio
    if abs(ratio - width / height) / ratio <= 0.01:
        canvas = (width, height)
    else:
        scale = math.sqrt(min(OUTPAINT_PIXELS, max(BASE_PIXELS, width * height)) / (width * height))
        if ratio >= width / height:
            h = _round16(min(height * scale, math.sqrt(OUTPAINT_PIXELS / ratio)))
            canvas = (_round16(h * ratio), h)
            base = (_round16(width * h / height), h)
        else:
            w = _round16(min(width * scale, math.sqrt(OUTPAINT_PIXELS * ratio)))
            canvas = (w, _round16(w / ratio))
            base = (w, _round16(height * w / width))
        return Plan(target, base, canvas, None)
    return Plan(target, (width, height), canvas, None)


# ---------------------------------------------------------------- image work (Pillow; Krea through maeve_edits)

def _pil():
    try:
        from PIL import Image, ImageFilter, ImageOps
    except ImportError:
        import maeve_pictures

        maeve_pictures._pillow()  # Pillow lives in the AI Toolkit's packages
        from PIL import Image, ImageFilter, ImageOps

    return Image, ImageFilter, ImageOps


def side_fill(image, canvas):
    """The picture centred on the bigger canvas, with blurred edge colours filling the new space, and the mask of
    what needs drawing (white = new, also OVERLAP pixels into the picture, then fading over FEATHER pixels)."""
    Image, ImageFilter, _ = _pil()
    cw, ch = canvas
    w, h = image.size
    left, top = (cw - w) // 2, (ch - h) // 2
    filled = image.resize(canvas, Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(max(cw, ch) / 24))
    # Smear the picture's own edge pixels outward so the new sides start from matching colours.
    if cw > w:
        left_edge = image.crop((0, 0, 1, h)).resize((left + 1, h))
        right_edge = image.crop((w - 1, 0, w, h)).resize((cw - left - w + 1, h))
        filled.paste(left_edge, (0, top))
        filled.paste(right_edge, (left + w - 1, top))
    if ch > h:
        top_edge = image.crop((0, 0, w, 1)).resize((w, top + 1))
        bottom_edge = image.crop((0, h - 1, w, h)).resize((w, ch - top - h + 1))
        filled.paste(top_edge, (left, 0))
        filled.paste(bottom_edge, (left, top + h - 1))
    filled = filled.filter(ImageFilter.GaussianBlur(12))
    filled.paste(image, (left, top))
    overlap = min(OVERLAP, w // 8, h // 8)
    feather = min(FEATHER, w // 12, h // 12)
    mask = Image.new("L", canvas, 255)
    inner = Image.new("L", (w, h), 0)
    ramp = Image.linear_gradient("L")  # 256 x 256, black at the top to white at the bottom
    if cw > w:
        across = ramp.rotate(-90, expand=True).resize((feather, h))  # white on the left, black on the right
        inner.paste(255, (0, 0, overlap, h))
        inner.paste(255, (w - overlap, 0, w, h))
        inner.paste(across, (overlap, 0))
        inner.paste(across.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (w - overlap - feather, 0))
    if ch > h:
        down = ramp.rotate(180).resize((w, feather))  # white at the top, black below
        inner.paste(255, (0, 0, w, overlap))
        inner.paste(255, (0, h - overlap, w, h))
        inner.paste(down, (0, overlap))
        inner.paste(down.transpose(Image.Transpose.FLIP_TOP_BOTTOM), (0, h - overlap - feather))
    mask.paste(inner, (left, top))
    return filled, mask


def fit_exact(image, width, height):
    """Scale to exactly width x height, trimming the few extra pixels rounding left instead of stretching."""
    Image, _, ImageOps = _pil()
    if image.size == (width, height):
        return image
    return ImageOps.fit(image, (width, height), Image.Resampling.LANCZOS, centering=(0.5, 0.5))


PERSON_WORDS = re.compile(
    r"\b(?:maeve\w*|partner\w*|she|her|hers|herself|he|him|his|himself|they|them|woman|women|man|men|girl|boy|"
    r"person|people|figure|character|subject|couple|wear\w*|dress\w*|outfit|cloth\w*|hair|eyes?|face|smil\w*|"
    r"pos(?:e|es|ed|ing)|stand\w*|sit\w*|seated|lean\w*|kneel\w*|lying|body|skin|lips|chest|breasts?|corset|"
    r"lingerie|naked|nude|holding|hands?|arms?|legs?|selfie|portrait)\b", re.I)


def _no_people(text):
    sentences = re.split(r"(?<=[.!?])\s+", text or "")
    return " ".join(part for part in sentences if part.strip() and not PERSON_WORDS.search(part)).strip()


def describe_setting(image):
    """Ask Maeve's own vision model what the surroundings look like, leaving out anyone in the picture. None when
    the chat model isn't running (the scene text is used instead)."""
    try:
        import maeve
        import maeve_edits

        reply = maeve.request("/api/chat", {
            "model": maeve.MODEL, "think": False, "stream": False, "keep_alive": 0,
            "messages": [{"role": "user", "images": [maeve_edits._encode(image)], "content": (
                "Describe only the place in this picture, for an artist who will paint more of it at the sides: the "
                "kind of place, the walls, floor or ground, lighting, colours and mood. Mention furniture or objects "
                "only in general terms and don't list them one by one. Do not mention any person or character at "
                "all. Two short plain sentences, no preamble.")}],
            "options": {"temperature": 0, "num_predict": 220},
        }, timeout=240)
        return _no_people(str((reply.get("message") or {}).get("content", "")).strip()) or None
    except Exception as error:  # noqa: BLE001 - any failure just means the scene text is used
        print(f"Couldn't describe the setting for widening: {error}")
        return None


def scenery_prompt(prompt, setting=None):
    """The widening prompt: the same look, but only the surroundings, so the new sides don't get more people."""
    look, found, scene = prompt.partition(". Scene: ")
    if not found:
        look, scene = "", prompt
    look = re.sub(r"^\s*(?:jaegerchar|partnerchar)\s*,\s*", "", look).strip()
    scene = re.split(r"\s(?:Maeve's appearance|the user's appearance):", scene)[0]
    setting = _no_people(setting) or _no_people(scene) or "The same surroundings as the middle of the picture."
    lead = f"{look}. " if look else ""
    return (f"{lead}Scene: an empty, unoccupied view of the surroundings, with nobody in it: {setting} "
            "Only the background scenery continues to the edges of the frame.")


def finish(photo, size_plan, *, prompt, adapter=None, extra_adapters=(), status=None, check_cancelled=None):
    """Turn the drawn picture at photo into the planned size, in place. Returns the path (the same file)."""
    import maeve_edits

    Image, _, _ = _pil()
    status = status or (lambda _message: None)
    photo = Path(photo)
    work = photo.parent / "sizing"
    work.mkdir(exist_ok=True)
    with Image.open(photo) as opened:
        image = opened.convert("RGB")
    steps = [{"step": "drawn", "size": list(image.size)}]
    image.save(work / "1-drawn.png")
    render = dict(adapter=adapter, extra_adapters=extra_adapters, output=work, check_cancelled=check_cancelled)
    if size_plan.widen:
        status("Maeve is extending the scene to the full width…" if size_plan.canvas[0] > image.size[0]
               else "Maeve is extending the scene to the full height…")
        start, mask = side_fill(image.resize(size_plan.base, Image.Resampling.LANCZOS), size_plan.canvas)
        # The sides are drawn without the character adapter and from a people-free description, so the person in
        # the middle isn't drawn again at each side.
        wide_prompt = scenery_prompt(prompt, describe_setting(image))
        (work / "widen-prompt.txt").write_text(wide_prompt + "\n", encoding="utf-8")
        image = maeve_edits._render(wide_prompt, start, size_plan.canvas, mask=mask, denoise=1.0, label="widen",
                                    **{**render, "adapter": None})
        image.save(work / "2-widened.png")
        steps.append({"step": "widened", "size": list(image.size)})
        status("Maeve is blending the edges…")
        image = maeve_edits._render(prompt, image, size_plan.canvas, denoise=BLEND_DENOISE, label="blend", **render)
        image.save(work / "2b-blended.png")
        steps.append({"step": "blended", "size": list(image.size)})
    if size_plan.refine:
        status("Maeve is adding detail at the bigger size…")
        image = image.resize(size_plan.refine, Image.Resampling.LANCZOS)
        image = maeve_edits._render(prompt, image, size_plan.refine, denoise=REFINE_DENOISE, label="detail", **render)
        image.save(work / "3-detail.png")
        steps.append({"step": "detail", "size": list(image.size)})
    target = size_plan.target
    if target.exact:
        image = fit_exact(image, target.width, target.height)
        steps.append({"step": "exact", "size": list(image.size)})
    image.save(photo, format="PNG")
    (work / "sizing.json").write_text(json.dumps({
        "asked": target.describe(), "base": list(size_plan.base), "canvas": list(size_plan.canvas),
        "refine": list(size_plan.refine) if size_plan.refine else None, "steps": steps}, indent=2) + "\n",
        encoding="utf-8")
    return photo


def reshape(source, target, output_root, *, prompt, status=None, check_cancelled=None):
    """Make an existing picture a new size or shape without stretching: extend the sides when the shape changes,
    then scale to the exact pixels. Writes a new file and returns its path; the original isn't changed."""
    from datetime import datetime

    Image, _, ImageOps = _pil()
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")
    size_plan = plan_for_picture(image.size, target)
    if target.exact and not size_plan.widen and image.size[0] * image.size[1] * REFINE_WHEN < target.width * target.height:
        refine = _dims(target.ratio, min(target.width * target.height, REFINE_PIXELS))
        if refine[0] > image.size[0]:
            size_plan = Plan(target, size_plan.base, size_plan.canvas, refine)
    output = Path(output_root) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output.mkdir(parents=True)
    path = output / "resized.png"
    image.save(path)
    return finish(path, size_plan, prompt=prompt, status=status, check_cancelled=check_cancelled)
