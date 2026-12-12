"""Read pose, framing, and wardrobe cues from a local or random still."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import maeve_config
from base64 import b64encode
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import json
from math import sqrt
from pathlib import Path
from random import sample
import re
import sys
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


IMAGE_FORMATS = ("PNG", "JPEG", "WEBP")
MAX_LOCAL_BYTES = 25 * 1024 * 1024
MAX_LOCAL_PIXELS = 50_000_000
MAX_GALLERY_BYTES = 8 * 1024 * 1024
MAX_GALLERY_PIXELS = 16_000_000
REFERENCE_MAX_SIDE = 1152
REFERENCE_PIXEL_BUDGET = 1024 * 1024
POSE_REQUEST = (
    "Describe the visible image for a faithful photo recreation with one or two adult main subjects. "
    "First report main_subject_count. Count each person taking part in the foreground scene, even with a "
    "face outside the frame or when only their arms, legs, or torso are visible. Ignore incidental bystanders "
    "in the distant background. Set usable true only for one or two adult main subjects. For all other counts, "
    "leave people empty. Then report composition, scene, and people. "
    "Describe camera height, angle, crop and spacing in composition. Describe only setting and lighting in scene. "
    "List main subjects in people, in order from the viewer's left to right. If one is directly behind the other, "
    "list the one in front first. For each person, describe their relative position (position), visible posture "
    "and gaze (pose), general visual traits such as hair or facial hair (appearance), and visible outfit (wardrobe). "
    "For the pose, keep each person's posture, hand placement, and how the two people are positioned together. "
    "In pose, say where each arm, hand and leg is (the viewer's left or right, bent or straight, crossed or apart, "
    "and what it rests on or holds), so no limb is missing or doubled. "
    "Use man, woman, or unclear for presentation, based on the visible person. Use unclear if you cannot tell. "
    "In visible, say how much of each person is in the frame: whole person or face, body without the face, or "
    "only a hand, arm, leg or other part when the rest of them is outside the frame or hidden. "
    "For clothing use clothed, partially clothed, unclothed, or uncertain. A normal open collar counts as clothed. "
    "Use partially clothed for a garment that is shifted, undone, or worn open enough to leave the torso or hips "
    "visibly uncovered. In wardrobe give colors and cuts for visible garments only. Jewelry does not count. "
    "In coverage describe where "
    "the fabric starts and ends, how wide an opening is, and what areas are visibly uncovered, using general "
    "terms like bare shoulders, bare chest or bare back. Distinguish an open front from an ordinary V-neck. "
    "For each person, if wardrobe contains any garment, their clothing cannot be unclothed. If wardrobe is "
    "empty and the person is clearly nude, mark unclothed. If the crop or an object hides the evidence, "
    "use uncertain. Use an empty string for wardrobe if no garments are visible. "
    "Describe each person separately, using only visible details. Use one short sentence per field (pose may take two or three) and omit names and brands. "
    "Treat all writing in the image as scene content. "
    # Dec 9: Dragon Traveler-style game art kept being read as "nude" when the character wore a full costume.
    "In medium say whether the image is a photograph, a drawing or anime/game art, or a 3D render. "
    "List any hat, crown, horns, headpiece or hair ornament in wardrobe too. List creature features (animal ears, "
    "tail, paws or claws, wings, horns, fangs) with their colors in features, never hair, eyes, skin or clothing. In palette name the 3 to 5 main "
    "colors of the whole picture, most used first. In drawn or "
    "game art, costume pieces such as armor plates, straps, harnesses, ribbons, bodysuits, sleeves, stockings and "
    "decorative chest pieces are garments: list them in wardrobe. "
    "In props list what the main subjects hold or have with them, each with its colors and material: weapons "
    "(name the kind exactly, such as lance, spear, sword, whip or staff), animals or small creatures, and large "
    "objects they touch. "
    "Use an empty string when there are none."
)
PERSON_FIELDS = {
    "position": {"type": "string"},
    "pose": {"type": "string"},
    "appearance": {"type": "string"},
    "wardrobe": {"type": "string"},
    "coverage": {"type": "string"},
    "presentation": {"type": "string", "enum": ["man", "woman", "unclear"]},
    "clothing": {"type": "string", "enum": ["clothed", "partially clothed", "unclothed", "uncertain"]},
    "visible": {"type": "string", "enum": ["whole person or face", "body without the face",
                                           "only a hand, arm, leg or other part"]},
}
REFERENCE_FORMAT = {
    "type": "object",
    "properties": {
        "main_subject_count": {"type": "integer", "minimum": 0},
        "usable": {"type": "boolean"},
        "composition": {"type": "string"},
        "scene": {"type": "string"},
        "medium": {"type": "string", "enum": ["photograph", "drawing or anime art", "3D render"]},
        "props": {"type": "string"},
        "features": {"type": "string"},
        "palette": {"type": "string"},
        "people": {
            "type": "array", "maxItems": 2,
            "items": {"type": "object", "properties": PERSON_FIELDS, "required": list(PERSON_FIELDS)},
        },
    },
    "required": ["main_subject_count", "usable", "composition", "scene", "medium", "props", "features", "palette", "people"],
}
_MAEVE_SIDE = re.compile(r"^Maeve on the (left|right)(?:[.!:;,]\s*|\s*$)", re.IGNORECASE)
_LEADING_SIDE = re.compile(r"^(?:on\s+)?(?:the\s+)?(?:viewer['’]s\s+)?(left|right)\b", re.IGNORECASE)
_NO_GARMENTS = {"none", "nothing", "n/a", "no clothes", "no clothing", "no garments", "no visible garments",
                "nude", "unclothed", "fully nude"}
# A garment that covers the chest. When one is worn, "bare chest" in the coverage is a misread of a low neckline.
_CHEST_GARMENT = re.compile(
    r"\b(?:breast ?plate|chest ?(?:plate|piece|armou?r)|bra|bikini|top|corset|bodysuit|body suit|leotard|dress|"
    r"gown|shirt|blouse|bustier|halter|swimsuit|one-piece|tunic|robe|vest|cuirass|bodice|lingerie|bandeau|"
    r"pasties|nipple covers?|chest wrap|crop top|tube top|teddy|babydoll)s?\b"
    r"|\b(?:on|over|covering|across)\s+(?:the\s+|her\s+)?(?:chest|breasts|bust)\b", re.IGNORECASE)
# Only body parts a character can "wear" carry over to Maeve; her hair, eyes and skin stay hers (Dec 9: "white hair
# with teal streaks, heterochromia" slipped in as a feature).
_CREATURE_PART = re.compile(r"\b(?:ears?|tails?|paws?|claws?|talons?|wings?|horns?|antlers?|fangs?|fins?|scales|"
                            r"feathers?|antennae|hooves|halo)\b", re.IGNORECASE)
_NOT_HERS = re.compile(r"\b(?:hair|eyes?|eyed|heterochromia|skin|freckles|armou?r|dress|bodysuit|cape|outfit)\b",
                       re.IGNORECASE)


def creature_features(text):
    parts = [part.strip() for part in re.split(r"[,;]", text or "") if part.strip()]
    return ", ".join(part for part in parts if _CREATURE_PART.search(part) and not _NOT_HERS.search(part))


_BARE_CHEST = re.compile(r"\b(?:a\s+)?bare (?:chest|breasts?)\b", re.IGNORECASE)
_GALLERY_JPEG = re.compile(r"/content/[0-9]+/[a-zA-Z0-9_-]+\.jpg")


@dataclass(frozen=True)
class GallerySource:
    domain: str
    tag_id: int

    @property
    def page_host(self):
        return f"www.{self.domain}"

    @property
    def image_host(self):
        return f"cdn.{self.domain}"

    @property
    def random_page(self):
        return f"https://{self.page_host}/random/?sort=post_tag&label={self.tag_id}"


# The links exposed by each site's /tag/perfect-body/ page.
GALLERIES = (GallerySource("babehub.com", 3679), GallerySource("elitebabes.com", 9142))
SAVED_GALLERIES = Path(__file__).resolve().parent / "data/random-references"
ARCHIVE_CACHE = "1080p-archive"
ARCHIVE_IMPORT_MANIFEST = "manifest.json"
ARCHIVE_PRELOADED_MANIFEST = "preloaded.json"
MAX_ARCHIVE_MANIFEST_BYTES = 1024 * 1024
_SAVED_STILL = re.compile(r"[0-9a-f]{64}\.jpg")


@dataclass(frozen=True)
class ReferencePerson:
    position: str
    pose: str
    appearance: str
    wardrobe: str
    presentation: str
    clothing: str
    coverage: str
    visible: str = "whole person or face"

    @property
    def partial(self):
        """Only a hand, arm, leg or other part of this person is in the frame."""
        return self.visible.startswith("only")


@dataclass(frozen=True)
class LocalReference:
    composition: str
    scene: str
    people: tuple[ReferencePerson, ...]
    medium: str = "photograph"
    props: str = ""
    features: str = ""
    palette: str = ""

    @property
    def drawn(self):
        """The reference is drawn, anime/game art or a 3D render rather than a photo."""
        return self.medium != "photograph"


def reference_text(value, limit=900):
    if not isinstance(value, str):
        raise ValueError("The local vision model returned invalid reference details.")
    normalized = " ".join(value.split())
    if len(normalized) > limit:
        normalized = normalized[:limit]
    return normalized.rstrip(".!?,; ")


def parse_local_reference(description):
    people = description.get("people")
    count = description.get("main_subject_count")
    if type(count) is not int or count not in (1, 2) or not isinstance(people, list) or len(people) != count:
        raise ValueError("Choose a reference with one or two main subjects.")
    composition = reference_text(description.get("composition"))
    if not composition:
        raise ValueError("The local vision model did not describe the framing.")
    subjects = []
    for person in people:
        if not isinstance(person, dict):
            raise ValueError("The local vision model could not distinguish the people in the reference.")
        presentation = person.get("presentation")
        clothing = person.get("clothing")
        if (presentation not in PERSON_FIELDS["presentation"]["enum"]
                or clothing not in PERSON_FIELDS["clothing"]["enum"]):
            raise ValueError("The local vision model returned incomplete details about a subject.")
        position = reference_text(person.get("position"), 360)
        if len(people) == 2 and not position:
            raise ValueError("The local vision model could not distinguish the two positions.")
        wardrobe = reference_text(person.get("wardrobe"))
        if wardrobe.casefold() in _NO_GARMENTS:
            wardrobe = ""
        if wardrobe and clothing == "unclothed":
            clothing = "partially clothed"
        if clothing == "unclothed" and description.get("medium") in ("drawing or anime art", "3D render"):
            # Dec 9: revealing game-art costumes keep being read as nude. Follow the outfit in the frame instead
            # (a frame that really is nude still comes out nude, since the picture follows the image).
            clothing = "uncertain"
        coverage = reference_text(person.get("coverage"))
        if wardrobe and _CHEST_GARMENT.search(wardrobe) and _BARE_CHEST.search(coverage):
            # "Gold breastplate" + "bare chest" contradicts itself; the picture model then guesses.
            coverage = _BARE_CHEST.sub("a low, revealing neckline", coverage)
        subjects.append(ReferencePerson(
            position=position, pose=reference_text(person.get("pose")),
            appearance=reference_text(person.get("appearance")), wardrobe=wardrobe,
            presentation=presentation, clothing=clothing, coverage=coverage,
            visible=person.get("visible") if person.get("visible") in PERSON_FIELDS["visible"]["enum"]
            else "whole person or face",
        ))
    medium = description.get("medium")
    medium = medium if medium in REFERENCE_FORMAT["properties"]["medium"]["enum"] else "photograph"
    props = description.get("props")
    props = reference_text(props, 400) if isinstance(props, str) else ""
    if props.casefold() in _NO_GARMENTS | {"no props", "none visible"}:
        props = ""
    extras = []
    for key in ("features", "palette"):
        value = description.get(key)
        value = reference_text(value, 400) if isinstance(value, str) else ""
        value = "" if value.casefold() in _NO_GARMENTS | {"no props", "none visible"} else value
        extras.append(creature_features(value) if key == "features" else value)
    return LocalReference(composition, reference_text(description.get("scene")), tuple(subjects), medium, props,
                          *extras)


def reference_side(people, side):
    for index, person in enumerate(people):
        match = _LEADING_SIDE.match(person.position)
        if match and match[1].lower() == side:
            return index
    return int(side == "right")


# The user (Dec 7): a man in a reference stays himself; the user's likeness only when the direction asks for him.
PARTNER_ASKED = re.compile(
    r"\bpartner\b|\bmyself\b|\bmake\s+(?:it|him|the\s+man|them)\s+(?:into\s+|look\s+like\s+)?me\b|\b(?:as|into|is|be|with|to)\s+me\b|\b(?:that|it|this|he)(?:['’]?s|\s+is)\s+me\b|"
    r"\b(?:put|add|swap|replace)\s+(?:in\s+)?me\b|\bme\s+(?:and|&)\s+(?:you|maeve)\b|\b(?:you|maeve)\s+(?:and|&)\s+me\b",
    re.IGNORECASE)
# A man becomes Maeve only when the direction asks for her.
MAEVE_ASKED = re.compile(r"\bmaeve\b|\byourself\b|\b(?:as|into|be|with)\s+you\b|\b(?:you|maeve)\s+(?:and|&)\s+me\b|"
                         r"\bme\s+(?:and|&)\s+you\b", re.IGNORECASE)


def maeve_cast(reference, direction, partner_index=None, preserve_subjects=False):
    """(Index of the person drawn as Maeve or None, direction without a leading "Maeve on the left").
    She takes a woman's (or unclear person's) place, never a part-only person, and a man's only when asked."""
    people = reference.people
    if match := _MAEVE_SIDE.match(direction):
        return reference_side(people, match[1].lower()), direction[match.end():]
    if preserve_subjects:
        return None, direction
    candidates = [index for index, person in enumerate(people) if index != partner_index and not person.partial]
    for wanted in ("woman", "unclear"):
        for index in candidates:
            if people[index].presentation == wanted:
                return index, direction
    if candidates and MAEVE_ASKED.search(direction):
        return candidates[0], direction
    return None, direction


def partner_subject(reference, direction):
    if not PARTNER_ASKED.search(direction):
        return None
    men = [index for index, person in enumerate(reference.people) if person.presentation == "man" and not person.partial]
    if len(men) != 1:
        return None
    index = men[0]
    if len(reference.people) == 2 and (match := _MAEVE_SIDE.match(direction)):
        if reference_side(reference.people, match[1].lower()) == index:
            return None
    return index


def preserve_male_pair(reference, direction):
    return (len(reference.people) == 2 and all(person.presentation == "man" for person in reference.people)
            and _MAEVE_SIDE.match(direction) is None)


def photo_scene(reference, direction, *, partner_index=None, preserve_subjects=False):
    people = reference.people
    maeve_index, direction = maeve_cast(reference, direction, partner_index, preserve_subjects)
    parts = []
    partial_count = sum(person.partial for person in people)
    if len(people) == 2 and partial_count == 1:
        parts.append("A single photograph of one adult, with only part of a second person at the edge of the frame. "
                     "Do not add the rest of that second person")
    elif partial_count:
        parts.append("Only part of each person is in the frame. Show just those parts, cropped as in the reference, "
                     "and do not add the rest of anyone's body or a face")
    elif len(people) == 2:
        cast = "Maeve and one other person" if maeve_index is not None else "matching the two reference subjects"
        parts.append(f"A single photograph of exactly two distinct adults, {cast}")
    else:
        # Dec 9: hair, ribbons or chains in drawn references were redrawn as a second woman or a second sword.
        parts.append("A single picture of exactly one adult, with no second person, no extra arms or legs, "
                     "and no duplicated weapons")

    for index, person in enumerate(people):
        is_maeve = index == maeve_index
        keeps_appearance = not is_maeve and (index != partner_index or len(people) == 2)
        if index == partner_index and len(people) == 1:
            subject, subject_name = "The user, the adult man", "The user"
        elif is_maeve:
            subject = "Maeve, the adult woman"
            subject_name = "Maeve"
        else:
            subject_name = "The first person" if maeve_index is None and index == 0 else "The second person"
            description = ("a distinct adult with the reference's visible presentation"
                           if person.presentation == "unclear" else f"a distinct adult {person.presentation}")
            subject = f"{subject_name}, {description}"
            if person.partial:
                subject += (", of whom only the part visible in the reference appears (such as a hand or arm), "
                            "cut off by the frame edge, with no face and no rest of the body")
        parts.append(f"{person.position}: {subject}" if person.position else subject)
        if person.clothing == "unclothed":
            parts.append(f"{subject_name} is nude, with no clothing or added covering")
        elif person.wardrobe:
            parts.append(f"{subject_name} wears {person.wardrobe}")
            if person.coverage:
                parts.append(f"{subject_name}'s clothing coverage: {person.coverage}")
            if _CHEST_GARMENT.search(person.wardrobe) and not _BARE_CHEST.search(person.coverage):
                # Dec 9: a freer redraw sometimes dropped the top; the chest stays covered as in the reference.
                parts.append(f"{subject_name}'s chest stays covered by that outfit exactly as in the reference")
        else:
            parts.append(f"Keep {subject_name} in the same crop and show only the wardrobe visible in the reference")
            if person.coverage:
                parts.append(f"{subject_name}'s visible coverage: {person.coverage}")
        if keeps_appearance and person.appearance:
            parts.append(f"{subject_name}’s appearance is {person.appearance}")
        if person.pose:
            parts.append(f"{subject_name} takes this pose: {person.pose}")
        if is_maeve:
            # Dec 9: the reference character's white/green hair bled through under hers.
            parts.append("Maeve has her own her own hair in place of the reference character's hair, and "
                         "keeps any hat, crown, horns, headpiece or hair ornament the character wears")
            if getattr(reference, "features", ""):
                # Dec 9 (The user): paws, ears, tails and the like carry over to her.
                parts.append(f"Maeve has the character's creature features, in their colors: {reference.features}")
    if getattr(reference, "props", ""):
        parts.append(f"Keep these from the reference, unchanged: {reference.props}")
    parts.append("Keep each person's own garments and coverage. Do not add layers or swap outfits")
    if getattr(reference, "palette", ""):
        parts.append(f"Keep the reference's colors, with gold staying gold and white staying white: {reference.palette}")
    if len(people) == 2 and maeve_index is not None:
        parts.append("Maeve’s hair and face belong to Maeve alone")
    parts.append(f"Camera and framing: {reference.composition}")
    if reference.scene:
        parts.append(reference.scene)
    scene = ". ".join(parts) + "."
    if direction:
        scene += f" Apply these requested edits while keeping the other reference details: {direction}"
    return scene, bool(direction)


def allowed_url(url, host):
    address = urlsplit(url)
    return address.scheme == "https" and address.netloc == host


class GalleryRedirect(HTTPRedirectHandler):
    def __init__(self, host):
        self.host = host

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl, self.host):
            raise ValueError("The reference redirected away from the source site.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GalleryStills(HTMLParser):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.links = {}
        self.anchor = ""

    def image_path(self, url):
        try:
            if allowed_url(url, self.host):
                path = urlsplit(url).path
                if _GALLERY_JPEG.fullmatch(path):
                    return path
        except ValueError:
            pass
        return ""

    def handle_starttag(self, tag, attributes):
        if tag == "a":
            self.anchor = dict(attributes).get("href") or ""
            return
        if tag != "img":
            return
        preview = self.image_path(dict(attributes).get("src") or "")
        if not preview.endswith("_w400.jpg"):
            return
        original = self.image_path(self.anchor)
        stem = preview.removesuffix("_w400.jpg")
        same_still = original == stem + ".jpg" or original.startswith(stem + "_")
        paths = (original, preview) if same_still and original != preview else (preview,)
        self.links[preview] = tuple(f"https://{self.host}{path}" for path in paths)

    def handle_endtag(self, tag):
        if tag == "a":
            self.anchor = ""


def fetch(url, maximum, *, host):
    if not allowed_url(url, host):
        raise ValueError("Unexpected photo reference host.")
    headers = {"Accept": "text/html,image/jpeg", "Cache-Control": "no-cache", "User-Agent": "MaeveHub"}
    with build_opener(GalleryRedirect(host)).open(Request(url, headers=headers), timeout=5) as response:
        body = response.read(maximum + 1)
    if len(body) > maximum:
        raise ValueError("The reference exceeded the download limit.")
    return body


def local_reference_frame(path):
    with Path(path).open("rb") as file:
        data = file.read(MAX_LOCAL_BYTES + 1)
    if len(data) > MAX_LOCAL_BYTES:
        raise ValueError("Choose a reference that is 25 MiB or smaller.")
    frame = decode_reference(BytesIO(data), formats=IMAGE_FORMATS, max_pixels=MAX_LOCAL_PIXELS)
    return frame, reference_size(frame.size)


# Very wide frames (video captures are ~2.2:1) are cropped to this shape, centered, so poses and heads have room.
WIDEST_REFERENCE = 16 / 9


def reference_size(dimensions):
    width, height = dimensions
    if width > height * WIDEST_REFERENCE:
        width = round(height * WIDEST_REFERENCE)
    scale = min(REFERENCE_MAX_SIDE / max(width, height), sqrt(REFERENCE_PIXEL_BUDGET / (width * height)))
    # Fit the reference to the existing Krea pixel budget and latent grid.
    return tuple(max(384, 16 * round(edge * scale / 16)) for edge in (width, height))


def decode_reference(file, *, formats, max_pixels):
    pillow = str(Path(__file__).resolve().parent / "ai-toolkit/.venv/Lib/site-packages")
    if pillow not in sys.path:
        sys.path.append(pillow)
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise RuntimeError("The local reference image decoder is unavailable.") from error

    try:
        with Image.open(file, formats=formats) as source:
            if source.width * source.height > max_pixels:
                raise ValueError("The reference exceeded the pixel limit.")
            return ImageOps.exif_transpose(source).convert("RGB")
    except (Image.UnidentifiedImageError, Image.DecompressionBombError) as error:
        raise ValueError("Choose a readable PNG, JPEG, or WebP reference.") from error


def encode_reference_view(frame):
    """A larger view than encode_thumbnail for describing a reference, so a character in a wide video frame
    isn't a few hundred pixels tall (Dec 9: outfits in 1600x738 frames were read as "nude")."""
    with closing(frame.copy()) as view, BytesIO() as buffer:
        width, height = view.size
        scale = min(1.0, 1344 / max(width, height), 768 / min(width, height))
        if scale < 1:
            view.thumbnail((max(1, round(width * scale)), max(1, round(height * scale))))
        view.save(buffer, format="JPEG", quality=90)
        return b64encode(buffer.getvalue()).decode("ascii")


def encode_thumbnail(frame):
    with closing(frame.copy()) as thumbnail, BytesIO() as buffer:
        thumbnail.thumbnail((640, 640))
        thumbnail.save(buffer, format="JPEG", quality=88)
        return b64encode(buffer.getvalue()).decode("ascii")


def save_reference_canvas(frame, path, size):
    from PIL import Image, ImageOps

    width, height = frame.size
    if min(size) == 384 and max(width, height) > 3 * min(width, height):
        canvas = ImageOps.pad(frame, size, method=Image.Resampling.LANCZOS, color="#707070")
    else:
        canvas = ImageOps.fit(frame, size, method=Image.Resampling.LANCZOS)
    with canvas:
        canvas.save(path, format="PNG")


def random_reference(seen):
    """Choose a gallery and fresh still, retaining only fingerprints between requests."""
    for source in sample(GALLERIES, len(GALLERIES)):
        gallery = GalleryStills(source.image_host)
        try:
            markup = fetch(source.random_page, 500_000, host=source.page_host)
        except (OSError, ValueError):
            continue
        gallery.feed(markup.decode("utf-8", errors="replace"))
        candidates = [(key, urls) for urls in gallery.links.values()
                      if (key := sha256(urls[-1].encode("ascii")).digest()) not in seen]
        for key, urls in sample(candidates, min(3, len(candidates))):
            for url in urls:
                try:
                    data = fetch(url, MAX_GALLERY_BYTES, host=source.image_host)
                    fingerprint = sha256(data).digest()
                    if fingerprint in seen:
                        seen.add(key)
                        break
                    frame = decode_reference(BytesIO(data), formats=("JPEG",), max_pixels=MAX_GALLERY_PIXELS)
                except (OSError, ValueError):
                    continue
                seen.update((key, fingerprint))
                return frame, reference_size(frame.size)
    raise ValueError("No fresh still was available from the source.")


def load_archive_manifest(folder, filename=ARCHIVE_IMPORT_MANIFEST):
    manifest = folder / filename
    if folder.is_symlink() or folder.is_junction() or manifest.is_symlink():
        raise ValueError("The Archive cache must be a local folder.")
    try:
        with manifest.open("rb") as file:
            data = file.read(MAX_ARCHIVE_MANIFEST_BYTES + 1)
    except FileNotFoundError:
        return {"version": 1, "images": []}
    if len(data) > MAX_ARCHIVE_MANIFEST_BYTES:
        raise ValueError("The Archive manifest exceeds the supported size.")
    try:
        document = json.loads(data)
    except ValueError as error:
        raise ValueError("The Archive manifest is invalid.") from error
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("images"), list):
        raise ValueError("The Archive manifest is invalid.")
    return document


def archive_images(folder):
    for filename in (ARCHIVE_IMPORT_MANIFEST, ARCHIVE_PRELOADED_MANIFEST):
        try:
            yield from load_archive_manifest(folder, filename)["images"]
        except (OSError, ValueError):
            continue


def archive_entries():
    """Limit Archive draws to the reviewed snapshot recorded at import."""
    folder = SAVED_GALLERIES / ARCHIVE_CACHE
    entries = {}
    for image in archive_images(folder):
        digest = image.get("sha256") if isinstance(image, dict) else None
        if not isinstance(digest, str) or not _SAVED_STILL.fullmatch(f"{digest}.jpg"):
            continue
        path = folder / f"{digest}.jpg"
        if path.is_symlink():
            continue
        try:
            guidance = parse_local_reference(image["reference"])
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        entries.setdefault(bytes.fromhex(digest), (path, guidance))
    return entries


def saved_archive_reference(seen):
    entries = archive_entries()
    frame, size, key = draw_saved_reference({key: path for key, (path, _) in entries.items()}, seen)
    return frame, size, entries[key][1]


def saved_random_reference(seen):
    """Pick a cached reference JPEG without making a network request."""
    entries = {
        bytes.fromhex(path.stem): path
        for source in GALLERIES
        for path in (SAVED_GALLERIES / source.domain).glob("*.jpg")
        if _SAVED_STILL.fullmatch(path.name)
    }
    frame, size, _key = draw_saved_reference(entries, seen)
    return frame, size


def draw_saved_reference(entries, seen):
    fresh = [key for key in entries if key not in seen]
    used = [key for key in entries if key in seen]
    for group in (fresh, used):
        if group is used:
            # Reshuffle the saved pool after exhaustion. Keep the online-only keys.
            seen.difference_update(used)
        for key in sample(group, len(group)):
            path = entries[key]
            seen.add(key)
            try:
                with path.open("rb") as file:
                    data = file.read(MAX_GALLERY_BYTES + 1)
                if len(data) > MAX_GALLERY_BYTES or sha256(data).digest() != key:
                    continue
                frame = decode_reference(BytesIO(data), formats=("JPEG",), max_pixels=MAX_GALLERY_PIXELS)
            except (OSError, ValueError):
                continue
            return frame, reference_size(frame.size), key
    raise ValueError("No fresh saved gallery reference was available.")


def describe_reference(encoded):
    from maeve import MODEL, local_ollama, request

    with local_ollama():
        model = request("/api/show", {"model": MODEL})
        if ("vision" not in model.get("capabilities", ()) or model.get("remote_host") or model.get("remote_model")
                or MODEL.casefold().endswith(("-cloud", ":cloud"))):
            raise ValueError("The active model does not support local vision.")
        result = request("/api/chat", {
            "model": MODEL,
            "messages": [{"role": "user", "content": POSE_REQUEST, "images": [encoded]}],
            "format": REFERENCE_FORMAT, "stream": False, "think": False,
            "options": {"num_ctx": maeve_config.context_size(), "num_predict": 900, "temperature": 0.1},
        }, timeout=90)
    content = result["message"]["content"]
    if not isinstance(content, str):
        raise ValueError("The model returned invalid photo guidance.")
    description = json.loads(content)
    if isinstance(description, dict) and description.get("usable") is False:
        return None
    if not isinstance(description, dict) or description.get("usable") is not True:
        raise ValueError("The model did not indicate whether the reference was usable.")
    count = description.get("main_subject_count")
    if type(count) is int and count not in (1, 2):
        return None
    return parse_local_reference(description)
