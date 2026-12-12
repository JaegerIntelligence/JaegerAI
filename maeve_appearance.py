"""Appearance defaults for Maeve's Professional and Personal workspaces."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent
PROFESSIONAL = "professional"
PERSONAL = "personal"
REFERENCES = {
    PROFESSIONAL: ROOT / "References" / "Cozy Pink-Lit Gaming Portrait.png",
    PERSONAL: ROOT / "References" / "Off-Shoulder Lace Corset in a elegant Gaming Room.png",
}
PORTRAITS = {
    PROFESSIONAL: ROOT / "assets" / "maeve-portrait-professional.png",
    PERSONAL: ROOT / "assets" / "maeve-portrait-personal.png",
}
PERSONAL_ROOM_BACKDROP = ROOT / "assets" / "maeve-personal-room.png"
MEDIA_OUTPUTS = {
    PROFESSIONAL: ROOT / "outputs" / "professional",
    PERSONAL: ROOT / "outputs",
}

SWEATSHIRT = "a cozy black crewneck sweatshirt with a high neckline and long sleeves"
CORSET_DRESS = "a black evening dress"

_MAEVE = re.compile(
    r"\bmaeve(?:char)?\b|\b(?:a|an|another|your|yourself|her)\s+(?:close[ -]up\s+)?"
    r"(?:selfie|self[ -]portrait)s?\b|^\s*(?:/image\s+)?(?:selfie|self[ -]portrait)\b|"
    r"\b(?:photo|picture|pic|portrait|image)\s+of\s+(?:you|yourself)\b",
    re.I,
)
_PERSON = re.compile(
    r"\b(?:(?:an?|the)\s+(?:[\w-]+\s+){0,6}(?:woman|lady)\b|she\s+|her\s+(?:hair|face|eyes)\b)",
    re.I,
)
_OUTFIT_INTENT = re.compile(
    r"\b(?:what (?:you(?:'re|’re| are)|she(?:'s|’s| is)) wearing|(?:your|her) outfit)\b", re.I
)
_WARDROBE = re.compile(
    r"\b(?:costumes?|uniforms?|dressed (?:in|as)|"
    r"sweatshirts?|sweaters?|jumpers?|hoodies?|crewnecks?|cardigans?|turtlenecks?|"
    r"dress(?:es)?|gowns?|corsets?|bodices?|tops?|blouses?|shirts?|tees?|t[- ]shirts?|"
    r"pants|trousers|slacks|jeans|shorts|skirts?|leggings|overalls|"
    r"jackets?|coats?|raincoats?|overcoats?|blazers?|suits?|tuxedos?|robes?|pajamas|pyjamas|"
    r"swimsuits?|swimwear|bikinis?|bathing suits?|one[- ]pieces?|"
    r"lingerie|bodysuits?|camisoles?|tank tops?|crop tops?|activewear|workout clothes)\b",
    re.I,
)
_CLOTHING_REQUEST = re.compile(
    r"\b(?:wearing|wears?|dressed (?:in|as)|"
    r"(?:same|different|new|another|previous|earlier|casual|cozy|comfy|formal) (?:outfit|attire|clothes)|"
    r"(?:this|that) (?:outfit|attire|clothes)|(?:casual|cozy|comfy|formal) look|"
    r"nude(?![- ](?:colou?r(?:ed)?|tones?|lipstick|makeup|beige)\b)|"
    r"naked|unclothed|undressed|topless|shirtless|bottomless|bare[- ](?:chested|breasted)|"
    r"(?:no|without|remove|take off|strip off) (?:(?:any|all|her|his|your|their) )*(?:clothes|clothing))\b",
    re.I,
)
_OUTFIT_IN_SCENE = re.compile(
    r"\b(?:wears?|wearing)\s+[^.,;]+|\bdressed (?:in|as)\s+[^.,;]+", re.I
)
# No clothes at all. "nude" as a colour (nude lipstick, nude tones) doesn't count.
_UNDRESSED = re.compile(
    r"\b(?:nude(?![- ](?:colou?r(?:ed)?|tones?|lipstick|makeup|beige|heels?|shades?)\b)|naked|unclothed|undressed|"
    r"(?:completely|fully|totally|entirely|all|stark) bare|bare[- ]?(?:naked|skinned|bodied)|in the buff|"
    r"nothing on|wearing nothing|"
    r"(?:no|without (?:any |a (?:single )?(?:stitch|thread) of )?)(?:clothes|clothing|garments)|"
    r"(?:take|took|taking|strip|stripped|stripping|remove|removed|removing|shed|shedding|slip|slipped|"
    r"peel|peeled|drop|dropped)s?\b[^.!?]{0,40}\b(?:off )?(?:all )?(?:of )?(?:your|her|my|the)? ?"
    r"(?:clothes|clothing)(?: off)?|"
    r"strip(?:s|ped|ping)? (?:down|naked|off|bare)|undress(?:es|ed|ing)?)\b",
    re.I,
)
# Asking her to put clothes back on, so an earlier nude photo stops carrying over.
_DRESSES_AGAIN = re.compile(
    r"\b(?:get(?:s|ting)? dressed|put(?:s|ting)? (?:on|(?:\w+ ){0,4}(?:back )?on)|dress(?:es|ed)? (?:up|back)|"
    r"(?:clothes|outfit|dress|bikini|lingerie) (?:back )?on|wear(?:s|ing)?|dressed (?:in|as)|change into)\b",
    re.I,
)
# Garments, for taking leftover mentions out of a nude scene: the picture model draws any garment it reads,
# even in "her corset lies on the floor".
_GARMENT = re.compile(_WARDROBE.pattern + r"|\b(?:lace|slips?|stockings?|bras?|panties|underwear|garters?|"
                      r"sleeves?|hems?|straps?|fabric)\b", re.I)
NUDE_NOTE = "Maeve is fully nude, with no clothing, lingerie or fabric anywhere on her body."


def is_undressed(text):
    """True when the text asks for, or describes, no clothes at all."""
    return bool(text) and bool(_UNDRESSED.search(text))


def wants_clothes(text):
    """True when the text asks her to wear something (which ends a nude scene)."""
    return bool(text) and bool(_DRESSES_AGAIN.search(text)) and not is_undressed(text)


def nude_scene(scene):
    """Take garment mentions out of a nude scene and say plainly that she wears nothing.

    Text-to-image models draw whatever garment they read, even in "her corset lies on the floor" or "without her
    dress", so clauses that name one are dropped and one plain sentence says she is nude.
    """
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", scene.strip()):
        clauses = re.split(r",\s+|;\s+|\s+(?:while|as|with|and) (?=her |his |the )", sentence)
        clean = [part.strip().rstrip(".!?") for part in clauses if part.strip() and not _GARMENT.search(part)]
        if clean:
            kept.append(", ".join(clean) + ".")
    return " ".join([*kept, NUDE_NOTE])


def outfit_carries_over(previous_scene):
    """The outfit words from the newest earlier photo, or "nude", or None."""
    if not previous_scene:
        return None
    if is_undressed(previous_scene):
        return "nude"
    match = _OUTFIT_IN_SCENE.search(previous_scene)
    return match.group(0).strip() if match else None


def _workspace_item(items, profile):
    if not isinstance(profile, str) or profile not in items:
        raise ValueError(f"Unknown Maeve workspace: {profile!r}")
    return items[profile]


def reference_for(profile):
    """Return the approved source still for a new video in this workspace."""
    return _workspace_item(REFERENCES, profile)


def portrait_for(profile):
    """Return the local 212 x 286 sidebar portrait for this workspace."""
    return _workspace_item(PORTRAITS, profile)


def image_root_for(profile):
    """Return where this workspace's new pictures go (The user's chosen folder, else outputs; see maeve_outputs)."""
    import maeve_outputs

    _workspace_item(MEDIA_OUTPUTS, profile)
    return maeve_outputs.folder("pictures", profile)


def video_root_for(profile):
    """Return where this workspace's new videos go (The user's chosen folder, else outputs; see maeve_outputs)."""
    import maeve_outputs

    _workspace_item(MEDIA_OUTPUTS, profile)
    return maeve_outputs.folder("videos", profile)


def image_roots_for(profile):
    """Every folder this workspace's pictures have been saved in, current first (for galleries and checks)."""
    import maeve_outputs

    _workspace_item(MEDIA_OUTPUTS, profile)
    return maeve_outputs.folders("pictures", profile)


def video_roots_for(profile):
    """Every folder this workspace's videos have been saved in, current first."""
    import maeve_outputs

    _workspace_item(MEDIA_OUTPUTS, profile)
    return maeve_outputs.folders("videos", profile)


def in_profile_media(path, profile):
    """True when path is one of this workspace's saved pictures or videos (and not the other workspace's)."""
    import maeve_outputs

    _workspace_item(MEDIA_OUTPUTS, profile)
    return maeve_outputs.owner(path) in (("pictures", profile), ("videos", profile))


def room_backdrop_for(profile):
    """Return the optional Personal atmosphere image."""
    reference_for(profile)
    return PERSONAL_ROOM_BACKDROP if profile == PERSONAL else None


def photo_policy(profile):
    """Guide the local chat model while it describes the requested photo."""
    reference_for(profile)
    if profile == PROFESSIONAL:
        return (
            f"In Professional, Maeve's default photo outfit is {SWEATSHIRT}. "
            "Use it in image_scene when Maeve is depicted and neither the request nor the established scene "
            "specifies an outfit. Follow the latest wardrobe and styling directions."
        )
    return (
        f"In Personal, Maeve's default photo outfit is {CORSET_DRESS}. "
        "Keep the outfit established for this scene in the current conversation. "
        "The user's latest wardrobe request takes priority. Keep her bikini "
        "when that is the requested or established outfit. For an unspecified location in a photo of her, favor her cozy "
        "a cozy room, with the established scene location taking priority."
    )


def apply_photo_defaults(scene, profile, *, user_text="", conversational=False, previous_scene=""):
    """Apply the workspace's clothing fallback to a request depicting Maeve.

    previous_scene: the newest earlier photo in this chat. Its outfit carries over (nude included) until the
    latest message asks for different clothes, instead of falling back to the default outfit.
    """
    reference_for(profile)
    depicted = _MAEVE.search(scene) or _MAEVE.search(user_text)
    if conversational:
        depicted = depicted or _PERSON.search(scene) or _OUTFIT_INTENT.search(user_text)
    if not scene.strip() or not depicted:
        return scene

    carried = outfit_carries_over(previous_scene)
    if not wants_clothes(user_text) and (
            is_undressed(user_text) or is_undressed(scene)
            or carried == "nude" and not _WARDROBE.search(user_text) and not _OUTFIT_IN_SCENE.search(scene)):
        return nude_scene(scene)
    if _WARDROBE.search(user_text) or _CLOTHING_REQUEST.search(user_text):
        return scene
    if _WARDROBE.search(scene) or _CLOTHING_REQUEST.search(scene) or _OUTFIT_IN_SCENE.search(scene):
        return scene
    if carried and carried != "nude":
        return f"{scene.rstrip().rstrip('.')}. Maeve is {carried}."
    outfit = SWEATSHIRT if profile == PROFESSIONAL else CORSET_DRESS
    return f"{scene.rstrip().rstrip('.')}. Maeve wears {outfit}."

