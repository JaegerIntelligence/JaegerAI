"""Comic pages and comic books for Maeve Tales: panels laid out on a page with speech bubbles and captions."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
import sys
import textwrap

ROOT = Path(__file__).resolve().parent
_PILLOW = str(ROOT / "ai-toolkit/.venv/Lib/site-packages")
PAGE_WIDTH = 1600
GUTTER = 28
BACKGROUND = (18, 8, 20)
BORDER = (255, 111, 216)
CAPTION = (232, 214, 255)
FONTS = ("C:/Windows/Fonts/comicbd.ttf", "C:/Windows/Fonts/comic.ttf", "C:/Windows/Fonts/segoeuib.ttf",
         "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
TITLE_FONTS = ("C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/georgia.ttf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf") + FONTS


def _pil():
    try:
        import PIL  # noqa: F401
    except ImportError:
        if _PILLOW not in sys.path:
            sys.path.append(_PILLOW)
    from PIL import Image, ImageDraw, ImageFont

    return Image, ImageDraw, ImageFont


def _font(size, names=FONTS):
    _, _, ImageFont = _pil()
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(draw, text, font, width):
    """Lines of text that fit within width pixels."""
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _fit(image, width, height):
    """Crop to the shape, then scale (keeps the middle of the picture)."""
    Image, _, _ = _pil()
    source_ratio, target_ratio = image.width / image.height, width / height
    if source_ratio > target_ratio:
        new_width = int(image.height * target_ratio)
        left = (image.width - new_width) // 2
        image = image.crop((left, 0, left + new_width, image.height))
    else:
        new_height = int(image.width / target_ratio)
        top = (image.height - new_height) // 3
        image = image.crop((0, top, image.width, top + new_height))
    return image.resize((width, height), Image.LANCZOS)


def _bubble(draw, box, text, font, *, tail_to=None, right=False):
    """A white speech bubble with a tail, text centred. box = (x, y, max_width); right=True hugs the right edge."""
    x, y, max_width = box
    lines = _wrap(draw, text, font, max_width - 44)
    line_height = font.size + 6
    width = min(max_width, max(int(draw.textlength(line, font=font)) for line in lines) + 44)
    height = line_height * len(lines) + 30
    if right:
        x = x + max_width - width
        tail_to = x + int(width * 0.7) if tail_to else None
    elif tail_to:
        tail_to = x + int(width * 0.3)
    if tail_to:
        tail_x = min(max(tail_to, x + 30), x + width - 30)
        draw.polygon([(tail_x - 16, y + height - 6), (tail_x + 16, y + height - 6), (tail_x - 4, y + height + 34)],
                     fill="white", outline="black")
    draw.rounded_rectangle((x, y, x + width, y + height), radius=min(36, height // 2), fill="white", outline="black",
                           width=3)
    if tail_to:  # hide the tail's top edge inside the bubble
        draw.rectangle((tail_x - 14, y + height - 8, tail_x + 14, y + height - 3), fill="white")
    for index, line in enumerate(lines):
        line_width = draw.textlength(line, font=font)
        draw.text((x + (width - line_width) / 2, y + 15 + index * line_height), line, font=font, fill="black")
    return height + (34 if tail_to else 0)


def _caption(draw, x, y, text, font, max_width):
    lines = _wrap(draw, text, font, max_width - 28)
    line_height = font.size + 5
    width = max(int(draw.textlength(line, font=font)) for line in lines) + 28
    height = line_height * len(lines) + 20
    draw.rectangle((x, y, x + width, y + height), fill=CAPTION, outline="black", width=3)
    for index, line in enumerate(lines):
        draw.text((x + 14, y + 10 + index * line_height), line, font=font, fill=(30, 10, 34))
    return height


def _layout(count, wide_first=True):
    """Rows of panels: each row is a list of (width share). Wide panels fill a row; the rest go in pairs."""
    if count <= 3:
        return [[1]] * count
    rows = [[1]]
    left = count - 1
    while left > 0:
        rows.append([1] if left == 1 else [0.5, 0.5])
        left -= 1 if left == 1 else 2
    return rows


def compose(panels, art, target, *, title="", speakers=None):
    """panels: [{caption, bubbles:[{speaker, text}]}] in reading order; art: picture paths in the same order."""
    Image, ImageDraw, _ = _pil()
    rows = _layout(len(art))
    inner = PAGE_WIDTH - 2 * GUTTER
    heights = []
    for row in rows:
        heights.append(int(inner * 0.5) if len(row) == 1 else int((inner - GUTTER) / 2))
    page_height = GUTTER * (len(rows) + 1) + sum(heights)
    page = Image.new("RGB", (PAGE_WIDTH, page_height), BACKGROUND)
    draw = ImageDraw.Draw(page)
    bubble_font, caption_font = _font(30), _font(26)
    index, y = 0, GUTTER
    for row, height in zip(rows, heights):
        x = GUTTER
        for share in row:
            if index >= len(art):
                break
            width = inner if share == 1 else int((inner - GUTTER) / 2)
            picture = _fit(Image.open(art[index]).convert("RGB"), width, height)
            page.paste(picture, (x, y))
            draw.rectangle((x - 2, y - 2, x + width + 1, y + height + 1), outline="black", width=5)
            draw.rectangle((x - 4, y - 4, x + width + 3, y + height + 3), outline=BORDER, width=2)
            panel = panels[index] if index < len(panels) else {}
            top = y + 16
            if str(panel.get("caption") or "").strip():
                top += _caption(draw, x + 16, top, panel["caption"].strip(), caption_font, min(width - 32, 760)) + 12
            bubbles = [item for item in panel.get("bubbles") or [] if str(item.get("text") or "").strip()][:2]
            for number, item in enumerate(bubbles):
                bubble_width = min(width - 40, 620)
                bubble_x = x + 20 if number % 2 == 0 else x + width - bubble_width - 20
                aim = bubble_x + (bubble_width * (0.3 if number % 2 == 0 else 0.7))
                used = _bubble(draw, (bubble_x, top, bubble_width),
                               item["text"].strip(), bubble_font, tail_to=int(aim), right=number % 2 == 1)
                top += used + 8
                if top > y + height * 0.7:
                    break
            x += width + GUTTER
            index += 1
        y += height + GUTTER
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    page.save(target)
    return target


def book(pages, target, *, title=""):
    """A PDF comic book: a cover from the first page, then every page."""
    Image, ImageDraw, _ = _pil()
    images = [Image.open(page).convert("RGB") for page in pages]
    first = images[0]
    cover = Image.new("RGB", (PAGE_WIDTH, int(PAGE_WIDTH * 1.45)), BACKGROUND)
    art = _fit(first, PAGE_WIDTH - 2 * GUTTER, int(PAGE_WIDTH * 1.45) - 420)
    cover.paste(art, (GUTTER, 360))
    draw = ImageDraw.Draw(cover)
    font = _font(96, TITLE_FONTS)
    lines = _wrap(draw, title or "A Maeve Tale", font, PAGE_WIDTH - 160)[:2]
    for number, line in enumerate(lines):
        width = draw.textlength(line, font=font)
        draw.text(((PAGE_WIDTH - width) / 2, 70 + number * 110), line, font=font, fill=(253, 238, 250))
    small = _font(34, TITLE_FONTS)
    tag = "◆ a Maeve Tale ◆"
    draw.text(((PAGE_WIDTH - draw.textlength(tag, font=small)) / 2, 300), tag, font=small, fill=BORDER)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    cover.save(target, "PDF", resolution=150, save_all=True, append_images=images)
    return target
