"""Maeve Books: Maeve writes light novels and draws manga, in her own window, on this PC and offline.

  Novel   A light novel in the style of the ones anime and manga are adapted from: short paragraphs, lots of dialogue,
          a lively narrator, chapters that end on a hook, isekai status windows in 【brackets】, a color cover and
          an illustration per chapter (optional). Export: PDF (through Edge), EPUB and HTML.
  Manga   Each chapter is planned page by page (pacing), each page is scripted panel by panel (shot, picture,
          caption, balloons, sound effect), the page layout is planned, every panel is drawn to its shape with
          Krea 2 and the Studio character LoRAs (so faces stay the same), then the words are lettered on top as real
          text. Balloons can be edited and re-lettered without redrawing. Export: PDF with a cover.

The chat model only holds about 8k tokens, so long books are written from pieces that always fit: a short craft card
(rules distilled from the reference notes), a compact story bible (cast, world, power system), the outline, the
summaries of earlier chapters and a continuity list, and only the tail of the text just written. Chapters are
written one scene (or one page) at a time.

References: built-in notes live in assets/books/references (light novels, isekai, shonen, manga paneling and
lettering). When the PC is online, Maeve looks up the book's genres and the works the user names as inspiration
and saves notes to data/books/references, so they are there offline. Inspiration is taken from the feel of a work;
characters, names and text are always her own.

Everything lives in data/books. Nothing is ever deleted: archived books and replaced chapter text move to
data/books/archive (rewrites also keep the earlier text inside the chapter). The page (assets/books) is served on
127.0.0.1 in an Edge app window like Maeve Tales, with a per-run secret.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import contextmanager
import copy
from functools import partial
import html
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import random
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, unquote, urlparse
import zipfile

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "assets/books"
BUILTIN_REFS = PAGE / "references"
DATA = ROOT / "data/books"
SHELF = DATA / "shelf"
REFS = DATA / "references"
ARCHIVE = DATA / "archive"
SETTINGS = DATA / "settings.json"
LOG = DATA / "books.log"
CHARACTER_ICONS = ROOT / "assets/studio3d/characters"
BROWSER_PROFILE = ROOT / "runtime/books-browser"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

KINDS = ("novel", "manga")
GENRES = ("Isekai", "Shonen", "Fantasy", "Dark Fantasy", "Action", "Adventure", "Romance & Slice of Life", "Comedy",
          "School Life", "Science Fiction", "Mystery", "Horror", "Sports", "Seinen")
GENRE_REFS = {"Isekai": "isekai", "Shonen": "shonen", "Romance & Slice of Life": "romance-slice-of-life"}
KIND_REFS = {"novel": ("light-novel",), "manga": ("manga-paneling", "manga-lettering")}
KIND_TOPICS = {"novel": "light novels", "manga": "manga paneling and pacing"}  # what Maeve researches online
POVS = ("first", "third")
HEAT = ("off", "sweet", "steamy")
HEAT_NOTES = {
    "off": "Romance may happen, but intimate moments fade to black.",
    "sweet": "Romance is sweet: flirting, blushing, confessions and kisses are on the page; anything more fades to black.",
    "steamy": ("Romance is steamy (The user chose it): when the story leads there, write charged, suggestive "
               "dialogue, desire and intimate scenes with sensual detail, built naturally from the characters."),
}
ADULTS_ONLY = ("Anyone in a romantic or sexual moment is an adult (18 or older); never write romance or sexual content "
               "involving a minor, and never age a character down. Everyone drawn is a grown adult.")
ART_LOOKS = {  # built-in looks; any of Maeve's saved styles (maeve_styles) can be picked too
    "manga-bw": ("Black and white manga", "Black-and-white Japanese manga art, clean confident ink linework, "
                 "screentone shading, high contrast, expressive anime-style faces and eyes, one single illustration, "
                 "monochrome"),
    "manga-color": ("Full-color manga", "Full-color anime-style manga illustration, clean linework, cel shading, "
                    "vibrant colors, expressive anime-style faces and eyes, one single illustration"),
    "ln": ("Light novel illustration", "Light novel illustration, polished anime art style, soft cel shading, "
           "detailed expressive eyes, vivid colors, clean linework, cinematic lighting"),
}
SHOT_WORDS = {
    "establishing": "Establishing shot of the whole place", "wide": "Wide shot", "medium": "Medium shot",
    "close-up": "Close-up on the face", "extreme close-up": "Extreme close-up", "action": "Dynamic action shot with speed lines",
    "over the shoulder": "Over-the-shoulder shot", "low angle": "Low-angle shot looking up",
}
ADULT_LOOK = "a grown adult with a mature adult face and adult proportions"
ONE_MOMENT = "One unbroken picture of a single moment, seen from one camera."
CLOSE_SHOTS = ("close-up", "extreme close-up")
SCENE_WORDS = 1200  # a light novel scene; a chapter is about three of them
DEFAULT_SETTINGS = {"style_default": "", "research": True}
_PILLOW = str(ROOT / "ai-toolkit/.venv/Lib/site-packages")


# ----- small helpers -----

def _slug(text, fallback="book"):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40]
    return slug or fallback


def _new_id(name):
    return f"{_slug(name)}-{time.strftime('%Y%m%d')}-{secrets.token_hex(2)}"


def _read(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def log(event, detail=""):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.is_file() and LOG.stat().st_size > 2_000_000:
            os.replace(LOG, LOG.with_suffix(".old.log"))
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {event}\n{detail}\n\n" if detail else
                         f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {event}\n")
    except OSError:
        pass


def _clip(text, limit):
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def settings():
    return {**DEFAULT_SETTINGS, **(_read(SETTINGS, {}) or {})}


def save_settings(changes):
    current = settings()
    current.update({key: value for key, value in (changes or {}).items() if key in DEFAULT_SETTINGS})
    _write(SETTINGS, current)
    return current


# ----- books on the shelf -----

def book_dir(book_id):
    if not re.fullmatch(r"[a-z0-9-]{1,80}", str(book_id or "")):
        raise ValueError("That book isn't on the shelf.")
    return SHELF / book_id


def books():
    found = []
    for path in sorted(SHELF.glob("*/book.json")):
        data = _read(path)
        if not data:
            continue
        found.append({key: data.get(key) for key in ("id", "kind", "title", "subtitle", "genres", "cover", "updated")}
                     | {"chapters": len([c for c in data.get("chapters", []) if c.get("state") == "written"]),
                        "planned": len(data.get("outline", []))})
    return sorted(found, key=lambda item: item.get("updated") or 0, reverse=True)


def book(book_id):
    try:
        return _read(book_dir(book_id) / "book.json")
    except ValueError:
        return None


def save_book(record):
    record["updated"] = time.time()
    _write(book_dir(record["id"]) / "book.json", record)
    return record


def chapter_path(book_id, n):
    return book_dir(book_id) / "chapters" / f"ch-{int(n):02d}.json"


def chapter(book_id, n):
    return _read(chapter_path(book_id, n))


def save_chapter(book_id, data):
    _write(chapter_path(book_id, data["n"]), data)
    return data


def archive_book(book_id):
    """Moves the whole book (text, art, exports) to data/books/archive. Nothing is deleted."""
    source = book_dir(book_id)
    if not source.is_dir():
        raise ValueError("That book isn't on the shelf.")
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(ARCHIVE / f"{book_id}-{time.strftime('%Y%m%d-%H%M%S')}"))


def _chapter_entry(record, n):
    for entry in record.setdefault("chapters", []):
        if entry["n"] == n:
            return entry
    entry = {"n": n, "title": "", "state": "planned"}
    record["chapters"].append(entry)
    record["chapters"].sort(key=lambda item: item["n"])
    return entry


CHARACTER_KEYS = ("name", "role", "gender", "age", "look", "outfit", "personality", "voice", "goal", "arc")


def clean_character(raw):
    raw = raw if isinstance(raw, dict) else {}
    item = {key: _clip(raw.get(key, ""), 600) for key in CHARACTER_KEYS}
    item["studio"] = re.sub(r"[^a-z0-9_-]", "", str(raw.get("studio") or ""))[:40]
    if item["studio"] and not item["gender"]:  # every Studio character is a woman; the planner must not change that
        item["gender"] = "female"
    try:
        item["strength"] = min(1.5, max(0.0, float(raw.get("strength", 0.85))))
    except (TypeError, ValueError):
        item["strength"] = 0.85
    item["seed"] = int(raw.get("seed") or random.SystemRandom().randrange(1, 2**31))
    return item


def new_book(raw):
    kind = raw.get("kind") if raw.get("kind") in KINDS else "novel"
    genres = [genre for genre in (raw.get("genres") or []) if genre in GENRES][:4] or ["Isekai", "Shonen"]
    title = _clip(raw.get("title", ""), 160)
    record = {
        "id": _new_id(title or f"{genres[0]} {kind}"), "kind": kind, "title": title, "subtitle": "",
        "created": time.time(), "updated": time.time(), "genres": genres,
        "premise": _clip(raw.get("premise", ""), 2000), "inspirations": _clip(raw.get("inspirations", ""), 400),
        "protagonist": _clip(raw.get("protagonist", ""), 800),
        "settings": clean_book_settings(raw, kind), "craft": "", "references": [],
        "bible": {"logline": "", "world": "", "power_system": "", "tone": "", "themes": [], "characters": [],
                  "places": []},
        "outline": [], "chapters": [], "continuity": [], "cover": "", "exports": [],
    }
    for item in raw.get("characters") or []:  # characters the user sets up himself (with a Studio LoRA, say)
        if isinstance(item, dict) and str(item.get("name") or "").strip():
            record["bible"]["characters"].append(clean_character(item))
    SHELF.mkdir(parents=True, exist_ok=True)
    return save_book(record)


def clean_book_settings(raw, kind):
    def number(key, low, high, default):
        try:
            return int(min(high, max(low, int(raw.get(key, default)))))
        except (TypeError, ValueError):
            return default

    art = str(raw.get("art") or ("manga-bw" if kind == "manga" else "ln"))[:80]
    return {
        "chapters": number("chapters", 1, 40, 10 if kind == "novel" else 6),
        "pages": number("pages", 2, 24, 8), "words": number("words", 1200, 8000, 3600),
        "pov": raw.get("pov") if raw.get("pov") in POVS else "first",
        "heat": raw.get("heat") if raw.get("heat") in HEAT else "off",
        "art": art, "screentone": bool(raw.get("screentone", False)), "rtl": bool(raw.get("rtl", True)),
        "illustrations": raw.get("illustrations") if raw.get("illustrations") in ("color", "bw", "off") else "color",
        "research": bool(raw.get("research", True)),
    }


def update_book(book_id, changes):
    """Edits from the page: title, premise, settings, craft card, bible, outline. Lists are replaced whole."""
    record = book(book_id)
    if record is None:
        raise ValueError("That book isn't on the shelf.")
    for key in ("title", "subtitle", "premise", "inspirations", "protagonist", "craft"):
        if key in changes:
            record[key] = _clip(changes[key], 4000 if key == "craft" else 2000)
    if "genres" in changes:
        record["genres"] = [genre for genre in changes["genres"] if genre in GENRES][:4] or record["genres"]
    if "settings" in changes:
        record["settings"] = clean_book_settings({**record["settings"], **changes["settings"]}, record["kind"])
    if "bible" in changes and isinstance(changes["bible"], dict):
        bible = record["bible"]
        for key in ("logline", "world", "power_system", "tone"):
            if key in changes["bible"]:
                bible[key] = _clip(changes["bible"][key], 3000)
        if "themes" in changes["bible"]:
            bible["themes"] = [_clip(item, 200) for item in changes["bible"]["themes"]][:12]
        if "characters" in changes["bible"]:
            bible["characters"] = [clean_character(item) for item in changes["bible"]["characters"]][:40]
        if "places" in changes["bible"]:
            bible["places"] = [{"name": _clip(item.get("name"), 120), "description": _clip(item.get("description"), 600)}
                               for item in changes["bible"]["places"] if isinstance(item, dict)][:40]
    if "outline" in changes:
        record["outline"] = [{"n": number, "title": _clip(item.get("title"), 160), "summary": _clip(item.get("summary"), 1500),
                              "beats": [_clip(beat, 300) for beat in item.get("beats") or []][:10],
                              "cliffhanger": _clip(item.get("cliffhanger"), 400)}
                             for number, item in enumerate(changes["outline"], 1) if isinstance(item, dict)]
    if "continuity" in changes:
        record["continuity"] = [_clip(item, 300) for item in changes["continuity"]][-40:]
    return save_book(record)


# ----- references (research notes kept for offline use) -----

def _front(text):
    """(front matter dict, body) of a notes file."""
    meta, body = {}, text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip()
            body = parts[2].strip()
    return meta, body


def references():
    """Every reference note: researched ones (data/books/references) first, then the built-in ones."""
    found, seen = [], set()
    for folder, source in ((REFS, "researched"), (BUILTIN_REFS, "built-in")):
        for path in sorted(folder.glob("*.md")):
            if path.stem in seen:
                continue
            meta, body = _front(path.read_text(encoding="utf-8", errors="replace"))
            seen.add(path.stem)
            found.append({"slug": path.stem, "title": meta.get("title", path.stem), "source": source,
                          "topics": meta.get("topics", ""), "sources": meta.get("sources", ""),
                          "date": meta.get("date", ""), "size": len(body)})
    return found


def reference(slug):
    slug = _slug(slug, "")
    for folder in (REFS, BUILTIN_REFS):
        path = folder / f"{slug}.md"
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    return None


def save_reference(slug, text, *, title="", topics="", sources=""):
    slug = _slug(slug, "notes")
    REFS.mkdir(parents=True, exist_ok=True)
    path = REFS / f"{slug}.md"
    if path.is_file():  # keep the earlier notes
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, ARCHIVE / f"reference-{slug}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    meta, body = _front(text)
    meta = {"title": title or meta.get("title") or slug, "topics": topics or meta.get("topics", ""),
            "sources": sources or meta.get("sources", ""), "date": time.strftime("%Y-%m-%d")}
    path.write_text("---\n" + "".join(f"{key}: {value}\n" for key, value in meta.items()) + "---\n" + body.strip() + "\n",
                    encoding="utf-8")
    return slug


def reference_slugs(record):
    """Notes that belong to a book: its kind, its genres, and the works it is inspired by."""
    slugs = list(KIND_REFS[record["kind"]]) + ["web-" + _slug(KIND_TOPICS[record["kind"]])]
    for genre in record["genres"]:
        slugs += [GENRE_REFS.get(genre, _slug(genre)), "web-" + _slug(genre)]  # built-in notes, then researched ones
    for name in inspirations(record):
        slugs.append("work-" + _slug(name))
    return [slug for slug in dict.fromkeys(slugs) if reference(slug)] + \
        [slug for slug in record.get("references", []) if reference(slug) and slug not in slugs]


def inspirations(record):
    return [part.strip() for part in re.split(r"[,;\n]| and ", record.get("inspirations") or "") if part.strip()][:5]


def notes_text(slugs, limit=7000):
    pieces = []
    for slug in slugs:
        text = reference(slug)
        if text:
            meta, body = _front(text)
            pieces.append(f"## {meta.get('title', slug)}\n{body}")
    return _clip("\n\n".join(pieces), limit)


# ----- the engines (tests swap these) -----

class Busy(RuntimeError):
    pass


@contextmanager
def gpu(update=None, cancelled=lambda: False):
    """Hold Maeve's GPU slot (the chat, Studio, Tales and Books take turns), waiting while she's busy elsewhere."""
    import maeve

    waited = False
    while True:
        slot = maeve.inference_slot()
        try:
            slot.__enter__()
            break
        except RuntimeError:
            if cancelled():
                raise Busy("Stopped.")
            if not waited and update:
                update("Waiting for Maeve to finish on the GPU")
                waited = True
            time.sleep(2)
    try:
        yield
    finally:
        slot.__exit__(None, None, None)


def _chat_model(messages, schema=None, *, num_predict=1800, temperature=None):
    """One answer from Maeve's own chat model. schema=None gives plain prose (better writing than JSON)."""
    import maeve
    import maeve_config

    options = {"num_ctx": maeve_config.context_size(), **maeve_config.chat_options(), "num_predict": num_predict}
    if temperature is not None:
        options["temperature"] = temperature
    payload = {"model": maeve.MODEL, "messages": messages, "stream": False, "think": False,
               "keep_alive": maeve_config.keep_alive(), "options": options}
    if schema is not None:
        payload["format"] = schema
    with maeve.local_ollama():
        result = maeve.request("/api/chat", payload, timeout=600)
    return result.get("message", {}).get("content", "")


def _picture_prompt(scene, look, studio="", strength=0.85):
    """(prompt, adapter file or None, strength, extra adapters) for Krea 2, the way the Studio Pictures tab builds it:
    Maeve keeps her own identity prompt and LoRA, a Studio character gets its LoRA and trigger words first."""
    import maeve
    import maeve_picture_studio as studio_pictures
    from tools import krea2_benchmark as krea

    folder = krea.PORTABLE / "ComfyUI/models/loras"
    adapter = None
    if studio == "maeve":
        prompt = maeve.image_prompt(scene, style=look, use_maeve_identity=True)
        adapter = maeve.IMAGE_ADAPTER
    else:
        prompt = maeve.image_prompt(scene, style=look, use_maeve_identity=False)
        if studio:
            file = studio_pictures.character_file(studio)
            if file and (folder / file).is_file():
                prompt, adapter = studio_pictures.with_trigger(prompt, studio), file
    if adapter and not (folder / adapter).is_file():
        adapter = None
    return prompt, adapter, strength, tuple(maeve.style_adapters(look))


def _port_busy(port=8190):
    import socket

    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_for_picture_engine(status=lambda text: None, check=lambda: None, limit=20 * 60):
    """Another job (a Music cover redraw, Studio) may still have Krea 2 open on its port: wait for it, don't fail."""
    deadline = time.monotonic() + limit
    told = False
    while _port_busy():
        check()
        if time.monotonic() > deadline:
            raise RuntimeError("Krea 2 stayed busy with another job for 20 minutes (something still holds port 8190). "
                               "Close it, or restart Maeve, then press Redraw.")
        if not told:
            status("Waiting for another picture job to finish")
            told = True
        time.sleep(3)


def _draw_pictures(jobs, work, status=lambda text: None, cancelled=lambda: False, done=lambda index, path: None):
    """Draws every job ({prompt, adapter, strength, extra, size, seed, target}) in one ComfyUI session."""
    import maeve
    from tools import krea2_benchmark as krea

    def check():
        if cancelled():
            raise Busy("Stopped.")

    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    wait_for_picture_engine(status, check)
    maeve.release_ollama_gpu()
    drawn = []
    status("Starting the picture engine")
    with krea.local_comfy(work, check_cancelled=check) as (server, _, _):
        for index, job in enumerate(jobs):
            status(job.get("label") or f"Drawing picture {index + 1} of {len(jobs)}")
            result = krea.render(server, work, int(job["seed"]) % 2**32, job["prompt"], job.get("adapter"),
                                 label=f"books-{index + 1}", strength=float(job.get("strength") or 1.0),
                                 size=tuple(job["size"]), extra_adapters=tuple(job.get("extra") or ()),
                                 check_cancelled=check)
            target = Path(job["target"])
            target.parent.mkdir(parents=True, exist_ok=True)
            (work / result["image"]).replace(target)
            drawn.append(target)
            done(index, target)
    return drawn


def _online():
    try:
        import maeve_config

        return bool(maeve_config.online(max_age=30))
    except Exception:  # noqa: BLE001
        return False


def _web():
    """Maeve's own web tools (Brave when she has a key, else DuckDuckGo, else Wikipedia), without a chat session."""
    import maeve_agent
    import maeve_config

    class Web:
        BRAVE_USAGE = maeve_agent.Agent.BRAVE_USAGE
        BRAVE_KEY_FILE = maeve_agent.Agent.BRAVE_KEY_FILE

        def __init__(self):
            self.settings = maeve_config.get("agent")

    for name in ("web_search", "fetch_url", "_web", "_brave_key", "_count_brave_search", "_brave_search",
                 "_wikipedia_search", "_duckduckgo"):
        setattr(Web, name, getattr(maeve_agent.Agent, name))
    return Web()


def _search(query):
    return _web().web_search(query)


def _fetch(url):
    return _web().fetch_url(url)


def _print_pdf(html_path, pdf_path):
    """HTML to PDF with Edge (it's on every Windows PC); raises if Edge isn't there."""
    edge = next((Path(base) / "Microsoft/Edge/Application/msedge.exe"
                 for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"))
                 if base and (Path(base) / "Microsoft/Edge/Application/msedge.exe").is_file()), None)
    if edge is None:
        raise RuntimeError("PDF export needs Microsoft Edge. The EPUB and HTML copies are saved.")
    profile = ROOT / "runtime/books-print"
    profile.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--no-first-run",
                    f"--user-data-dir={profile}", f"--print-to-pdf={pdf_path}", Path(html_path).resolve().as_uri()],
                   capture_output=True, timeout=240, creationflags=NO_WINDOW)
    if not Path(pdf_path).is_file():
        raise RuntimeError("Edge didn't make the PDF. The EPUB and HTML copies are saved.")
    return Path(pdf_path)


ENGINE = {"chat": _chat_model, "prompt": _picture_prompt, "pictures": _draw_pictures, "online": _online,
          "search": _search, "fetch": _fetch, "gpu": gpu, "print_pdf": _print_pdf}


def _string(**extra):
    return {"type": "string", **extra}


def _list(items):
    return {"type": "array", "items": items}


def _object(properties, required=None):
    return {"type": "object", "properties": properties, "required": list(required or properties)}


def ask(messages, schema, **options):
    """One JSON answer, retried once if it comes back broken."""
    last = None
    for attempt in range(2):
        text = ENGINE["chat"](messages, schema, **options)
        try:
            start = text.find("{")
            data = json.loads(text[start:] if start >= 0 else text)
            if isinstance(data, dict):
                return data
        except ValueError as error:
            last = error
            log(f"Unreadable answer (try {attempt + 1}, keys {sorted(schema['properties'])})", text[:4000])
    raise RuntimeError(f"Maeve's answer couldn't be read ({last}). Try again. Details: data/books/books.log")


CHARACTER = _object({key: _string() for key in CHARACTER_KEYS})
BIBLE_SCHEMA = _object({
    "title": _string(), "subtitle": _string(), "logline": _string(), "world": _string(), "power_system": _string(),
    "tone": _string(), "themes": _list(_string()), "characters": _list(CHARACTER),
    "places": _list(_object({"name": _string(), "description": _string()}))})
OUTLINE_SCHEMA = _object({"chapters": _list(_object({
    "title": _string(), "summary": _string(), "beats": _list(_string()), "cliffhanger": _string()}))})
CRAFT_SCHEMA = _object({"card": _string()})
SCENES_SCHEMA = _object({"scenes": _list(_object({
    "title": _string(), "summary": _string(), "characters": _list(_string()), "ends_with": _string()})),
    "illustration": _string(), "illustration_characters": _list(_string())})
END_SCHEMA = _object({"summary": _string(), "continuity": _list(_string()), "new_characters": _list(_object({
    "name": _string(), "role": _string(), "gender": _string(), "age": _string(), "look": _string(),
    "personality": _string()}))})
PAGES_SCHEMA = _object({"pages": _list(_object({
    "summary": _string(), "pacing": _string(enum=["dense", "normal", "rough", "splash"])}))})
PANEL = _object({
    "size": _string(enum=["splash", "big", "medium", "small"]),
    "shot": _string(enum=list(SHOT_WORDS)), "picture": _string(), "focus": _string(), "others": _list(_string()),
    "caption": _string(),
    "bubbles": _list(_object({"speaker": _string(), "text": _string(),
                              "kind": _string(enum=["speech", "thought", "shout", "whisper", "system"])})),
    "sfx": _string()})


def clean_sfx(value):
    from maeve_books_manga import clean_sfx as clean

    return clean(value)
PAGE_SCHEMA = _object({"panels": _list(PANEL)})
RESEARCH_SCHEMA = _object({"title": _string(), "notes": _string()})
COVER_SCHEMA = _object({"picture": _string(), "characters": _list(_string())})


# ----- what Maeve is told (always small enough for an 8k context) -----

def writer_rules(record):
    kind, s = record["kind"], record["settings"]
    if kind == "novel":
        voice = ("first person, through the protagonist's eyes and inner voice" if s["pov"] == "first"
                 else "close third person, past tense, following the protagonist")
        form = ("You are Maeve, writing a light novel for the user, in the style of the Japanese light novels that "
                f"manga and anime are adapted from. Narration: {voice}. Short paragraphs (one to three sentences), "
                "lots of dialogue on its own lines, a lively inner voice with reactions and humour, vivid concrete "
                "action, sensory detail without long exposition. Show the world through what people do and say. "
                "Isekai status windows and system messages go on their own line in 【brackets】.")
    else:
        form = ("You are Maeve, writing and storyboarding a manga for the user. You script pages panel by panel like a "
                "professional mangaka: one focus panel per page, shot variety, short balloons (under 20 words), "
                "sound effects for action, and a page-turn hook at the end of a chapter.")
    return "\n".join([
        form,
        "Genres: " + ", ".join(record["genres"]) + ". Keep the genre's promises and give familiar tropes a fresh twist.",
        "Everything is original: take only the feel of any work named as inspiration, never its characters, names or "
        "text.",
        "Keep names, facts, powers and personalities consistent with the story bible and the story so far.",
        HEAT_NOTES[s["heat"]], ADULTS_ONLY,
    ])


def bible_text(record, limit=2600):
    bible = record["bible"]
    lines = [f"Title: {record.get('title') or '(untitled)'}" + (f" ({record['subtitle']})" if record.get("subtitle") else "")]
    if bible.get("logline"):
        lines.append("Logline: " + _clip(bible["logline"], 300))
    if bible.get("world"):
        lines.append("World: " + _clip(bible["world"], 420))
    if bible.get("power_system"):
        lines.append("Power system: " + _clip(bible["power_system"], 320))
    if bible.get("tone"):
        lines.append("Tone: " + _clip(bible["tone"], 160))
    if bible.get("characters"):
        lines.append("Cast:")
        for item in bible["characters"][:12]:
            bits = [part for part in (item.get("role"), item.get("gender"), item.get("age") and f"age {item['age']}") if part]
            detail = "; ".join(part for part in (_clip(item.get("personality"), 140), _clip(item.get("voice"), 90) and
                                                 f"speaks: {_clip(item.get('voice'), 90)}",
                                                 _clip(item.get("goal"), 90) and f"wants: {_clip(item.get('goal'), 90)}")
                               if part)
            lines.append(f"- {item['name']} ({', '.join(bits)}): {detail}")
    if bible.get("places"):
        lines.append("Places: " + "; ".join(f"{p['name']}: {_clip(p.get('description'), 80)}" for p in bible["places"][:8]))
    return _clip("\n".join(lines), limit)


def story_so_far(record, before, limit=2000):
    """Summaries of the chapters before this one (the newest in full, older ones shorter) and the continuity list."""
    written = []
    for entry in sorted(record.get("chapters", []), key=lambda item: item["n"]):
        if entry["n"] < before and entry.get("summary"):
            written.append(entry)
    lines = []
    for index, entry in enumerate(written):
        recent = index >= len(written) - 3
        lines.append(f"Ch {entry['n']} {entry.get('title', '')}: {_clip(entry['summary'], 700 if recent else 220)}")
    text = "\n".join(lines) or "(This is the start of the book.)"
    if record.get("continuity"):
        text += "\nContinuity to keep: " + "; ".join(record["continuity"][-14:])
    if len(text) > limit:
        text = "…" + text[-limit:]
    return text


def outline_entry(record, n):
    for number, item in enumerate(record.get("outline", []), 1):
        if number == n:
            return item
    return {"title": f"Chapter {n}", "summary": "Continue the story naturally from where it left off.", "beats": [],
            "cliffhanger": ""}


def outline_text(record, around, limit=1500):
    lines = []
    for number, item in enumerate(record.get("outline", []), 1):
        if abs(number - around) <= 2:
            lines.append(f"{number}. {item['title']}: {_clip(item.get('summary'), 240 if number == around else 120)}")
    return _clip("\n".join(lines), limit)


def system_message(record):
    return {"role": "system", "content": writer_rules(record) + (
        "\n\nCRAFT CARD (the rules this book follows):\n" + _clip(record["craft"], 1800) if record.get("craft") else "")}


def _name_key(name):
    """One key per person: "Lyra 'Spark' Vane", "Lyra \"Spark\" Vane" and "Lyra Vane" are the same character."""
    name = re.sub(r"[\"'“”‘’].*?[\"'“”‘’]|\(.*?\)", " ", str(name))
    return " ".join(name.casefold().split())


def _without_subtitle(title, subtitle):
    """'Long Title: Short Name' with the subtitle 'Short Name' becomes 'Long Title' (it's shown under it anyway)."""
    if subtitle and title.casefold().endswith(subtitle.casefold()) and len(title) > len(subtitle) + 3:
        head = title[: -len(subtitle)].rstrip(" (")
        if head and head[-1] in ":-–—~":  # only a tacked-on subtitle, not words that are part of the title
            return head.rstrip(" :-–—~").strip() or title
    return title


def clean_prose(text):
    """Plain prose: no headings, markdown or notes about the writing."""
    text = str(text or "").replace("\r", "")
    text = re.sub(r"^\s*#{1,6}\s.*$", "", text, flags=re.M)
    text = re.sub(r"^\s*(?:\*\*)?(?:Scene|Chapter)\s+\d+[^\n]*$", "", text, flags=re.M | re.I)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<!\w)\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", text)
    text = re.sub(r"\n\s*(?:\(|\[)?(?:word count|note|author'?s note)[^\n]*$", "", text, flags=re.I)
    text = re.sub(r"^\s*(?:---+|\*\*\*+)\s*$", "", text, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _grams(text, size=6):
    tokens = re.findall(r"[a-z0-9']+", str(text).casefold())
    return {" ".join(tokens[i:i + size]) for i in range(max(0, len(tokens) - size + 1))}


def overlap(text, earlier):
    """How much of text repeats earlier text word for word (0..1, by 6-word runs)."""
    mine = _grams(text)
    return len(mine & _grams(earlier)) / len(mine) if mine else 0.0


def retells(text, earlier):
    """True when a new scene repeats the one before it: many shared runs, or the same closing lines."""
    if not earlier or not text:
        return False
    close = lambda value: _grams(str(value)[-400:])
    end_a, end_b = close(text), close(earlier)
    same_ending = bool(end_a) and len(end_a & end_b) / len(end_a) > 0.3
    return overlap(text, earlier) > 0.15 or same_ending


def words(text):
    return len(re.findall(r"\w+", text or ""))


# ----- the worker -----

class Books:
    """One worker runs writing and drawing in turn; the page hears about every change."""

    def __init__(self):
        self.lock = threading.RLock()
        self.listeners = []
        self.jobs = queue.PriorityQueue()
        self.counter = 0
        self.worker = None
        self.status = {}  # book id -> what Maeve is doing on it
        self.stopping = set()
        self.rng = random.SystemRandom()

    def listen(self):
        listener = queue.Queue()
        with self.lock:
            self.listeners.append(listener)
        return listener

    def forget(self, listener):
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def push(self, message):
        text = json.dumps(message)
        with self.lock:
            for listener in self.listeners:
                listener.put(text)

    def busy(self, book_id, text):
        if text:
            self.status[book_id] = text
        else:
            self.status.pop(book_id, None)
        self.push({"type": "status", "book": book_id, "text": text or ""})

    def changed(self, book_id, n=None):
        self.push({"type": "book", "book": book_id, "chapter": n})

    def start(self):
        with self.lock:
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self.work, daemon=True, name="maeve-books")
                self.worker.start()

    def submit(self, priority, function, *args, label="", book_id=None):
        self.start()
        with self.lock:
            self.counter += 1
            self.jobs.put((priority, self.counter, function, args, label, book_id))
        if book_id:
            self.push({"type": "queued", "book": book_id, "text": label})

    def work(self):
        while True:
            _, _, function, args, label, book_id = self.jobs.get()
            try:
                if book_id and book_id in self.stopping:
                    continue
                if book_id:
                    self.busy(book_id, label)
                function(*args)
            except Busy as error:
                self.push({"type": "note", "book": book_id, "text": str(error)})
            except Exception as error:  # noqa: BLE001  (every failure goes to the page and the log)
                import traceback

                log(f"FAILED: {label or getattr(function, '__name__', 'job')} (book {book_id})", traceback.format_exc())
                self.push({"type": "error", "book": book_id, "text": str(error)[:500] or type(error).__name__})
            finally:
                if book_id:
                    self.busy(book_id, "")
                    if self.jobs.empty():
                        self.stopping.discard(book_id)
                self.jobs.task_done()

    def run_now(self):
        """Tests: run every queued job on this thread."""
        while not self.jobs.empty():
            _, _, function, args, label, book_id = self.jobs.get()
            try:
                if not (book_id and book_id in self.stopping):
                    function(*args)
            finally:
                self.jobs.task_done()
        self.stopping.clear()

    def stop(self, book_id):
        """Stops after the current step; queued work for the book is dropped. Nothing written so far is lost."""
        self.stopping.add(book_id)
        self.push({"type": "note", "book": book_id, "text": "Stopping after this step."})

    def _cancelled(self, book_id):
        return lambda: book_id in self.stopping

    def _check(self, book_id):
        if book_id in self.stopping:
            raise Busy("Stopped. Everything written so far is kept.")

    def _ask(self, book_id, messages, schema, **options):
        self._check(book_id)
        with ENGINE["gpu"](lambda text: self.busy(book_id, text), self._cancelled(book_id)):
            return ask(messages, schema, **options)

    def _prose(self, book_id, messages, **options):
        self._check(book_id)
        with ENGINE["gpu"](lambda text: self.busy(book_id, text), self._cancelled(book_id)):
            return clean_prose(ENGINE["chat"](messages, None, **options))

    # --- research ---
    def research(self, topic, kind="craft", book_id=None):
        self.submit(1, self._research, topic, kind, book_id, label=f"Maeve is researching {topic}", book_id=book_id)

    def _research(self, topic, kind="craft", book_id=None):
        slug = research_topic(topic, kind, ask_json=lambda messages, schema, **o: self._ask(book_id or "", messages,
                                                                                               schema, **o))
        if book_id and slug and (record := book(book_id)) is not None and slug not in record.get("references", []):
            record.setdefault("references", []).append(slug)
            save_book(record)
            self.changed(book_id)
        self.push({"type": "references", "slug": slug})
        return slug

    # --- planning ---
    def plan(self, book_id, *, fresh=False):
        self.submit(0, self._plan, book_id, fresh, label="Maeve is planning the book", book_id=book_id)

    def _plan(self, book_id, fresh=False):
        record = book(book_id)
        status = lambda text: self.busy(book_id, text)
        if record["settings"].get("research") and ENGINE["online"]():
            topics = [(genre, "craft") for genre in record["genres"]]
            topics += [(KIND_TOPICS[record["kind"]], "craft")]
            topics += [(name, "work") for name in inspirations(record)]
            for topic, kind in topics:
                slug = ("work-" if kind == "work" else "web-") + _slug(topic)
                if _fresh_reference(slug):
                    continue
                status(f"Researching {topic} online")
                try:
                    found = research_topic(topic, kind, ask_json=lambda m, s, **o: self._ask(book_id, m, s, **o))
                except Busy:
                    raise
                except Exception as error:  # noqa: BLE001  (research is a bonus; the book goes on without it)
                    log(f"Research failed: {topic}", repr(error))
                    continue
                if found and found not in record["references"]:
                    record["references"].append(found)
            save_book(record)
        status("Writing the craft card")
        notes = notes_text(reference_slugs(record))
        if notes and (fresh or not record.get("craft")):
            data = self._ask(book_id, [system_message({**record, "craft": ""}), {"role": "user", "content": (
                "REFERENCE NOTES:\n" + notes + "\n\nDistill these notes into a CRAFT CARD for this book: at most 220 "
                "words of concrete rules for how its chapters are written and paced (and, for manga, paneled and "
                "lettered), fitted to its genres. Bullets with '- '. Only rules, no summary of the notes.")}],
                CRAFT_SCHEMA, num_predict=700)
            record["craft"] = _clip(data.get("card", ""), 2000)
            save_book(record)
            self.changed(book_id)
        if fresh or not record["bible"].get("logline"):
            status("Creating the world and the cast")
            self._make_bible(record)
            save_book(record)
            self.changed(book_id)
        if fresh or not record.get("outline"):
            status("Outlining the chapters")
            record["outline"] = []
            self._extend_outline(record, record["settings"]["chapters"])
            save_book(record)
            self.changed(book_id)
        if not record.get("cover"):
            self.cover(book_id)

    def _make_bible(self, record):
        kept = [item for item in record["bible"].get("characters", []) if item.get("name")]
        given = "\n".join(f"- {item['name']}: {item.get('gender', '')} {item.get('role', '')} {item.get('look', '')} "
                          f"{item.get('personality', '')}"
                          + (" (drawn from a fixed Studio face: keep this gender; don't change her face)" if item.get("studio") else "")
                          for item in kept)
        request = (
            f"Create the STORY BIBLE for a new {'light novel' if record['kind'] == 'novel' else 'manga'}.\n"
            f"Genres: {', '.join(record['genres'])}\n"
            f"The user's premise: {record.get('premise') or '(none: invent a great one for these genres)'}\n"
            f"Protagonist ideas: {record.get('protagonist') or '(your choice)'}\n"
            f"Inspired by (feel only, invent everything): {record.get('inspirations') or '(none)'}\n"
            + (f"Characters the user already set up (keep them, same names):\n{given}\n" if given else "")
            + (f"Title wanted: {record['title']}\n" if record.get("title") else
               "Give it a light-novel style title: a long, catchy title that states the premise, as the subtitle a "
               "short nickname.\n" if record["kind"] == "novel" else "Give it a punchy manga title.\n")
            + "World: 3-5 sentences. Power system: its source, rules and costs, and how the protagonist's power is "
            "special. 4-8 characters: the protagonist, the main heroine or partner, a rival, a mentor or ally, an "
            "antagonist, plus others the premise needs. For each give a look an illustrator can draw the same way "
            "every time (hair color and style, eye color, build, distinctive features), a signature outfit, "
            "personality, how they talk, what they want, and their arc. Every main character is an adult (18+); "
            "give ages. 3-6 places.")
        data = self._ask(record["id"], [system_message(record), {"role": "user", "content": request}], BIBLE_SCHEMA,
                         num_predict=3200)
        if not record.get("title"):
            record["title"] = _clip(data.get("title"), 160) or "Untitled"
        if not record.get("subtitle"):
            record["subtitle"] = _clip(data.get("subtitle"), 120)
        record["title"] = _without_subtitle(record["title"], record.get("subtitle", ""))
        bible = record["bible"]
        for key in ("logline", "world", "power_system", "tone"):
            bible[key] = _clip(data.get(key), 1500)
        bible["themes"] = [_clip(item, 160) for item in data.get("themes") or []][:8]
        names = {_name_key(item["name"]): item for item in kept}
        characters = list(kept)
        for item in data.get("characters") or []:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            if _name_key(name) in names:  # the same person twice (or one the user set up): fill in what's empty
                own = names[_name_key(name)]
                for key in CHARACTER_KEYS:
                    if own.get("studio") and key in ("gender", "look", "name"):
                        continue  # the Studio face decides who she is and how she looks
                    if not own.get(key):
                        own[key] = _clip(item.get(key), 600)
                continue
            character = clean_character(item)
            characters.append(character)
            names[_name_key(name)] = character
        bible["characters"] = characters[:16]
        bible["places"] = [{"name": _clip(p.get("name"), 100), "description": _clip(p.get("description"), 400)}
                           for p in data.get("places") or [] if p.get("name")][:10]

    def extend_outline(self, book_id, count):
        self.submit(0, self._extend_and_save, book_id, int(count), label="Maeve is planning more chapters",
                    book_id=book_id)

    def _extend_and_save(self, book_id, count):
        record = book(book_id)
        self._extend_outline(record, count)
        save_book(record)
        self.changed(book_id)

    def _extend_outline(self, record, count):
        """Adds chapters to the outline, at most 8 per answer so it always fits."""
        left = max(1, min(40, int(count)))
        while left > 0:
            batch = min(8, left)
            start = len(record["outline"]) + 1
            known = "\n".join(f"{n}. {item['title']}: {_clip(item.get('summary'), 160)}"
                              for n, item in enumerate(record["outline"], 1))
            ending = start + batch - 1 >= record["settings"]["chapters"]
            request = (
                f"STORY BIBLE:\n{bible_text(record)}\n\n"
                + (f"OUTLINE SO FAR:\n{_clip(known, 2400)}\n\n" if known else "")
                + f"Outline chapters {start} to {start + batch - 1} of this "
                f"{'light novel volume' if record['kind'] == 'novel' else 'manga'} (the volume has "
                f"{record['settings']['chapters']} chapters). For each: a short punchy title, a summary of what happens "
                "(4-6 sentences, concrete events), 3-5 beats, and the hook it ends on. Escalate: each chapter raises "
                "the stakes; mix action, character moments and humour; plant setups that pay off later."
                + (" The last of these chapters is the volume's climax and ending, with a teaser for the next volume."
                   if ending else ""))
            data = self._ask(record["id"], [system_message(record), {"role": "user", "content": request}],
                             OUTLINE_SCHEMA, num_predict=2600)
            items = [item for item in data.get("chapters") or [] if item.get("title")][:batch]
            if not items:
                raise RuntimeError("Maeve couldn't outline those chapters. Try again.")
            for item in items:
                record["outline"].append({"n": len(record["outline"]) + 1, "title": _clip(item.get("title"), 160),
                                          "summary": _clip(item.get("summary"), 1200),
                                          "beats": [_clip(b, 240) for b in item.get("beats") or []][:6],
                                          "cliffhanger": _clip(item.get("cliffhanger"), 300)})
            left -= len(items)
        record["settings"]["chapters"] = max(record["settings"]["chapters"], len(record["outline"]))

    # --- writing ---
    def write(self, book_id, n=None, notes="", count=1):
        record = book(book_id)
        if record is None:
            raise ValueError("That book isn't on the shelf.")
        if n is None:
            written = [entry["n"] for entry in record.get("chapters", []) if entry.get("state") == "written"]
            n = max(written, default=0) + 1
        for number in range(int(n), int(n) + max(1, min(12, int(count)))):
            if record["kind"] == "novel":
                self.submit(0, self._write_chapter, book_id, number, notes, label=f"Maeve is writing chapter {number}",
                            book_id=book_id)
            else:
                self.submit(0, self._manga_chapter, book_id, number, notes,
                            label=f"Maeve is making chapter {number}", book_id=book_id)
        return int(n)

    def _start_chapter(self, record, n, notes):
        if not record.get("outline") or n > len(record["outline"]):
            self._extend_outline(record, max(1, n - len(record.get("outline", []))))
        entry = _chapter_entry(record, n)
        entry["title"] = outline_entry(record, n)["title"]
        entry["state"] = "writing"
        save_book(record)
        self.changed(record["id"], n)
        old = chapter(record["id"], n)
        data = {"n": n, "title": entry["title"], "notes": notes, "versions": []}
        if old:  # a rewrite keeps the earlier version inside the chapter and in the archive
            data["versions"] = (old.get("versions") or []) + [{key: old.get(key) for key in
                                                              ("scenes", "pages", "summary", "time") if key in old}]
            ARCHIVE.mkdir(parents=True, exist_ok=True)
            shutil.copy2(chapter_path(record["id"], n),
                         ARCHIVE / f"{record['id']}-ch-{n:02d}-{time.strftime('%Y%m%d-%H%M%S')}.json")
        return entry, data

    def _brief(self, record, n, notes=""):
        item = outline_entry(record, n)
        brief = (f"STORY BIBLE:\n{bible_text(record)}\n\nSTORY SO FAR:\n{story_so_far(record, n)}\n\n"
                 f"NEARBY OUTLINE:\n{outline_text(record, n)}\n\nTHIS CHAPTER {n}: {item['title']}\n{item.get('summary', '')}\n"
                 + ("Beats: " + "; ".join(item.get("beats") or []) + "\n" if item.get("beats") else "")
                 + (f"Ends on: {item['cliffhanger']}\n" if item.get("cliffhanger") else ""))
        if notes:
            brief += f"\nTHE USER'S NOTES FOR THIS CHAPTER (follow them): {_clip(notes, 600)}\n"
        return brief

    def _write_chapter(self, book_id, n, notes=""):
        record = book(book_id)
        status = lambda text: self.busy(book_id, text)
        entry, data = self._start_chapter(record, n, notes)
        target_words = record["settings"]["words"]
        scenes = max(2, min(5, round(target_words / SCENE_WORDS)))
        status(f"Chapter {n}: planning the scenes")
        plan = self._ask(book_id, [system_message(record), {"role": "user", "content": self._brief(record, n, notes) + (
            f"\nPlan this chapter as {scenes} scenes in order. For each: a title, what happens (3-4 sentences), who is "
            "in it, and the moment it ends on. The last scene ends on the chapter's hook. Also give the single best "
            "moment of the chapter for an illustration (one visual sentence) and who is in it.")}],
            SCENES_SCHEMA, num_predict=1400)
        planned = [item for item in plan.get("scenes") or [] if item.get("summary")][:6] or [
            {"title": entry["title"], "summary": outline_entry(record, n).get("summary", ""), "characters": [],
             "ends_with": outline_entry(record, n).get("cliffhanger", "")}]
        data.update(plan={"scenes": planned, "illustration": plan.get("illustration", ""),
                          "illustration_characters": plan.get("illustration_characters") or []},
                    scenes=[], illustrations=[], time=time.time())
        save_chapter(book_id, data)
        per_scene = max(500, target_words // len(planned))
        scene_list = "\n".join(f"{i}. {item['title']}: {_clip(item['summary'], 220)}" for i, item in enumerate(planned, 1))
        tail = ""
        if n > 1 and (previous := chapter(book_id, n - 1)) and previous.get("scenes"):
            tail = previous["scenes"][-1]["text"][-1200:]
        for index, item in enumerate(planned, 1):
            status(f"Chapter {n}: writing scene {index} of {len(planned)}")
            last = index == len(planned)
            written = "\n".join(f"{i}. {done['title']}: {_clip(done['summary'], 220)}"
                                 for i, done in enumerate(planned[:index - 1], 1))
            later = "\n".join(f"{i}. {todo['title']}: {_clip(todo['summary'], 160)}"
                               for i, todo in enumerate(planned[index:], index + 1))
            ending = item.get("ends_with", "") or "the moment this scene's events are done"
            request = (self._brief(record, n, notes)
                       + (f"\nSCENES ALREADY WRITTEN IN THIS CHAPTER (they happened; never retell them):\n{written}\n" if written else "")
                       + (f"\nTHE TEXT JUST BEFORE THIS (continue right where it stops, don't repeat it):\n…{tail}\n\n" if tail else
                          "\nThis is the very beginning of the book: open with a hook on the first line.\n\n" if n == 1 and index == 1
                          else "\n")
                       + f"Write ONLY SCENE {index} of {len(planned)}: {item['title']}. {item['summary']} "
                       f"Move the story forward from the text above; start with something new. Stop as soon as this "
                       f"happens: {ending}. About {per_scene} words."
                       + (f"\nSCENES STILL TO COME (don't write any of them yet):\n{later}" if later else
                          " This is the chapter's last scene: end on the hook.")
                       + "\nWrite only the story text, no title and no notes.")
            budget = min(3200, int(per_scene * 1.9) + 200)
            text = self._prose(book_id, [system_message(record), {"role": "user", "content": request}], num_predict=budget)
            earlier = "\n\n".join(scene["text"] for scene in data["scenes"]) or tail
            if words(text) < 120 or retells(text, earlier):  # a stub or a retelling: one more try
                retry = request + ("\nYour first try retold what already happened. This time start after it and "
                                   "write only new events." if words(text) >= 120 else "")
                again = self._prose(book_id, [system_message(record), {"role": "user", "content": retry}],
                                    num_predict=budget)
                if words(text) < 120 or overlap(again, earlier) < overlap(text, earlier):
                    text = again
            data["scenes"].append({"title": item["title"], "text": text})
            save_chapter(book_id, data)
            self.changed(book_id, n)
            tail = text[-1200:]
        self._finish_chapter(record, data, "\n\n".join(scene["text"] for scene in data["scenes"]))
        if record["settings"]["illustrations"] != "off" and data["plan"].get("illustration"):
            self.illustrate(book_id, n)

    def _finish_chapter(self, record, data, text):
        """Summary, continuity notes and new characters, so later chapters remember this one."""
        book_id, n = record["id"], data["n"]
        self.busy(book_id, f"Chapter {n}: remembering what happened")
        excerpt = text if len(text) < 9000 else text[:4200] + "\n…\n" + text[-4200:]
        end = self._ask(book_id, [system_message(record), {"role": "user", "content": (
            f"CHAPTER {n} TEXT:\n{excerpt}\n\nSummarize this chapter in 80-120 words (concrete events, who did what, "
            "how it ends). List continuity facts later chapters must keep (injuries, items, levels and skills gained, "
            "promises, secrets revealed, relationships), at most 6 short items. List characters who appear for the "
            "first time and aren't in this cast: " + ", ".join(c["name"] for c in record["bible"]["characters"]))}],
            END_SCHEMA, num_predict=1100)
        record = book(book_id)
        data["summary"] = _clip(end.get("summary"), 1200)
        entry = _chapter_entry(record, n)
        entry.update(title=data["title"], state="written", summary=data["summary"],
                     words=words(text) if record["kind"] == "novel" else 0,
                     pages=len(data.get("pages") or []))
        facts = (record.get("continuity") or []) + [_clip(item, 240) for item in end.get("continuity") or []][:6]
        record["continuity"] = list(dict.fromkeys(fact for fact in facts if fact))[-40:]
        known = {c["name"].casefold() for c in record["bible"]["characters"]}
        for item in end.get("new_characters") or []:
            if item.get("name") and item["name"].casefold() not in known and len(record["bible"]["characters"]) < 30:
                record["bible"]["characters"].append(clean_character(item))
                known.add(item["name"].casefold())
        save_chapter(book_id, data)
        save_book(record)
        self.changed(book_id, n)

    def rewrite_scene(self, book_id, n, index, notes=""):
        self.submit(0, self._rewrite_scene, book_id, int(n), int(index), notes,
                    label=f"Maeve is rewriting chapter {n}, scene {int(index) + 1}", book_id=book_id)

    def _rewrite_scene(self, book_id, n, index, notes):
        record, data = book(book_id), chapter(book_id, n)
        scene = data["scenes"][index]
        before = data["scenes"][index - 1]["text"][-1000:] if index > 0 else ""
        after = data["scenes"][index + 1]["text"][:600] if index + 1 < len(data["scenes"]) else ""
        request = (self._brief(record, n) + (f"\nTHE TEXT JUST BEFORE:\n…{before}\n" if before else "")
                   + (f"\nTHE TEXT RIGHT AFTER (lead into it):\n{after}…\n" if after else "")
                   + f"\nCURRENT VERSION OF THIS SCENE:\n{_clip(scene['text'], 3500)}\n\n"
                   f"Rewrite this scene ({scene['title']}), about {max(500, words(scene['text']))} words. "
                   f"The user's notes: {notes or 'make it stronger: livelier dialogue, sharper reactions, better pacing'}. "
                   "Write only the story text.")
        text = self._prose(book_id, [system_message(record), {"role": "user", "content": request}],
                           num_predict=min(3200, int(max(500, words(scene["text"])) * 1.9) + 200))
        data.setdefault("versions", []).append({"scene": index, "text": scene["text"], "time": time.time()})
        scene["text"] = text
        save_chapter(book_id, data)
        record = book(book_id)
        _chapter_entry(record, n)["words"] = sum(words(item["text"]) for item in data["scenes"])
        save_book(record)
        self.changed(book_id, n)

    # --- pictures ---
    def _look(self, record, *, cover=False, illustration=False):
        art = record["settings"]["art"]
        if illustration or (cover and record["kind"] == "novel"):
            name = "ln" if art in ART_LOOKS else art
        elif cover:
            name = "manga-color" if art == "manga-bw" else art
        else:
            name = art
        if name in ART_LOOKS:
            return {"name": ART_LOOKS[name][0], "recipe": ART_LOOKS[name][1]}
        try:
            import maeve_styles

            style = maeve_styles.load(name)
            if style:
                return style
        except Exception:  # noqa: BLE001
            pass
        return {"name": ART_LOOKS["manga-bw"][0], "recipe": ART_LOOKS["manga-bw"][1]}

    def _cast(self, record, names):
        found = []
        wanted = [str(name).strip().casefold() for name in names if str(name).strip()]
        for want in wanted:
            for item in record["bible"]["characters"]:
                name = item["name"].casefold()
                if want == name or want in name.split() or name in want:
                    if item not in found:
                        found.append(item)
                    break
        return found

    def picture_job(self, record, description, names, *, shot="medium", size=(1024, 1024), target, look=None,
                    seed_offset=0, label=""):
        cast = self._cast(record, names)
        if shot in CLOSE_SHOTS and cast:  # a face fills the frame: one person, no action (else the model makes a collage)
            cast = cast[:1]
            description = f"{cast[0]['name']}'s face fills the frame, head and shoulders only. " + _clip(
                re.split(r"(?<=[.!?])\s", str(description).strip(), maxsplit=1)[0], 220)
        lead = next((item for item in cast if item.get("studio")), cast[0] if cast else None)
        looks = []
        for item in cast[:3]:
            words_ = ", ".join(part for part in (item.get("gender"), item.get("look"),
                                                 item.get("outfit") and f"wearing {item['outfit']}") if part)
            if item.get("studio"):  # the LoRA carries the face; keep gender and outfit only
                words_ = ", ".join(part for part in (item.get("gender") or "female",
                                                     item.get("outfit") and f"wearing {item['outfit']}") if part)
            looks.append(f"{item['name']}: {ADULT_LOOK}" + (f", {_clip(words_, 260)}" if words_ else ""))
        scene = f"{SHOT_WORDS.get(shot, 'Medium shot')}. {_clip(description, 700)}" + (
            " Characters: " + "; ".join(looks) + "." if looks else "") + " " + ONE_MOMENT
        prompt, adapter, strength, extra = ENGINE["prompt"](scene, look or self._look(record),
                                                            (lead or {}).get("studio", ""), (lead or {}).get("strength", 0.85))
        seed = ((lead or {}).get("seed") or self.rng.randrange(1, 2**31)) + seed_offset
        return {"prompt": prompt, "adapter": adapter, "strength": strength, "extra": list(extra), "size": list(size),
                "seed": seed, "target": str(target), "label": label}

    def _draw(self, book_id, jobs, done=lambda index, path: None):
        self._check(book_id)
        with ENGINE["gpu"](lambda text: self.busy(book_id, text), self._cancelled(book_id)):
            return ENGINE["pictures"](jobs, book_dir(book_id) / ".work", lambda text: self.busy(book_id, text),
                                      self._cancelled(book_id), done)

    def illustrate(self, book_id, n, description=""):
        self.submit(1, self._illustrate, book_id, int(n), description,
                    label=f"Maeve is illustrating chapter {n}", book_id=book_id)

    def _illustrate(self, book_id, n, description=""):
        record, data = book(book_id), chapter(book_id, n)
        plan = data.get("plan") or {}
        moment = description or plan.get("illustration") or outline_entry(record, n).get("summary", "")
        names = plan.get("illustration_characters") or [c["name"] for c in self._cast(record, re.findall(r"[A-Z]\w+", moment))]
        target = book_dir(book_id) / "art" / f"ch{n:02d}-illustration-{time.strftime('%Y%m%d-%H%M%S')}.png"
        job = self.picture_job(record, moment, names, shot="wide", size=(1216, 832), target=target,
                               look=self._look(record, illustration=True), label=f"Illustrating chapter {n}")
        self._draw(book_id, [job])
        if record["settings"]["illustrations"] == "bw":
            from maeve_books_manga import _pil, ink

            Image = _pil()[0]
            with Image.open(target) as opened:
                ink(opened.convert("RGB"), record["settings"].get("screentone")).save(target)
        data = chapter(book_id, n)
        data.setdefault("illustrations", []).append({"file": target.name, "caption": _clip(moment, 300),
                                                     "after_scene": max(0, len(data.get("scenes") or []) // 2 - 1)})
        save_chapter(book_id, data)
        self.changed(book_id, n)

    def cover(self, book_id, description=""):
        self.submit(1, self._cover, book_id, description, label="Maeve is painting the cover", book_id=book_id)

    def _cover(self, book_id, description=""):
        record = book(book_id)
        if not description:
            data = self._ask(book_id, [system_message(record), {"role": "user", "content": (
                f"STORY BIBLE:\n{bible_text(record)}\n\nDescribe the cover illustration for this "
                f"{'light novel' if record['kind'] == 'novel' else 'manga'} in one paragraph for an illustrator: the "
                "protagonist (and at most one other main character) in a striking pose that sells the genre, the "
                "setting behind them, mood and lighting. Keep the people in the lower two thirds, with open sky or "
                "background in the top third. Name who is in it.")}], COVER_SCHEMA, num_predict=600)
            description, names = data.get("picture", ""), data.get("characters") or []
        else:
            names = [c["name"] for c in self._cast(record, re.findall(r"[A-Z]\w+", description))]
        if not names and record["bible"]["characters"]:
            names = [record["bible"]["characters"][0]["name"]]
        art = book_dir(book_id) / "art" / f"cover-art-{time.strftime('%Y%m%d-%H%M%S')}.png"
        job = self.picture_job(record, description + " People in the lower two thirds, open sky above them.", names, shot="low angle",
                               size=(896, 1344), target=art, look=self._look(record, cover=True),
                               label="Painting the cover")
        self._draw(book_id, [job])
        from maeve_books_manga import cover

        target = book_dir(book_id) / "covers" / f"cover-{time.strftime('%Y%m%d-%H%M%S')}.png"
        record = book(book_id)
        cover(art, target, title=record.get("title") or "Untitled", subtitle=record.get("subtitle", ""))
        record["cover"] = target.name  # earlier covers stay in covers/
        record["cover_art"] = art.name
        save_book(record)
        self.changed(book_id)

    # --- manga ---
    def _manga_chapter(self, book_id, n, notes=""):
        record = book(book_id)
        status = lambda text: self.busy(book_id, text)
        entry, data = self._start_chapter(record, n, notes)
        count = record["settings"]["pages"]
        status(f"Chapter {n}: pacing the pages")
        plan = self._ask(book_id, [system_message(record), {"role": "user", "content": self._brief(record, n, notes) + (
            f"\nBreak this chapter into exactly {count} manga pages. For each page: what happens on it (2-3 "
            "sentences) and its pacing: dense (many small panels, fast), normal, rough (few big panels, slow, "
            "emotional) or splash (one huge panel: only for the biggest reveal or hit, at most one per chapter). "
            "Put a hook on the last page.")}], PAGES_SCHEMA, num_predict=1600)
        pages = [item for item in plan.get("pages") or [] if item.get("summary")][:24] or [
            {"summary": outline_entry(record, n)["summary"], "pacing": "normal"}]
        data.update(pages=[{"n": i, "summary": item["summary"], "pacing": item.get("pacing", "normal"), "panels": [],
                            "file": ""} for i, item in enumerate(pages, 1)], time=time.time())
        save_chapter(book_id, data)
        self.changed(book_id, n)
        for page in data["pages"]:
            status(f"Chapter {n}: scripting page {page['n']} of {len(data['pages'])}")
            page["panels"] = self._script_page(record, data, page, notes)
            save_chapter(book_id, data)
            self.changed(book_id, n)
        script = "\n".join(f"Page {p['n']}: " + " / ".join(
            "; ".join(f"{b.get('speaker')}: {b.get('text')}" for b in panel.get("bubbles") or []) or _clip(panel.get("picture"), 80)
            for panel in p["panels"]) for p in data["pages"])
        self._finish_chapter(record, data, script)
        self._draw_pages(book_id, n, [page["n"] for page in data["pages"]])

    def _script_page(self, record, data, page, notes=""):
        n = data["n"]
        previous = next((p for p in data["pages"] if p["n"] == page["n"] - 1), None)
        last_lines = ""
        if previous and previous.get("panels"):
            last = previous["panels"][-1]
            last_lines = "; ".join(f"{b.get('speaker')}: {b.get('text')}" for b in last.get("bubbles") or [])
        page_list = "\n".join(f"{p['n']}. ({p['pacing']}) {_clip(p['summary'], 160)}" for p in data["pages"])
        panels_hint = {"dense": "6-7", "normal": "4-6", "rough": "2-4", "splash": "1"}.get(page["pacing"], "4-6")
        request = (self._brief(record, n, notes) + f"\nPAGES OF THIS CHAPTER:\n{page_list}\n\n"
                   + (f"Page {page['n'] - 1} ended on: {_clip(previous['panels'][-1].get('picture'), 200)} {last_lines}\n\n"
                      if previous and previous.get("panels") else "")
                   + f"Script PAGE {page['n']} ({page['pacing']}): {page['summary']}\n"
                   f"Use {panels_hint} panels in reading order. Exactly one panel is the focus panel (size big, or "
                   "splash if the page is a splash page); others are medium or small. For each panel: the shot, the "
                   "picture for the illustrator (one paragraph: who is where, pose, action, expression, place, light; "
                   "name characters but don't describe their looks), the focus character's name, others in it, an "
                   "optional short caption (narration box), 0-2 balloons (speaker, under 20 words each, kind: speech, "
                   "thought, shout, whisper or system for isekai status windows), and an optional sound effect for "
                   "action (like BOOM, KRAK, SWISH, or quiet ones like tap). Not every panel needs words.")
        answer = self._ask(record["id"], [system_message(record), {"role": "user", "content": request}], PAGE_SCHEMA,
                           num_predict=2200)
        panels = []
        for item in (answer.get("panels") or [])[:7]:
            bubbles = [{"speaker": _clip(b.get("speaker"), 60), "text": _clip(b.get("text"), 220),
                        "kind": b.get("kind") if b.get("kind") in ("speech", "thought", "shout", "whisper", "system") else "speech"}
                       for b in item.get("bubbles") or [] if str(b.get("text") or "").strip()][:3]
            panels.append({"size": item.get("size") if item.get("size") in ("splash", "big", "medium", "small") else "medium",
                           "shot": item.get("shot") if item.get("shot") in SHOT_WORDS else "medium",
                           "picture": _clip(item.get("picture"), 900), "focus": _clip(item.get("focus"), 60),
                           "others": [_clip(name, 60) for name in item.get("others") or []][:4],
                           "caption": _clip(item.get("caption"), 240), "bubbles": bubbles,
                           "sfx": clean_sfx(item.get("sfx")), "art": ""})
        if not panels:
            raise RuntimeError(f"Maeve couldn't script page {page['n']}. Try Re-script.")
        if len(panels) > 1:  # one focus panel a page (the craft rule): keep the first big one, others go medium
            for panel in panels:
                if panel["size"] == "splash":
                    panel["size"] = "big"
            bigs = [panel for panel in panels if panel["size"] == "big"]
            if not bigs:
                max(panels, key=lambda panel: len(panel["picture"]))["size"] = "big"
            for panel in bigs[1:]:
                panel["size"] = "medium"
        return panels

    def draw_pages(self, book_id, n, pages=None, panel=None):
        self.submit(1, self._draw_pages, book_id, int(n), pages, panel,
                    label=f"Maeve is drawing chapter {n}", book_id=book_id)

    def _draw_pages(self, book_id, n, pages=None, only_panel=None):
        """Draws the panels (all, or the pages / one panel given) to their shapes, then letters each page."""
        from maeve_books_manga import art_size, layout

        record, data = book(book_id), chapter(book_id, n)
        wanted = [page for page in data["pages"] if not pages or page["n"] in pages]
        rtl = record["settings"]["rtl"]
        jobs, where = [], []
        art_dir = book_dir(book_id) / "art"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for page in wanted:
            boxes = layout([panel["size"] for panel in page["panels"]], rtl=rtl)
            for index, (panel, box) in enumerate(zip(page["panels"], boxes)):
                if only_panel is not None and index != only_panel:
                    continue
                target = art_dir / f"ch{n:02d}-p{page['n']:02d}-{index + 1}-{stamp}.png"
                names = [panel.get("focus")] + list(panel.get("others") or [])
                description = panel["picture"]
                if record["settings"]["art"] == "manga-bw":
                    description += " Black and white manga panel."
                jobs.append(self.picture_job(record, description, names, shot=panel.get("shot", "medium"),
                                             size=art_size(box), target=target,
                                             seed_offset=page["n"] * 10 + index if only_panel is None else self.rng.randrange(1, 9999),
                                             label=f"Chapter {n}: page {page['n']}, panel {index + 1}"))
                where.append((page["n"], index))
        if not jobs:
            raise ValueError("There's nothing to draw on those pages yet.")
        finished = {}

        def done(index, path):
            page_n, panel_index = where[index]
            current = chapter(book_id, n)
            page = next(p for p in current["pages"] if p["n"] == page_n)
            page["panels"][panel_index]["art"] = Path(path).name
            save_chapter(book_id, current)
            finished.setdefault(page_n, 0)
            finished[page_n] += 1
            if finished[page_n] == sum(1 for p, _ in where if p == page_n):
                self._letter(book_id, n, page_n)

        self._draw(book_id, jobs, done)

    def _letter(self, book_id, n, page_n):
        """Puts the page together: panel art inked to the layout, then captions, balloons and sound effects."""
        from maeve_books_manga import compose

        record, data = book(book_id), chapter(book_id, n)
        page = next(p for p in data["pages"] if p["n"] == page_n)
        art_dir = book_dir(book_id) / "art"
        art = [art_dir / panel["art"] if panel.get("art") else None for panel in page["panels"]]
        target = book_dir(book_id) / "pages" / f"ch{n:02d}-p{page_n:02d}.png"
        if target.is_file():  # the earlier lettering is kept in the archive
            ARCHIVE.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, ARCHIVE / f"{book_id}-{target.stem}-{time.strftime('%Y%m%d-%H%M%S')}.png")
        compose(page["panels"], art, target, rtl=record["settings"]["rtl"],
                black_and_white=record["settings"]["art"] == "manga-bw", screentone=record["settings"]["screentone"],
                page_number=page_n)
        page["file"], page["v"] = target.name, int(time.time())
        save_chapter(book_id, data)
        self.changed(book_id, n)
        return target

    def reletter(self, book_id, n, page_n, panels=None):
        """Edited words (or sizes) go straight onto the page; the art isn't redrawn. Runs right away."""
        data = chapter(book_id, n)
        page = next((p for p in data["pages"] if p["n"] == int(page_n)), None)
        if page is None:
            raise ValueError("That page isn't in the chapter.")
        if panels is not None:
            for panel, change in zip(page["panels"], panels):
                for key in ("caption", "sfx", "picture"):
                    if key in change:
                        panel[key] = _clip(change[key], 900 if key == "picture" else 240)
                if "size" in change and change["size"] in ("splash", "big", "medium", "small"):
                    panel["size"] = change["size"]
                if "bubbles" in change:
                    panel["bubbles"] = [{"speaker": _clip(b.get("speaker"), 60), "text": _clip(b.get("text"), 220),
                                         "kind": b.get("kind") if b.get("kind") in ("speech", "thought", "shout", "whisper", "system") else "speech"}
                                        for b in change["bubbles"] if str(b.get("text") or "").strip()][:3]
            save_chapter(book_id, data)
        return self._letter(book_id, int(n), int(page_n))

    def rescript(self, book_id, n, page_n, notes=""):
        self.submit(0, self._rescript, book_id, int(n), int(page_n), notes,
                    label=f"Maeve is re-scripting page {page_n}", book_id=book_id)

    def _rescript(self, book_id, n, page_n, notes):
        record, data = book(book_id), chapter(book_id, n)
        page = next(p for p in data["pages"] if p["n"] == page_n)
        data.setdefault("versions", []).append({"page": page_n, "panels": copy.deepcopy(page["panels"]), "time": time.time()})
        page["panels"] = self._script_page(record, data, page, notes)
        page["file"] = ""
        save_chapter(book_id, data)
        self.changed(book_id, n)
        self._draw_pages(book_id, n, [page_n])

    # --- export ---
    def export(self, book_id, fmt="pdf", first=1, last=None):
        self.submit(2, self._export, book_id, fmt, int(first or 1), int(last) if last else None,
                    label="Maeve is binding the book", book_id=book_id)

    def _export(self, book_id, fmt="pdf", first=1, last=None):
        record = book(book_id)
        written = [entry["n"] for entry in record["chapters"] if entry.get("state") == "written"
                   and first <= entry["n"] <= (last or 999)]
        if not written:
            raise ValueError("No finished chapters in that range yet.")
        folder = book_dir(book_id) / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{_slug(record.get('title') or 'book')}-ch{written[0]}-{written[-1]}"
        made = []
        if record["kind"] == "manga":
            from maeve_books_manga import pdf

            pages = [book_dir(book_id) / "covers" / record["cover"]] if record.get("cover") else []
            for n in written:
                for page in chapter(book_id, n).get("pages") or []:
                    if page.get("file"):
                        pages.append(book_dir(book_id) / "pages" / page["file"])
            made.append(pdf(pages, folder / f"{name}.pdf"))
        else:
            html_path = folder / f"{name}.html"
            html_path.write_text(novel_html(record, written, for_print=True), encoding="utf-8")
            made.append(html_path)
            made.append(novel_epub(record, written, folder / f"{name}.epub"))
            if fmt in ("pdf", "all"):
                try:
                    made.append(ENGINE["print_pdf"](html_path, folder / f"{name}.pdf"))
                except Exception as error:  # noqa: BLE001
                    log("PDF print failed", repr(error))
                    self.push({"type": "note", "book": book_id, "text": str(error)})
        record = book(book_id)
        record.setdefault("exports", []).append({"files": [path.name for path in made], "first": written[0],
                                                 "last": written[-1], "time": time.time()})
        save_book(record)
        self.changed(book_id)
        self.push({"type": "exported", "book": book_id, "files": [path.name for path in made]})


SYSTEM_LINE = re.compile(r"^\s*[【\[](.+)[】\]]\s*$")


def _paragraphs(text):
    out = []
    for line in str(text or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        match = SYSTEM_LINE.match(line)
        if match:
            out.append(f'<div class="sys">{html.escape(match.group(1))}</div>')
        else:
            out.append(f"<p>{html.escape(line)}</p>")
    return "\n".join(out)


def novel_html(record, chapters, *, for_print=True, image_prefix=None):
    """The light novel as one HTML page (A5 pages when printed): cover, cast page, chapters with illustrations."""
    folder = book_dir(record["id"])

    def image(sub, name):
        path = folder / sub / name
        return (image_prefix + name) if image_prefix is not None else path.resolve().as_uri()

    parts = []
    if record.get("cover"):
        parts.append(f'<section class="cover"><img src="{image("covers", record["cover"])}" alt="cover"></section>')
    parts.append(f'<section class="titlepage"><h1>{html.escape(record.get("title") or "Untitled")}</h1>'
                 + (f'<div class="sub">{html.escape(record["subtitle"])}</div>' if record.get("subtitle") else "")
                 + '<div class="by">written by Maeve for the user</div></section>')
    cast = record["bible"].get("characters") or []
    if cast:
        parts.append('<section class="cast"><h2>Characters</h2>' + "".join(
            f'<div class="who"><b>{html.escape(c["name"])}</b><span>{html.escape(c.get("role") or "")}</span>'
            f'<p>{html.escape(_clip(c.get("personality"), 200))}</p></div>' for c in cast[:10]) + "</section>")
    for n in chapters:
        data = chapter(record["id"], n) or {}
        parts.append(f'<section class="chapter"><h2><small>Chapter {n}</small>{html.escape(data.get("title") or "")}</h2>')
        pictures = {}
        for item in data.get("illustrations") or []:
            pictures.setdefault(item.get("after_scene", 0), []).append(item)
        for index, scene in enumerate(data.get("scenes") or []):
            if index:
                parts.append('<div class="break">◆</div>')
            parts.append(_paragraphs(scene["text"]))
            for item in pictures.get(index, []):
                parts.append(f'<figure><img src="{image("art", item["file"])}" alt=""></figure>')
        parts.append("</section>")
    style = """
@page { size: 148mm 210mm; margin: 16mm 15mm 18mm; }
body { font-family: Georgia, 'Times New Roman', serif; font-size: 11pt; line-height: 1.6; color: #1d1320; margin: 0; }
section { page-break-after: always; }
.cover { margin: -16mm -15mm 0; } .cover img { width: 100%; display: block; }
.titlepage { text-align: center; padding-top: 30%; }
h1 { font-size: 24pt; margin: 0 0 10px; } .sub { font-style: italic; color: #7a3a74; } .by { margin-top: 40px; color: #8a6a86; font-size: 10pt; }
h2 { font-size: 17pt; text-align: center; margin: 22% 0 28px; font-weight: normal; }
h2 small { display: block; font-size: 10pt; letter-spacing: 3px; text-transform: uppercase; color: #9a5a94; margin-bottom: 6px; }
p { margin: 0 0 .62em; text-indent: 1.2em; } p:first-of-type { text-indent: 0; }
.sys { margin: .8em 2em; padding: .5em .8em; border: 1.5px solid #3b5bc9; border-radius: 4px; background: #eef2ff;
       color: #1c2c6a; font-family: 'Segoe UI', Arial, sans-serif; font-size: 9.5pt; text-align: center; }
.break { text-align: center; color: #b07aa8; margin: 1em 0; }
figure { margin: 1em 0; page-break-inside: avoid; } figure img { width: 100%; }
.cast h2 { margin-top: 10%; } .who { margin-bottom: 12px; } .who span { color: #8a5a84; margin-left: 8px; font-style: italic; }
.who p { text-indent: 0; margin: 2px 0 0; font-size: 10pt; }
"""
    if not for_print:
        style += "body { max-width: 720px; margin: 0 auto; padding: 24px; }"
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{html.escape(record.get('title') or '')}"
            f"</title><style>{style}</style></head><body>{''.join(parts)}</body></html>")


def novel_epub(record, chapters, target):
    """An EPUB 3 any e-reader opens (Kindle via Send to Kindle, Apple Books on the iPhone)."""
    folder = book_dir(record["id"])
    title = html.escape(record.get("title") or "Untitled")
    uid = f"maeve-books-{record['id']}"
    items, spine, images = [], [], []

    def page(name, body):
        return (f'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml">'
                f'<head><title>{title}</title><link rel="stylesheet" href="style.css"/></head><body>{body}</body></html>')

    files = {}
    if record.get("cover") and (folder / "covers" / record["cover"]).is_file():
        images.append(("cover.png", folder / "covers" / record["cover"]))
        files["cover.xhtml"] = page("cover", '<div class="cover"><img src="cover.png" alt="cover"/></div>')
    for n in chapters:
        data = chapter(record["id"], n) or {}
        body = [f'<h2><small>Chapter {n}</small><br/>{html.escape(data.get("title") or "")}</h2>']
        pictures = {}
        for item in data.get("illustrations") or []:
            if (folder / "art" / item["file"]).is_file():
                pictures.setdefault(item.get("after_scene", 0), []).append(item)
                images.append((item["file"], folder / "art" / item["file"]))
        for index, scene in enumerate(data.get("scenes") or []):
            if index:
                body.append('<p class="break">◆</p>')
            body.append(_paragraphs(scene["text"]).replace("<br>", "<br/>"))
            for item in pictures.get(index, []):
                body.append(f'<div class="fig"><img src="{item["file"]}" alt=""/></div>')
        files[f"ch{n:02d}.xhtml"] = page(f"ch{n}", "".join(body))
    css = ("body{font-family:serif;line-height:1.55} p{margin:0 0 .6em;text-indent:1.2em} h2{text-align:center}"
           " h2 small{font-size:.6em;letter-spacing:.2em} .sys{border:1px solid #3b5bc9;background:#eef2ff;padding:.4em;"
           "margin:.8em 1.5em;text-align:center;font-family:sans-serif} .break{text-align:center;text-indent:0}"
           " .fig img,.cover img{width:100%}")
    nav = "".join(f'<li><a href="{name}">{"Cover" if name == "cover.xhtml" else "Chapter " + str(int(name[2:4]))}</a></li>'
                  for name in files)
    files["nav.xhtml"] = (f'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" '
                          f'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>{title}</title></head><body>'
                          f'<nav epub:type="toc"><ol>{nav}</ol></nav></body></html>')
    for name in files:
        if name != "nav.xhtml":
            items.append(f'<item id="{name.split(".")[0]}" href="{name}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="{name.split(".")[0]}"/>')
    seen = set()
    for number, (name, _) in enumerate(images):
        if name not in seen:
            seen.add(name)
            props = ' properties="cover-image"' if name == "cover.png" else ""
            items.append(f'<item id="img{number}" href="{name}" media-type="image/png"{props}/>')
    opf = (f'<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
           f'unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">{uid}'
           f'</dc:identifier><dc:title>{title}</dc:title><dc:creator>Maeve</dc:creator><dc:language>en</dc:language>'
           f'<meta property="dcterms:modified">{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}</meta></metadata>'
           f'<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           f'<item id="css" href="style.css" media-type="text/css"/>{"".join(items)}</manifest>'
           f'<spine>{"".join(spine)}</spine></package>')
    target = Path(target)
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" '
                         'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile '
                         'full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
                         compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/style.css", css, compress_type=zipfile.ZIP_DEFLATED)
        for name, text in files.items():
            archive.writestr(f"OEBPS/{name}", text, compress_type=zipfile.ZIP_DEFLATED)
        for name in seen:
            source = next(path for item, path in images if item == name)
            archive.write(source, f"OEBPS/{name}", compress_type=zipfile.ZIP_DEFLATED)
    return target


# ----- research -----

def _fresh_reference(slug, days=30):
    path = REFS / f"{slug}.md"
    return path.is_file() and time.time() - path.stat().st_mtime < days * 86400


def research_topic(topic, kind="craft", *, ask_json=None):
    """Looks a topic up online (search + the two best pages) and saves Maeve's notes for offline use.

    kind "craft": how to write a genre or form. kind "work": a named light novel / manga / anime the user likes, for
    what makes it work (never to copy it). Returns the notes' slug, or None when offline."""
    topic = _clip(topic, 120)
    if not topic:
        raise ValueError("Name something to research.")
    if not ENGINE["online"]():
        raise ValueError("This PC is offline right now. Maeve will use the notes she already has.")
    if kind == "work":
        queries = [f"{topic} light novel manga premise themes characters", f"{topic} why it is popular analysis"]
        slug = "work-" + _slug(topic)
    else:
        queries = [f"how to write {topic} light novel manga conventions tips", f"{topic} tropes story structure"]
        slug = "web-" + _slug(topic)  # never replaces a built-in note of the same name
    found, pages, sources = [], [], []
    for query in queries:
        try:
            result = ENGINE["search"](query)
        except Exception as error:  # noqa: BLE001
            log(f"Search failed: {query}", repr(error))
            continue
        found.append(_clip(result, 2500))
        for url in re.findall(r"https?://[^\s)]+", result):
            if len(pages) >= 2 or url in sources or re.search(r"youtube|tiktok|instagram|facebook|pinterest|amazon\.", url):
                continue
            try:
                pages.append(_clip(ENGINE["fetch"](url), 3500))
                sources.append(url)
            except Exception as error:  # noqa: BLE001
                log(f"Fetch failed: {url}", repr(error))
    if not found and not pages:
        raise RuntimeError(f"Maeve couldn't reach anything about {topic} online.")
    material = "SEARCH RESULTS:\n" + "\n\n".join(found) + "\n\nPAGES:\n" + "\n\n---\n\n".join(pages)
    instruction = (
        f"You are Maeve, researching {topic} so you can write light novels and manga for the user later without the "
        "internet. From the material, write reference notes: 8-14 bullets ('- '), at most 380 words, in your own "
        "words. " + ("Cover what it is (premise, setting, its kind of hero), what makes it work (structure, pacing, "
                     "humour, power system, character dynamics), its signature tropes, and what to borrow in spirit. "
                     "Never copy its text, names or characters into a book." if kind == "work" else
                     "Cover concrete, practical rules: structure, pacing, character types, tropes and how to freshen "
                     "them, pitfalls. Skip anything that isn't useful for writing.")
        + " Also give a short title for the notes.")
    ask_json = ask_json or (lambda messages, schema, **options: ask(messages, schema, **options))
    data = ask_json([{"role": "system", "content": instruction}, {"role": "user", "content": _clip(material, 9000)}],
                    RESEARCH_SCHEMA, num_predict=1100)
    notes = str(data.get("notes") or "").strip()
    if not notes:
        raise RuntimeError("Maeve's research notes came back empty.")
    return save_reference(slug, notes, title=_clip(data.get("title") or topic, 100),
                          topics=topic, sources=", ".join(sources) or "search results")


SERVICE_BOOKS = Books()


# ----- the window and its server -----

class _Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.server = None
        self.window = None
        self.secret = secrets.token_urlsafe(18)

    def start(self):
        with self.lock:
            if self.server is None:
                handler = partial(_Handler, directory=str(PAGE), service=self)
                self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
                self.server.daemon_threads = True
                threading.Thread(target=self.server.serve_forever, daemon=True, name="maeve-books-web").start()
        SERVICE_BOOKS.start()
        return f"http://127.0.0.1:{self.server.server_port}/?key={self.secret}"

    def open_window(self):
        url = self.start()
        if self.window is not None and self.window.poll() is None:
            return url
        edge = next((Path(base) / "Microsoft/Edge/Application/msedge.exe"
                     for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"))
                     if base and (Path(base) / "Microsoft/Edge/Application/msedge.exe").is_file()), None)
        if edge is None:
            import webbrowser

            webbrowser.open(url)
            return url
        BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
        self.window = subprocess.Popen(
            [str(edge), f"--app={url}", "--window-size=1500,940", f"--user-data-dir={BROWSER_PROFILE}",
             "--no-first-run", "--no-default-browser-check", "--disable-sync"], creationflags=NO_WINDOW)
        return url

    def close(self):
        if self.window is not None and self.window.poll() is None:
            self.window.terminate()


SERVICE = _Service()


def _styles():
    try:
        import maeve_styles

        return [style["name"] for style in maeve_styles.all_styles() if style.get("name")]
    except Exception:  # noqa: BLE001
        return []


def _studio_characters():
    try:
        import maeve_picture_studio

        return [{"id": item["id"], "name": item["name"], "icon": bool(item.get("icon"))}
                for item in maeve_picture_studio.characters()]
    except Exception:  # noqa: BLE001
        return []


def overview():
    return {"books": books(), "references": references(), "genres": GENRES, "styles": _styles(),
            "looks": {key: label for key, (label, _) in ART_LOOKS.items()}, "characters": _studio_characters(),
            "settings": settings(), "status": dict(SERVICE_BOOKS.status), "online": ENGINE["online"]()}


def full_book(book_id):
    record = book(book_id)
    if record is None:
        return None
    record["chapter_data"] = {str(entry["n"]): chapter(book_id, entry["n"]) for entry in record.get("chapters", [])}
    for data in record["chapter_data"].values():
        if data:
            data.pop("versions", None)  # kept on disk; the page doesn't need them
    record["busy"] = SERVICE_BOOKS.status.get(book_id, "")
    return record


FILE = re.compile(r"[\w][\w .()+-]*\.(png|pdf|epub|html)", re.I)
KINDS_OF_FILES = {".png": "image/png", ".pdf": "application/pdf", ".epub": "application/epub+zip",
                  ".html": "text/html; charset=utf-8"}


class _Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, service, **kwargs):
        self.service = service
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def list_directory(self, path):
        self.send_error(404)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _allowed(self):
        query = parse_qs(urlparse(self.path).query)
        return secrets.compare_digest(query.get("key", [""])[0] or self.headers.get("X-Books-Key", ""),
                                      self.service.secret)

    def _json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, download=None):
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", KINDS_OF_FILES.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        route = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)
        if route.startswith(("/api/", "/files/")) and not self._allowed():
            return self.send_error(403)
        if route == "/api/overview":
            return self._json(overview())
        if route == "/api/book":
            record = full_book(query.get("id", [""])[0])
            return self._json(record) if record else self._json({"error": "That book isn't on the shelf."}, 404)
        if route == "/api/reference":
            text = reference(query.get("slug", [""])[0])
            return self._json({"text": text}) if text is not None else self._json({"error": "No such notes."}, 404)
        if route == "/api/events":
            return self.events()
        if route.startswith("/files/"):
            # /files/book/<id>/<art|pages|covers|exports>/<file>   /files/character/<id>.png
            parts = [unquote(part) for part in route.split("/")]
            path = None
            if (len(parts) == 6 and parts[2] == "book" and parts[4] in ("art", "pages", "covers", "exports")
                    and FILE.fullmatch(parts[5]) and book(parts[3]) is not None):
                path = book_dir(parts[3]) / parts[4] / parts[5]
            elif len(parts) == 4 and parts[2] == "character" and re.fullmatch(r"[a-z0-9_-]{1,40}\.png", parts[3]):
                path = CHARACTER_ICONS / parts[3]
            if path is not None and path.is_file():
                return self._file(path, download=parts[-1] if query.get("download") else None)
            return self.send_error(404)
        return super().do_GET()

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        listener = SERVICE_BOOKS.listen()
        try:
            self.wfile.write(b": hello\n\n")
            self.wfile.flush()
            while True:
                try:
                    message = listener.get(timeout=15)
                    self.wfile.write(f"data: {message}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            SERVICE_BOOKS.forget(listener)

    def do_POST(self):
        route = urlparse(self.path).path
        if not self._allowed():
            return self.send_error(403)
        length = min(int(self.headers.get("Content-Length") or 0), 5_000_000)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json({"error": "Bad request."}, 400)
        try:
            return self._json(handle(route, body) or {"ok": True})
        except Exception as error:  # noqa: BLE001  (always answer the page)
            if not isinstance(error, ValueError):
                import traceback

                log(f"FAILED: {route}", traceback.format_exc())
            return self._json({"error": str(error)[:400] or type(error).__name__}, 400)


def handle(route, body):
    """Every action the page can take. Writing and drawing are queued; the page hears back over /api/events."""
    work = SERVICE_BOOKS
    if route == "/api/book/new":
        record = new_book(body)
        work.plan(record["id"])
        return {"book": record["id"]}
    if route == "/api/settings":
        return {"settings": save_settings(body.get("settings") or {})}
    if route == "/api/reference/research":
        work.research(str(body.get("topic") or ""), "work" if body.get("kind") == "work" else "craft", body.get("book"))
        return None
    if route == "/api/reference/save":
        return {"slug": save_reference(str(body.get("slug") or body.get("title") or "notes"), str(body.get("text") or ""),
                                       title=str(body.get("title") or ""))}
    book_id = body.get("book")
    record = book(book_id)
    if record is None:
        raise ValueError("That book isn't on the shelf.")
    if route == "/api/book/update":
        update_book(book_id, body.get("changes") or {})
        work.changed(book_id)
    elif route == "/api/book/plan":
        work.plan(book_id, fresh=bool(body.get("fresh")))
    elif route == "/api/book/outline-more":
        work.extend_outline(book_id, body.get("count") or 3)
    elif route == "/api/book/write":
        return {"chapter": work.write(book_id, body.get("chapter"), str(body.get("notes") or "")[:800],
                                      body.get("count") or 1)}
    elif route == "/api/book/stop":
        work.stop(book_id)
    elif route == "/api/book/cover":
        work.cover(book_id, str(body.get("description") or "")[:900])
    elif route == "/api/book/export":
        work.export(book_id, body.get("format") or "pdf", body.get("first") or 1, body.get("last"))
    elif route == "/api/book/archive":
        archive_book(book_id)
    elif route == "/api/chapter/save":  # novel text edited by hand
        data = chapter(book_id, int(body.get("chapter")))
        index = int(body.get("scene"))
        data.setdefault("versions", []).append({"scene": index, "text": data["scenes"][index]["text"], "time": time.time()})
        data["scenes"][index]["text"] = str(body.get("text") or "")[:200_000]
        save_chapter(book_id, data)
        work.changed(book_id, data["n"])
    elif route == "/api/chapter/rewrite-scene":
        work.rewrite_scene(book_id, body.get("chapter"), body.get("scene"), str(body.get("notes") or "")[:800])
    elif route == "/api/chapter/illustrate":
        work.illustrate(book_id, body.get("chapter"), str(body.get("description") or "")[:900])
    elif route == "/api/manga/reletter":
        work.reletter(book_id, body.get("chapter"), body.get("page"), body.get("panels"))
    elif route == "/api/manga/redraw":
        panel = body.get("panel")
        work.draw_pages(book_id, body.get("chapter"), [int(body.get("page"))] if body.get("page") else None,
                        None if panel is None else int(panel))
    elif route == "/api/manga/rescript":
        work.rescript(book_id, body.get("chapter"), body.get("page"), str(body.get("notes") or "")[:800])
    else:
        raise ValueError("Unknown action.")
    return None


def check():
    """Health check for Maeve's troubleshooting: python maeve_books.py --check."""
    problems, notes = [], []
    for path in SHELF.rglob("*.json"):
        if ".work" in path.parts:
            continue
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            problems.append(f"Broken data file {path}: {error}. A copy may be in data/books/archive.")
    for name in ("index.html", "books.js", "books.css"):
        if not (PAGE / name).is_file():
            problems.append(f"The page file assets/books/{name} is missing.")
    notes.append(f"{len(books())} books on the shelf, {len(references())} reference notes "
                 f"({sum(1 for item in references() if item['source'] == 'researched')} researched online).")
    for item in books():
        record = book(item["id"])
        for entry in record.get("chapters", []):
            if entry.get("state") == "writing" and not SERVICE_BOOKS.status:
                notes.append(f"{record['title']}: chapter {entry['n']} was left half-written (Maeve closed mid-way); "
                             "press Write on it again.")
    try:
        import maeve

        models = maeve.request("/api/tags", timeout=3).get("models", [])
        notes.append("Ollama is running" + (" with Maeve's model." if any(m.get("name") == maeve.MODEL for m in models)
                                            else ", but Maeve's chat model isn't listed."))
    except Exception as error:  # noqa: BLE001
        notes.append(f"Ollama isn't answering right now ({type(error).__name__}); Books starts it when it needs it.")
    notes.append(f"Studio characters for faces: {', '.join(c['name'] for c in _studio_characters()) or 'none found'}.")
    if LOG.is_file():
        notes.append("Last lines of data/books/books.log:\n" + LOG.read_text(encoding="utf-8", errors="replace")[-3000:])
    print("PROBLEMS:\n" + ("\n".join(f"- {item}" for item in problems) or "- none"))
    print("NOTES:\n" + "\n".join(f"- {item}" for item in notes))
    return not problems


def main():
    """Open Maeve Books on its own. Keeps running while the page is open or Maeve is still writing or drawing."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    url = SERVICE.open_window()
    print(f"Maeve Books is open at {url}")
    quiet_since = None
    try:
        while True:
            time.sleep(2)
            open_page = bool(SERVICE_BOOKS.listeners) or (SERVICE.window is not None and SERVICE.window.poll() is None)
            if open_page or SERVICE_BOOKS.status or not SERVICE_BOOKS.jobs.empty():
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since > 20:
                break
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.path.insert(0, str(ROOT))
        sys.exit(0 if check() else 1)
    main()
