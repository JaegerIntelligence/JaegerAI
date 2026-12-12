"""Shared video helpers (FFmpeg tools, frame extraction, clip folders) for Maeve's SVI 2.0 Pro clips.

The SVD XT 1.1 fallback was removed on 2026-12-12; tools/svi_pro_benchmark.py makes every clip."""

import json
import subprocess
from hashlib import file_digest

from tools import krea2_benchmark as comfy


ROOT = comfy.ROOT
REFERENCE = ROOT / "References/Cozy Pink-Lit Gaming Portrait.png"
VIDEO_ROOT = ROOT / "outputs/maeve-videos"
FFMPEG = ROOT / "ai-toolkit/.ffmpeg/bin/ffmpeg.exe"
FFPROBE = FFMPEG.with_name("ffprobe.exe")
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
MISSING_SVI = ("Video needs the SVI 2.0 Pro runtime, and it isn't installed or is incomplete on this PC "
               "(runtime/svi). Reinstall it to make clips.")


def digest(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def extract_frame(source, target, video_filter):
    try:
        subprocess.run([
            str(FFMPEG), "-nostdin", "-v", "error", "-xerror", "-y", "-protocol_whitelist", "file,pipe",
            "-i", str(source), "-map", "0:v:0", "-frames:v", "1", "-vf", video_filter,
            "-pix_fmt", "rgb24", "-update", "1", str(target),
        ], check=True, capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"Could not read a frame from {source.name}. {error.stderr.strip()}") from error
    if not target.is_file():
        raise RuntimeError(f"No image frame could be read from {source.name}.")


def conditioning_filter(width, height, *, preserve_framing=False):
    if preserve_framing:
        return (f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    return (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height}:(iw-ow)/2:(ih-oh)*0.12,setsar=1")
