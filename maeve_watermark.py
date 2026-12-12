"""The user's own watermark on the pictures and videos Maeve makes for him (Dec 12).

Every finished picture (chat pictures, quick edits, AI edits, Studio Pictures) and every finished video (chat clips,
Studio Video) gets his mark, small but readable, in the bottom-right corner. On/off and the text are in
Customize > Settings > Watermark (custom/watermark.json); on by default.

Nothing is lost: before a file is marked, the clean original is archived in outputs/watermark-originals, and
outputs/watermark-originals/index.jsonl maps the marked file (by its SHA-256, so it is found even after a move) to that
original. When a marked picture is edited, upscaled, used as a Studio input or animated, Maeve works from the clean
original (clean / clean_bytes), so marks never pile up or get smeared into a redraw. Deleting a picture for good in
the gallery also erases its archived original (The user's gallery rule).

Not for the public installer: this is the user-personal.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent
SETTINGS = ROOT / "custom" / "watermark.json"
ARCHIVE = ROOT / "outputs" / "watermark-originals"
INDEX = ARCHIVE / "index.jsonl"
DEFAULTS = {"enabled": False, "text": ""}
PICTURE_TYPES = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_TYPES = {".mp4", ".webm", ".mov", ".mkv"}
TAG = "maeve-watermark"            # PNG text chunk on a marked picture
FONTS = ("C:/Windows/Fonts/seguisb.ttf", "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf")
RECENT_SECONDS = 3 * 3600          # a chat turn only marks files made this recently (never old art it points at)

_lock = threading.RLock()
_index = {"stamp": None, "map": {}}


# ----- settings -----

def settings():
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        saved = {}
    result = dict(DEFAULTS)
    if isinstance(saved, dict):
        if isinstance(saved.get("enabled"), bool):
            result["enabled"] = saved["enabled"]
        if isinstance(saved.get("text"), str) and saved["text"].strip():
            result["text"] = " ".join(saved["text"].split())[:40]
    return result


def enabled():
    return settings()["enabled"]


def save(*, enabled=None, text=None):
    current = settings()
    if enabled is not None:
        current["enabled"] = bool(enabled)
    if text is not None:
        current["text"] = " ".join(str(text).split())[:40] or DEFAULTS["text"]
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return current


# ----- the archive of clean originals -----

def _digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _digest(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _load_index():
    with _lock:
        try:
            stamp = INDEX.stat().st_mtime_ns
        except OSError:
            return {}
        if _index["stamp"] != stamp:
            found = {}
            try:
                for line in INDEX.read_text(encoding="utf-8").splitlines():
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if entry.get("forgotten"):
                        found.pop(entry.get("marked"), None)
                    elif entry.get("marked") and entry.get("original"):
                        found[entry["marked"]] = entry
            except OSError:
                return _index["map"]
            _index.update(stamp=stamp, map=found)
        return _index["map"]


def _record(entry):
    with _lock:
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        with INDEX.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")


def _original_of_digest(digest):
    entry = _load_index().get(digest)
    if not entry:
        return None
    original = ARCHIVE / entry["original"]
    return original if original.is_file() else None


def original_of(path):
    """The archived clean original of a marked file, or None (not marked, or marked before archiving)."""
    try:
        return _original_of_digest(_digest(path))
    except OSError:
        return None


def clean(path):
    """The file to work from: the clean original when path is a marked file, else path itself."""
    if path is None:
        return path
    found = original_of(path)
    return Path(found) if found else path


@contextmanager
def clean_copy(path):
    """Yield a path to work from that sits in the same folder as path (so anything that reads the folder, like the
    video maker's "is this one of Maeve's pictures" check, still sees it there): path itself when it isn't marked,
    else a temporary copy of its clean original in a hidden subfolder, removed afterwards."""
    found = original_of(path) if path is not None else None
    if not found:
        yield path
        return
    path = Path(path)
    scratch = path.parent / ".watermark-clean"
    scratch.mkdir(exist_ok=True)
    copy = scratch / f"{path.stem}-{os.getpid()}-{threading.get_ident()}{found.suffix}"
    shutil.copyfile(found, copy)
    try:
        yield copy
    finally:
        try:
            copy.unlink()
            scratch.rmdir()
        except OSError:
            pass


def clean_bytes(data):
    """The same for picture bytes (an upload or a dropped file): the clean original's bytes when they are marked."""
    try:
        found = _original_of_digest(_digest_bytes(data))
        return found.read_bytes() if found else data
    except (OSError, TypeError):
        return data


def is_marked(path):
    try:
        return _digest(path) in _load_index()
    except OSError:
        return False


def forget(path):
    """Erase the archived original of a marked picture (a gallery delete-for-good). Call before deleting path."""
    try:
        digest = _digest(path)
    except OSError:
        return False
    original = _original_of_digest(digest)
    if original is None:
        return False
    try:
        original.unlink()
    except OSError:
        return False
    _record({"marked": digest, "forgotten": True, "at": int(time.time())})
    return True


def _archive(path, digest, kind):
    folder = ARCHIVE / kind / digest[:2]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{digest}{path.suffix.lower()}"
    if not target.is_file():
        shutil.copy2(path, target)
    return target.relative_to(ARCHIVE).as_posix()


# ----- drawing the mark -----

def _font(size):
    from PIL import ImageFont

    for name in FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def overlay(width, height, text=None):
    """A transparent RGBA layer the size of the picture with the mark in the bottom-right corner."""
    from PIL import Image, ImageDraw, ImageFilter

    text = text or settings()["text"]
    short = min(width, height)
    size = max(16, round(short * 0.026))          # about 27 px on a 1024 picture: small but readable
    margin = max(8, round(short * 0.02))
    font = _font(size)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    x = width - margin - (right - left) - left
    y = height - margin - (bottom - top) - top
    # A soft dark shadow keeps it readable on bright skies and white sheets alike.
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((x + 1, y + 1), text, font=font, fill=(0, 0, 0, 170),
                                stroke_width=max(1, size // 14), stroke_fill=(0, 0, 0, 170))
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(1, size / 12)))
    layer = Image.alpha_composite(layer, shadow)
    ImageDraw.Draw(layer).text((x, y), text, font=font, fill=(255, 255, 255, 225))
    return layer


def stamp(image, text=None):
    """image with the mark drawn on it (any mode in, same mode out)."""
    from PIL import Image

    mode = image.mode
    base = image.convert("RGBA")
    marked = Image.alpha_composite(base, overlay(*base.size, text=text))
    if mode == "RGBA":
        return marked
    if mode == "LA":
        return marked.convert("LA")
    return marked.convert("RGB" if mode not in ("L",) else "L")


# ----- marking files -----

def _replace(path, write):
    """Write a new version of path next to it, then swap it in (never a half-written picture)."""
    handle, temporary = tempfile.mkstemp(prefix=".watermark-", suffix=path.suffix, dir=path.parent)
    os.close(handle)
    temporary = Path(temporary)
    try:
        write(temporary)
        stat = path.stat()
        for attempt in range(8):  # Windows refuses while a viewer briefly has the file open
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.5)
        try:
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # galleries keep their order
        except OSError:
            pass
    finally:
        if temporary.exists():
            temporary.unlink()


def mark_picture(path, *, force=False):
    """Mark one picture in place (archiving its clean original). Returns True when it was marked now."""
    if path is None:
        return False
    path = Path(path)
    if (not force and not enabled()) or path.suffix.lower() not in PICTURE_TYPES or not path.is_file():
        return False
    from PIL import Image, PngImagePlugin

    with _lock:
        try:
            digest = _digest(path)
            if digest in _load_index():
                return False
            with Image.open(path) as opened:
                opened.load()
                if opened.info.get(TAG):
                    return False
                info = dict(opened.info)
                kind = opened.format
                marked = stamp(opened)
            original = _archive(path, digest, "pictures")

            def write(target):
                if kind == "PNG" or path.suffix.lower() == ".png":
                    meta = PngImagePlugin.PngInfo()
                    for key, value in info.items():
                        if isinstance(value, str) and key != TAG:
                            meta.add_text(key, value)
                    meta.add_text(TAG, settings()["text"])
                    marked.save(target, format="PNG", pnginfo=meta)
                elif path.suffix.lower() == ".webp":
                    marked.save(target, format="WEBP", quality=95)
                else:
                    marked.convert("RGB").save(target, format="JPEG", quality=95, subsampling=0)

            _replace(path, write)
            _record({"marked": _digest(path), "original": original, "file": str(path), "kind": "picture",
                     "at": int(time.time())})
            return True
        except Exception as error:  # a mark must never cost the user the picture itself
            print(f"Maeve's watermark skipped {path.name}: {error}", file=sys.stderr)
            return False


def _ffmpeg():
    for candidate in (ROOT / "ai-toolkit/.ffmpeg/bin/ffmpeg.exe", ROOT / "ai-toolkit/.ffmpeg/bin/ffmpeg"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg")


def _video_size(ffmpeg, path):
    probe = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                           errors="replace", timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    import re

    found = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", probe.stderr)
    return (int(found.group(1)), int(found.group(2))) if found else None


def mark_video(path, *, force=False):
    """Mark one video in place with ffmpeg (archiving the clean original). Returns True when it was marked now."""
    if path is None:
        return False
    path = Path(path)
    if (not force and not enabled()) or path.suffix.lower() not in VIDEO_TYPES or not path.is_file():
        return False
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        print("Maeve's watermark skipped a video: ffmpeg is missing.", file=sys.stderr)
        return False
    with _lock:
        try:
            digest = _digest(path)
            if digest in _load_index():
                return False
            size = _video_size(ffmpeg, path)
            if size is None:
                raise RuntimeError("couldn't read the video size")
            with tempfile.TemporaryDirectory(prefix=".watermark-", dir=path.parent) as scratch:
                mark = Path(scratch) / "mark.png"
                overlay(*size).save(mark)
                original = _archive(path, digest, "videos")

                def write(target):
                    command = [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(path), "-i", str(mark),
                               "-filter_complex", "[0:v][1:v]overlay=0:0:format=auto,format=yuv420p[v]",
                               "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "16", "-preset", "medium",
                               "-c:a", "copy", "-map_metadata", "0", "-movflags", "+faststart", str(target)]
                    if path.suffix.lower() == ".webm":
                        command[command.index("libx264")] = "libvpx-vp9"
                        command[command.index("-preset"):command.index("-preset") + 2] = ["-b:v", "0"]
                        command.remove("-movflags")
                        command.remove("+faststart")
                    done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=900,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if done.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
                        raise RuntimeError((done.stderr or "ffmpeg failed").strip()[-300:])

                _replace(path, write)
            _record({"marked": _digest(path), "original": original, "file": str(path), "kind": "video",
                     "at": int(time.time())})
            return True
        except Exception as error:
            print(f"Maeve's watermark skipped {path.name}: {error}", file=sys.stderr)
            return False


def mark(path, *, force=False):
    if path is None:
        return False
    suffix = Path(path).suffix.lower()
    if suffix in VIDEO_TYPES:
        return mark_video(path, force=force)
    return mark_picture(path, force=force)


def mark_new(path, kinds=("pictures", "videos")):
    """For a chat turn: mark a picture or video only when it is Maeve's own new output (in her save folders and made
    in the last few hours), never an older picture a turn points at or a photo the user attached."""
    if path is None or not enabled():
        return False
    try:
        path = Path(path)
        if time.time() - path.stat().st_mtime > RECENT_SECONDS:
            return False
        import maeve_outputs

        owner = maeve_outputs.owner(path)
        if not owner or owner[0] not in kinds:
            return False
    except Exception:
        return False
    return mark(path)



# ----- art made before the watermark (Dec 12, the user: "a standalone add watermark feature for all my art") -----

# Working files that sit beside her pictures and videos but aren't the art itself.
HELPER_NAMES = {"depth.png", "depth-source.png", "source.png", "mask.png", "prefill.png", "flat.png", "poster.png",
                "thumb.png", "input.png", "start.png", "scene.png", "last-frame.png", "reference.png", "1-drawn.png",
                "2-widened.png", "2b-blended.png", "person.png"}
HELPER_FOLDERS = {"sizing", "input", "inputs", "hub-random", "self-tests"}


def _job_files(folder, field):
    try:
        data = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    names = data.get(field) or []
    names = [names] if isinstance(names, str) else names
    return [folder / str(name) for name in names if name and (folder / str(name)).is_file()]


def existing_art(kinds=("pictures", "videos")):
    """Every finished picture and video in Maeve's save folders (chats, edits, Studio), marked or not. Skips her
    working files, the Hub's random photos, self-test pictures and Studio's removed jobs."""
    import maeve_outputs

    found, seen = [], set()
    for kind in kinds:
        suffixes = PICTURE_TYPES if kind == "pictures" else VIDEO_TYPES
        for part in maeve_outputs.KINDS[kind]["parts"]:
            for root in maeve_outputs.existing(kind, part):
                root = Path(root)
                for folder, dirs, files in os.walk(root):
                    folder = Path(folder)
                    dirs[:] = [d for d in dirs if not d.startswith(".") and d.casefold() not in HELPER_FOLDERS]
                    if "job.json" in files:  # a Studio job: only the pictures or clip it lists
                        candidates = _job_files(folder, "pictures" if kind == "pictures" else "clip")
                    else:
                        candidates = [folder / name for name in files if Path(name).suffix.lower() in suffixes
                                      and name.casefold() not in HELPER_NAMES and not name.startswith(".")]
                    for path in candidates:
                        key = str(path.resolve()).casefold()
                        if path.suffix.lower() in suffixes and key not in seen:
                            seen.add(key)
                            found.append(path)
    return found


def count_existing(kinds=("pictures", "videos")):
    """(pictures without the mark, videos without the mark, already marked)."""
    marked = set(_load_index())
    pictures = videos = done = 0
    for path in existing_art(kinds):
        try:
            if _digest(path) in marked:
                done += 1
            elif path.suffix.lower() in VIDEO_TYPES:
                videos += 1
            else:
                pictures += 1
        except OSError:
            continue
    return pictures, videos, done


def unmark(path):
    """Put the clean original back in place of a marked file. Returns True when it was restored."""
    path = Path(path)
    with _lock:
        try:
            digest = _digest(path)
            original = _original_of_digest(digest)
            if original is None:
                return False
            _replace(path, lambda target: shutil.copyfile(original, target))
            _record({"marked": digest, "forgotten": True, "restored": str(path), "at": int(time.time())})
            return True  # the archived copy stays (a twin of the restored file; marking again reuses it)
        except Exception as error:
            print(f"Maeve couldn't remove the watermark from {path.name}: {error}", file=sys.stderr)
            return False


_running = threading.Event()


def run_many(paths, *, remove=False, progress=lambda done, total, path: None, cancelled=lambda: False):
    """Mark (or, with remove, unmark) many files. Returns {"changed", "skipped", "failed", "total"}."""
    paths = list(paths)
    result = {"changed": 0, "skipped": 0, "failed": 0, "total": len(paths)}
    for number, path in enumerate(paths, 1):
        if cancelled():
            break
        try:
            if remove:
                changed = unmark(path)
            else:
                changed = mark(path, force=True)
            result["changed" if changed else "skipped"] += 1
        except Exception:
            result["failed"] += 1
        progress(number, len(paths), path)
    return result


def describe_result(result, remove=False):
    verb = "Removed the watermark from" if remove else "Watermarked"
    text = f"{verb} {result['changed']:,} of {result['total']:,} file{'s' * (result['total'] != 1)}"
    if result["skipped"]:
        text += f" ({result['skipped']:,} {'had no watermark' if remove else 'already had it'})"
    if result["failed"]:
        text += f", {result['failed']:,} couldn't be changed"
    return text + ". Clean originals are in outputs\\watermark-originals."


def run_in_background(paths=None, *, remove=False, report=lambda text: None, status=lambda text: None, done=None):
    """Mark or unmark files (all her existing art when paths is None) on a worker thread. False if one is running."""
    if _running.is_set():
        return False
    _running.set()

    def work():
        try:
            items = existing_art() if paths is None else list(paths)
            last = [0.0]

            def progress(number, total, path):
                now = time.monotonic()
                if now - last[0] > 1.5 or number == total:
                    last[0] = now
                    status(f"{'Removing the watermark' if remove else 'Watermarking'}: {number:,} of {total:,}…")

            result = run_many(items, remove=remove, progress=progress)
            report(describe_result(result, remove))
            if done is not None:
                done(result)
        except Exception as error:
            report(f"Watermarking stopped: {error}")
        finally:
            _running.clear()

    threading.Thread(target=work, name="maeve-watermark", daemon=True).start()
    return True


def running():
    return _running.is_set()


def chat(value):
    """/watermark [all | remove all | on | off | text <words>]: the chat side of the feature."""
    words = " ".join(str(value or "").split())
    lowered = words.casefold()
    if lowered in ("on", "off"):
        save(enabled=lowered == "on")
        return (f"The watermark is {lowered} for new pictures and videos." +
                ("" if lowered == "on" else " Your existing art keeps its mark; /watermark remove all takes it off."))
    if lowered.startswith("text "):
        current = save(text=words[5:])
        return f"New pictures and videos will be marked \"{current['text']}\"."
    import maeve_outputs

    if lowered in ("all", "everything", "existing", "old", "all my art", "add all"):
        pictures, videos, done = count_existing()
        if not pictures + videos:
            return f"All {done:,} of your pictures and videos already have the watermark."
        if not run_in_background(report=maeve_outputs._notify):
            return "Already watermarking. I'll tell you when it's done."
        return (f"Adding your \"{settings()['text']}\" watermark to {pictures:,} picture{'s' * (pictures != 1)} and "
                f"{videos:,} video{'s' * (videos != 1)} you already made. Clean originals are kept. I'll tell you when "
                "it's done.")
    if lowered in ("remove all", "remove", "undo all", "off all", "remove everything"):
        if not run_in_background(remove=True, report=maeve_outputs._notify):
            return "Already working on the watermark. I'll tell you when it's done."
        return "Taking the watermark off everything I marked, from the clean originals. I'll tell you when it's done."
    state = settings()
    pictures, videos, done = count_existing()
    return (f"Watermark \"{state['text']}\" is {'on' if state['enabled'] else 'off'} for new pictures and videos. "
            f"{done:,} file{'s' * (done != 1)} {'have' if done != 1 else 'has'} it; {pictures:,} older picture{'s' * (pictures != 1)} "
            f"and {videos:,} video{'s' * (videos != 1)} don't.\n"
            "/watermark all adds it to everything you made before, /watermark remove all takes it off, "
            "/watermark on|off, /watermark text <words>.")

if __name__ == "__main__":
    # python maeve_watermark.py <file>...  marks files by hand (works even with the switch off).
    for name in sys.argv[1:]:
        print(name, "marked" if mark(Path(name), force=True) else "skipped")
