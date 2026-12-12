"""Lyrics for Maeve Music, synced line by line when the source has timings.

Where they come from, in order:
  1. A .lrc (or .txt) file next to the song, with the same name.
  2. Lyrics inside the song file itself (ID3 SYLT/USLT, FLAC/Ogg LYRICS tags, MP4 ©lyr, APE Lyrics).
  3. LRCLIB (lrclib.net), a free open lyrics database with no key, only when Maeve is online.

Online results are saved in data/music/lyrics so a song is only looked up once and works offline after.
Songs with no lyrics anywhere are remembered too, and looked up again after a few days.
The music files themselves are never changed.
"""

from __future__ import annotations
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data/music/lyrics"
LRCLIB = "https://lrclib.net/api"
USER_AGENT = "MaeveMusic/1.0 (personal music player)"
RETRY_MISSING_SECONDS = 3 * 24 * 3600
TIMEOUT = 10

_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")
_WORD_STAMP = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
_OFFSET = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]\s*$", re.I | re.M)
_TAG_LINE = re.compile(r"^\s*\[(ar|ti|al|au|by|re|ve|length|offset|#)\b[^\]]*\]\s*$", re.I)
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


# ----- LRC text -----

def looks_synced(text: str) -> bool:
    return len(_STAMP.findall(text or "")) >= 3


def parse_lrc(text: str) -> list[list]:
    """[[seconds, line], ...] in time order. Handles several stamps on one line, word stamps and [offset:]."""
    if not text:
        return []
    offset = 0.0
    match = _OFFSET.search(text)
    if match:
        offset = int(match[1]) / 1000.0  # a positive offset shows the words sooner
    lines = []
    for raw in text.splitlines():
        if _TAG_LINE.match(raw):
            continue
        stamps = []
        rest = raw
        while True:
            found = _STAMP.match(rest.lstrip())
            if not found:
                break
            minutes, seconds = int(found[1]), float(found[2].replace(":", "."))
            stamps.append(minutes * 60 + seconds)
            rest = rest.lstrip()[found.end():]
        if not stamps:
            continue
        words = _WORD_STAMP.sub("", rest).strip()
        for stamp in stamps:
            lines.append([round(max(0.0, stamp - offset), 2), words])
    lines.sort(key=lambda line: line[0])
    return lines


def plain_from(text: str) -> str:
    """Lyrics text without any timings."""
    if not looks_synced(text):
        return (text or "").strip()
    return "\n".join(words for _, words in parse_lrc(text)).strip()


def result(source: str, text: str = "", *, synced: list | None = None, instrumental: bool = False) -> dict:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if synced is None and looks_synced(text):
        synced = parse_lrc(text)
    synced = [line for line in (synced or [])]
    plain = "\n".join(words for _, words in synced).strip() if synced and not text.strip() else plain_from(text)
    return {"source": source, "synced": synced, "plain": plain, "instrumental": bool(instrumental)}


def empty(source: str = "none") -> dict:
    return {"source": source, "synced": [], "plain": "", "instrumental": False}


def found(lyrics: dict | None) -> bool:
    return bool(lyrics and (lyrics.get("synced") or lyrics.get("plain") or lyrics.get("instrumental")))


# ----- next to the song, and inside it -----

def _read(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("utf-8", "replace")


def from_sidecar(song: Path) -> dict | None:
    for suffix in (".lrc", ".LRC", ".txt"):
        path = song.with_suffix(suffix)
        if path.is_file() and path != song:
            try:
                text = _read(path)
            except OSError:
                continue
            if text.strip():
                return result("file", text)
    return None


def from_tags(song: Path, mutagen) -> dict | None:
    if mutagen is None:
        return None
    try:
        audio = mutagen.File(song)
    except Exception:  # noqa: BLE001  (a damaged file just has no lyrics)
        return None
    tags = getattr(audio, "tags", None)
    if not tags:
        return None
    texts = []
    # ID3 (mp3): SYLT is timed, USLT is plain (but is often LRC text).
    getall = getattr(tags, "getall", None)
    if callable(getall):
        try:
            for frame in getall("SYLT"):
                if getattr(frame, "format", 2) == 2 and frame.text:  # 2 = milliseconds
                    lines = sorted([round(ms / 1000.0, 2), str(words).strip()] for words, ms in frame.text)
                    if lines:
                        return result("embedded", synced=lines)
            texts += [str(frame.text) for frame in getall("USLT")]
            texts += [str(frame) for frame in getall("TXXX:LYRICS")]
        except Exception:  # noqa: BLE001
            pass
    else:
        for name in ("SYNCEDLYRICS", "LYRICS", "UNSYNCEDLYRICS", "UNSYNCED LYRICS", "Lyrics", "©lyr", "lyrics"):
            try:
                value = tags.get(name)
            except Exception:  # noqa: BLE001
                value = None
            if not value:
                continue
            values = value if isinstance(value, list) else [value]
            texts += [str(item) for item in values]
    texts = [text for text in texts if text and text.strip()]
    if not texts:
        return None
    best = next((text for text in texts if looks_synced(text)), texts[0])
    return result("embedded", best)


# ----- LRCLIB -----

def _get(url: str):
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        if error.code == 404:
            return None
        raise


def _clean_title(title: str) -> str:
    """'Song (Remastered 2011)' / 'Song - Live' -> 'Song', for a second try."""
    title = re.sub(r"\s*[\(\[][^)\]]*(remaster|live|version|edit|mix|mono|stereo|deluxe|bonus|explicit|feat\.?|ft\.)[^)\]]*[\)\]]",
                   "", title, flags=re.I)
    title = re.sub(r"\s+-\s+.*(remaster|live|version|edit|mix|mono|stereo).*$", "", title, flags=re.I)
    return title.strip() or title


def _from_record(record: dict) -> dict:
    if record.get("syncedLyrics"):
        return result("lrclib", record["syncedLyrics"])
    return result("lrclib", record.get("plainLyrics") or "", instrumental=bool(record.get("instrumental")))


def from_lrclib(artist: str, title: str, album: str = "", duration: float | None = None) -> dict | None:
    if not (artist and title) or artist.lower().startswith("unknown"):
        return None
    titles = [title] + ([_clean_title(title)] if _clean_title(title) != title else [])
    for name in titles:
        query = {"artist_name": artist, "track_name": name}
        if album:
            query["album_name"] = album
        if duration:
            query["duration"] = int(round(duration))
        record = _get(f"{LRCLIB}/get?{urlencode(query)}")
        if record and (record.get("syncedLyrics") or record.get("plainLyrics") or record.get("instrumental")):
            return _from_record(record)
    # Nothing exact: search, and take the closest length (synced first).
    for name in titles:
        records = _get(f"{LRCLIB}/search?{urlencode({'artist_name': artist, 'track_name': name})}") or []
        usable = [r for r in records if isinstance(r, dict) and (r.get("syncedLyrics") or r.get("plainLyrics"))]
        if duration:
            usable = [r for r in usable if not r.get("duration") or abs(float(r["duration"]) - duration) <= 4]
        if usable:
            usable.sort(key=lambda r: (not r.get("syncedLyrics"),
                                       abs(float(r.get("duration") or duration or 0) - (duration or 0))))
            return _from_record(usable[0])
    return None


# ----- the cache -----

def cache_key(artist: str, title: str, duration: float | None) -> str:
    text = f"{(artist or '').strip().lower()}|{(title or '').strip().lower()}|{int(round(duration or 0))}"
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]


def _cache_path(key: str) -> Path:
    return CACHE / f"{key}.json"


def read_cache(key: str) -> dict | None:
    try:
        return json.loads(_cache_path(key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_cache(key: str, lyrics: dict, artist: str, title: str) -> None:
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        data = dict(lyrics, artist=artist, title=title, checked=time.time())
        temp = _cache_path(key).with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temp.replace(_cache_path(key))
    except OSError:
        pass


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def lyrics_for(path, artist: str, title: str, album: str = "", duration: float | None = None, *,
               mutagen=None, online=lambda: True, use_online: bool = True) -> dict:
    """The best lyrics for one song. Always answers; 'source' is 'none' (or 'offline') when there are none."""
    song = Path(path) if path else None
    if song is not None and song.is_file():
        for finder in (from_sidecar, lambda p: from_tags(p, mutagen)):
            lyrics = finder(song)
            if found(lyrics):
                return lyrics
    key = cache_key(artist, title, duration)
    with _lock(key):
        cached = read_cache(key)
        if cached is not None and (found(cached) or time.time() - cached.get("checked", 0) < RETRY_MISSING_SECONDS):
            return {name: cached.get(name) for name in ("source", "synced", "plain", "instrumental")}
        if not use_online:
            return empty()
        if not online():
            return empty("offline")
        try:
            lyrics = from_lrclib(artist, title, album, duration)
        except Exception:  # noqa: BLE001  (LRCLIB down or slow: try again next time)
            return empty("offline")
        lyrics = lyrics if found(lyrics) else empty()
        write_cache(key, lyrics, artist, title)
        return lyrics


def line_at(synced: list, position: float) -> int:
    """Index of the line being sung at position seconds, or -1 before the first."""
    low, high = 0, len(synced)
    while low < high:
        middle = (low + high) // 2
        if synced[middle][0] <= position:
            low = middle + 1
        else:
            high = middle
    return low - 1
