"""Look up how named characters look before Maeve makes a picture of them.

The picture model only knows what the prompt tells it, so "Magik from Marvel Rivals" alone gives a made-up
heroine. When a picture request names a specific character, franchise character or real person (other than Maeve
and the user, who have their own looks) and the PC is online, Maeve searches the web, reads a page or two about
them, and adds a short description of their look (hair, eyes, outfit, colours, signature items) to the prompt.
Offline, or when nothing is found, the prompt is left as it was. Descriptions are kept in
outputs/references/appearances.json so the same character isn't looked up twice.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import json
from pathlib import Path
import re
import time

import maeve_config

CACHE = Path(__file__).resolve().parent / "outputs" / "references" / "appearances.json"
CACHE_DAYS = 30
SELF_NAMES = re.compile(r"\b(maeve|partner)\b", re.IGNORECASE)
PREFERRED = ("fandom.com", "wikipedia.org", "marvel.com", "wiki")


def _chat(request, prompt, limit=300):
    reply = request("/api/chat", {
        "model": _model(), "think": False, "stream": False, "keep_alive": maeve_config.keep_alive(),
        "messages": [{"role": "user", "content": prompt}],
        "options": {"num_ctx": 8192, "temperature": 0.1, "num_predict": limit},
    }, timeout=180)
    return (reply.get("message") or {}).get("content", "").strip()


def _model():
    import maeve

    return maeve.MODEL


def _style_name(name):
    """Saved art style names (Forceball, Harbor Print) are looks, not characters to look up."""
    try:
        import maeve_styles

        return maeve_styles.is_style_name(name)
    except (OSError, ValueError, ImportError):
        return False


def named_subjects(request, scene):
    """Specific named characters or people in a picture request, as [(name, where they're from)]."""
    answer = _chat(request, (
        "A user asked an image generator for this picture:\n\n" + scene + "\n\n"
        "List every specific, named character or real person the picture should show whose look the image "
        "generator would need to know: characters from games, films, comics, shows or books, and real people. "
        "Leave out Maeve and the user, generic people (a knight, a barista), and places or objects. "
        'Reply with JSON only: {"subjects": [{"name": "...", "from": "the game, show or franchise, or \'\'"}]}'),
        limit=150)
    match = re.search(r"\{.*\}", answer, re.S)
    try:
        items = json.loads(match.group(0)).get("subjects", []) if match else []
    except ValueError:
        return []
    found = []
    for item in items[:3]:
        name = str((item or {}).get("name", "")).strip()
        if name and not SELF_NAMES.fullmatch(name) and name.lower() in scene.lower() and not _style_name(name):
            found.append((name, str(item.get("from") or "").strip()))
    return found


def _cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(cache):
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


INFOBOX_FIELDS = ("hair", "eyes", "skin", "height", "build", "species", "gender", "outfit", "weapon", "weapons")


def _wiki_page(web, api, name):
    """(title, picture URL, appearance facts, page text) for the best match on a MediaWiki site, or None."""
    from urllib.parse import quote_plus

    page, _ = web._web(f"{api}?action=query&list=search&format=json&srlimit=3&srsearch={quote_plus(name)}")
    hits = json.loads(page).get("query", {}).get("search", [])
    if not hits:
        return None
    wanted = name.lower()
    title = next((hit["title"] for hit in hits if hit["title"].lower() == wanted), hits[0]["title"])
    if wanted.split()[0] not in title.lower():
        return None
    page, _ = web._web(f"{api}?action=query&prop=pageimages&piprop=original&format=json&redirects=1"
                       f"&titles={quote_plus(title)}")
    pages = json.loads(page).get("query", {}).get("pages", {})
    picture = next((item.get("original", {}).get("source") for item in pages.values() if item.get("original")), None)
    page, _ = web._web(f"{api}?action=parse&prop=wikitext&format=json&redirects=1&page={quote_plus(title)}")
    wikitext = json.loads(page).get("parse", {}).get("wikitext", {}).get("*", "")
    facts = []
    for field in INFOBOX_FIELDS:
        found = re.search(rf"(?im)^\|[ \t]*{field}[ \t]*=[ \t]*(\S.*)$", wikitext)
        if found:
            value = re.sub(r"<br\s*/?>", "; ", found.group(1))
            value = re.sub(r"<[^>]+>|\[\[(?:[^|\]]*\|)?([^\]]*)\]\]|\{\{[^}]*\}\}", r"\1", value).strip(" ;")
            if value:
                facts.append(f"{field}: {value}")
    section = re.search(r"(?ims)^==+\s*(appearance|design|physical appearance|costume)\s*==+\s*$(.+?)(?=^==[^=])",
                        wikitext)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", section.group(2))[:3000] if section else ""
    return title, picture, facts, text


def _wikis(name, origin):
    """MediaWiki APIs to try, best first: the franchise's Fandom wiki, then Wikipedia."""
    sites = []
    for words in (origin, name):
        slug = re.sub(r"[^a-z0-9]", "", str(words).lower())
        if slug:
            sites.append(f"https://{slug}.fandom.com/api.php")
    sites.append("https://en.wikipedia.org/w/api.php")
    return list(dict.fromkeys(sites))


def _look_at(request, picture_url, web, prompt):
    import base64
    import tempfile

    import maeve_selfdev

    data, _kind = None, None
    from urllib.request import Request

    if "nocookie.net" in picture_url and "format=original" not in picture_url:
        picture_url += ("&" if "?" in picture_url else "?") + "format=original"  # Fandom sends WebP otherwise
    with maeve_agent_web().open(Request(picture_url, headers={"User-Agent": "Mozilla/5.0 MaeveLocal/1.0",
                                                              "Accept": "image/png,image/jpeg;q=0.9"}),
                                timeout=20) as response:
        data = response.read(12_000_000)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / ("picture" + (".webp" if b"WEBP" in data[:16] else ".png" if data[:4] == b"\x89PNG"
                                            else ".jpg"))
        path.write_bytes(data)
        encoded = maeve_selfdev.encode_image(path, 1024)
    reply = request("/api/chat", {
        "model": _model(), "think": False, "stream": False, "keep_alive": maeve_config.keep_alive(),
        "messages": [{"role": "user", "content": prompt, "images": [encoded]}],
        "options": {"num_ctx": 8192, "temperature": 0.1, "num_predict": 220},
    }, timeout=180)
    return (reply.get("message") or {}).get("content", "").strip()


def maeve_agent_web():
    import maeve_agent

    return maeve_agent.WEB


def appearance(request, name, origin, *, costume_only=False, status=None):
    """A short visual description of a named character, from their wiki page's facts and official picture (which
    Maeve looks at), or None when nothing reliable is found."""
    key = f"{name} | {origin}".lower()
    cache = _cache()
    entry = cache.get(key)
    if entry and time.time() - entry.get("saved", 0) < CACHE_DAYS * 86400 and not costume_only:
        return entry["text"]
    import maeve_agent

    web = maeve_agent.Agent(None, system_prompt="", model=_model(), chat_stream=None)
    if status:
        status(f"Maeve is looking up how {name} looks…")
    found, source = None, None
    for api in _wikis(name, origin):
        try:
            found = _wiki_page(web, api, name)
        except (OSError, ValueError, KeyError):
            found = None
        if found and (found[1] or found[2] or found[3]):
            source = api.replace("/api.php", "").replace("/w", "") + "/wiki/" + found[0].replace(" ", "_")
            break
    if not found:
        return None
    title, picture, facts, section = found
    focus = ("Describe only the costume and signature items (someone else will wear it), not the face, hair or "
             "body." if costume_only else
             "Describe the hair (colour, length, style, bangs, accessories), eyes, skin, build, outfit with its colours and "
             "materials, legwear and footwear, "
             "and signature items or weapons.")
    known = ("Facts from the wiki: " + "; ".join(facts) + ".\n" if facts else "") + (
        f"From the wiki's appearance section: {section}\n" if section else "")
    ask = (f"{known}This is the official picture of {title}" + (f" from {origin}" if origin else "") + ". "
           f"{focus} Write it for an image generator: plain comma-separated visual details, at most 70 words, no "
           "story, no names. Where the facts above and the picture agree, use them; trust the facts for eye and "
           "hair colour.")
    text = None
    if picture:
        try:
            text = _look_at(request, picture, web, ask)
        except (OSError, ValueError, RuntimeError):
            text = None
    if not text and (facts or section):
        text = _chat(request, known + f"Using only these facts, write how {title} looks for an image generator. "
                     f"{focus} Plain comma-separated details, at most 50 words. If they don't describe the look, "
                     "reply NONE.", limit=150)
    text = " ".join((text or "").replace("*", "").split())
    if not text or text.upper().startswith("NONE"):
        return None
    if not costume_only:
        cache[key] = {"text": text, "saved": time.time(), "source": source, "picture": picture, "facts": facts}
        _save_cache(cache)
    return text


def enrich(request, scene, *, maeve_subject=False, status=None):
    """The scene with a description added for each named character found on the web. Returns (scene, notes)."""
    if not maeve_config.online(max_age=30):
        return scene, []
    try:
        subjects = named_subjects(request, scene)
    except (OSError, ValueError, RuntimeError):
        return scene, []
    notes = []
    for name, origin in subjects:
        try:
            look = appearance(request, name, origin, costume_only=maeve_subject, status=status)
        except (OSError, ValueError, RuntimeError):
            look = None
        if look:
            scene += (f" {name}'s costume, as worn here: {look}." if maeve_subject else f" {name} looks like this: {look}.")
            notes.append(name)
    return scene, notes


if __name__ == "__main__":
    import sys

    import maeve

    print(enrich(maeve.request, " ".join(sys.argv[1:]) or "Magik from marvel rivals", status=print))
