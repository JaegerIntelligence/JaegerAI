"""Resolve either an installed Ollama or the copy shipped with Maeve."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from hashlib import sha256
import os
from pathlib import Path
from shutil import which


ROOT = Path(__file__).resolve().parent
DEFAULT_HOST = "127.0.0.1:11434"


def bundled_executable():
    executable = ROOT / "runtime/ollama/ollama.exe"
    return executable if executable.is_file() else None


def executable():
    if bundled := bundled_executable():
        return bundled
    if installed := which("ollama"):
        return Path(installed)
    if app_data := os.environ.get("LOCALAPPDATA"):
        candidate = Path(app_data) / "Programs/Ollama/ollama.exe"
        if candidate.is_file():
            return candidate
    return None


def model_store():
    if bundled := bundled_executable():
        return bundled.parent / "models"
    configured = os.environ.get("OLLAMA_MODELS", "").strip()
    return Path(configured).expanduser().absolute() if configured else Path.home() / ".ollama/models"


def host():
    if not bundled_executable():
        return DEFAULT_HOST
    # Keep both Maeve launchers on the same port while isolating the Windows Ollama service.
    digest = sha256(str(ROOT).casefold().encode("utf-8")).digest()
    port = 41000 + int.from_bytes(digest[:2], "big") % 8000
    return f"127.0.0.1:{port}"
