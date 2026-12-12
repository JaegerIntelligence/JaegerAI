"""Manga pages for Maeve Books: panel layouts, black-and-white inking, speech bubbles lettered as real text, PDF books.

The page is planned first (layout), the panel art is drawn to each panel's shape, then the words are lettered on
top. Lettering never touches the art files, so bubbles can be edited and re-lettered without redrawing anything.

Layout follows the notes in assets/books/references/manga-paneling.md: one focus panel (the biggest) per page,
wider horizontal gutters than vertical ones, right-to-left reading by default (first panel top right).
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
import math
import re
import sys

ROOT = Path(__file__).resolve().parent
_PILLOW = str(ROOT / "ai-toolkit/.venv/Lib/site-packages")
PAGE_SIZE = (1600, 2300)  # close to a tankobon page (1 : 1.42)
MARGIN = 64
GUTTER_X = 18   # between panels in one row
GUTTER_Y = 34   # between rows (wider, so the eye reads across first)
INK = (12, 10, 14)
PAPER = (250, 248, 246)
SIZES = ("splash", "big", "medium", "small")
SHOTS = ("establishing", "wide", "medium", "close-up", "extreme close-up", "action", "over the shoulder", "low angle")
KINDS = ("speech", "thought", "shout", "whisper", "system")
FONTS = ("C:/Windows/Fonts/comicbd.ttf", "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
SFX_FONTS = ("C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/arialbd.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
CAPTION_FONTS = ("C:/Windows/Fonts/georgiai.ttf", "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
TITLE_FONTS = ("C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/impact.ttf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf")


def _pil():
    try:
        import PIL  # noqa: F401
    except ImportError:
        if _PILLOW not in sys.path:
            sys.path.append(_PILLOW)
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

    return Image, ImageDraw, ImageFont, ImageOps, ImageFilter


def font(size, names=FONTS):
    _, _, ImageFont, _, _ = _pil()
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


# ----- layout -----

def _rows(sizes):
    """Group panels (in reading order) into rows: [(row weight, [(panel index, width share)])]."""
    if len(sizes) == 1:
        return [(1.0, [(0, 1.0)])]
    sizes = ["big" if size == "splash" else size if size in SIZES else "medium" for size in sizes]
    rows, index, flip = [], 0, False
    while index < len(sizes):
        size = sizes[index]
        following = sizes[index + 1] if index + 1 < len(sizes) else None
        after = sizes[index + 2] if index + 2 < len(sizes) else None
        if size == "big":
            if following == "small" and len(sizes) > 5:
                rows.append((3.0, [(index, 0.64), (index + 1, 0.36)]))
                index += 2
            else:
                rows.append((3.0, [(index, 1.0)]))
                index += 1
        elif size == "small" and following == "small" and after == "small":
            rows.append((1.5, [(index, 1 / 3), (index + 1, 1 / 3), (index + 2, 1 / 3)]))
            index += 3
        elif following in ("medium", "small"):
            split = (0.58, 0.42) if not flip else (0.42, 0.58)
            if size == "small" and following == "medium":
                split = (0.4, 0.6)
            elif size == "medium" and following == "small":
                split = (0.6, 0.4)
            flip = not flip
            rows.append((2.0 if "medium" in (size, following) else 1.6, [(index, split[0]), (index + 1, split[1])]))
            index += 2
        else:
            rows.append((2.0 if size == "medium" else 1.6, [(index, 1.0)]))
            index += 1
    return rows


def layout(sizes, *, rtl=True, page=PAGE_SIZE):
    """Panel boxes (x0, y0, x1, y1) for the panels in reading order. rtl: the first panel of a row is on the right."""
    width, height = page
    rows = _rows(list(sizes))
    inner_w = width - 2 * MARGIN
    inner_h = height - 2 * MARGIN - GUTTER_Y * (len(rows) - 1)
    total = sum(weight for weight, _ in rows)
    boxes = [None] * len(sizes)
    y = MARGIN
    for number, (weight, cells) in enumerate(rows):
        row_h = inner_h - (y - MARGIN - GUTTER_Y * number) if number == len(rows) - 1 else round(inner_h * weight / total)
        usable = inner_w - GUTTER_X * (len(cells) - 1)
        x = MARGIN
        for position, (index, share) in enumerate(cells):
            cell_w = usable - (x - MARGIN - GUTTER_X * position) if position == len(cells) - 1 else round(usable * share)
            box = (x, y, x + cell_w, y + row_h)
            if rtl:
                box = (width - box[2], y, width - box[0], y + row_h)
            boxes[index] = box
            x += cell_w + GUTTER_X
        y += row_h + GUTTER_Y
    return boxes


def art_size(box, pixels=1_048_576, max_ratio=1.6):
    """A model-friendly drawing size (multiples of 64, about one megapixel) with the panel's shape.
    Very wide or tall pictures make the model repeat the hero side by side, so the shape is capped and fit() crops."""
    ratio = (box[2] - box[0]) / max(1, box[3] - box[1])
    ratio = min(max_ratio, max(1 / max_ratio, ratio))
    w = math.sqrt(pixels * ratio)
    h = pixels / w
    return max(512, int(round(w / 64)) * 64), max(512, int(round(h / 64)) * 64)


# ----- art -----

def fit(image, width, height, focus=0.4):
    """Crop to the panel's shape (keeping the upper middle, where faces usually are), then scale."""
    Image, _, _, _, _ = _pil()
    source, target = image.width / image.height, width / height
    if source > target:
        new_w = int(image.height * target)
        left = (image.width - new_w) // 2
        image = image.crop((left, 0, left + new_w, image.height))
    else:
        new_h = int(image.width / target)
        top = int((image.height - new_h) * focus)
        image = image.crop((0, top, image.width, top + new_h))
    return image.resize((max(1, width), max(1, height)), Image.LANCZOS)


def ink(image, screentone=False):
    """Black-and-white manga look: grey, strong contrast, crisp lines; optional dot screentone in the mid greys."""
    Image, _, _, ImageOps, ImageFilter = _pil()
    grey = ImageOps.autocontrast(ImageOps.grayscale(image), cutoff=1)
    grey = grey.filter(ImageFilter.UnsharpMask(radius=2, percent=90, threshold=3))
    if not screentone:
        return grey.convert("RGB")
    step = 7
    dots = Image.new("L", grey.size, 255)
    draw = _pil()[1].Draw(dots)
    small = grey.resize((max(1, grey.width // step), max(1, grey.height // step)), Image.BILINEAR)
    pixels = small.load()
    for gy in range(small.height):
        for gx in range(small.width):
            value = pixels[gx, gy]
            if 70 < value < 205:  # mid tones become dots, darker = bigger
                radius = (1 - value / 255) * step * 0.62
                cx, cy = gx * step + step / 2, gy * step + step / 2
                draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=0)
    mid = grey.point(lambda v: 255 if 70 < v < 205 else 0)
    toned = Image.composite(dots, grey.point(lambda v: 0 if v <= 70 else 255), mid)
    return Image.blend(grey, toned, 0.55).convert("RGB")


# ----- lettering -----

def wrap(draw, text, face, width):
    words, lines, line = str(text).split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=face) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines or [""]


def _text_block(draw, text, face, max_width):
    """Lines balanced to look like a manga balloon (narrower than wide, centred)."""
    lines = wrap(draw, text, face, max_width)
    if len(lines) == 1 and draw.textlength(lines[0], font=face) > max_width * 0.6 and len(lines[0].split()) > 3:
        lines = wrap(draw, text, face, max(draw.textlength(lines[0], font=face) * 0.58, face.size * 4))
    line_h = int(face.size * 1.18)
    width = max(int(draw.textlength(line, font=face)) for line in lines)
    return lines, width, line_h * len(lines), line_h


def _draw_lines(draw, lines, face, cx, top, line_h, fill=INK):
    for number, line in enumerate(lines):
        draw.text((cx - draw.textlength(line, font=face) / 2, top + number * line_h), line, font=face, fill=fill)


def _ellipse_points(cx, cy, rx, ry, count=64, spikes=0, depth=0.0):
    points = []
    for step in range(count):
        angle = 2 * math.pi * step / count
        scale = 1 + (depth if spikes and step % 2 == 0 else 0)
        points.append((cx + rx * scale * math.cos(angle), cy + ry * scale * math.sin(angle)))
    return points


def clean_text(text, kind="speech"):
    """Comic fonts lack CJK brackets: a system box needs none, other text gets plain brackets and quotes."""
    text = " ".join(str(text).split())
    if kind == "system":
        return text.strip("【】[] ")
    return text.translate(str.maketrans({"【": "[", "】": "]", "「": '"', "」": '"', "『": '"', "』": '"'}))


def clean_sfx(value):
    """A sound effect is a short sound word: drop stage directions like "(FAINT, FROM THE…" or "[soft]"."""
    text = re.split(r"[(\[{,;:/]|\s[-–—]\s", str(value or ""), maxsplit=1)[0]
    text = re.sub(r"[^\w!?~'.\- ]", "", text).strip(" .-'")
    text = " ".join(text.split()[:3])
    return text[:24].strip()


def balloon(draw, kind, text, face, center, max_width, tail=None):
    """One balloon centred at center. Returns its box. tail: the point the tail aims at (speech/shout/whisper)."""
    text = clean_text(text, kind)
    lines, text_w, text_h, line_h = _text_block(draw, text, face, max_width)
    cx, cy = center
    if kind == "system":
        pad_x, pad_y = 22, 16
        box = (cx - text_w / 2 - pad_x, cy - text_h / 2 - pad_y, cx + text_w / 2 + pad_x, cy + text_h / 2 + pad_y)
        draw.rectangle(box, fill=(236, 244, 255), outline=INK, width=3)
        draw.rectangle((box[0] + 5, box[1] + 5, box[2] - 5, box[3] - 5), outline=(90, 120, 200), width=2)
        _draw_lines(draw, lines, face, cx, box[1] + pad_y, line_h, fill=(20, 30, 70))
        return box
    rx, ry = text_w / 2 * 1.34 + 14, text_h / 2 * 1.42 + 14
    box = (cx - rx, cy - ry, cx + rx, cy + ry)
    if tail and kind in ("speech", "whisper", "shout"):
        angle = math.atan2(tail[1] - cy, tail[0] - cx)
        base = 0.16
        left = (cx + rx * 0.92 * math.cos(angle - base), cy + ry * 0.92 * math.sin(angle - base))
        right = (cx + rx * 0.92 * math.cos(angle + base), cy + ry * 0.92 * math.sin(angle + base))
        reach = min(60, max(34, math.hypot(tail[0] - cx, tail[1] - cy) - max(rx, ry)))
        tip = (cx + (max(rx, ry) + reach) * math.cos(angle), cy + (max(rx, ry) + reach) * math.sin(angle))
        draw.polygon([left, tip, right], fill="white", outline=INK)
        draw.line([left, tip, right], fill=INK, width=3)
    if kind == "shout":
        points = _ellipse_points(cx, cy, rx * 1.05, ry * 1.08, count=26, spikes=True, depth=0.22)
        draw.polygon(points, fill="white", outline=INK)
        draw.line(points + [points[0]], fill=INK, width=4, joint="curve")
    elif kind == "thought":
        bumps = 14
        for step in range(bumps):
            angle = 2 * math.pi * step / bumps
            bx, by = cx + rx * 0.92 * math.cos(angle), cy + ry * 0.92 * math.sin(angle)
            r = min(rx, ry) * 0.36
            draw.ellipse((bx - r, by - r, bx + r, by + r), fill="white", outline=INK, width=3)
        draw.ellipse((cx - rx * 0.95, cy - ry * 0.92, cx + rx * 0.95, cy + ry * 0.92), fill="white")
        if tail:
            angle = math.atan2(tail[1] - cy, tail[0] - cx)
            for number, r in enumerate((13, 9, 6)):
                distance = max(rx, ry) + 22 + number * 26
                bx, by = cx + distance * math.cos(angle), cy + distance * math.sin(angle)
                draw.ellipse((bx - r, by - r, bx + r, by + r), fill="white", outline=INK, width=3)
    else:
        draw.ellipse(box, fill="white")
        if kind == "whisper":
            points = _ellipse_points(cx, cy, rx, ry, count=48)
            for step in range(0, len(points), 2):
                draw.line([points[step], points[(step + 1) % len(points)]], fill=INK, width=3)
        else:
            draw.ellipse(box, outline=INK, width=3)
    if tail and kind in ("speech", "whisper", "shout"):  # cover the tail's base inside the balloon
        inner = 0.86 if kind != "shout" else 0.9
        draw.ellipse((cx - rx * inner, cy - ry * inner, cx + rx * inner, cy + ry * inner), fill="white")
    _draw_lines(draw, lines, face, cx, cy - text_h / 2, line_h)
    return box


def caption(draw, text, face, corner, max_width, *, right=False):
    lines = wrap(draw, text, face, max_width - 28)
    line_h = int(face.size * 1.2)
    width = max(int(draw.textlength(line, font=face)) for line in lines) + 28
    height = line_h * len(lines) + 20
    x, y = corner
    if right:
        x -= width
    draw.rectangle((x, y, x + width, y + height), fill=(255, 255, 255), outline=INK, width=3)
    for number, line in enumerate(lines):
        draw.text((x + 14, y + 10 + number * line_h), line, font=face, fill=INK)
    return (x, y, x + width, y + height)


def sfx(page, text, box, size, *, rtl=True):
    """A sound effect drawn big and tilted, white letters with a thick black edge, in the panel's lower part."""
    Image, ImageDraw, _, _, _ = _pil()
    face = font(size, SFX_FONTS)
    text = str(text).strip().upper()
    probe = ImageDraw.Draw(page)
    width = int(probe.textlength(text, font=face)) + 40
    layer = Image.new("RGBA", (width, size + 50), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((20, 10), text, font=face, fill="white", stroke_width=max(4, size // 12),
                               stroke_fill=INK)
    layer = layer.rotate(9 if rtl else -9, expand=True, resample=Image.BICUBIC)
    x0, y0, x1, y1 = box
    max_w = int((x1 - x0) * 0.8)
    if layer.width > max_w:
        layer = layer.resize((max_w, max(1, int(layer.height * max_w / layer.width))), Image.LANCZOS)
    x = x0 + 18 if rtl else x1 - layer.width - 18
    y = y1 - layer.height - 18
    page.paste(layer, (int(x), int(max(y0, y))), layer)


def letter_panel(page, draw, box, panel, *, rtl=True, scale=1.0):
    """Captions, balloons and the sound effect of one panel, placed in reading order."""
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    small = width < 520 or height < 360
    face = font(int((24 if small else 28) * scale))
    cap_face = font(int((22 if small else 25) * scale), CAPTION_FONTS)
    top = y0 + 14
    start_right = rtl
    if str(panel.get("caption") or "").strip():
        corner = (x1 - 14, top) if start_right else (x0 + 14, top)
        cap_box = caption(draw, panel["caption"].strip(), cap_face, corner, min(width - 28, 620), right=start_right)
        top = cap_box[3] + 12
    bubbles = [item for item in (panel.get("bubbles") or []) if str(item.get("text") or "").strip()][:3]
    max_text = min(int(width * (0.62 if len(bubbles) == 1 else 0.44)), int(360 * scale))
    for number, item in enumerate(bubbles):
        right_side = start_right if number % 2 == 0 else not start_right
        kind = item.get("kind") if item.get("kind") in KINDS else "speech"
        lines, text_w, text_h, _ = _text_block(draw, clean_text(item["text"], kind), face, max_text)
        rx, ry = text_w / 2 * 1.34 + 14, text_h / 2 * 1.42 + 14
        if kind == "system":
            rx, ry = text_w / 2 + 22, text_h / 2 + 16
        cx = x1 - 14 - rx if right_side else x0 + 14 + rx
        if len(bubbles) == 1 and not panel.get("caption"):
            cx = x1 - 20 - rx if rtl else x0 + 20 + rx
        cy = top + ry
        if cy + ry > y1 - 10:  # out of room: shrink this one in place
            cy = max(y0 + ry + 6, y1 - ry - 10)
        side = 1 if cx > (x0 + x1) / 2 else -1  # the tail points down and out, toward the speaker, not across faces
        aim = (cx + side * rx * 0.7, cy + ry + 80)
        used = balloon(draw, kind, item["text"].strip(), face, (cx, cy), max_text, tail=aim)
        top = used[3] - ry * 0.35 + 6  # the next balloon sits lower, staggered like manga lettering
    if clean_sfx(panel.get("sfx")):
        sfx(page, clean_sfx(panel["sfx"]), box, int((70 if small else 96) * scale), rtl=rtl)


def compose(panels, art, target, *, rtl=True, black_and_white=True, screentone=False, page_number=None,
            boxes=None):
    """A finished page. panels: script dicts in reading order (size, caption, bubbles, sfx); art: picture paths."""
    Image, ImageDraw, _, _, _ = _pil()
    boxes = boxes or layout([panel.get("size", "medium") for panel in panels], rtl=rtl)
    page = Image.new("RGB", PAGE_SIZE, PAPER)
    for box, picture in zip(boxes, art):
        width, height = box[2] - box[0], box[3] - box[1]
        if picture and Path(picture).is_file():
            with Image.open(picture) as opened:
                drawn = fit(opened.convert("RGB"), width, height)
            if black_and_white:
                drawn = ink(drawn, screentone)
        else:
            drawn = Image.new("RGB", (width, height), (225, 222, 228))
            ImageDraw.Draw(drawn).text((20, 20), "(panel not drawn yet)", font=font(26), fill=(120, 110, 125))
        page.paste(drawn, box[:2])
    draw = ImageDraw.Draw(page)
    for box in boxes:
        draw.rectangle((box[0] - 2, box[1] - 2, box[2] + 1, box[3] + 1), outline=INK, width=5)
    for box, panel in zip(boxes, panels):
        letter_panel(page, draw, box, panel, rtl=rtl)
    if page_number is not None:
        face = font(26, CAPTION_FONTS)
        label = str(page_number)
        x = (PAGE_SIZE[0] - draw.textlength(label, font=face)) / 2
        draw.text((x, PAGE_SIZE[1] - MARGIN + 16), label, font=face, fill=(90, 80, 95))
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    page.save(target)
    return target


def cover(art, target, *, title, subtitle="", author="Maeve", black_and_white=False):
    """A manga cover: full-bleed art, the title in a bold block, Maeve's name at the bottom."""
    Image, ImageDraw, _, _, _ = _pil()
    if subtitle and subtitle.casefold().strip() in title.casefold():  # already part of the title: say it once
        subtitle = ""
    page = Image.new("RGB", PAGE_SIZE, (18, 8, 20))
    if art and Path(art).is_file():
        with Image.open(art) as opened:
            drawn = fit(opened.convert("RGB"), *PAGE_SIZE, focus=0.3)
        page.paste(ink(drawn) if black_and_white else drawn, (0, 0))
    draw = ImageDraw.Draw(page)
    size = 124
    while True:  # shrink a long light-novel title until it fits in four lines
        face = font(size, TITLE_FONTS)
        lines = wrap(draw, title, face, PAGE_SIZE[0] - 200)
        if len(lines) <= (3 if size > 84 else 4) or size <= 60:
            break
        size -= 8
    if len(lines) > 4:
        lines = lines[:4]
        lines[-1] = lines[-1].rstrip(" ,.;:") + "…"
    step = int(size * 1.13)
    sub_face = font(44, CAPTION_FONTS)
    sub_lines = wrap(draw, subtitle, sub_face, PAGE_SIZE[0] - 260)[:3] if subtitle else []
    band = 80 + step * len(lines) + 56 * len(sub_lines) + 120
    shade = Image.new("L", (1, band))  # a dark fade behind the title so it reads over any art
    for row in range(band):
        shade.putpixel((0, row), int(215 * min(1.0, (band - row) / (band * 0.55))))
    dark = Image.new("RGB", (PAGE_SIZE[0], band), (18, 8, 20))
    page.paste(dark, (0, 0), shade.resize((PAGE_SIZE[0], band)))
    y = 80
    for line in lines:
        width = draw.textlength(line, font=face)
        draw.text(((PAGE_SIZE[0] - width) / 2, y), line, font=face, fill="white", stroke_width=max(5, size // 16),
                  stroke_fill=(30, 6, 34))
        y += step
    for line in sub_lines:
        width = draw.textlength(line, font=sub_face)
        draw.text(((PAGE_SIZE[0] - width) / 2, y + 10), line, font=sub_face, fill="white", stroke_width=4,
                  stroke_fill=(30, 6, 34))
        y += 56
    tag = font(46, TITLE_FONTS)
    label_w = draw.textlength(author, font=tag)
    x, y = (PAGE_SIZE[0] - label_w) / 2, PAGE_SIZE[1] - 120
    draw.text((x, y), author, font=tag, fill=(255, 156, 230), stroke_width=4, stroke_fill=(30, 6, 34))
    middle = y + 46 * 0.62
    for cx in (x - 40, x + label_w + 40):  # drawn diamonds: Windows title fonts have no ◆ glyph
        points = [(cx, middle - 15), (cx + 12, middle), (cx, middle + 15), (cx - 12, middle)]
        draw.polygon(points, fill=(255, 156, 230), outline=(30, 6, 34))
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    page.save(target)
    return target


def pdf(pages, target):
    """Every page (cover first if given) in one PDF."""
    Image, _, _, _, _ = _pil()
    images = [Image.open(page).convert("RGB") for page in pages if Path(page).is_file()]
    if not images:
        raise ValueError("There are no finished pages to put in the book yet.")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    images[0].save(target, "PDF", resolution=200, save_all=True, append_images=images[1:])
    for image in images:
        image.close()
    return target
