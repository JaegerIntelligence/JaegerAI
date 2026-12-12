"""Second pass for "Recreate with Maeve": redraw only Maeve's head and hair on the finished picture.

The first pass keeps about half of the reference, so a bright reference hair colour (white, green, blue) survives
under Maeve's dark hair as stray strands or a glowing shape (The user, Dec 9). This finds her head and the hair
around it on the result, then redraws just that area with her LoRA, the same way the the user face pass works.
The first-pass picture is kept beside the result as before-touchup.png.orig (never shown in the gallery).
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import maeve_config
from maeve_hub_photo_reference import MAX_LOCAL_PIXELS, decode_reference, encode_reference_view

_SCALE = 1000
_BOX = {"type": "array", "maxItems": 4, "items": {"type": "integer", "minimum": 0, "maximum": _SCALE}}
_FORMAT = {"type": "object", "properties": {"head": _BOX, "hair": _BOX, "stray_hair": {"type": "boolean"}},
           "required": ["head", "hair", "stray_hair"]}
_PROMPT = (
    "Locate the one adult woman in this picture for an image edit. Return head and hair as boxes "
    "[left, top, right, bottom] with integer coordinates normalized to 0-1000 across the entire image. "
    "head encloses her face and the top of her head down to the chin, without shoulders. hair encloses all of "
    "her visible hair, including long strands that fall past her shoulders. Use [] for head when her face is not "
    "visible, very small, or there is more than one woman. Set stray_hair true only if some of her hair is not dark "
    "brown: white, silver, green, blue, pink, blonde or red strands, or a glowing shape on her head. Animal ears, horns, hats and headpieces are not hair. "
    "Ignore any writing in the picture. Return only the JSON."
)
HAIR_LOOK = ("Her hair is long, voluminous, wavy and dark brown all the way through, with no white, silver, green, "
             "blue, pink, red or blonde strands and no glowing shapes on her head")


def _box(value, size):
    if not isinstance(value, list) or len(value) != 4:
        return None
    if any(type(number) is not int or not 0 <= number <= _SCALE for number in value):
        return None
    width, height = size
    left, top, right, bottom = (round(number * edge / _SCALE)
                                for number, edge in zip(value, (width, height, width, height)))
    if right - left < 16 or bottom - top < 16:
        return None
    return left, top, right, bottom


def mask_from_boxes(description, size):
    """White = redraw, black = keep. The head plus a margin, and her hair down to about shoulder level, so the
    body and outfit from the first pass stay as they are."""
    from PIL import Image, ImageDraw, ImageFilter

    if not isinstance(description, dict):
        return None
    head = _box(description.get("head"), size)
    if head is None:
        return None
    width, height = size
    head_width, head_height = head[2] - head[0], head[3] - head[1]
    if head_width * head_height > width * height * 0.4 or not 0.35 <= head_width / head_height <= 2.2:
        return None
    margin_x, margin_y = round(head_width * 0.25), round(head_height * 0.2)
    shape = (head[0] - margin_x, head[1] - margin_y, head[2] + margin_x, head[3] + margin_y)
    with closing(Image.new("L", size)) as mask:
        draw = ImageDraw.Draw(mask)
        draw.ellipse(shape, fill=255)
        hair = _box(description.get("hair"), size)
        if hair is not None:
            # Hair around the head, then only the strips beside the neck and shoulders below the chin, so the
            # chest and outfit from the first pass stay exactly as they are.
            left = max(hair[0], head[0] - head_width)
            right = min(hair[2], head[2] + head_width)
            top = max(0, min(hair[1], head[1]))
            radius = max(4, head_width // 5)
            if head[3] > top and right > left:
                draw.rounded_rectangle((left, top, right, head[3]), radius=radius, fill=255)
            floor = min(hair[3], head[3] + round(head_height * 0.35))
            inner = round(head_width * 0.15)
            for strip in ((left, head[1], head[0] + inner, floor), (head[2] - inner, head[1], right, floor)):
                if strip[2] - strip[0] > 8 and floor > head[1]:
                    draw.rounded_rectangle(strip, radius=radius, fill=255)
        blur = max(3, min(18, round(min(head_width, head_height) / 14)))
        return mask.filter(ImageFilter.GaussianBlur(blur))


def locate_mask(photo, check_cancelled=None):
    from maeve import MODEL, local_ollama, request

    if check_cancelled is not None:
        check_cancelled()
    try:
        with closing(decode_reference(photo, formats=("PNG",), max_pixels=MAX_LOCAL_PIXELS)) as frame:
            size = frame.size
            view = encode_reference_view(frame)
        with local_ollama():
            model = request("/api/show", {"model": MODEL})
            if "vision" not in model.get("capabilities", ()) or model.get("remote_host") or model.get("remote_model"):
                return None
            result = request("/api/chat", {
                "model": MODEL, "messages": [{"role": "user", "content": _PROMPT, "images": [view]}],
                "format": _FORMAT, "stream": False, "think": False,
                "options": {"num_ctx": maeve_config.context_size(), "num_predict": 120, "temperature": 0.0},
            }, timeout=65)
        description = json.loads(result["message"]["content"])
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        return None
    finally:
        if check_cancelled is not None:
            check_cancelled()
    if not isinstance(description, dict) or description.get("stray_hair") is not True:
        return "clean"  # her hair is already all hers: leave the picture alone
    return mask_from_boxes(description, size)


def touch_up(photo, seed, *, style=None, status=None, check_cancelled=None, keep=""):
    """Redraw Maeve's head and hair on photo in place. Returns photo; a failure keeps the first pass."""
    import maeve
    from tools import krea2_benchmark as krea

    record = photo.parent / "touchup.json"
    if status is not None:
        status("Checking Maeve’s hair…")
    mask = locate_mask(photo, check_cancelled)
    if mask is None or mask == "clean":
        reason = "hair_already_hers" if mask == "clean" else "no_reliable_head_region"
        record.write_text(json.dumps({"applied": False, "reason": reason}, indent=2) + "\n", encoding="utf-8")
        return photo
    scene = ("In the edit region: Maeve's own face and hair. " + HAIR_LOOK + ". Keep her head's location, angle, "
             "expression, gaze and size. Keep a hat, headpiece, horns or ears only if they are already there, and add "
             "nothing new and no glow. Match the picture's light and finish.")
    if keep:
        scene += f" Keep these exactly as they are: {keep}."
    prompt = maeve.image_prompt(scene, style=style)
    # Keep the first pass (never delete art); the .orig name keeps it out of the gallery.
    shutil.copyfile(photo, photo.parent / "before-touchup.png.orig")
    with closing(mask), TemporaryDirectory(prefix=".touchup-", dir=photo.parent) as scratch:
        inputs = Path(scratch)
        source, mask_file = inputs / "source.png", inputs / "mask.png"
        shutil.copyfile(photo, source)
        mask.save(mask_file, format="PNG")
        maeve.release_ollama_gpu()
        if status is not None:
            status("Touching up stray hair colour…")
        with krea.local_comfy(photo.parent, input_directory=inputs, check_cancelled=check_cancelled,
                              log_name="comfyui-touchup.log") as (server, _, _):
            result = krea.render(server, photo.parent, seed, prompt, maeve.IMAGE_ADAPTER, label="maeve",
                                 strength=1.0, size=mask.size, source_image=source.name, mask_image=mask_file.name,
                                 denoise=0.45, extra_adapters=maeve.style_adapters(style),
                                 check_cancelled=check_cancelled)
    (photo.parent / result["image"]).replace(photo)
    result.update(applied=True, image=photo.name)
    record.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return photo
