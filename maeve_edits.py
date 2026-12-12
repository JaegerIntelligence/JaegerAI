"""Change pictures the user sends: remove or change one thing and leave the rest untouched, or redraw the whole
picture in a saved art style while keeping what's in it.

Edits find the thing with Maeve's own vision model (it gives a box around it), cut a piece of the picture around it,
let Krea redraw only the inside of a soft mask in that piece, and paste the piece back at the original resolution,
so every pixel outside the mask stays exactly as it was. Restyles describe the picture and redraw it image-to-image
with the style's recipe (and its LoRA when it has one).
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import json
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory

import maeve_config

ROOT = Path(__file__).resolve().parent
DEPTH_MODEL = ROOT / "runtime/models/depth-anything-v2-small"
import maeve_pictures

maeve_pictures._pillow()  # Pillow lives in the AI Toolkit's packages
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps  # noqa: E402

WORK_SIDE = 1024  # the longest side Krea redraws the piece at
REMOVE_DENOISE = 0.85  # how freely the filled hole is redrawn (1.0 ignores the fill)
CHANGE_DENOISE = 1.0
STYLE_SIDE = 1216
SECOND_PASS = 0.75  # how freely the restyle's second pass redraws the first
DEPTH_PASSES = (1.0,)  # with depth control: redraw fully, the depth map keeps the layout
DEPTH_STRENGTH = 0.8  # how tightly the depth map holds the layout (1.0 keeps it exact but resists the style)
FLAT_COLOURS = 10  # colours the starting picture is reduced to before a restyle


def _encode(image, side=1024):
    import base64
    import io

    copy = image.convert("RGB")
    copy.thumbnail((side, side), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    copy.save(buffer, format="JPEG", quality=92)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _ask(chat, model, image, question, tokens=400):
    reply = chat({
        "model": model, "think": False, "stream": False, "keep_alive": maeve_config.keep_alive(),
        "messages": [{"role": "user", "content": question, "images": [_encode(image)]}],
        "options": {"num_ctx": 16384, "temperature": 0, "num_predict": tokens},
    })
    return str((reply.get("message") or reply).get("content", "")).strip()


def _json(text):
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError(f"Expected JSON, got: {text[:200]}")
    return json.loads(match.group(0))


def plan(chat, model, image, instruction):
    """What to change: the thing to find and what should be there afterwards."""
    data = _json(_ask(chat, model, image, (
        f"The user asks for this change to the picture: \"{instruction}\".\n"
        "Answer only with JSON: {\"target\": the thing in the picture to change or remove, in a few words "
        "(e.g. \"the ginger cat\"), \"remove\": true if it should be taken out, false if changed, \"after\": "
        "what that spot should show after the change, in a short phrase (for a removal, what is behind or under "
        "it, e.g. \"empty grey sofa cushion\")}.")))
    if not data.get("target"):
        raise ValueError("Couldn't tell what to change in the picture.")
    return data


def locate(chat, model, image, target):
    """Boxes (left, top, right, bottom in pixels) around every match for target, or []."""
    text = _ask(chat, model, image, (
        f"Find {target} in this picture, including its shadow or reflection if it has one. Answer only with "
        "JSON: {\"boxes\": [[x1, y1, x2, y2], ...]} with one box per match, in coordinates from 0 to 1000 "
        "relative to the image width and height. {\"boxes\": []} if it isn't there."))
    data = _json(text)
    boxes = data.get("boxes") if "boxes" in data else [data["box"]] if data.get("box") else []
    width, height = image.size
    found = []
    for box in boxes:
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            continue
        x1, y1, x2, y2 = (max(0.0, min(1000.0, float(value))) for value in box)
        if x2 - x1 >= 2 and y2 - y1 >= 2:
            found.append((x1 * width / 1000, y1 * height / 1000, x2 * width / 1000, y2 * height / 1000))
    return found


def mask_for(size, boxes, grow=0.15):
    """A soft-edged mask covering each box, grown a little so edges and shadows are redrawn too."""
    width, height = size
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    for x1, y1, x2, y2 in boxes:
        pad_x, pad_y = (x2 - x1) * grow + 6, (y2 - y1) * grow + 6
        draw.rounded_rectangle((max(0, x1 - pad_x), max(0, y1 - pad_y), min(width, x2 + pad_x),
                                min(height, y2 + pad_y * 1.4)), radius=int(min(pad_x, pad_y) * 2), fill=255)
    feather = max(3, int(min(width, height) * 0.006))
    return mask.filter(ImageFilter.MaxFilter(feather * 2 + 1)).filter(ImageFilter.GaussianBlur(feather))


def _piece(size, mask):
    """The part of the picture Krea redraws: the mask with room around it, so it sees the surroundings."""
    width, height = size
    left, top, right, bottom = mask.getbbox()
    side = max(right - left, bottom - top)
    margin = max(side * 0.6, min(width, height) * 0.15)
    left, top = max(0, int(left - margin)), max(0, int(top - margin))
    right, bottom = min(width, int(right + margin)), min(height, int(bottom + margin))
    return left, top, right, bottom


def prefill(piece, mask):
    """Fill the hole with its surroundings first (OpenCV's Telea fill), so Krea refines the background that
    belongs there instead of redrawing the removed thing from its outline and colours."""
    import cv2
    import numpy

    pixels = cv2.cvtColor(numpy.array(piece), cv2.COLOR_RGB2BGR)
    hole = (numpy.array(mask) > 24).astype("uint8") * 255
    filled = cv2.inpaint(pixels, hole, max(3, min(piece.size) // 100), cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(filled, cv2.COLOR_BGR2RGB))


def flatten(image):
    """Take the photo texture out of the starting picture (smooth flat colour areas, edges kept), so the redraw
    keeps the layout and colours but has to draw surfaces in the new style instead of copying the photo."""
    import cv2
    import numpy

    pixels = cv2.cvtColor(numpy.array(image), cv2.COLOR_RGB2BGR)
    smooth = cv2.pyrMeanShiftFiltering(pixels, 12, 36)
    smooth = cv2.bilateralFilter(smooth, 9, 60, 60)
    # A few flat colours, like a poster: photo shading and texture are gone, shapes and colours stay.
    samples = smooth.reshape(-1, 3).astype("float32")
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centres = cv2.kmeans(samples, FLAT_COLOURS, None, criteria, 2, cv2.KMEANS_PP_CENTERS)
    poster = centres.astype("uint8")[labels.flatten()].reshape(smooth.shape)
    poster = cv2.medianBlur(poster, 5)
    return Image.fromarray(cv2.cvtColor(poster, cv2.COLOR_BGR2RGB))


def _work_size(width, height, side):
    scale = side / max(width, height)
    return max(256, round(width * scale / 16) * 16), max(256, round(height * scale / 16) * 16)


def depth_available():
    from tools import krea2_benchmark as krea

    comfy = krea.PORTABLE / "ComfyUI"
    return ((comfy / "custom_nodes/comfyui-krea2-controlnet/nodes.py").is_file()
            and (comfy / "models/loras" / krea.DEPTH_CONTROL).is_file() and (DEPTH_MODEL / "model.safetensors").is_file())


def depth_map(image, scratch):
    """A depth map of the picture (near = white), from Depth Anything V2 Small run with ComfyUI's Python."""
    import subprocess
    import sys
    from tools import krea2_benchmark as krea

    source, target = Path(scratch) / "depth-source.png", Path(scratch) / "depth.png"
    image.save(source)
    python = krea.PORTABLE / "python_embeded/python.exe"
    done = subprocess.run([str(python), "-I", str(ROOT / "tools/depth_map.py"), str(source), str(target)],
                          capture_output=True, text=True, timeout=300,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode or not target.is_file():
        raise RuntimeError(f"Couldn't make the depth map: {(done.stderr or done.stdout)[-600:]}")
    with Image.open(target) as depth:
        return depth.convert("RGB")


def _render(prompt, source, size, *, mask=None, denoise=1.0, adapter=None, label="edit", extra_adapters=(),
            output, check_cancelled=None, depth=None, depth_strength=1.0):
    import maeve
    from tools import krea2_benchmark as krea

    maeve.release_ollama_gpu()
    with TemporaryDirectory(prefix=".edit-", dir=output) as scratch:
        inputs = Path(scratch)
        source.save(inputs / "source.png")
        options = {"source_image": "source.png", "denoise": denoise}
        if mask is not None:
            mask.convert("RGB").save(inputs / "mask.png")
            options["mask_image"] = "mask.png"
        if depth is not None:
            depth.resize(size, Image.Resampling.LANCZOS).save(inputs / "depth.png")
            options.update(depth_image="depth.png", depth_strength=depth_strength)
        cancellation = {"check_cancelled": check_cancelled} if check_cancelled else {}
        nodes = (krea.DEPTH_NODES,) if depth is not None else ()
        with krea.local_comfy(output, input_directory=inputs, log_name=f"comfyui-{label}.log", custom_nodes=nodes,
                              **cancellation) as (server, _, _):
            result = krea.render(server, output, secrets.randbits(32), prompt, adapter, label=label, strength=1.0,
                                 size=size, extra_adapters=extra_adapters, **options, **cancellation)
    path = output / result["image"]
    with Image.open(path) as image:
        drawn = image.convert("RGB")
    path.unlink()
    return drawn


def edit(chat, model, source_path, instruction, output_root, status=lambda _m: None, check_cancelled=None):
    """Make one change (remove or change something) and return (new picture path, notes)."""
    import maeve_watermark

    with Image.open(maeve_watermark.clean(source_path)) as original:  # the clean original (Dec 12)
        original = ImageOps.exif_transpose(original).convert("RGB")
    status("Maeve is working out what to change…")
    change = plan(chat, model, original, instruction)
    status(f"Maeve is finding {change['target']}…")
    boxes = locate(chat, model, original, change["target"])
    if not boxes:
        raise ValueError(f"I couldn't find {change['target']} in the picture.")
    output = Path(output_root) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output.mkdir(parents=True)
    result, notes = original, []
    for attempt in range(2):
        mask = mask_for(original.size, boxes, grow=0.15 + 0.15 * attempt)
        left, top, right, bottom = _piece(original.size, mask)
        piece, piece_mask = result.crop((left, top, right, bottom)), mask.crop((left, top, right, bottom))
        size = _work_size(right - left, bottom - top, WORK_SIDE)
        status("Maeve is describing the spot…")
        described = _ask(chat, model, piece, (
            f"Describe this picture as it should look after this change: {instruction} (that spot should show: "
            f"{change['after']}). Describe the whole picture as it would then look, in 40 to 70 words: what is "
            "there, materials, colours, light, and photo style. Don't mention the change or what was removed."),
            tokens=200)
        prompt = " ".join(described.replace("*", "").split())
        status("Maeve is redrawing just that part…")
        start = prefill(piece, piece_mask) if change.get("remove") else piece
        drawn = _render(prompt, start.resize(size, Image.Resampling.LANCZOS), size,
                        mask=piece_mask.resize(size, Image.Resampling.LANCZOS), output=output,
                        denoise=REMOVE_DENOISE if change.get("remove") else CHANGE_DENOISE,
                        check_cancelled=check_cancelled)
        drawn = drawn.resize(piece.size, Image.Resampling.LANCZOS)
        result = result.copy()
        result.paste(Image.composite(drawn, piece, piece_mask), (left, top))
        notes.append(prompt)
        if not change.get("remove"):
            break
        status("Maeve is checking the result…")
        still = locate(chat, model, result.crop((left, top, right, bottom)), change["target"])
        if not still:
            break
        notes.append(f"{change['target']} was still visible after try {attempt + 1}.")
    path = output / "edited.png"
    result.save(path)
    unchanged = ImageChops.difference(original, result).point(lambda v: 255 if v > 2 else 0).convert("L")
    changed = sum(1 for v in unchanged.getdata() if v) / (original.width * original.height)
    (output / "edit.json").write_text(json.dumps({
        "source": str(source_path), "instruction": instruction, "plan": change, "boxes": boxes, "prompts": notes,
        "changed_share": round(changed, 4)}, indent=2) + "\n", encoding="utf-8")
    return path, change, changed


def describe_for_restyle(chat, model, image, recipe):
    """What's in the picture, described as it will look in the new style, background included. Styles made from
    character pictures otherwise restyle only the people and animals and leave rooms and scenery photographic."""
    return " ".join(_ask(chat, model, image, (
        f"This picture will be redrawn completely in this style: {recipe}\n\nDescribe exactly what is in the "
        "picture as it will look in that style: every person, animal and object, where each one is (left, "
        "right, front, back), poses, clothing, colours, the setting and the viewpoint. For EVERY part, including "
        "the walls, floor, furniture, plants, sky and background, say how that style renders it (its materials, "
        "shading and finish in that style), so nothing is left looking like a real photograph. 100 to 160 words. "
        "Don't use the words photo, photograph, photorealistic, realistic or camera."), tokens=400)
        .replace("*", "").split())


def restyle(chat, model, source_path, style, output_root, strength=None, maeve_in_it=False, status=lambda _m: None,
            check_cancelled=None, use_depth=True):
    """Redraw the picture in a saved style, keeping what's in it. strength: 0.4 (close to the original) to 0.9."""
    import maeve

    import maeve_watermark

    with Image.open(maeve_watermark.clean(source_path)) as original:  # the clean original (Dec 12)
        original = ImageOps.exif_transpose(original).convert("RGB")
    status("Maeve is looking at what's in the picture…")
    content = describe_for_restyle(chat, model, original, style["recipe"])
    look = maeve.style_look(style)
    adapter = maeve.IMAGE_ADAPTER if maeve_in_it else None
    prompt = (f"{look}. Scene: {content} The entire picture, background and surroundings included, is in this "
              f"style, nothing photographic: {look}")
    if maeve_in_it:
        prompt = "jaegerchar, " + prompt
    size = _work_size(*original.size, STYLE_SIDE)
    output = Path(output_root) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output.mkdir(parents=True)
    depth = None
    if use_depth and depth_available():
        status("Maeve is mapping the picture's layout…")
        depth = depth_map(original.resize(size, Image.Resampling.LANCZOS), output)
        depth.save(output / "depth.png")
    status(f"Maeve is redrawing it in your {style['name']} style…")
    drawn = flatten(original.resize(size, Image.Resampling.LANCZOS))
    if depth is not None:
        # The depth control holds the layout, so the picture can be redrawn freely in the style.
        passes = DEPTH_PASSES if strength is None else (max(0.3, min(float(strength), 1.0)),)
    else:
        # Two passes: the first redraws most of the picture over its flattened layout, the second redraws the
        # result again, which pushes the whole picture into the style while the layout carries over.
        passes = (max(0.3, min(float(strength or 0.95), 0.95)), SECOND_PASS)
    for denoise in passes:
        drawn = _render(prompt, drawn, size, denoise=denoise, adapter=adapter, label="restyle",
                        extra_adapters=maeve.style_adapters(style), output=output, check_cancelled=check_cancelled,
                        depth=depth, depth_strength=DEPTH_STRENGTH)
    path = output / "restyled.png"
    drawn.save(path)
    (output / "restyle.json").write_text(json.dumps({
        "source": str(source_path), "style": style["name"], "passes": passes, "depth": depth is not None,
        "prompt": prompt},
        indent=2) + "\n", encoding="utf-8")
    return path
