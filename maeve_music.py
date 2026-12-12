"""Maeve Music: The user's music library, player and visualizer in its own window.

The library is the music files in the chosen folders (the Windows Music folder by default). Tags and album art
come from the files (mutagen, borrowed read-only from the ai-toolkit venv like Pillow). Playlists, favorites,
themes and play counts live in data/music/library.sqlite3; the music files themselves are never changed.

New albums with a person on the cover get a Maeve version of the cover: the same local reference pipeline as
"Recreate a reference photo" (vision model reads the cover, Krea redraws it with Maeve in the person's place).
Those covers live in data/music/maeve-covers and show in both profiles, in place of the originals.

Get music searches the Internet Archive for free, legal music (Creative Commons, public domain, netlabels and
the Live Music Archive) and downloads albums into Music/Maeve Downloads.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "assets/music"
DATA = ROOT / "data/music"
DATABASE = DATA / "library.sqlite3"
ART = DATA / "art"
COVERS = DATA / "maeve-covers"
COVER_ARCHIVE = DATA / "cover-archive"  # The user's own Maeve album covers, used first when an album matches
BROWSER_PROFILE = ROOT / "runtime/music-browser"
MUSIC = Path.home() / "Music"
DOWNLOADS = MUSIC / "Maeve Downloads"
IMPORTS = MUSIC / "Maeve Imports"
AUDIO = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4", ".aac": "audio/aac",
         ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav", ".webm": "audio/webm"}
IMAGES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
COVER_NAMES = ("cover", "folder", "front", "album", "albumart", "albumartsmall")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WATCH_SECONDS = 300
_MUTAGEN = str(ROOT / "ai-toolkit/.venv/Lib/site-packages")
USER_AGENT = "MaeveMusic/1.0 (personal music player)"
ARCHIVE_FILTER = ("mediatype:audio AND (collection:etree OR collection:netlabels OR licenseurl:*creativecommons* "
                  "OR licenseurl:*publicdomain*) AND NOT collection:georgeblood")


def _mutagen():
    if _MUTAGEN not in sys.path:
        sys.path.append(_MUTAGEN)
    import mutagen

    return mutagen


# ----- the library database -----

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, mtime REAL, size INTEGER, title TEXT, artist TEXT,
    album TEXT, album_artist TEXT, genre TEXT, year TEXT, track INTEGER, disc INTEGER, duration REAL,
    album_id INTEGER, added REAL, plays INTEGER DEFAULT 0, last_played REAL);
CREATE TABLE IF NOT EXISTS albums (
    id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, title TEXT, artist TEXT, year TEXT, genre TEXT, folder TEXT,
    art TEXT, maeve_cover TEXT, cover_state TEXT DEFAULT '', cover_note TEXT DEFAULT '', added REAL);
CREATE TABLE IF NOT EXISTS themes (album_id INTEGER, theme TEXT, PRIMARY KEY (album_id, theme));
CREATE TABLE IF NOT EXISTS playlists (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, created REAL);
CREATE TABLE IF NOT EXISTS playlist_tracks (playlist_id INTEGER, track_id INTEGER, position REAL);
CREATE TABLE IF NOT EXISTS favorites (kind TEXT, ref TEXT, added REAL, PRIMARY KEY (kind, ref));
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT);
"""
DEFAULTS = {"folders": [str(MUSIC)], "view": "visualizer", "visual": "aura", "covers": "auto", "volume": 0.8,
            "show_maeve_covers": True, "cover_method": "redraw", "cover_style": "", "cover_lettering": "maeve", "spin_cover": True, "cover_review": True,
            "lyrics_online": True, "lyrics_shown": True}


def connect():
    DATA.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE, timeout=20, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    if "pending_cover" not in {row[1] for row in db.execute("PRAGMA table_info(albums)")}:
        with db:  # a cover Maeve made that waits for the user's OK
            db.execute("ALTER TABLE albums ADD COLUMN pending_cover TEXT")
    return db


def setting(db, name):
    row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return json.loads(row["value"]) if row else DEFAULTS.get(name)


def set_setting(db, name, value):
    with db:
        db.execute("INSERT OR REPLACE INTO settings (name, value) VALUES (?, ?)", (name, json.dumps(value)))


def settings(db):
    return {name: setting(db, name) for name in DEFAULTS}


# ----- scanning -----

def _first(tags, *names):
    for name in names:
        value = tags.get(name) if tags else None
        if isinstance(value, list):
            value = value[0] if value else None
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _number(value):
    match = re.match(r"\s*(\d+)", str(value or ""))
    return int(match[1]) if match else None


def read_tags(path):
    """Title, artist, album and so on from the file's tags, falling back to Artist/Album/NN Title folders."""
    mutagen = _mutagen()
    info = {"duration": None}
    tags = {}
    try:
        easy = mutagen.File(path, easy=True)
        if easy is not None:
            info["duration"] = round(getattr(easy.info, "length", 0) or 0, 2) or None
            tags = dict(easy.tags or {})
    except Exception:  # noqa: BLE001  (a damaged file still gets a row from its name)
        pass
    stem = re.sub(r"^\s*\d+\s*[-.)_ ]\s*", "", path.stem).strip() or path.stem
    folder = path.parent.name
    parent = path.parent.parent.name if path.parent.parent != path.parent else ""
    return {
        "title": _first(tags, "title") or stem,
        "artist": _first(tags, "artist", "albumartist") or (parent if parent and parent != MUSIC.name else "Unknown artist"),
        "album": _first(tags, "album") or re.sub(r"\s*\(single\)$", "", folder, flags=re.I) or folder,
        "album_artist": _first(tags, "albumartist", "artist") or (parent if parent and parent != MUSIC.name else ""),
        "genre": _first(tags, "genre"),
        "year": (_first(tags, "date", "originaldate", "year") or "")[:4],
        "track": _number(_first(tags, "tracknumber")) or _number(path.stem),
        "disc": _number(_first(tags, "discnumber")),
        "duration": info["duration"],
    }


def embedded_art(path):
    """The first picture inside the file, as (bytes, extension), or None."""
    mutagen = _mutagen()
    try:
        audio = mutagen.File(path)
    except Exception:  # noqa: BLE001
        return None
    if audio is None:
        return None
    pictures = []
    if getattr(audio, "pictures", None):  # FLAC
        pictures = [(picture.data, picture.mime, picture.type) for picture in audio.pictures]
    tags = getattr(audio, "tags", None)
    if tags is not None:
        if hasattr(tags, "getall"):  # ID3
            pictures += [(frame.data, frame.mime, frame.type) for frame in tags.getall("APIC")]
        elif "covr" in tags:  # MP4
            pictures += [(bytes(cover), "image/png" if getattr(cover, "imageformat", 0) == 14 else "image/jpeg", 3)
                         for cover in tags["covr"]]
        elif "metadata_block_picture" in tags:  # Ogg
            import base64
            from mutagen.flac import Picture

            for value in tags["metadata_block_picture"]:
                try:
                    picture = Picture(base64.b64decode(value))
                    pictures.append((picture.data, picture.mime, picture.type))
                except Exception:  # noqa: BLE001
                    pass
    if not pictures:
        return None
    data, mime, _ = sorted(pictures, key=lambda item: item[2] != 3)[0]  # type 3 is the front cover
    return data, ".png" if "png" in str(mime) else ".jpg"


def folder_art(folder):
    images = [path for path in folder.iterdir() if path.suffix.lower() in IMAGES and path.is_file()] if folder.is_dir() else []
    for name in COVER_NAMES:
        for path in images:
            if path.stem.lower() == name:
                return path
    return max(images, key=lambda path: path.stat().st_size, default=None)


def audio_files(folders):
    for folder in folders:
        base = Path(folder)
        if not base.is_dir():
            continue
        for directory, names, files in os.walk(base):
            names[:] = [name for name in names if not name.startswith(".")]
            for name in files:
                if Path(name).suffix.lower() in AUDIO:
                    yield Path(directory) / name


def album_key(info):
    return f"{(info['album_artist'] or info['artist']).casefold()}|{info['album'].casefold()}"


def scan(db=None, report=None):
    """Bring the library up to date with the music folders. Returns the ids of albums that are new."""
    own = db is None
    db = db or connect()
    try:
        folders = setting(db, "folders")
        known = {row["path"]: (row["mtime"], row["size"]) for row in db.execute("SELECT path, mtime, size FROM tracks")}
        seen, new_albums, changed = set(), [], 0
        duplicates, skipped = None, 0
        for path in audio_files(folders):
            key = str(path)
            seen.add(key)
            try:
                stat = path.stat()
            except OSError:
                continue
            if known.get(key) == (stat.st_mtime, stat.st_size):
                continue
            info = read_tags(path)
            if key not in known:  # a new file: is it a song the library already has?
                duplicates = duplicates or Duplicates(db)
                if duplicates.find(info["artist"] or info["album_artist"], info["title"], info["duration"], path):
                    skipped += 1
                    continue
                duplicates.add(info["artist"] or info["album_artist"], info["title"], info["duration"], path,
                               stat.st_size)
            with db:
                row = db.execute("SELECT id FROM albums WHERE key = ?", (album_key(info),)).fetchone()
                if row is None:
                    cursor = db.execute(
                        "INSERT INTO albums (key, title, artist, year, genre, folder, added) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (album_key(info), info["album"], info["album_artist"] or info["artist"], info["year"],
                         info["genre"], str(path.parent), time.time()))
                    album_id = cursor.lastrowid
                    new_albums.append(album_id)
                else:
                    album_id = row["id"]
                db.execute(
                    """INSERT INTO tracks (path, mtime, size, title, artist, album, album_artist, genre, year, track,
                       disc, duration, album_id, added) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, size=excluded.size, title=excluded.title,
                       artist=excluded.artist, album=excluded.album, album_artist=excluded.album_artist,
                       genre=excluded.genre, year=excluded.year, track=excluded.track, disc=excluded.disc,
                       duration=excluded.duration, album_id=excluded.album_id""",
                    (key, stat.st_mtime, stat.st_size, info["title"], info["artist"], info["album"],
                     info["album_artist"], info["genre"], info["year"], info["track"], info["disc"],
                     info["duration"], album_id, time.time()))
            changed += 1
            if report and changed % 50 == 0:
                report(f"Reading your music… {changed} songs")
        gone = [path for path in known if path not in seen]
        merge_strays(db)
        with db:
            db.executemany("DELETE FROM tracks WHERE path = ?", [(path,) for path in gone])
            db.execute("DELETE FROM albums WHERE id NOT IN (SELECT DISTINCT album_id FROM tracks)")
        for album in db.execute("SELECT id, folder FROM albums WHERE art IS NULL OR art = ''").fetchall():
            find_art(db, album["id"])
        if skipped and report:
            report(f"Left out {skipped} song{'s' if skipped != 1 else ''} already in your library.")
        return [album for album in new_albums
                if db.execute("SELECT 1 FROM albums WHERE id = ?", (album,)).fetchone()], changed, len(gone)
    finally:
        if own:
            db.close()


# ----- one copy of each song -----

DUPLICATE_SECONDS = 3  # the same artist and title within this many seconds is the same recording


def song_key(artist, title):
    """Artist and title with the usual differences taken out: case, punctuation, "The", featured artists,
    and remaster or edition notes. Live, acoustic and remix versions keep their note, so they stay apart."""
    title = str(title or "").casefold()
    title = re.sub(r"\s*[(\[][^)\]]*\b(remaster(ed)?|explicit|clean|album version|single version|mono|stereo|"
                   r"bonus track|deluxe)\b[^)\]]*[)\]]", "", title)
    title = re.sub(r"\s*-\s*(\d{4}\s*)?remaster(ed)?(\s*\d{4})?\s*$", "", title)
    title = re.sub(r"\s*[(\[]?\s*\b(feat|ft|featuring)\b\.?\s.*$", "", title)
    artist = str(artist or "").casefold()
    artist = re.split(r"\s*(?:,|&|\band\b|\bx\b|\bfeat\b\.?|\bft\b\.?|\bfeaturing\b)\s*", artist)[0]
    artist = re.sub(r"^the\s+", "", artist)
    clean = lambda text: re.sub(r"[\W_]+", " ", text).strip()  # noqa: E731
    return f"{clean(artist)}|{clean(title)}"


def _same_file(first, second):
    """Byte for byte the same (the size, then the start and end of each file)."""
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as a, second.open("rb") as b:
            if a.read(1 << 18) != b.read(1 << 18):
                return False
            a.seek(-min(1 << 18, first.stat().st_size), 2)
            b.seek(-min(1 << 18, second.stat().st_size), 2)
            return a.read() == b.read()
    except OSError:
        return False


class Duplicates:
    """The songs already in the library, to tell when a new file is one of them."""

    def __init__(self, db):
        self.by_key, self.by_size = {}, {}
        for row in db.execute("SELECT path, artist, album_artist, title, duration, size FROM tracks"):
            self.add(row["artist"] or row["album_artist"], row["title"], row["duration"], Path(row["path"]), row["size"])

    def add(self, artist, title, duration, path, size=None):
        key = song_key(artist, title)
        if key.split("|")[1]:
            self.by_key.setdefault(key, []).append((path, duration))
        if size:
            self.by_size.setdefault(size, []).append(path)

    def find(self, artist, title, duration, path):
        """The library file this one duplicates, or None. A copy that has since been deleted doesn't count."""
        path = Path(path)
        for other, length in self.by_key.get(song_key(artist, title), []):
            if other == path:
                continue
            close = duration and length and abs(float(duration) - float(length)) <= DUPLICATE_SECONDS
            if (close or not (duration and length) and _same_file(path, other)) and other.exists():
                return other
        try:
            size = path.stat().st_size
        except OSError:
            return None
        for other in self.by_size.get(size, []):
            if other != path and _same_file(path, other):
                return other
        return None


STRAY_TITLE = re.compile(r"^.*\s-\s(\d{1,3})\s*[-.]?\s*(.+)$")


def merge_strays(db):
    """A few songs in an album's folder with odd tags join the album most of the folder belongs to."""
    groups = {}
    for row in db.execute("SELECT id, path, album_id, title, track FROM tracks"):
        groups.setdefault(str(Path(row["path"]).parent), []).append(row)
    for rows in groups.values():
        counts = {}
        for row in rows:
            counts[row["album_id"]] = counts.get(row["album_id"], 0) + 1
        if len(counts) < 2:
            continue
        main, count = max(counts.items(), key=lambda pair: pair[1])
        if count / len(rows) < 0.6:
            continue
        album = db.execute("SELECT title, artist FROM albums WHERE id = ?", (main,)).fetchone()
        with db:
            for row in rows:
                if row["album_id"] == main:
                    continue
                title, track = row["title"], row["track"]
                if match := STRAY_TITLE.match(title or ""):
                    track, title = track or int(match[1]), match[2].strip()
                db.execute("UPDATE tracks SET album_id = ?, album = ?, artist = ?, album_artist = ?, title = ?, "
                           "track = ? WHERE id = ?", (main, album["title"], album["artist"], album["artist"], title,
                                                    track, row["id"]))


def find_art(db, album_id):
    album = db.execute("SELECT * FROM albums WHERE id = ?", (album_id,)).fetchone()
    tracks = [Path(row["path"]) for row in db.execute(
        "SELECT path FROM tracks WHERE album_id = ? ORDER BY disc, track", (album_id,))]
    ART.mkdir(parents=True, exist_ok=True)
    for path in tracks[:4]:
        found = embedded_art(path)
        if found:
            target = ART / f"{album_id}{found[1]}"
            target.write_bytes(found[0])
            break
    else:
        source = folder_art(Path(album["folder"])) if album and album["folder"] else None
        if source is None:
            return None
        target = ART / f"{album_id}{source.suffix.lower()}"
        shutil.copyfile(source, target)
    with db:
        db.execute("UPDATE albums SET art = ? WHERE id = ?", (target.name, album_id))
    return target


# ----- views for the page -----

def library(db, private):
    favorites = {(row["kind"], row["ref"]) for row in db.execute("SELECT kind, ref FROM favorites")}
    themes = {}
    for row in db.execute("SELECT album_id, theme FROM themes ORDER BY theme"):
        themes.setdefault(row["album_id"], []).append(row["theme"])
    albums = []
    for row in db.execute("SELECT * FROM albums ORDER BY artist COLLATE NOCASE, year, title COLLATE NOCASE"):
        cover_ok = bool(row["maeve_cover"])  # shown in both profiles
        albums.append({
            "id": row["id"], "title": row["title"], "artist": row["artist"], "year": row["year"], "genre": row["genre"],
            "art": f"/art/{row['art']}" if row["art"] else None,
            "maeve": f"/maeve/{row['id']}/{quote(row['maeve_cover'])}" if cover_ok else None,
            "cover_state": row["cover_state"], "cover_note": row["cover_note"],
            "pending": f"/maeve/{row['id']}/{quote(row['pending_cover'])}" if row["pending_cover"] else None,
            "themes": themes.get(row["id"], []), "favorite": ("album", str(row["id"])) in favorites,
            "added": row["added"], "folder": Path(row["folder"] or "").name})
    tracks = [{
        "id": row["id"], "title": row["title"], "artist": row["artist"], "album": row["album"],
        "album_id": row["album_id"], "genre": row["genre"], "year": row["year"], "track": row["track"],
        "disc": row["disc"], "duration": row["duration"], "plays": row["plays"], "added": row["added"],
        "favorite": ("track", str(row["id"])) in favorites, "type": Path(row["path"]).suffix.lower().lstrip("."),
    } for row in db.execute("SELECT * FROM tracks ORDER BY album_id, disc, track, title COLLATE NOCASE")]
    playlists = []
    for row in db.execute("SELECT * FROM playlists ORDER BY name COLLATE NOCASE"):
        ids = [item["track_id"] for item in db.execute(
            "SELECT track_id FROM playlist_tracks WHERE playlist_id = ? ORDER BY position", (row["id"],))]
        playlists.append({"id": row["id"], "name": row["name"], "tracks": ids})
    artists = sorted({favorite[1] for favorite in favorites if favorite[0] == "artist"})
    return {"albums": albums, "tracks": tracks, "playlists": playlists, "favorite_artists": artists,
            "settings": settings(db), "private": private}


def search(db, query, limit=25):
    words = [word for word in re.split(r"\W+", query.casefold()) if word]
    rows = db.execute("""SELECT t.*, (SELECT group_concat(theme, ' ') FROM themes WHERE album_id = t.album_id) AS themes
                         FROM tracks t""").fetchall()
    scored = []
    for row in rows:
        text = " ".join(str(row[name] or "") for name in ("title", "artist", "album", "album_artist", "genre", "themes"))
        text = text.casefold()
        if words and all(word in text for word in words):
            score = sum(3 if word in str(row["title"]).casefold() else 1 for word in words) + (row["plays"] or 0) / 100
            scored.append((score, row))
    return [row for _, row in sorted(scored, key=lambda pair: -pair[0])[:limit]]


# ----- Maeve album covers -----

AGE_CHECK = ("Look at every person in this album cover. Could any of them be under 18 (a baby, child or teenager), "
             "or is any age unclear? Answer in JSON.")
AGE_FORMAT = {"type": "object", "properties": {"people": {"type": "integer", "minimum": 0},
                                               "anyone_possibly_under_18": {"type": "boolean"}},
              "required": ["people", "anyone_possibly_under_18"]}


HUMAN_CHECK = ("Describe the main subject of this album cover in a few words, then count the human beings on it: "
               "real people or realistic drawings of people. Animals (snakes, cats, birds), statues, masks, "
               "skeletons, toys and objects are not human beings. Answer in JSON.")
HUMAN_FORMAT = {"type": "object", "properties": {"main_subject": {"type": "string"},
                                                "human_beings": {"type": "integer", "minimum": 0}},
                "required": ["main_subject", "human_beings"]}


def human_count(encoded):
    """How many people are on the cover, asked on its own so an animal is never taken for a person."""
    import maeve
    import maeve_config

    with maeve.local_ollama():
        result = maeve.request("/api/chat", {
            "model": maeve.MODEL, "messages": [{"role": "user", "content": HUMAN_CHECK, "images": [encoded]}],
            "format": HUMAN_FORMAT, "stream": False, "think": False,
            "options": {"num_ctx": maeve_config.context_size(), "num_predict": 120, "temperature": 0},
        }, timeout=65)
    return int(json.loads(result["message"]["content"]).get("human_beings") or 0)


def only_adults(encoded):
    """A second, separate look at the cover: covers with anyone who might be a minor are never redrawn."""
    import maeve
    import maeve_config

    with maeve.local_ollama():
        result = maeve.request("/api/chat", {
            "model": maeve.MODEL, "messages": [{"role": "user", "content": AGE_CHECK, "images": [encoded]}],
            "format": AGE_FORMAT, "stream": False, "think": False,
            "options": {"num_ctx": maeve_config.context_size(), "num_predict": 80, "temperature": 0},
        }, timeout=65)
    answer = json.loads(result["message"]["content"])
    return answer.get("anyone_possibly_under_18") is False

def _key(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def archive_keys(stem):
    """Names an archive cover answers to: 'Maeve - Dangerous Woman - Pose Revision' -> dangerouswoman, ..."""
    name = re.sub(r"^\s*maeve\s*[-–]\s*", "", stem, flags=re.I).strip()
    variants = {name, re.split(r"\s+[-–]\s+", name)[0], re.sub(r"\s*[(\[].*?[)\]]", "", name),
                re.sub(r"\s+inspired$", "", name, flags=re.I)}
    return {_key(variant) for variant in variants if _key(variant)}


def album_keys(title, artist=""):
    words = re.findall(r"[a-z0-9]+", str(title or "").casefold())
    keys = {_key(title), _key(re.sub(r"\s*[(\[].*?[)\]]", "", str(title or "")))}
    if len(words) >= 4:
        keys.add("".join(word[0] for word in words))  # NIRATIAS-style initials
    return {key for key in keys if key}


def archive_covers():
    if not COVER_ARCHIVE.is_dir():
        return []
    return sorted((path for path in COVER_ARCHIVE.iterdir() if path.suffix.lower() in IMAGES and path.is_file()),
                  key=lambda path: path.name.casefold())


def archive_match(title, artist=""):
    wanted = album_keys(title, artist)
    for path in archive_covers():
        if archive_keys(path.stem) & wanted:
            return path
    return None


def import_cover_archive(folder):
    """Copy covers from a folder into the archive (the originals stay where they are). Returns how many are new."""
    COVER_ARCHIVE.mkdir(parents=True, exist_ok=True)
    added = 0
    for path in sorted(Path(folder).iterdir()):
        if path.suffix.lower() not in IMAGES or not path.is_file():
            continue
        target = COVER_ARCHIVE / safe_name(path.name, path.name)
        if target.exists() and target.stat().st_size == path.stat().st_size:
            continue
        shutil.copy2(path, target)
        added += 1
    return added


def apply_archive(db):
    """Albums whose name matches an archive cover use it as their Maeve cover. Returns how many changed."""
    changed = 0
    for album in db.execute("SELECT id, title, artist, maeve_cover, cover_state FROM albums").fetchall():
        if album["cover_state"] == "off":
            continue
        match = archive_match(album["title"], album["artist"])
        if match is None:
            continue
        name = f"archive-{match.name}"
        if album["maeve_cover"] == name and (COVERS / str(album["id"]) / name).is_file():
            continue
        folder = COVERS / str(album["id"])
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(match, folder / name)
        with db:
            db.execute("UPDATE albums SET maeve_cover = ?, pending_cover = NULL, cover_state = 'done', cover_note = ? "
                       "WHERE id = ?", (name, "From your cover archive.", album["id"]))
        changed += 1
    return changed


COVER_SIDE = 1216  # covers are redrawn and saved at this size (longest side)
COVER_DENOISE = 0.75  # how freely the cover is redrawn (Recreate with Maeve's 0.75; 1.0 ignores its colours)
COVER_DEPTH = 0.9  # how tightly the depth map holds the layout and pose (Recreate's 0.9; 1.0 copies it exactly)
LETTER_CONTRAST = 80  # how far a pixel's colour must be from its box's background to count as lettering


def person_mask(size, boxes):
    """Where the redraw is used: the people, grown a little, fading out over a wide soft edge."""
    from PIL import Image, ImageDraw, ImageFilter

    width, height = size
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    for x1, y1, x2, y2 in boxes:
        pad_x, pad_y = (x2 - x1) * 0.12 + 10, (y2 - y1) * 0.12 + 10
        draw.rectangle((x1 - pad_x, y1 - pad_y, x2 + pad_x, y2 + pad_y), fill=255)
    return mask.filter(ImageFilter.GaussianBlur(max(8, min(width, height) * 0.045)))


def lettering_mask(image, boxes):
    """The letters themselves (not their whole boxes): pixels that stand out from each box's background."""
    import cv2
    import numpy
    from PIL import Image, ImageFilter

    if not boxes:
        return None
    pixels = numpy.asarray(image.convert("RGB"), dtype=numpy.int16)
    mask = numpy.zeros(pixels.shape[:2], numpy.uint8)
    for x1, y1, x2, y2 in boxes:
        left, top = max(0, int(x1) - 4), max(0, int(y1) - 4)
        right, bottom = min(image.width, int(x2) + 4), min(image.height, int(y2) + 4)
        region = pixels[top:bottom, left:right]
        if region.size == 0:
            continue
        # Each pixel against the local background around it (a wide median), so thin strokes stand out
        # even where the lettering sits across several colours.
        size = max(9, min(151, int((bottom - top) * 0.9))) | 1
        background = cv2.medianBlur(numpy.ascontiguousarray(region.astype(numpy.uint8)), size).astype(numpy.int16)
        letters = numpy.abs(region - background).sum(axis=2) > LETTER_CONTRAST
        if letters.mean() > 0.6:  # mostly "letters" means the box is a picture, not lettering
            continue
        mask[top:bottom, left:right] = numpy.maximum(mask[top:bottom, left:right], letters * 255)
    found = Image.fromarray(mask)
    return found.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.2)) if found.getbbox() else None


def without_lettering(image, letters):
    """The cover with its lettering painted out (OpenCV's Telea fill from the surroundings), so the redraw and
    its depth map never see the title or logo and Krea doesn't paint its own copy of them."""
    import cv2
    import numpy
    from PIL import Image, ImageFilter

    if letters is None:
        return image
    hole = numpy.asarray(letters.filter(ImageFilter.MaxFilter(7))) > 24
    pixels = cv2.cvtColor(numpy.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    filled = cv2.inpaint(pixels, hole.astype("uint8") * 255, max(3, min(image.size) // 150), cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(filled, cv2.COLOR_BGR2RGB))


# Words that make Krea paint lettering when they are in a prompt, even as "no text".
TEXT_WORDS = re.compile(r"\b(text|texts|lettering|letters?|typography|typeface|fonts?|logos?|titles?|captions?|"
                        r"writing|written|inscriptions?|words?|graffiti|parental advisory|band name|album name)\b",
                        re.I)


def without_text_words(text):
    """A prompt part with every phrase about text, logos or titles taken out (quoted words too)."""
    text = re.sub(r"[\"“”][^\"“”]{1,80}[\"“”]", "", text)
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if not TEXT_WORDS.search(sentence):
            kept.append(sentence)
            continue
        # Keep the parts of the sentence that aren't about text ("photo of a man, with hand-drawn text").
        parts = [part.strip(" .") for part in re.split(r",\s*|;\s*|\s+with\s+|\s+featuring\s+", sentence)
                 if part.strip(" .") and not TEXT_WORDS.search(part)]
        if parts:
            kept.append(", ".join(parts) + ("." if sentence.rstrip().endswith(".") else ""))
    return " ".join(" ".join(kept).split()).strip()


def box_mask(size, boxes, grow=0):
    """A hard mask of the boxes (each grown by grow pixels)."""
    from PIL import Image, ImageDraw

    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    for x1, y1, x2, y2 in boxes:
        draw.rectangle((x1 - grow, y1 - grow, x2 + grow, y2 + grow), fill=255)
    return mask


def title_area(size, lettering, people):
    """Where the original cover comes back whole: each lettering box (a little bigger, soft edge), except where it
    lies over a person. There only the letters themselves go back (lettering_mask), so Maeve isn't cut off, and
    nothing Krea drew around the title survives next to it."""
    from PIL import ImageChops, ImageFilter

    # A box over a third of the cover is the vision model boxing the picture, not a title.
    lettering = [box for box in lettering or () if (box[2] - box[0]) * (box[3] - box[1]) < size[0] * size[1] / 3]
    if not lettering:
        return None
    grow = max(6, min(size) // 100)
    area = box_mask(size, lettering, grow)
    area = ImageChops.subtract(area, box_mask(size, people))
    return area.filter(ImageFilter.GaussianBlur(grow / 2)) if area.getbbox() else None


GENDER_WORDS = {"man": "woman", "men": "women", "male": "female", "boy": "woman", "boys": "women", "guy": "woman",
                "guys": "women", "gentleman": "woman", "he": "she", "him": "her", "his": "her", "himself": "herself",
                "bearded": "", "shirtless": ""}


def as_woman(text):
    """The cover's look with the person as a woman ("photograph of a man" -> "photograph of a woman"), so the look
    never tells Krea to draw Maeve as a man."""
    def swap(match):
        word = GENDER_WORDS[match[0].lower()]
        return word.capitalize() if word and match[0][0].isupper() else word
    text = re.sub(r"\b(" + "|".join(GENDER_WORDS) + r")\b", swap, text, flags=re.I)
    return " ".join(text.split())


def mask_share(mask, box):
    """How much of a box lies inside a (soft) mask, 0 to 1."""
    from PIL import ImageStat

    x1, y1, x2, y2 = (max(0, int(value)) for value in box)
    x2, y2 = min(mask.width, x2), min(mask.height, y2)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    return ImageStat.Stat(mask.crop((x1, y1, x2, y2))).mean[0] / 255


COVER_TRIES = 2  # at most this many drawings per cover: a second only when her face is hidden in the first
COVER_METHODS = ("redraw", "edit")  # Settings "cover_method": redraw (depth-held img2img) or edit (Krea2 Edit add-on)
COVER_EDIT_MAEVE = 0.8  # Maeve's identity LoRA under the Identity Edit LoRA (the edit already carries her portrait)
COVER_EDIT_GROUNDING = 1024  # Krea2Edit grounding resolution: higher keeps the likeness, lower follows the prompt
COVER_REFERENCE = ROOT / "assets/music/maeve-cover-reference.png"  # Maeve's approved portrait, for edit covers


def _check_covers(maeve, edits, pictures, people_area, known=()):
    """For each picture: lettering Krea made up where Maeve was drawn (boxes), and whether her face can be seen.
    All pictures are checked in one go, so the vision model loads once. known: the cover's own lettering boxes,
    which an edit keeps, so lettering found there isn't made up."""
    title = box_mask(people_area.size, known, max(6, min(people_area.size) // 100)) if known else None
    results = []
    with maeve.local_ollama():
        chat = lambda payload: maeve.request("/api/chat", payload, timeout=300)  # noqa: E731
        for picture in pictures:
            # Dec 10: no more lettering hunt here. On the test covers it only ever flagged a crown or skulls as
            # "made-up lettering" and spent ~35 s painting them out; the prompt never asks for text anyway.
            found = []
            # Dec 10: asked the other way round. "Are both eyes, nose and mouth clearly visible?" failed a fine
            # face tilted back in a scream (Countdown to Extinction) twice, so each cover was drawn twice.
            hidden = edits._ask(chat, maeve.MODEL, picture, (
                "Is the woman's face hidden: covered by her hair, a hand, a crown or an object, or cut off by the "
                "edge of the picture? A face tilted back, turned a little or with closed eyes is not hidden. Answer "
                "only yes or no."), tokens=5)
            # The whole cover is her drawing now, so lettering anywhere but the cover's own title is made up.
            invented = [box for box in found if title is None or mask_share(title, box) < 0.5]
            results.append((invented, not hidden.strip().lower().startswith("yes")))
    return results


def clear_scratch(folder):
    """Scratch folders a stopped redraw left behind (copies of the cover and its depth map, never art)."""
    for scratch in list(folder.glob(".edit-*")) + list(folder.glob(".depth-*")):
        if scratch.is_dir():
            shutil.rmtree(scratch, ignore_errors=True)


def _comfy_pictures(folder, inputs, check, nodes, workflows):
    """Run several workflows in ONE picture-engine session (it starts and loads Krea once), returning the pictures.
    workflows: callables (server, label) -> path of the saved picture."""
    import maeve
    from PIL import Image
    from tools import krea2_benchmark as krea

    maeve.release_ollama_gpu()
    pictures = []
    with krea.local_comfy(folder, input_directory=inputs, log_name="comfyui-cover.log", custom_nodes=nodes,
                          check_cancelled=check) as (server, _, _):
        for index, run in enumerate(workflows):
            check()
            path = run(server, f"cover-{index + 1}")
            with Image.open(path) as image:
                pictures.append(image.convert("RGB"))
            path.unlink()  # a step on the way: the finished cover is saved separately
    return pictures


def _redraw_versions(prompt, clean, depth, size, folder, check, count, adapters=()):
    """The whole cover redrawn from itself (lettering painted out), the depth map holding layout and pose."""
    import maeve
    from PIL import Image
    from tempfile import TemporaryDirectory
    from tools import krea2_benchmark as krea

    with TemporaryDirectory(prefix=".edit-", dir=folder) as scratch:
        inputs = Path(scratch)
        clean.resize(size, Image.Resampling.LANCZOS).save(inputs / "source.png")
        options = {"source_image": "source.png", "denoise": COVER_DENOISE}
        if depth is not None:
            depth.resize(size, Image.Resampling.LANCZOS).save(inputs / "depth.png")
            options.update(depth_image="depth.png", depth_strength=COVER_DEPTH)

        def run(server, label):
            made = krea.render(server, folder, secrets.randbits(32), prompt, maeve.IMAGE_ADAPTER, label=label,
                               strength=1.0, size=size, check_cancelled=check, extra_adapters=tuple(adapters),
                               **options)
            return folder / made["image"]

        nodes = (krea.DEPTH_NODES,) if depth is not None else ()
        return _comfy_pictures(folder, inputs, check, nodes, [run] * count)


def _edit_versions(prompt, work, size, folder, check, count):
    """The Krea2 Edit add-on with the Identity Edit LoRA: the cover is the scene, Maeve's portrait the person, and
    she is put in the cover person's place while the rest of the cover stays as it is."""
    import maeve
    import maeve_picture_studio as studio
    from PIL import Image, ImageOps
    from tempfile import TemporaryDirectory

    settings = {"edit_strength": 1.0, "ref_boost": 1.0, "grounding": COVER_EDIT_GROUNDING, "negative": "",
                "steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"}
    adapters = ((maeve.IMAGE_ADAPTER, COVER_EDIT_MAEVE),)
    with TemporaryDirectory(prefix=".edit-", dir=folder) as scratch:
        inputs = Path(scratch)
        work.resize(size, Image.Resampling.LANCZOS).save(inputs / "scene.png")
        with Image.open(COVER_REFERENCE) as portrait:
            ImageOps.exif_transpose(portrait).convert("RGB").save(inputs / "person.png")

        def run(server, label):
            workflow = studio.edit_graph(secrets.randbits(32), prompt, size, kind="identity", settings=settings,
                                         adapters=adapters, scene=True)
            return studio._run_workflow(server, folder, workflow, label, check)

        return _comfy_pictures(folder, inputs, check, (studio.EDIT_NODES,), [run] * count)


def _fix_lettering(prompt, drawn, spots, size, folder, check, adapters=()):
    """Lettering Krea still made up over Maeve, painted over just there from what's around it."""
    import maeve
    import maeve_edits as edits
    from PIL import Image
    from tempfile import TemporaryDirectory
    from tools import krea2_benchmark as krea

    with TemporaryDirectory(prefix=".edit-", dir=folder) as scratch:
        inputs = Path(scratch)
        edits.prefill(drawn, spots).resize(size, Image.Resampling.LANCZOS).save(inputs / "source.png")
        spots.resize(size, Image.Resampling.LANCZOS).convert("RGB").save(inputs / "mask.png")

        def run(server, label):
            made = krea.render(server, folder, secrets.randbits(32), prompt, maeve.IMAGE_ADAPTER, label=label,
                               strength=1.0, size=size, check_cancelled=check, source_image="source.png",
                               extra_adapters=tuple(adapters),
                               mask_image="mask.png", denoise=0.85)
            return folder / made["image"]

        fixed = _comfy_pictures(folder, inputs, check, (), [run])[0]
    return Image.composite(fixed.resize(drawn.size, Image.Resampling.LANCZOS), drawn, spots)


def _skip(db, album_id, note):
    with db:
        db.execute("UPDATE albums SET cover_state = 'none', cover_note = ? WHERE id = ?", (note, album_id))


class CoverSkipped(Exception):
    """This cover isn't redrawn (no person, maybe a minor, ...); the message says why."""


COVER_LETTERING = ("original", "maeve")  # the cover's own title put back, or Maeve redraws the title herself
TEXTFUSION = "TextFusionV1.safetensors"  # helps Krea write the title when Maeve redraws it (only used at 1.0)


def cover_styles():
    """The saved styles a cover can be redrawn in (the Pictures tab's LoRA styles), for the album's Redraw menu."""
    import maeve_styles

    return [{"name": style["name"], "lora": bool(style.get("lora") or style.get("preset"))}
            for style in maeve_styles.all_styles() if style.get("name")]


def _real_lettering(lettering, people, size):
    """Lettering boxes that really are lettering: a box over a third of the cover, or one lying mostly on a person
    (a crown, an angel, a figure), is the vision model boxing part of the picture, and is redrawn like the rest."""
    core = box_mask(size, people)
    return [box for box in lettering or ()
            if (box[2] - box[0]) * (box[3] - box[1]) < size[0] * size[1] / 3 and mask_share(core, box) < 0.4]


def _read_lettering(chat, maeve, edits, work):
    text = edits._ask(chat, maeve.MODEL, work, (
        "Write out exactly the words printed on this album cover (band name, album title, any other lettering), "
        "in reading order, separated by ' / '. Answer with the words only, or 'none' if there are none."), tokens=80)
    text = " ".join(text.replace("*", "").replace('"', "").split()).strip(" .")
    return "" if text.lower() in ("", "none", "no text") else text[:160]


def draw_maeve_cover(art, title, folder, *, method="redraw", style=None, lettering="original", status=print,
                     check=lambda: None):
    """Maeve's version of one album cover, as (picture, notes). Raises CoverSkipped when it stays as it is.

    Dec 10 (The user: "just like our recreate with Maeve", "don't keep any of the original picture, just the
    layout"): the whole cover is redrawn the way Recreate with Maeve redraws a reference: a depth map holds the
    layout and pose (Recreate's strength 0.9) and the picture is drawn fresh (Recreate's denoise 0.75), with Maeve
    always in the person's place, as herself, a woman. No pixels of the original picture are kept. lettering
    "original" paints the title out first and puts just its letters back on top at the end; "maeve" lets her
    redraw the title too (TextFusion helps Krea write it). style: a saved style name (maeve_styles), or None for
    the cover's own look. One version is drawn and checked; only when her face is hidden is a second drawn (the
    better one is kept), and made-up lettering is painted out. Dec 10 (The user: "should be fairly fast"): one
    drawing instead of two and no hair touch-up (it never applied on the test covers) bring a cover near Recreate.
    method "edit" (Krea2 Edit add-on) is kept from the Dec 10 comparison, which the user judged worse.
    """
    import maeve
    import maeve_edits as edits
    import maeve_styles
    from maeve_hub_photo_reference import describe_reference, encode_thumbnail, maeve_cast, photo_scene
    from tempfile import TemporaryDirectory

    from PIL import Image, ImageOps

    started, timings = time.perf_counter(), {}

    def lap(name):  # seconds spent on each step, kept in the cover's notes
        timings[name] = round(time.perf_counter() - started - sum(timings.values()), 1)

    method = method if method in COVER_METHODS else "redraw"
    if method == "edit" and not COVER_REFERENCE.is_file():
        method = "redraw"
    lettering_mode = lettering if lettering in COVER_LETTERING else "original"
    saved_style = maeve_styles.load(style) if style else None
    with Image.open(art) as source:
        original = ImageOps.exif_transpose(source).convert("RGB")
    scale = COVER_SIDE / max(original.size)
    work = original.resize((round(original.width * scale), round(original.height * scale)), Image.Resampling.LANCZOS)
    folder.mkdir(parents=True, exist_ok=True)
    clear_scratch(folder)
    with maeve.inference_slot():
        lap("waiting for the GPU")
        status(f"Maeve is looking at the cover of {title}…")
        encoded = encode_thumbnail(work)
        if human_count(encoded) not in (1, 2):
            raise CoverSkipped("Maeve only redraws covers with one or two people clearly on them, so this one "
                               "stays as it is.")
        if not only_adults(encoded):
            raise CoverSkipped("This cover may show someone under 18, so Maeve leaves it as it is.")
        lap("people and age checks")
        guidance = describe_reference(encoded)
        lap("describing the cover")
        if guidance is None:
            raise CoverSkipped("Maeve only redraws covers with one or two people clearly on them, so this one "
                               "stays as it is.")
        check()
        with maeve.local_ollama():
            chat = lambda payload: maeve.request("/api/chat", payload, timeout=300)  # noqa: E731
            people = edits.locate(chat, maeve.MODEL, work, "each person, including all of their hair and their "
                                                             "whole visible body")
            # The title's boxes are only needed when the original letters go back on top (Dec 10 speed-up).
            found = edits.locate(chat, maeve.MODEL, work, "each piece of text, band logo, title lettering and "
                                                            "sticker or label (such as Parental Advisory)") \
                if lettering_mode == "original" else []
            # The look and the words on the cover in one question (two used to cost a second vision call).
            answer = edits._ask(chat, maeve.MODEL, work, (
                "Answer in exactly two lines.\nLOOK: in under 15 words, this album cover's visual medium and look "
                "(for example 'moody black and white studio photograph' or 'painted dark fantasy illustration'), "
                "describing only the picture, not any text, title or logo.\nWORDS: exactly the words printed on the "
                "cover (band name, album title, other lettering) in reading order separated by ' / ', or 'none'."),
                tokens=120)
            medium = words = ""
            for line in answer.splitlines():
                key, _, value = line.partition(":")
                if key.strip(" *").upper() == "LOOK":
                    medium = value
                elif key.strip(" *").upper() == "WORDS":
                    words = " ".join(value.replace("*", "").replace('"', "").split()).strip(" .")
            if not medium and answer and ":" not in answer:
                medium = answer
            words = "" if lettering_mode != "maeve" or words.lower() in ("", "none", "no text") else words[:160]
        lap("finding people, title and look")
        if not people:
            raise CoverSkipped("Maeve couldn't find the person on this cover, so it stays as it is.")
        check()
        status(f"Maeve is redrawing the cover of {title} with her in it…")
        size = edits._work_size(work.width, work.height, COVER_SIDE)
        lettering = _real_lettering(found, people, work.size)
        letters = lettering_mask(work, lettering)
        clean = without_lettering(work, letters)
        people_area = person_mask(work.size, people)
        # Maeve always takes the person's place as herself, a woman, even when the cover shows a man: without a
        # direction the reference pipeline would only cast her over a woman and draw the man as he is.
        direction = "" if maeve_cast(guidance, "")[0] is not None else "Maeve on the left"
        scene = without_text_words(photo_scene(guidance, direction)[0])
        visual = _jaeger_brand.look()
        look = without_text_words(" ".join(medium.replace("*", "").split()).strip(" .\"'")).strip(" .,") \
            or "photorealistic photograph"
        look = maeve.style_look(saved_style) if saved_style else as_woman(look)
        adapters = list(maeve.style_adapters(saved_style))
        frame = clean
        if lettering_mode == "maeve":
            frame = work  # the title stays in what she redraws from, so it lands in the same place
            if words:
                scene += f" The cover's lettering reads: {words}, in the same place and lettering style."
            if (krea_loras() / TEXTFUSION).is_file() and TEXTFUSION not in [name for name, _ in adapters]:
                adapters.append((TEXTFUSION, 1.0))
        prompt = f"{_jaeger_brand.trigger()}, {look}. Scene: {scene} Maeve's appearance: {visual}"
        edit_prompt = ""
        if method == "edit":
            edit_prompt = (
                f"{_jaeger_brand.trigger()}, Put the woman from the second picture in place of the main person in the first picture: "
                "the same spot, size, pose, framing and expression, wearing what that person wears there. She keeps "
                "her own face and hair. Keep everything else in the first picture "
                f"exactly as it is, with its {look} look, colours, light and grain.")
            versions = _edit_versions(edit_prompt, work, size, folder, check, COVER_TRIES)
        else:
            depth = None
            if edits.depth_available():
                with TemporaryDirectory(prefix=".depth-", dir=folder) as scratch:
                    depth = edits.depth_map(frame, scratch)
            lap("depth map")
            versions = _redraw_versions(prompt, frame, depth, size, folder, check, 1, adapters)
        lap("drawing")
        versions = [drawn.resize(work.size, Image.Resampling.LANCZOS) for drawn in versions]
        status(f"Maeve is checking her cover of {title}…")
        checks = _check_covers(maeve, edits, versions, people_area, lettering)
        lap("checking")
        if not checks[0][1] and method == "redraw" and COVER_TRIES > 1:
            # Her face is hidden: one more drawing (only then, so a good first drawing costs one Krea pass).
            check()
            status(f"Maeve is redrawing the cover of {title} again (her face was hidden)…")
            extra = _redraw_versions(prompt, frame, depth, size, folder, check, 1, adapters)[0]
            versions.append(extra.resize(work.size, Image.Resampling.LANCZOS))
            checks += _check_covers(maeve, edits, versions[-1:], people_area, lettering)
            lap("second drawing and check")
        # Her face showing matters most; made-up lettering can still be painted out.
        ranked = sorted(range(len(versions)), key=lambda index: (not checks[index][1], bool(checks[index][0]),
                                                                 index))
        drawn, (invented, face_ok) = versions[ranked[0]], checks[ranked[0]]
        if invented:
            check()
            status(f"Maeve is painting out lettering she added to {title}…")
            drawn = _fix_lettering(prompt, drawn, edits.mask_for(work.size, invented, grow=0.1), size, folder, check,
                                   adapters)
            lap("painting out lettering")
    # Everything is her drawing; only the title's own letters go back on top when they're kept, and never over
    # where the person was (Countdown to Extinction: the man's head inside the logo's box came back on her face).
    result = drawn
    if lettering_mode == "original" and letters is not None:
        from PIL import ImageChops

        keep = ImageChops.subtract(letters, box_mask(work.size, people, max(4, min(work.size) // 150)))
        if keep.getbbox():
            result = Image.composite(work, result, keep)
    touched = False  # Recreate's hair touch-up: never needed on 6 test covers (Dec 10), so covers skip it
    notes = {"people": people, "lettering": lettering, "lettering_mode": lettering_mode, "style": style or "",
             "medium": look, "method": method, "prompt": edit_prompt or prompt, "versions": len(versions),
             "picked": ranked[0] + 1, "face_visible": face_ok, "timings": timings, "painted_out": invented, "touched_up": touched}
    return result, notes


def krea_loras():
    from tools import krea2_benchmark as krea

    return krea.PORTABLE / "ComfyUI/models/loras"


def _tracked_cover(function):
    """The tray icon shows which album cover Maeve is redrawing."""
    import functools

    @functools.wraps(function)
    def tracked(art, title, *args, **kwargs):
        import maeve
        import maeve_activity

        background = getattr(maeve._SLOT_THREAD, "background", False)
        with maeve_activity.doing("cover", f"Redrawing the {title} album cover", where="music",
                                  background=background):
            return function(art, title, *args, **kwargs)
    return tracked


draw_maeve_cover = _tracked_cover(draw_maeve_cover)


COVER_REQUESTS = {}  # album id -> {"style", "lettering"} picked in the album's Redraw menu, for its next drawing


def make_maeve_cover(db, album_id, *, status=print, cancelled=lambda: False):
    """Draw Maeve's version of an album's cover (draw_maeve_cover) and file it for review or straight in.
    A Redraw picked on the album (COVER_REQUESTS) sets the style and lettering; otherwise Settings do."""
    from datetime import datetime

    album = db.execute("SELECT * FROM albums WHERE id = ?", (album_id,)).fetchone()
    if album is None or not album["art"]:
        return None
    with db:
        db.execute("UPDATE albums SET cover_state = 'making', cover_note = '' WHERE id = ?", (album_id,))

    def check():
        if cancelled():
            raise RuntimeError("Stopped.")

    folder = COVERS / str(album_id)
    try:
        wanted = COVER_REQUESTS.get(album_id) or {}
        result, notes = draw_maeve_cover(ART / album["art"], album["title"], folder,
                                         method=setting(db, "cover_method"), status=status, check=check,
                                         style=wanted.get("style", setting(db, "cover_style")) or None,
                                         lettering=wanted.get("lettering", setting(db, "cover_lettering")))
        COVER_REQUESTS.pop(album_id, None)
    except CoverSkipped as skipped:
        COVER_REQUESTS.pop(album_id, None)
        _skip(db, album_id, str(skipped))
        return None
    name = f"{datetime.now():%Y%m%d-%H%M%S}-maeve.png"
    result.save(folder / name)
    (folder / f"{name[:-4]}.json").write_text(json.dumps({
        "album": album["title"], "artist": album["artist"], **notes}, indent=1), encoding="utf-8")
    with db:
        if setting(db, "cover_review"):  # it waits for the user's OK; the cover shown so far stays
            db.execute("UPDATE albums SET pending_cover = ?, cover_state = 'review', cover_note = '' WHERE id = ?",
                       (name, album_id))
        else:
            db.execute("UPDATE albums SET maeve_cover = ?, pending_cover = NULL, cover_state = 'done', "
                       "cover_note = '' WHERE id = ?", (name, album_id))
    return folder / name


# ----- free music from the Internet Archive -----

def _get_json(url, timeout=20):
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def archive_search(query, rows=30):
    params = {"q": f"({query}) AND {ARCHIVE_FILTER}", "fl[]": ["identifier", "title", "creator", "year", "licenseurl",
                                                                 "collection", "downloads"],
              "rows": rows, "output": "json", "sort[]": "downloads desc"}
    data = _get_json("https://archive.org/advancedsearch.php?" + urlencode(params, doseq=True))
    results = []
    for doc in data.get("response", {}).get("docs", []):
        creator = doc.get("creator")
        collection = doc.get("collection") or []
        collection = collection if isinstance(collection, list) else [collection]
        license_url = doc.get("licenseurl") or ""
        results.append({
            "id": doc["identifier"], "title": doc.get("title") or doc["identifier"],
            "artist": ", ".join(creator) if isinstance(creator, list) else creator or "Unknown artist",
            "year": str(doc.get("year") or ""), "downloads": doc.get("downloads") or 0,
            "license": ("Live Music Archive (trade-friendly)" if "etree" in collection else
                        "Public domain" if "publicdomain" in license_url else
                        "Creative Commons" if "creativecommons" in license_url else "Netlabel release"),
            "license_url": license_url,
            "art": f"https://archive.org/services/img/{quote(doc['identifier'])}"})
    return results


def archive_files(identifier):
    data = _get_json(f"https://archive.org/metadata/{quote(identifier)}")
    files = data.get("files", [])
    for wanted in ("VBR MP3", "MP3", "Ogg Vorbis", "Flac", "24bit Flac"):
        picked = [item for item in files if item.get("format") == wanted]
        if picked:
            break
    else:
        picked = [item for item in files if Path(item.get("name", "")).suffix.lower() in AUDIO]
    art = next((item for item in files if item.get("format") in ("JPEG", "Item Image", "PNG")
                and item.get("source") == "original"), None)
    meta = data.get("metadata", {})
    picked.sort(key=lambda item: (_number(item.get("track")) or 999, item.get("name", "")))
    return meta, picked, art


def safe_name(text, fallback):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(text or "")).strip(" .")
    return text[:80] or fallback


def archive_download(identifier, *, report=print, cancelled=lambda: False):
    meta, files, art = archive_files(identifier)
    if not files:
        raise RuntimeError("That item has no music files.")
    creator = meta.get("creator")
    artist = safe_name(", ".join(creator) if isinstance(creator, list) else creator, "Unknown artist")
    title = safe_name(meta.get("title"), identifier)
    folder = DOWNLOADS / artist / title
    folder.mkdir(parents=True, exist_ok=True)
    base = f"https://archive.org/download/{quote(identifier)}/"
    for index, item in enumerate(files, 1):
        if cancelled():
            raise RuntimeError("Stopped.")
        name = safe_name(Path(item["name"]).name, f"track {index}{Path(item['name']).suffix}")
        target = folder / name
        if target.exists() and target.stat().st_size == int(item.get("size") or -1):
            continue
        report(f"Downloading {title}: song {index} of {len(files)}")
        partial = target.with_suffix(target.suffix + ".part")
        with urlopen(Request(base + quote(item["name"]), headers={"User-Agent": USER_AGENT}), timeout=60) as response, \
                partial.open("wb") as out:
            shutil.copyfileobj(response, out, 1 << 20)
        partial.replace(target)
    if art:
        with urlopen(Request(base + quote(art["name"]), headers={"User-Agent": USER_AGENT}), timeout=60) as response:
            (folder / f"cover{Path(art['name']).suffix.lower() or '.jpg'}").write_bytes(response.read())
    note = meta.get("licenseurl") or "Internet Archive"
    (folder / "SOURCE.txt").write_text(f"https://archive.org/details/{identifier}\nLicense: {note}\n", encoding="utf-8")
    return folder, len(files)


# ----- dropping a whole album folder -----

INCOMING = DATA / "incoming"  # a dropped folder lands here first, then is sorted into Music\Maeve Imports


def _most(values):
    values = [value for value in values if value]
    return max(set(values), key=values.count) if values else ""


def _clean_title(stem, artist=""):
    title = re.sub(r"^\s*(\d{1,2}[-.])?\d{1,3}\s*[-.)_]*\s*", "", stem)  # "01 - ", "1. ", "2-03 "
    if artist and title.casefold().startswith(artist.casefold() + " - "):
        title = title[len(artist) + 3:]
    title = re.sub(r"[_]+", " ", title)
    return re.sub(r"\s+", " ", title).strip() or stem


def _folder_guess(name):
    """'Artist - Album (2004)' or just 'Album' from a folder name."""
    name = re.sub(r"\s*[\[(](19|20)\d\d[\])]\s*", " ", name).strip()
    name = re.sub(r"[_]+", " ", name)
    if " - " in name:
        artist, album = name.split(" - ", 1)
        return artist.strip(), album.strip()
    return "", name.strip()


def _disc_from(path, root):
    for part in path.relative_to(root).parts[:-1]:
        match = re.match(r"(?:cd|disc|disk)\s*(\d+)", part.strip(), re.I)
        if match:
            return int(match[1])
    return None


def lookup_cover(artist, album):
    """The front cover from MusicBrainz's Cover Art Archive, as bytes, or None."""
    if not album:
        return None
    query = f'releasegroup:"{album}"' + (f' AND artist:"{artist}"' if artist else "")
    for attempt in range(3):  # MusicBrainz asks for one request a second and is sometimes busy
        try:
            data = _get_json("https://musicbrainz.org/ws/2/release-group/?"
                             + urlencode({"query": query, "fmt": "json", "limit": 5}))
            break
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (attempt + 1))
    else:
        return None
    for group in data.get("release-groups", []):
        if int(group.get("score", 0)) < 90 or _key(group.get("title", "")) != _key(album):
            continue  # only the album with exactly this name
        credited = {_key(name) for credit in group.get("artist-credit", []) if isinstance(credit, dict)
                    for name in (credit.get("name", ""), credit.get("artist", {}).get("name", ""))}
        if artist and _key(artist) not in credited:
            continue  # and by this artist
        try:
            request = Request(f"https://coverartarchive.org/release-group/{group['id']}/front-500",
                              headers={"User-Agent": USER_AGENT})
            with urlopen(request, timeout=30) as response:
                return response.read()
        except Exception:  # noqa: BLE001
            continue
    return None


def plain_cover(artist, album, target):
    """A simple cover in Maeve's colours with the album's name, for an album nobody has a picture of."""
    from PIL import Image, ImageDraw, ImageFont

    side = 1000
    image = Image.new("RGB", (side, side))
    draw = ImageDraw.Draw(image)
    for y in range(side):
        t = y / side
        draw.line([(0, y), (side, y)], fill=(int(40 + 120 * t), int(8 + 10 * t), int(46 + 60 * (1 - t))))
    def face(size):
        for name in ("seguisb.ttf", "segoeui.ttf", "arial.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default()
    for text, size, y in ((album, 92, 430), (artist, 48, 560)):
        font = face(size)
        while draw.textlength(text, font=font) > side - 120 and size > 24:
            size -= 4
            font = face(size)
        draw.text((side / 2, y), text, font=font, fill=(255, 214, 244), anchor="mm")
    draw.ellipse((side / 2 - 10, 650, side / 2 + 10, 670), fill=(255, 111, 216))
    image.save(target, quality=92)


def _artist_title(stem):
    """'Artist - Title' in a file name (after any track number), or ('', stem)."""
    rest = re.sub(r"^\s*(\d{1,2}[-.])?\d{1,3}\s*[-.)_]*\s*", "", stem)
    if " - " in rest:
        artist, title = rest.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", rest


def _album_cover(group, staging, everything_one_album, report):
    """A cover for one album: its own picture, the picture inside its songs, MusicBrainz, or a plain one."""
    folder, artist, album, songs = group["folder"], group["artist"], group["album"], group["songs"]
    if any(path.stem.lower() in COVER_NAMES for path in folder.iterdir() if path.suffix.lower() in IMAGES):
        return "kept"
    # A picture counts as this album's own only if it sits with this album's songs and no other album's.
    homes = {song["path"].parent for song in songs}
    pictures = []
    for home in homes:
        if everything_one_album or home != staging and not group["shares"].get(home):
            pictures += [path for path in home.iterdir() if path.is_file() and path.suffix.lower() in IMAGES]
    picked = next((path for name in COVER_NAMES for path in pictures if path.stem.lower() == name), None) \
        or max(pictures, key=lambda path: path.stat().st_size, default=None)
    if picked:
        shutil.copy2(picked, folder / f"cover{picked.suffix.lower()}")
        return "folder"
    for song in songs:
        if art := embedded_art(song["path"]):
            (folder / f"cover{art[1]}").write_bytes(art[0])
            return "songs"
    report(f"Looking up the cover of {album}…")
    if data := lookup_cover(artist if artist != "Unknown artist" else "", album):
        (folder / "cover.jpg").write_bytes(data)
        return "musicbrainz"
    plain_cover(artist, album, folder / "cover.jpg")
    return "plain"


def import_album(staging, folder_name, *, report=print):
    """Sort a dropped folder into Music\\Maeve Imports\\Artist\\Album with tidy names and covers.

    The folder may be one album or a mix of songs by different artists: every song is placed by its own
    tags first (album artist or artist, album, year, track and disc numbers), then by its file name
    ("Artist - Title"), its subfolder, and the dropped folder's name ("Artist - Album (2004)"). Songs are
    copied (the dropped folder itself is never touched), missing tags are filled in on the copies so each
    album stays together, and each album gets a cover. Returns one entry per album.
    """
    mutagen = _mutagen()
    tracks = sorted((path for path in staging.rglob("*") if path.is_file() and path.suffix.lower() in AUDIO),
                    key=lambda path: str(path).casefold())
    if not tracks:
        raise RuntimeError("That folder has no music files.")
    guess_artist, guess_album = _folder_guess(folder_name)
    folder_year = (re.search(r"[\[(]((?:19|20)\d\d)[\])]", folder_name) or [None, ""])[1]
    songs = []
    for index, path in enumerate(tracks, 1):
        try:
            easy = mutagen.File(path, easy=True)
            tags = dict(easy.tags or {}) if easy is not None else {}
        except Exception:  # noqa: BLE001
            easy, tags = None, {}
        name_artist, name_title = _artist_title(path.stem)
        inner = path.parent.relative_to(staging).parts
        subfolder = next((part for part in reversed(inner)
                          if not re.match(r"(?:cd|disc|disk)\s*\d+$", part.strip(), re.I)), "")
        try:
            length = round(getattr(easy.info, "length", 0) or 0, 2) if easy is not None else None
        except Exception:  # noqa: BLE001
            length = None
        songs.append({"path": path, "tags": tags, "order": index, "subfolder": subfolder, "length": length,
                      "tag_artist": _first(tags, "albumartist") or _first(tags, "artist"),
                      "track_artist": _first(tags, "artist"), "name_artist": name_artist,
                      "album_tag": _first(tags, "album"),
                      "title": _first(tags, "title") or _clean_title(name_title),
                      "year": (_first(tags, "date", "originaldate", "year") or "")[:4]
                      or (re.search(r"[\[(]((?:19|20)\d\d)[\])]", subfolder) or [None, ""])[1],
                      "disc": _number(_first(tags, "discnumber")) or _disc_from(path, staging),
                      "track": _number(_first(tags, "tracknumber")) or _number(path.stem)})
    artists = {(song["tag_artist"] or song["name_artist"]).casefold() for song in songs} - {""}
    albums = {song["album_tag"].casefold() for song in songs} - {""}
    # One album when the songs agree (or say nothing); then the folder's name fills any gaps.
    one_album = len(artists) <= 1 and len(albums) <= 1 and len({song["subfolder"] for song in songs}) <= 1
    for song in songs:
        artist = song["tag_artist"] or song["name_artist"] or (guess_artist if one_album else "") or "Unknown artist"
        if song["album_tag"]:
            album = song["album_tag"]
        elif song["subfolder"]:
            sub_artist, sub_album = _folder_guess(song["subfolder"])
            album = sub_album
            if not (song["tag_artist"] or song["name_artist"]) and sub_artist:
                artist = sub_artist
        elif one_album and guess_album:
            album = guess_album
        else:
            album = song["title"]  # a loose song on its own becomes a single, under its artist
            song["single"] = True
            if not _first(song["tags"], "tracknumber"):
                song["track"] = 1  # a number in its file name was its place in the folder, not on an album
        song["artist"], song["album"] = artist, album
    with closing(connect()) as db:
        duplicates = Duplicates(db)
    kept, skipped = [], []
    for song in songs:
        artist = song["track_artist"] or song["artist"]
        same = duplicates.find(artist, song["title"], song["length"], song["path"])
        if same:
            skipped.append({"title": song["title"], "artist": artist, "file": song["path"].name, "same_as": str(same)})
            continue
        duplicates.add(artist, song["title"], song["length"], song["path"], song["path"].stat().st_size)
        kept.append(song)
    songs = kept
    groups = {}
    for song in songs:
        key = (song["artist"].casefold(), song["album"].casefold())
        groups.setdefault(key, {"artist": song["artist"], "album": song["album"], "songs": []})["songs"].append(song)
    homes = {}
    for key, group in groups.items():
        for song in group["songs"]:
            homes.setdefault(song["path"].parent, set()).add(key)
    results = []
    for key, group in sorted(groups.items()):
        artist, album, members = group["artist"], group["album"], group["songs"]
        group["shares"] = {home: len(keys) > 1 for home, keys in homes.items()}
        year = _most([song["year"] for song in members]) or (folder_year if one_album else "")
        if any(song["track"] is None for song in members):
            members.sort(key=lambda song: song["order"])
            for position, song in enumerate(members, 1):
                song["track"] = song["track"] or position
        discs = {song["disc"] for song in members if song["disc"]}
        single = all(song.get("single") for song in members)
        folder = IMPORTS / safe_name(artist, "Unknown artist") / (f"{safe_name(album, 'Single')} (Single)" if single
                                                                   else safe_name(album, "Unknown album"))
        folder.mkdir(parents=True, exist_ok=True)
        group["folder"] = folder
        added = 0
        for song in sorted(members, key=lambda song: (song["disc"] or 1, song["track"])):
            number = f"{song['disc'] or 1}-{song['track']:02d}" if len(discs) > 1 else f"{song['track']:02d}"
            target = folder / f"{number} {safe_name(song['title'], 'Track')}{song['path'].suffix.lower()}"
            report(f"Adding {album}: {target.name}")
            if target.exists() and target.stat().st_size == song["path"].stat().st_size:
                continue
            shutil.copy2(song["path"], target)
            added += 1
            fill = {"title": song["title"], "artist": song["track_artist"] or artist, "album": album,
                    "albumartist": artist, "tracknumber": str(song["track"])}
            if year:
                fill["date"] = year
            if song["disc"] and len(discs) > 1:
                fill["discnumber"] = str(song["disc"])
            fill = {name: value for name, value in fill.items() if not _first(song["tags"], name)}
            if fill:
                try:
                    easy = mutagen.File(target, easy=True)
                    if easy is not None:
                        if easy.tags is None:
                            easy.add_tags()
                        for name, value in fill.items():
                            easy[name] = value
                        easy.save()
                except Exception:  # noqa: BLE001  (an untaggable file still plays and is named well)
                    pass
        cover = _album_cover(group, staging, len(groups) == 1, report)
        results.append({"artist": artist, "album": album, "year": year, "folder": str(folder), "songs": len(members),
                        "added": added, "cover": cover, "single": single})
    total = sum(result["songs"] for result in results)
    return {"albums": results, "songs": total, "skipped": skipped,
            **({key: results[0][key] for key in ("artist", "album", "cover")} if len(results) == 1 else {})}


# ----- lyrics -----

def track_lyrics(db, track_id):
    """Lyrics for one library song: a .lrc next to it, its own tags, then LRCLIB when online (see maeve_lyrics)."""
    import maeve_lyrics

    row = db.execute("SELECT path, title, artist, album, duration FROM tracks WHERE id = ?", (int(track_id),)).fetchone()
    if row is None:
        return maeve_lyrics.empty()

    def online():
        try:
            import maeve_config

            return maeve_config.online()
        except Exception:  # noqa: BLE001
            return True

    try:
        mutagen = _mutagen()
    except Exception:  # noqa: BLE001
        mutagen = None
    return maeve_lyrics.lyrics_for(row["path"], row["artist"] or "", row["title"] or "", row["album"] or "",
                                   row["duration"], mutagen=mutagen, online=online,
                                   use_online=setting(db, "lyrics_online") is not False)


# ----- the window and its server -----

class _Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.listeners = []
        self.server = None
        self.window = None
        self.secret = secrets.token_urlsafe(18)
        self.private = True  # until Maeve says which profile is open
        self.idle = lambda: True  # Maeve's window replaces this so covers wait while she's busy
        self.pending = []  # commands for a page that hasn't connected yet
        self.state = {}
        self.jobs = queue.Queue()
        self.covers = queue.Queue()
        self.status_text = ""
        self.stop_covers = False
        self.started = False

    def start(self):
        with self.lock:
            if self.server is None:
                handler = partial(_Handler, directory=str(PAGE), service=self)
                self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
                self.server.daemon_threads = True
                threading.Thread(target=self.server.serve_forever, daemon=True, name="maeve-music").start()
            if not self.started:
                self.started = True
                threading.Thread(target=self.work, daemon=True, name="maeve-music-jobs").start()
                threading.Thread(target=self.cover_work, daemon=True, name="maeve-music-covers").start()
                threading.Thread(target=self.watch, daemon=True, name="maeve-music-watch").start()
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
            [str(edge), f"--app={url}", "--window-size=1400,900", f"--user-data-dir={BROWSER_PROFILE}",
             "--no-first-run", "--no-default-browser-check", "--disable-sync",
             "--autoplay-policy=no-user-gesture-required"], creationflags=NO_WINDOW)
        return url

    def window_open(self):
        return self.window is not None and self.window.poll() is None

    def close(self):
        if self.window_open():
            self.window.terminate()

    def set_profile(self, profile):
        private = profile != "personal"
        if private != self.private:
            self.private = private
            self.broadcast({"type": "reload"})

    # events to the page
    def listen(self):
        listener = queue.Queue()
        with self.lock:
            self.listeners.append(listener)
            pending, self.pending = self.pending, []
        for message in pending:
            listener.put(message)
        return listener

    def forget(self, listener):
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def broadcast(self, message):
        text = json.dumps(message)
        with self.lock:
            for listener in self.listeners:
                listener.put(text)

    def command(self, message):
        """Send a player command, opening the window first if it's closed."""
        text = json.dumps(message)
        with self.lock:
            live = bool(self.listeners) and self.window_open()
            if live:
                for listener in self.listeners:
                    listener.put(text)
            else:
                self.pending.append(text)
        if not live:
            self.open_window()

    def status(self, text):
        self.status_text = text
        self.broadcast({"type": "status", "text": text})

    # background work
    def work(self):
        while True:
            kind, value = self.jobs.get()
            try:
                if kind == "scan":
                    self.status("Reading your music…")
                    with closing(connect()) as db:
                        new, changed, gone = scan(db, report=self.status)
                        changed += apply_archive(db)
                        auto = setting(db, "covers") == "auto"
                        for album in new:
                            row = db.execute("SELECT art, maeve_cover FROM albums WHERE id = ?", (album,)).fetchone()
                            if row and row["art"] and not row["maeve_cover"] and auto:
                                with db:
                                    db.execute("UPDATE albums SET cover_state = 'queued' WHERE id = ?", (album,))
                                self.covers.put(album)
                    self.status(f"{len(new)} new album{'s' if len(new) != 1 else ''} found." if new else "")
                    if changed or gone:
                        self.broadcast({"type": "reload"})
                elif kind == "download":
                    self.broadcast({"type": "download", "id": value, "state": "working"})
                    folder, count = archive_download(value, report=self.status)
                    self.broadcast({"type": "download", "id": value, "state": "done", "count": count})
                    self.jobs.put(("scan", None))
            except Exception as error:  # noqa: BLE001  (shown in the page)
                if kind == "download":
                    self.broadcast({"type": "download", "id": value, "state": "failed", "error": str(error)[:300]})
                self.status(f"Something went wrong: {str(error)[:200]}")

    def watch(self):
        """Look for new music now and every few minutes after."""
        while True:
            if self.jobs.empty():
                self.jobs.put(("scan", None))
            time.sleep(WATCH_SECONDS)

    def queue_waiting_covers(self):
        with closing(connect()) as db:
            for row in db.execute("SELECT id FROM albums WHERE cover_state IN ('queued', 'making')"):
                self.covers.put(row["id"])

    def cover_work(self):
        import maeve

        self.queue_waiting_covers()
        while True:
            album = self.covers.get()
            # Covers are background work: they wait while Maeve is busy, and until the user's own pictures (chat,
            # Studio, phone, Books, Tales) have left the GPU alone for a couple of minutes.
            while not self.idle() or not maeve.foreground_quiet():
                time.sleep(10)
            gave_way = []

            def cancelled():
                # One of the user's own jobs is waiting for the GPU: stop here, let go, and redo this cover later.
                if maeve.foreground_waiting():
                    gave_way.append(True)
                    return True
                return self.stop_covers

            with closing(connect()) as db:
                # A cover from the user's archive always comes first: look again right before drawing one.
                if apply_archive(db):
                    self.broadcast({"type": "reload"})
                row = db.execute("SELECT cover_state FROM albums WHERE id = ?", (album,)).fetchone()
                if row is None or row["cover_state"] not in ("queued", "making"):
                    continue
                try:
                    with maeve.background_work():
                        make_maeve_cover(db, album, status=self.status, cancelled=cancelled)
                    self.status("")
                except Exception as error:  # noqa: BLE001
                    # Another picture job (Books, Studio) holding Krea, or stepping aside for one, is a wait, not a
                    # failed cover.
                    busy = bool(gave_way) or "already using the GPU" in str(error) \
                        or "Port 8190 is already in use" in str(error)
                    with db:
                        db.execute("UPDATE albums SET cover_state = ?, cover_note = ? WHERE id = ?",
                                   ("queued" if busy else "failed", "" if busy else str(error)[:200], album))
                    if gave_way:
                        self.status("Album covers are paused while Maeve makes your picture.")
                    elif busy:
                        time.sleep(60)
                    if busy:
                        self.covers.put(album)
            self.broadcast({"type": "reload"})


SERVICE = _Service()


# ----- what Maeve's agent calls -----

def _tracks_for(db, query):
    """Tracks for a song, album, artist, playlist, theme or 'favorites', best match first."""
    text = str(query or "").strip()
    folded = text.casefold()
    if folded in ("favorites", "favourites", "my favorites", "liked songs"):
        rows = db.execute("""SELECT t.id FROM tracks t JOIN favorites f ON f.kind = 'track' AND f.ref = CAST(t.id AS TEXT)
                             ORDER BY f.added""").fetchall()
        return [row["id"] for row in rows], "your favorites"
    playlist = db.execute("SELECT * FROM playlists WHERE name = ? COLLATE NOCASE", (text,)).fetchone()
    if playlist:
        rows = db.execute("SELECT track_id FROM playlist_tracks WHERE playlist_id = ? ORDER BY position",
                          (playlist["id"],)).fetchall()
        return [row["track_id"] for row in rows], f"the playlist {playlist['name']}"
    album = db.execute("SELECT * FROM albums WHERE title = ? COLLATE NOCASE", (text,)).fetchone()
    if album:
        rows = db.execute("SELECT id FROM tracks WHERE album_id = ? ORDER BY disc, track", (album["id"],)).fetchall()
        return [row["id"] for row in rows], f"{album['title']} by {album['artist']}"
    artist = db.execute("SELECT DISTINCT artist FROM tracks WHERE artist = ? COLLATE NOCASE OR album_artist = ? "
                        "COLLATE NOCASE", (text, text)).fetchone()
    if artist:
        rows = db.execute("""SELECT id FROM tracks WHERE artist = ? COLLATE NOCASE OR album_artist = ? COLLATE NOCASE
                             ORDER BY year, album, disc, track""", (text, text)).fetchall()
        return [row["id"] for row in rows], f"songs by {artist['artist']}"
    theme = db.execute("SELECT album_id FROM themes WHERE theme = ? COLLATE NOCASE", (folded,)).fetchall()
    genre = db.execute("SELECT id FROM tracks WHERE genre = ? COLLATE NOCASE", (text,)).fetchall()
    if theme or genre:
        ids = [row["id"] for row in genre]
        for row in theme:
            ids += [item["id"] for item in db.execute("SELECT id FROM tracks WHERE album_id = ? ORDER BY disc, track",
                                                      (row["album_id"],))]
        return list(dict.fromkeys(ids)), f"your {text} music"
    found = search(db, text, limit=50)
    if not found:
        return [], ""
    best = found[0]
    return [row["id"] for row in found], f"{best['title']} by {best['artist']}"


def play(query, shuffle=False):
    with closing(connect()) as db:
        ids, label = _tracks_for(db, query)
    if not ids:
        return None
    SERVICE.command({"type": "play", "tracks": ids, "shuffle": bool(shuffle)})
    return label, len(ids)


def control(action, value=None):
    SERVICE.command({"type": "control", "action": action, "value": value})


def describe_library():
    with closing(connect()) as db:
        counts = db.execute("SELECT count(*), count(DISTINCT album_id), count(DISTINCT artist) FROM tracks").fetchone()
        return counts[0], counts[1], counts[2]


# ----- HTTP -----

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
        return secrets.compare_digest(query.get("key", [""])[0] or self.headers.get("X-Music-Key", ""),
                                      self.service.secret)

    def _json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, kind):
        size = path.stat().st_size
        start, end = 0, size - 1
        ranged = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if ranged and (ranged[1] or ranged[2]):
            if ranged[1]:
                start = int(ranged[1])
                end = min(int(ranged[2]), size - 1) if ranged[2] else size - 1
            else:
                start = max(0, size - int(ranged[2]))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with path.open("rb") as file:
                file.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = file.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except OSError:
            pass  # the player moved on

    def do_GET(self):
        route = urlparse(self.path).path
        if route in ("/", "/index.html", "/music.css", "/music.js") or re.fullmatch(r"/icons/icon-\d+\.png", route):
            return super().do_GET()
        if not self._allowed():
            return self.send_error(403)
        if route == "/api/events":
            return self.events()
        parts = [unquote(part) for part in route.split("/")]
        with closing(connect()) as db:
            if route == "/api/library":
                return self._json(library(db, self.service.private) | {"status": self.service.status_text})
            if route == "/api/archive":
                query = parse_qs(urlparse(self.path).query).get("q", [""])[0].strip()
                try:
                    return self._json({"results": archive_search(query) if query else []})
                except OSError as error:
                    return self._json({"error": f"The Internet Archive didn't answer: {error}"}, 502)
            if route == "/api/portrait":
                import maeve_appearance

                profile = "professional" if self.service.private else "personal"
                return self._send_file(maeve_appearance.portrait_for(profile), "image/png")
            if len(parts) == 3 and parts[1] == "track" and parts[2].isdigit():
                row = db.execute("SELECT path FROM tracks WHERE id = ?", (int(parts[2]),)).fetchone()
                path = Path(row["path"]) if row else None
                if path and path.is_file():
                    return self._send_file(path, AUDIO.get(path.suffix.lower(), "application/octet-stream"))
            if len(parts) == 4 and parts[1:3] == ["api", "lyrics"] and parts[3].isdigit():
                return self._json(track_lyrics(db, int(parts[3])))
            if len(parts) == 3 and parts[1] == "art" and re.fullmatch(r"\d+\.\w+", parts[2]):
                path = ART / parts[2]
                if path.is_file():
                    return self._send_file(path, IMAGES.get(path.suffix.lower(), "image/jpeg"))
            if route == "/api/cover-styles":
                return self._json({"styles": cover_styles(), "style": setting(db, "cover_style"),
                                   "lettering": setting(db, "cover_lettering")})
            if route == "/api/cover-archive":
                matched = {}
                for row in db.execute("SELECT id, title, maeve_cover FROM albums WHERE maeve_cover LIKE 'archive-%'"):
                    matched[row["maeve_cover"][len("archive-"):]] = {"id": row["id"], "title": row["title"]}
                return self._json({"covers": [{
                    "name": path.name, "title": re.sub(r"^\s*maeve\s*[-–]\s*", "", path.stem, flags=re.I),
                    "url": f"/archive/{quote(path.name)}", "album": matched.get(path.name)} for path in archive_covers()]})
            if len(parts) == 3 and parts[1] == "archive":
                path = (COVER_ARCHIVE / parts[2]).resolve()
                if path.parent == COVER_ARCHIVE.resolve() and path.is_file() and path.suffix.lower() in IMAGES:
                    return self._send_file(path, IMAGES[path.suffix.lower()])
            if len(parts) >= 4 and parts[1] == "maeve" and parts[2].isdigit():
                folder = (COVERS / parts[2]).resolve()
                path = (folder / "/".join(parts[3:])).resolve()
                if folder in path.parents and path.is_file() and path.suffix.lower() in IMAGES:
                    return self._send_file(path, IMAGES[path.suffix.lower()])
        return self.send_error(404)

    def do_POST(self):
        route = urlparse(self.path).path
        if not self._allowed():
            return self.send_error(403)
        length = int(self.headers.get("Content-Length") or 0)
        if route == "/api/import":
            return self._import(length)
        try:
            body = json.loads(self.rfile.read(min(length, 2_000_000)) or b"{}")
        except ValueError:
            return self._json({"error": "Bad request."}, 400)
        try:
            with closing(connect()) as db:
                return self._json(self._action(db, route, body) or {"ok": True})
        except Exception as error:  # noqa: BLE001  (always answer the page)
            return self._json({"error": str(error)[:300] or type(error).__name__}, 400)

    def _import(self, length):
        name = safe_name(Path(unquote(self.headers.get("X-File-Name", ""))).name, "")
        batch = re.sub(r"[^A-Za-z0-9]", "", self.headers.get("X-Album-Batch", ""))[:32]
        if batch:
            relative = [safe_name(part, "") for part in unquote(self.headers.get("X-Relative-Path", "")).split("/")]
            relative = [part for part in relative if part and part != ".."]
            if not relative or Path(relative[-1]).suffix.lower() not in {*AUDIO, *IMAGES} or length > 400_000_000:
                self.rfile.read(min(length, 400_000_000))
                return self._json({"error": "Only music files and pictures can be added."}, 400)
            target = INCOMING.joinpath(batch, *relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as out:
                left = length
                while left > 0:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    out.write(chunk)
                    left -= len(chunk)
            return self._json({"ok": True})
        if name and Path(name).suffix.lower() in IMAGES and length <= 60_000_000:
            COVER_ARCHIVE.mkdir(parents=True, exist_ok=True)
            (COVER_ARCHIVE / name).write_bytes(self.rfile.read(length))
            with closing(connect()) as db:
                apply_archive(db)
            return self._json({"ok": True, "archive": True})
        if not name or Path(name).suffix.lower() not in AUDIO or length > 400_000_000:
            self.rfile.read(min(length, 400_000_000))
            return self._json({"error": "Only music files can be added."}, 400)
        stage = INCOMING / secrets.token_hex(6)
        stage.mkdir(parents=True, exist_ok=True)
        staged = stage / name
        with staged.open("wb") as out:
            left = length
            while left > 0:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                out.write(chunk)
                left -= len(chunk)
        try:
            result = import_album(stage, "", report=self.service.status)
        finally:
            shutil.rmtree(stage, ignore_errors=True)  # only Maeve's own staging copy
        with closing(connect()) as db:
            folders = setting(db, "folders")
            if not any(Path(folder) in (IMPORTS, *IMPORTS.parents) for folder in folders):
                set_setting(db, "folders", folders + [str(IMPORTS)])
        self.service.jobs.put(("scan", None))
        return self._json({"ok": True, "duplicate": not result["albums"], **result})

    def _action(self, db, route, body):
        service = self.service
        if route == "/api/scan":
            service.jobs.put(("scan", None))
        elif route == "/api/album-import":
            batch = re.sub(r"[^A-Za-z0-9]", "", str(body.get("batch", "")))[:32]
            staging = INCOMING / batch
            if not batch or not staging.is_dir():
                raise RuntimeError("Nothing was received from that folder.")
            try:
                result = import_album(staging, str(body.get("folder", "")), report=service.status)
            finally:
                shutil.rmtree(staging, ignore_errors=True)  # only Maeve's own staging copies
            folders = setting(db, "folders")
            if not any(Path(folder) in (IMPORTS, *IMPORTS.parents) for folder in folders):
                set_setting(db, "folders", folders + [str(IMPORTS)])
            service.jobs.put(("scan", None))
            return result
        elif route == "/api/favorite":
            kind, ref = str(body.get("kind")), str(body.get("ref"))
            if kind not in ("track", "album", "artist"):
                raise ValueError("Unknown favorite.")
            with db:
                if body.get("on"):
                    db.execute("INSERT OR IGNORE INTO favorites (kind, ref, added) VALUES (?, ?, ?)",
                               (kind, ref, time.time()))
                else:
                    db.execute("DELETE FROM favorites WHERE kind = ? AND ref = ?", (kind, ref))
        elif route == "/api/themes":
            themes = sorted({re.sub(r"\s+", " ", str(theme)).strip().lower()[:40]
                             for theme in body.get("themes") or [] if str(theme).strip()})[:20]
            with db:
                db.execute("DELETE FROM themes WHERE album_id = ?", (int(body["album"]),))
                db.executemany("INSERT INTO themes (album_id, theme) VALUES (?, ?)",
                               [(int(body["album"]), theme) for theme in themes])
        elif route == "/api/playlist":
            action = body.get("action")
            with db:
                if action == "create":
                    name = str(body.get("name") or "").strip()[:80] or "New playlist"
                    cursor = db.execute("INSERT INTO playlists (name, created) VALUES (?, ?)", (name, time.time()))
                    playlist = cursor.lastrowid
                    tracks = [int(track) for track in body.get("tracks") or []]
                    db.executemany("INSERT INTO playlist_tracks (playlist_id, track_id, position) VALUES (?, ?, ?)",
                                   [(playlist, track, index) for index, track in enumerate(tracks)])
                    return {"id": playlist}
                playlist = int(body["id"])
                if action == "add":
                    start = db.execute("SELECT coalesce(max(position), -1) + 1 FROM playlist_tracks WHERE playlist_id = ?",
                                       (playlist,)).fetchone()[0]
                    db.executemany("INSERT INTO playlist_tracks (playlist_id, track_id, position) VALUES (?, ?, ?)",
                                   [(playlist, int(track), start + index)
                                    for index, track in enumerate(body.get("tracks") or [])])
                elif action == "remove":
                    db.execute("DELETE FROM playlist_tracks WHERE rowid IN (SELECT rowid FROM playlist_tracks WHERE "
                               "playlist_id = ? AND track_id = ? LIMIT 1)", (playlist, int(body["track"])))
                elif action == "rename":
                    db.execute("UPDATE playlists SET name = ? WHERE id = ?",
                               (str(body.get("name") or "").strip()[:80] or "Playlist", playlist))
                elif action == "delete":  # only the list; the songs stay
                    db.execute("DELETE FROM playlist_tracks WHERE playlist_id = ?", (playlist,))
                    db.execute("DELETE FROM playlists WHERE id = ?", (playlist,))
        elif route == "/api/played":
            with db:
                db.execute("UPDATE tracks SET plays = plays + 1, last_played = ? WHERE id = ?",
                           (time.time(), int(body["track"])))
        elif route == "/api/state":
            service.state = {key: body.get(key) for key in ("track", "title", "artist", "album", "playing", "position")}
            service.state["at"] = time.monotonic()  # so the side panel can follow the song between reports
        elif route == "/api/settings":
            for name in DEFAULTS:
                if name in body:
                    value = body[name]
                    if name == "folders":
                        value = [str(Path(folder)) for folder in value if str(folder).strip()][:20]
                    set_setting(db, name, value)
            if "folders" in body:
                service.jobs.put(("scan", None))
        elif route == "/api/cover":
            album = int(body["album"])
            action = body.get("action")
            # Every cover Maeve draws stays in data/music/maeve-covers/<album>; these only pick which one shows.
            if action == "approve":
                with db:
                    db.execute("UPDATE albums SET maeve_cover = pending_cover, pending_cover = NULL, "
                               "cover_state = 'done', cover_note = '' WHERE id = ? AND pending_cover IS NOT NULL",
                               (album,))
            elif action == "keep":  # not this one: the cover shown so far stays
                with db:
                    db.execute("UPDATE albums SET pending_cover = NULL, cover_note = '', cover_state = CASE "
                               "WHEN maeve_cover IS NULL THEN 'off' ELSE 'done' END WHERE id = ?", (album,))
            elif action == "clear":
                with db:
                    db.execute("UPDATE albums SET maeve_cover = NULL, pending_cover = NULL, cover_state = 'off', "
                               "cover_note = '' WHERE id = ?", (album,))
            else:  # make, or try again (with a style and lettering when picked in the album's Redraw menu)
                if "style" in body or "lettering" in body:
                    style = str(body.get("style") or "")
                    if style and style not in {item["name"] for item in cover_styles()}:
                        raise ValueError("That style isn't saved.")
                    COVER_REQUESTS[album] = {"style": style,
                                             "lettering": body.get("lettering") if body.get("lettering")
                                             in COVER_LETTERING else "original"}
                with db:
                    db.execute("UPDATE albums SET pending_cover = NULL, cover_state = 'queued', cover_note = '' "
                               "WHERE id = ?", (album,))
                service.covers.put(album)
        elif route == "/api/download":
            identifier = str(body.get("id") or "")
            if not re.fullmatch(r"[\w.\-]{1,120}", identifier):
                raise ValueError("That isn't an Internet Archive item.")
            service.jobs.put(("download", identifier))
        elif route == "/api/archive-folder":
            COVER_ARCHIVE.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer", str(COVER_ARCHIVE)])
        elif route == "/api/folder":
            album = db.execute("SELECT folder FROM albums WHERE id = ?", (int(body.get("album") or 0),)).fetchone()
            target = album["folder"] if album else str(MUSIC)
            subprocess.Popen(["explorer", target])
        else:
            raise ValueError("Unknown request.")
        return None

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        listener = self.service.listen()
        try:
            while True:
                try:
                    message = listener.get(timeout=15)
                except queue.Empty:
                    message = None
                self.wfile.write(b": keepalive\n\n" if message is None else f"data: {message}\n\n".encode())
                self.wfile.flush()
        except OSError:
            pass
        finally:
            self.service.forget(listener)


if __name__ == "__main__":
    print(SERVICE.open_window())
    threading.Event().wait()
