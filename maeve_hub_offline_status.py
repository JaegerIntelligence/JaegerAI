"""Check the on-disk prerequisites for using Maeve offline."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import sqlite3

import maeve_archives as archives
import maeve_ollama
from maeve_hub_model_updates import (
    CHAT_MODEL, ModelUpdateError, _installed_manifest, _missing_layers, _store,
)
from maeve_hub_news_data import load_news
from tools import krea2_benchmark as krea
from tools import maeve_video
from tools import pocket_speech as pocket
from tools import svi_pro_benchmark as svi


@dataclass(frozen=True)
class ReadinessRow:
    title: str
    status: str
    detail: str


@dataclass(frozen=True)
class Readiness:
    rows: tuple[ReadinessRow, ...]
    checked_at: datetime


def _file_present(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _ollama_present():
    executable = maeve_ollama.executable()
    return bool(executable and executable.is_absolute() and archives._local_drive(executable)
                and _file_present(executable))


def _chat():
    from maeve import MODEL

    if MODEL != CHAT_MODEL:
        return ReadinessRow("Chat", "Not checked", "Maeve is configured for a custom Ollama model. "
                            "This check verifies the default Qwen model only.")
    store = _store()
    if not archives._local_drive(store):
        return ReadinessRow("Chat", "Unavailable", "The Ollama model store is not on a local drive.")
    try:
        _, manifest = _installed_manifest(store)
        missing = _missing_layers(store, manifest)
    except (OSError, ModelUpdateError):
        return ReadinessRow("Chat", "Unavailable", "Could not verify the default Qwen model in Ollama’s local store.")
    if missing:
        return ReadinessRow("Chat", "Unavailable", f"{len(missing)} files for the Qwen model are missing.")
    if not _ollama_present():
        return ReadinessRow("Chat", "Limited", "Qwen model files match the manifest. Ollama’s executable was not located.")
    return ReadinessRow("Chat", "Ready", "Ollama is installed and Qwen 3.5 model files match the manifest sizes.")


def _voice():
    cache = pocket.RUNTIME / "pocket-cache/hub/models--kyutai--pocket-tts-without-voice-cloning/snapshots"
    files = ("model.safetensors", "tokenizer.json", "embeddings/eve.safetensors",
             "embeddings/alba.safetensors", "embeddings/azelma.safetensors")
    binary = pocket.executable()
    complete = binary and _file_present(binary) and all(
        any(_file_present(path) for path in cache.glob(f"*/languages/english_2026-04/{file}"))
        for file in files
    )
    if not complete:
        return ReadinessRow("Voice", "Limited", "Pocket TTS or its English voice files are missing. "
                            "Maeve can fall back to Windows speech if it’s available.")
    if not _file_present(pocket.FFMPEG):
        return ReadinessRow("Voice", "Limited", "Pocket TTS voice files are cached. Warm voice shaping needs FFmpeg.")
    return ReadinessRow("Voice", "Ready", "Pocket TTS, its English model and voice files, and FFmpeg are installed.")


def _comfy_present():
    return all(_file_present(krea.PORTABLE / item) for item in ("ComfyUI/main.py", "python_embeded/python.exe"))


def _photos(comfy_present):
    from maeve import IMAGE_ADAPTER

    if not comfy_present:
        return ReadinessRow("Photos", "Unavailable", "ComfyUI or its Python executable is missing.")
    models = krea.PORTABLE / "ComfyUI/models"
    missing = [Path(item).name for item in (*krea.KREA_MODELS, f"loras/{IMAGE_ADAPTER}")
               if not _file_present(models / item)]
    if missing:
        return ReadinessRow("Photos", "Unavailable", "Missing or empty files: " + ", ".join(missing))
    return ReadinessRow("Photos", "Ready", "ComfyUI, Krea 2 Turbo, and Maeve’s photo adapter are installed.")


def _video(comfy_present):
    if not comfy_present or not all(_file_present(path) for path in (maeve_video.FFMPEG, maeve_video.FFPROBE)):
        return ReadinessRow("Video", "Unavailable", "Video needs ComfyUI, its Python executable, and FFmpeg tools.")
    if svi.available():
        if not _file_present(svi.RUNTIME / "models/loras" / svi.MAEVE_LOW):
            return ReadinessRow("Video", "Limited", "SVI 2.0 Pro is installed. Maeve’s video identity adapter is missing.")
        return ReadinessRow("Video", "Ready", "SVI 2.0 Pro model files match the runtime’s expected sizes. "
                            "Maeve’s video identity adapter is installed.")
    return ReadinessRow("Video", "Unavailable", "The SVI 2.0 Pro runtime is missing or incomplete (runtime/svi).")


def _archive_library():
    path = archives.DATABASE
    journal = path.with_name(path.name + "-wal")
    try:
        count = 0
        if path.is_file():
            if _file_present(journal):
                return ReadinessRow("The Archives", "Not checked", "The local index has pending journal data.")
            # An immutable read avoids creating SQLite sidecar files from this status check.
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True, timeout=1)) as db:
                count, = db.execute("SELECT COUNT(*) FROM archive_roots").fetchone()
            if _file_present(journal):
                return ReadinessRow("The Archives", "Not checked", "The local index changed during this check.")
    except (sqlite3.Error, OSError):
        return ReadinessRow("The Archives", "Unavailable", "Could not read the local index.")
    if not count:
        return ReadinessRow("The Archives", "Not configured", "Add a local folder in The Archives to make it searchable.")
    locations = f"{count} folder{'s' if count != 1 else ''}"
    return ReadinessRow("The Archives", "Ready", f"Local search index found with {locations} configured.")


def _headlines():
    from maeve_hub_news import SOURCES

    snapshot = load_news(SOURCES)
    if not snapshot.items or snapshot.refreshed_at is None:
        return ReadinessRow("Saved headlines", "Unavailable", "No recent headlines are saved. Connect to refresh News.")
    latest = snapshot.refreshed_at.astimezone().strftime("%b %d, %I:%M %p")
    return ReadinessRow("Saved headlines", "Ready", f"{len(snapshot.items)} headlines saved. "
                        f"Latest saved refresh: {latest}. Linked articles require internet access.")


def read_status():
    """Return local file and cache status without starting or contacting any service."""
    comfy = _comfy_present()
    rows = (_chat(), _voice(), _photos(comfy), _video(comfy), _archive_library(), _headlines())
    return Readiness(rows, datetime.now().astimezone())
