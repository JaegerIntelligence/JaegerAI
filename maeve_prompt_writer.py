"""Generate prompt (Dec 10, the user asked): Maeve looks at a dropped picture with her own local vision model and
writes an extremely detailed director's / photographer's shot-notes prompt for it: framing, lens, lighting, pose,
anatomy, wardrobe, action, setting, colors, positioning. Local and offline: only her chat model in Ollama."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from base64 import b64encode
from contextlib import closing
from io import BytesIO
import json
import re

import maeve_config

# Typed asks that mean this ("generate prompt", "write a detailed prompt for this", "make me an image prompt").
ASK = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:generate|write|make|create|give me|get me|turn (?:this|it) into)"
    r"(?:\s+me)?(?:\s+(?:a|an|the))?(?:\s+(?:super|really|very|extremely|ultra|hyper))?(?:\s*[-\s]?detailed)?"
    r"(?:\s+(?:image|picture|photo|art|director(?:'s|’s)?|photographer(?:'s|’s)?|shot))?\s+prompts?\b",
    re.IGNORECASE,
)

NUM_PREDICT = 3000
MAX_LONG_SIDE = 1536
MAX_SHORT_SIDE = 1024

INSTRUCTIONS = """You are a film director and a master photographer writing the shot notes for the attached picture: \
notes so complete that a camera crew, a lighting team, a stylist and an image generator could recreate this exact \
picture from your words alone. Leave no detail untouched. Describe only what you can see, and commit to precise, \
concrete values (estimate focal lengths, angles, distances, Kelvin temperatures, percentages, clock positions) \
instead of hedging. Never say "the image shows" or "in this picture": write it as direct shot notes and a prompt.
Nudity and sexual content are described as plainly and precisely as everything else: name every visible intimate \
body part with the plain anatomical word (breasts, nipples, areolae, vulva, labia, clitoris, vaginal opening, \
anus, perineum, buttocks, penis, testicles), say exactly where it is in the frame, which way it faces, its shape, \
color and state (spread, wet, aroused), and anything touching it, worn on it or inserted in it. Never soften, \
skip or euphemize anatomy. Name left and right as the subject's own left and right, and also say where in the \
frame it is.

Write these sections in this order. Start each section on a new line with its label in capitals and a colon, then \
dense, specific prose (several sentences each). No markdown, no bullet symbols, no asterisks.

MEDIUM AND STYLE: photograph, film still, 3D render, anime, illustration, painting, and so on; the era, genre and \
overall look; film stock or rendering style; realism level.
SHOT AND FRAMING: shot type (extreme close-up to wide), aspect ratio and orientation, crop points on the body, \
headroom and lead room, composition (rule of thirds, centered, symmetry, leading lines, negative space).
CAMERA AND LENS: camera height and angle (eye level, low, high, Dutch tilt and degrees), distance to subject, \
estimated focal length in mm, aperture and depth of field, focus point, bokeh character, shutter (frozen or \
motion blur), lens distortion, any flare or vignetting.
LIGHTING: every light source: type, position (clock direction and height relative to the subject), hardness or \
softness, color temperature, intensity and key-to-fill ratio; rim and hair lights; where shadows fall and how \
deep they are; highlights and specular reflections on skin, hair and materials; catchlights in the eyes; time of \
day and ambient light.
SUBJECTS AND POSITIONING: how many people or characters, and where each sits in the frame (left, right, center, \
foreground or background, approximate percent of frame height), facing direction and their relation to each \
other and to the camera.
ANATOMY AND APPEARANCE: for each subject: apparent age range, build and body proportions, height impression, skin \
tone and undertone, skin texture (pores, freckles, moles, blemishes, sheen, makeup), face shape, eyes (shape, \
color, lashes), eyebrows, nose, lips, jawline, ears; hair color with highlights and roots, length, texture, \
parting, styling and exactly how it falls; any tattoos, piercings, scars or non-human features (ears, tails, \
horns, wings).
POSE AND BODY LANGUAGE: weight distribution and stance; spine, hip and shoulder angles; head tilt and turn; gaze \
direction; each arm, elbow, wrist, hand and individual finger placement; each leg, knee and foot; contact \
points with furniture, props, the ground or other people; tension or relaxation in the body.
EXPRESSION AND EMOTION: facial expression in detail (brows, eyes, mouth, jaw), the emotion and its intensity, \
and the energy the subject projects.
WARDROBE AND ACCESSORIES: every garment from head to toe: type, cut, fit, fabric, texture, color, pattern, \
condition, how it drapes, folds or clings, what is covered and what is exposed; footwear; jewelry, glasses, \
bags, weapons, held objects.
ACTION AND MOTION: what is happening in this exact moment, what just happened and what is about to happen; any \
movement in hair, fabric, water, particles or the camera.
SETTING AND BACKGROUND: location type, architecture or landscape; the foreground, midground and background in \
order; props and set dressing with their positions; floor, walls, sky; weather and atmosphere (haze, fog, dust, \
rain, smoke); how blurred the background is.
COLOR AND GRADE: the dominant and accent colors with descriptive names and approximate hex values, the color \
harmony, saturation and contrast levels, black and white points, the color grade or LUT feel, film grain or \
digital noise, sharpness, any post-processing.
MOOD AND STORY: the atmosphere, the story the frame tells, and the references it evokes.
FULL PROMPT: one long flowing paragraph that merges every detail above into a single ready-to-paste image \
generation prompt, written as shot notes, most important details first."""


REGIONS = ("top_left", "top_center", "top_right", "middle_left", "center", "middle_right", "bottom_left",
           "bottom_center", "bottom_right")
SUBJECT_FIELDS = {
    "who": "what kind of person or character, apparent adult age range",
    "highest_in_frame": "the body part nearest the TOP edge of the frame",
    "lowest_in_frame": "the body part nearest the BOTTOM edge of the frame",
    "closest_to_camera": "the body parts nearest the lens",
    "head": "where the head is in the frame, upright / upside down / sideways, what it rests on, tilt",
    "face_and_gaze": "expression, mouth open or closed, where the eyes look",
    "torso": "where the chest and belly are and which way they face",
    "hips_and_buttocks": "height of the hips compared with the head and shoulders, which way the buttocks face",
    "left_arm": "her own left arm: shoulder, elbow, wrist, hand, what it touches",
    "right_arm": "her own right arm: shoulder, elbow, wrist, hand, what it touches",
    "left_leg": "her own left leg: thigh direction, knee bent or straight and where it points, shin, where the foot is",
    "right_leg": "her own right leg: thigh direction, knee bent or straight and where it points, shin, where the "
                 "foot is",
    "feet": "where each foot is in the frame, which body part it is next to, whether the soles or the tops face "
            "the camera, which way the toes point",
    "skin_and_fluids": "skin tone, sheen, wetness, drops, fluids and where",
}
MAP_INSTRUCTIONS = """Map this picture precisely before anyone writes about it. Work region by region: first say \
what occupies each ninth of the frame, then use those positions to work out the pose. Trace the body: find the \
head, follow the neck to the shoulders and torso, then each arm, then the hips, then each leg from thigh to knee to \
foot. Do not assume a common pose: decide from what is actually where. Say which parts are upside down. Count \
tails, limbs and people exactly. Name nudity and intimate anatomy plainly with anatomical words and say exactly \
where each part is and what is on or in it. Left and right mean the subject's own left and right. The first \
picture is the whole frame; the next four are zoomed views of its top-left, top-right, bottom-left and \
bottom-right quarters: use them for small details (piercings, rings, hair ends, tail tips, anatomy). Answer in JSON."""

CHECK_INSTRUCTIONS = """Below is a first map of this picture. Check every field against the pictures (the whole \
frame first, then zoomed top-left, top-right, bottom-left and bottom-right quarters) and return the corrected map \
in the same JSON shape. Check especially: whether the body is folded at the hips or arched, where the knees and \
feet really are, which way the soles face, the hair length, the exact tail count, every visible intimate body part \
(named plainly), every piercing, ring and inserted object, and left versus right. Fix anything wrong, add \
anything missed, keep what is right. Answer in JSON."""


def map_payload(model, encoded, tiles=(), first_map=None):
    text_fields = {key: {"type": "string", "description": text} for key, text in SUBJECT_FIELDS.items()}
    subject = {"type": "object",
               "properties": text_fields,
               "required": list(SUBJECT_FIELDS)}
    schema = {"type": "object", "properties": {
        "medium": {"type": "string"},
        "regions": {"type": "object", "properties": {key: {"type": "string"} for key in REGIONS},
                    "required": list(REGIONS)},
        "camera": {"type": "string", "description": "camera height, which side of the subject it looks from "
                                                     "(from her head, her feet, her side, above), tilt"},
        "people_count": {"type": "integer"},
        "subjects": {"type": "array", "items": subject},
        "setting": {"type": "string"},
        "text_and_watermarks": {"type": "string"},
    }, "required": ["medium", "regions", "camera", "people_count", "subjects", "setting", "text_and_watermarks"]}
    return {
        "model": model,
        "messages": [{"role": "user", "images": [encoded, *tiles], "content": MAP_INSTRUCTIONS if first_map is None
                      else CHECK_INSTRUCTIONS + "\n\nFIRST MAP\n" + json.dumps(first_map, ensure_ascii=False)}],
        "format": schema, "stream": False, "think": False,
        "options": {"num_ctx": max(16384, maeve_config.context_size()), "num_predict": 2500, "temperature": 0.1},
    }


def body_map(chat, model, encoded, tiles=(), *, check=True, status=None, check_cancelled=None):
    """Structured map of regions, pose and anatomy (whole frame + zoomed quarters), then a second look that
    checks and corrects it. chat(payload) -> Ollama /api/chat result. Returns a dict, or None if unreadable
    (the notes are then written without it)."""
    def ask(first=None):
        try:
            result = json.loads(chat(map_payload(model, encoded, tiles, first))["message"]["content"])
        except (KeyError, TypeError, ValueError):
            return None
        return result if isinstance(result, dict) and result.get("subjects") is not None else None

    first = ask()
    if first is None or not check:
        return first
    if check_cancelled:
        check_cancelled()
    if status:
        status("Maeve is double-checking the pose and details…")
    return ask(first) or first


def frame_size(path):
    from maeve_hub_photo_reference import local_reference_frame

    frame, _size = local_reference_frame(path)
    with closing(frame):
        return frame.size


# Short separate questions (Dec 10 test on the user's picture: asked one at a time, her model read the pose right
# 7/9 times; asked inside one long description it said "backbend" every time). Each: key, question, choices
# (None = free answer), and when to ask it.
QUESTIONS = (
    ("people", "How many people or characters are in this picture? Answer with the number, then one sentence "
               "saying who they are.", None, None),
    ("dress", "Is the main person nude, partly dressed, or fully dressed?", ("nude", "partly dressed",
              "fully dressed", "no person"), None),
    ("pose", "Which best describes the main person's pose?", (
        "standing", "walking or running", "sitting", "kneeling", "squatting", "on all fours",
        "lying on her or his back", "lying on the front", "lying on the side",
        "backbend or bridge with the belly up", "legs folded back over the body (plow or jackknife), hips up",
        "bent over at the waist", "other"), "person"),
    ("lying_pose", "She or he is lying down. Which is it?", (
        "(a) backbend or bridge, belly pushed up, back off the floor",
        "(b) legs folded back over the body (plow or jackknife), hips up over the chest",
        "(c) legs raised straight up", "(d) knees bent with the feet on the floor near the hips",
        "(e) legs flat or stretched out", "(f) something else"), "lying"),
    ("feet_visible", "Are the person's feet visible in the picture?", ("yes, both", "one", "no"), "person"),
    ("back_on_floor", "Are the person's shoulders and upper back resting on the floor or bed?", ("yes", "no"),
     "person"),
    ("hips_over_head", "Are the person's hips higher in the picture than the head?", ("yes", "no"), "person"),
    ("feet_by_head", "Are the person's feet beside or above the head?", ("yes", "no"), "feet"),
    ("soles", "Do the soles of the feet face the camera?", ("yes, both", "one", "no"), "feet"),
    ("toes", "In the picture, which edge do the tips of the toes point toward?", ("the top edge",
             "the bottom edge", "the left edge", "the right edge"), "feet"),
    ("view", "From where does the camera see the person?", ("from the front", "from behind", "from the left side",
             "from the right side", "from the head end", "from the feet end", "from above", "from below"),
     "person"),
    ("hair", "Where do the ends of the person's hair reach on the body, ignoring how it falls on the floor?",
     ("shaved or very short", "above the jaw", "jaw or chin", "neck", "shoulders", "chest", "waist or longer"),
     "person"),
    ("creature", "Does the person have animal or fantasy features (animal ears, tails, horns, wings)? Name each "
                 "and its color, and count the tails tip by tip.", None, "person"),
    ("intimate", "Name plainly every intimate body part that is visible (breasts, nipples, vulva, labia, anus, "
                 "penis, testicles, buttocks), where each one is in the picture and which way it faces.", None,
     "nude"),
    ("inserted", "Is anything inserted in or touching the anus, vagina or penis? Say exactly what and where.", None,
     "nude"),
    ("vulva_place", "Where is the vulva in relation to the anus?", ("not visible", "just below the anus in the "
                    "picture", "just above the anus in the picture", "no anus visible, vulva between the legs",
                    "other"), "nude"),
    ("ears", "What kind of ears does the person have?", ("human", "fox", "cat", "wolf or dog", "rabbit",
             "elf (pointed)", "other animal", "not visible"), "person"),
    ("nipple_piercing", "Look closely at each visible nipple. Is either nipple pierced? Only say pierced if you can "
                        "clearly see metal through it.", ("no", "her or his left nipple", "her or his right nipple",
                                                          "both nipples", "nipples not visible"), "nude"),
    ("navel_piercing", "Is there a piercing in the navel? Only say yes if you clearly see jewelry in the navel.",
     ("no", "yes", "navel not visible"), "nude"),
    ("nose_piercing", "Is the nose pierced?", ("no", "one nostril", "both nostrils", "septum (middle)",
                                               "nose not visible"), "person"),
    ("piercings", "Besides nipples, navel and nose, list any other piercings, rings and jewelry on the body (ears, "
                  "lips, tongue, genitals, fingers, toes) and exactly where each one is. Say none if there are none.",
     None, "person"),
)


def question_payload(model, encoded, question, choices):
    if choices:
        schema = {"type": "object", "properties": {"answer": {"type": "string", "enum": list(choices)},
                                                   "detail": {"type": "string"}}, "required": ["answer", "detail"]}
        text = question + " Answer with one of the choices and one short sentence of detail."
    else:
        schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
        text = question + " Answer plainly and briefly."
    return {"model": model, "messages": [{"role": "user", "content": text, "images": [encoded]}],
            "format": schema, "stream": False, "think": False,
            "options": {"num_ctx": max(16384, maeve_config.context_size()), "num_predict": 400,
                        "temperature": 0.1}}


def ask_questions(chat, model, encoded, *, status=None, check_cancelled=None):
    """The QUESTIONS, one request each. Returns {key: "answer - detail"} for the ones asked and answered."""
    facts, person, nude, lying, feet = {}, True, False, False, True
    for key, question, choices, when in QUESTIONS:
        if ((when == "person" and not person) or (when == "nude" and not nude) or (when == "lying" and not lying)
                or (when == "feet" and not (person and feet))):
            continue
        if check_cancelled:
            check_cancelled()
        try:
            reply = json.loads(chat(question_payload(model, encoded, question, choices))["message"]["content"])
        except (KeyError, TypeError, ValueError):
            continue
        answer = str(reply.get("answer", "")).strip()
        detail = str(reply.get("detail", "")).strip()
        if not answer:
            continue
        if key == "people":
            person = not re.match(r"^\s*(0|no|none|zero)\b", answer, re.I)
        if key == "dress":
            person = answer != "no person"
            nude = answer in ("nude", "partly dressed")
        if key == "pose":
            lying = answer.startswith("lying")
        if key == "feet_visible":
            feet = answer != "no"
        facts[key] = f"{answer} - {detail}" if detail else answer
    return derive_pose(facts)


FOLDED = ("legs folded back over the torso (plow / jackknife): shoulders and upper back on the floor, spine curled "
          "forward (not arched), hips stacked up over the chest, legs swung back over the body so the feet rest "
          "beside the head")


def derive_pose(facts):
    """Short yes/no answers are more reliable than one pose label (Dec 10 tests): back on the floor + hips above
    the head + feet beside the head can only be the folded pose, so say so plainly."""
    def yes(key):
        return facts.get(key, "").casefold().startswith("yes")

    if (yes("back_on_floor") and yes("hips_over_head") and yes("feet_by_head")) or \
            facts.get("lying_pose", "").startswith("(b)"):
        facts["pose"] = FOLDED
        facts.pop("lying_pose", None)
    return facts


def encode_tiles(path, size=1024, overlap=0.12):
    """Zoomed quarters (top-left, top-right, bottom-left, bottom-right, slightly overlapping) as base64 JPEGs."""
    from maeve_hub_photo_reference import local_reference_frame

    frame, _size = local_reference_frame(path)
    tiles = []
    with closing(frame):
        width, height = frame.size
        half_w, half_h = width / 2, height / 2
        pad_w, pad_h = width * overlap / 2, height * overlap / 2
        for top in (0, 1):
            for left in (0, 1):
                box = (round(max(0, left * half_w - pad_w)), round(max(0, top * half_h - pad_h)),
                       round(min(width, (left + 1) * half_w + pad_w)), round(min(height, (top + 1) * half_h + pad_h)))
                with closing(frame.crop(box)) as tile, BytesIO() as buffer:
                    tile.thumbnail((size, size))
                    tile.save(buffer, format="JPEG", quality=92)
                    tiles.append(b64encode(buffer.getvalue()).decode("ascii"))
    return tiles


def encode_view(path):
    """The picture at a size her vision model reads in detail (up to 1536 x 1024), as base64 JPEG."""
    from maeve_hub_photo_reference import local_reference_frame

    frame, _size = local_reference_frame(path)
    with closing(frame):
        width, height = frame.size
        scale = min(1.0, MAX_LONG_SIDE / max(width, height), MAX_SHORT_SIDE / min(width, height))
        with closing(frame.copy()) as view, BytesIO() as buffer:
            if scale < 1:
                view.thumbnail((max(1, round(width * scale)), max(1, round(height * scale))))
            view.save(buffer, format="JPEG", quality=92)
            return b64encode(buffer.getvalue()).decode("ascii")


FACT_LABELS = {
    "people": "people in the picture", "dress": "dressed or nude", "pose": "pose", "lying_pose": "lying pose",
    "feet_visible": "feet visible",
    "back_on_floor": "shoulders and upper back on the floor", "hips_over_head": "hips higher than the head",
    "feet_by_head": "feet beside or above the head", "soles": "soles facing the camera", "toes": "toes point",
    "view": "camera sees the person", "hair": "hair length (where the ends reach)",
    "creature": "animal or fantasy features", "intimate": "visible intimate anatomy",
    "inserted": "inserted or touching", "piercings": "other jewelry", "vulva_place": "vulva position",
    "ears": "ears", "nipple_piercing": "nipple piercing", "navel_piercing": "navel piercing",
    "nose_piercing": "nose piercing",
}


def payload(model, encoded, extra="", body_map=None, frame=None, facts=None):
    text = INSTRUCTIONS
    if facts:
        text += ("\n\nVERIFIED FACTS: answers to separate, careful questions about this picture. They are correct "
                 "and override anything else, including the body map: build the pose, framing and anatomy around "
                 "them, and include every one in the notes and in FULL PROMPT. Copy the pose fact into POSE AND BODY LANGUAGE "
                 "and FULL PROMPT, and the intimate anatomy and inserted facts, with their positions, into ANATOMY AND "
                 "APPEARANCE and FULL PROMPT. FULL PROMPT must name the pose, every visible intimate body part with its "
                 "position, every inserted object and every piercing exactly as in these facts; a piercing answered "
                 "no or not visible does not exist. When the spine is curled forward, never call it arched. Do not "
                 "repeat this list itself at the end.\n"
                 + "\n".join(f"- {FACT_LABELS.get(key, key)}: {value}" for key, value in facts.items()))
    if frame:
        width, height = frame
        shape = "landscape" if width > height * 1.05 else "portrait" if height > width * 1.05 else "square"
        text += (f"\n\nFRAME (measured): {width} x {height} pixels, {shape}, aspect ratio about "
                 f"{width / height:.2f}:1. Use exactly this.")
    if body_map:
        text += ("\n\nBODY MAP: a careful first look at this picture, checked region by region. Treat every fact in "
                 "it as correct: keep all of them (pose, which way the body faces, what is highest, lowest and "
                 "nearest the camera, limb by limb placement, counts, hair length, exposed anatomy, jewelry and "
                 "inserted objects), never contradict them, and add the finer detail you see. Every intimate body part, piercing and inserted object \
the map names must appear, by its plain anatomical name, in ANATOMY AND APPEARANCE, POSE AND BODY LANGUAGE and \
FULL PROMPT. Do not repeat the map itself in your answer.\n"
                 + json.dumps(body_map, ensure_ascii=False, indent=1))
    if extra.strip():
        text += f"\n\nthe user also asked: {extra.strip()}"
    return {
        "model": model,
        "messages": [{"role": "user", "content": text, "images": [encoded]}],
        "stream": False, "think": False,
        "options": {"num_ctx": max(16384, maeve_config.context_size()), "num_predict": NUM_PREDICT,
                    "temperature": 0.35, "top_p": 0.9, "repeat_penalty": 1.05},
    }


def extra_direction(question):
    """What the user typed beyond the ask itself ("generate prompt, focus on the lighting")."""
    rest = ASK.sub("", question or "", count=1).strip(" \t\n,.:;-–—")
    rest = re.sub(r"^(?:for|from|of|about)\s+(?:this|it|the)(?:\s+(?:image|picture|photo|pic))?\b[\s,.:;-]*", "",
                  rest, flags=re.IGNORECASE)
    return rest.strip()


def clean(text):
    """Tidy the model's notes: no markdown marks, labels on their own lines, no trailing filler."""
    text = re.split(r"\n\s*(?:BODY MAP|VERIFIED FACTS|FRAME \(measured\))\b", text, maxsplit=1)[0]
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"^\s*#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*•]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def is_ask(question):
    return bool(question) and bool(ASK.match(question))


# ---- Dec 12 (The user asked "swap the generate prompt to joycaption"): JoyCaption Pre-Alpha writes the prompt. ----
# The same offline JoyCaption the LoRA trainer uses (tools/joycaption.py, runtime/models/joycaption-pre-alpha, run
# by runtime/krea2-training's Python, ~10 GB VRAM). Its one fixed ask is "A descriptive caption for this image", so
# typed directions ("focus on the lighting", "make it anime") are applied afterwards by Maeve's chat model, text
# only. If JoyCaption is missing or fails, Generate prompt falls back to Maeve's own shot notes (above).
JOYCAPTION_TOKENS = 700   # the trainer uses 300 (~220 words); a prompt gets room for every detail it sees


def joycaption_ready():
    import maeve_lora_trainer

    return maeve_lora_trainer.joycaption_ready()


def joycaption_caption(source, work, cancelled=None, timeout=600):
    """JoyCaption's caption of one picture (models load each time: about 20 s, then about 10-30 s)."""
    import subprocess
    import time

    import maeve_lora_trainer as trainer

    work.mkdir(parents=True, exist_ok=True)
    listing, out, log_path = work / "pictures.json", work / "captions.json", work / "log.txt"
    listing.write_text(json.dumps([str(source)]), encoding="utf-8")
    out.unlink(missing_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([str(trainer.RUNTIME / "python/python.exe"), "-I", str(trainer.JOYCAPTION_SCRIPT),
                                    str(listing), str(out), str(JOYCAPTION_TOKENS)], stdout=subprocess.DEVNULL,
                                   stderr=log, creationflags=trainer.NO_WINDOW)
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if cancelled is not None and cancelled():
                    raise InterruptedError("Prompt canceled.")
                if time.monotonic() > deadline:
                    raise TimeoutError("JoyCaption took too long.")
                time.sleep(0.25)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    try:
        text = str(json.loads(out.read_text(encoding="utf-8")).get(str(source), ""))
    except (OSError, ValueError):
        text = ""
    if not text.strip():
        tail = log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:] if log_path.is_file() else []
        raise RuntimeError("JoyCaption returned no caption" + (f": {tail[0][:200]}" if tail else "."))
    return text


def joycaption_prompt(text, frame=None):
    """JoyCaption's caption as a generation-ready prompt: no "This image is", no signature or watermark lines
    (a generator would paint them in), the size at the end."""
    text = " ".join(str(text).split())
    text = re.sub(r"^(?:This|The)\s+(?:image|picture|artwork|illustration|photo(?:graph)?)\s+is\s+(?:an?\s+)?", "A ",
                  text, flags=re.IGNORECASE)
    text = re.sub(r"^This\s+is\s+(?:an?\s+)?", "A ", text, flags=re.IGNORECASE)
    sentences = re.split(r"(?<=[.!?])\s+", text)
    drop = re.compile(r"\b(?:signed|signature|watermark|artist's name|artist’s name|logo|website|patreon|username)\b",
                      re.IGNORECASE)
    kept = [s for s in sentences if not drop.search(s)]
    # A base model can stop mid-sentence when it runs out of room: end on the last whole sentence.
    if kept and not re.search(r"[.!?]\"?$", kept[-1]) and len(kept) > 1:
        kept = kept[:-1]
    text = " ".join(kept).strip()
    if frame:
        width, height = frame
        shape = "portrait" if height > width * 1.05 else "landscape" if width > height * 1.05 else "square"
        text += f" {shape.capitalize()} orientation, {width} x {height}."
    return text


def direction_payload(model, prompt, direction):
    """Maeve's chat model applies the user's typed direction to JoyCaption's prompt (text only)."""
    ask = (f"Here is a detailed image-generation prompt written from a picture:\n\n{prompt}\n\nthe user asked: "
           f"\"{direction}\". Rewrite the prompt following that, as one generation-ready prompt in plain direct "
           "sentences. Keep every detail that the request doesn't change, word explicit anatomy, nudity and sex as "
           "plainly as the original, and invent nothing that wasn't asked for. Reply with only the prompt.")
    return {"model": model, "think": False, "stream": True, "keep_alive": maeve_config.keep_alive(),
            "messages": [{"role": "user", "content": ask}],
            "options": {"num_ctx": 8192, "temperature": 0.3, "num_predict": 1500}}
