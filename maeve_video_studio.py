"""Maeve Studio's Video tab: animate a picture into a clip with SVI 2.0 Pro (Wan 2.2), the engine Maeve's chat videos use.

The user picks the start picture (Maeve's gallery, a Studio picture, the newest one, an upload, or the last frame of an
earlier clip), writes the motion, and chooses Fast or Quality, the length (2-60 s), the seed and whether Maeve's face
LoRA is used. The clip is made by tools/svi_pro_benchmark.generate_clip on the studio's queue (maeve_studio3d.run_job),
which holds Maeve's GPU slot and frees Ollama's memory first, like chat videos do.

Videos live where Maeve's chat videos live, one folder per clip with clip.json and poster.png: outputs/maeve-videos for
Personal, outputs/professional/maeve-videos for Professional. A Studio job adds job.json and start.png to that folder, so
the gallery shows chat clips and Studio clips together. Nothing here deletes: Delete goes to the Recycle Bin.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import time

import maeve_outputs
import maeve_studio3d as studio

ROOT = Path(__file__).resolve().parent
PROFILES = ("personal", "professional")
MODES = ("fast", "quality")
FACES = ("auto", "on", "off")
MIN_SECONDS, MAX_SECONDS, DEFAULT_SECONDS = 2, 60, 5
# Rough times measured on this PC (Fast: 15 s of video in about 8 min, plus the engine start).
STARTUP, PER_SECOND = 30, {"fast": 40, "quality": 150}
THUMBS = ROOT / "data/studio-video-thumbs"
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
VIDEO_ID = re.compile(r"vid-(personal|professional)-([\w][\w-]*)")
ROOTS = None  # {profile: folder}; tests set this


def roots():
    """{profile: where new clips go}: The user's chosen video folder, else outputs (maeve_outputs)."""
    if ROOTS is not None:
        return ROOTS
    import maeve_appearance

    return {profile: maeve_appearance.video_root_for(profile) for profile in PROFILES}


def all_roots(profile):
    """Every folder this profile's clips were saved in, current first."""
    if ROOTS is not None:
        return [ROOTS[profile]]
    import maeve_appearance

    return maeve_appearance.video_roots_for(profile)


def image_root(profile):
    import maeve_appearance

    return maeve_appearance.image_root_for(profile)


def image_roots(profile):
    """Every folder this profile's pictures were saved in, current first."""
    if ROOTS is not None:  # tests
        return [image_root(profile)]
    import maeve_appearance

    return maeve_appearance.image_roots_for(profile)


def estimate(mode, seconds):
    """About how long a clip takes, in seconds."""
    return STARTUP + PER_SECOND.get(mode, PER_SECOND["fast"]) * int(seconds)


def options():
    from tools import svi_pro_benchmark as svi

    return {"ready": svi.available(), "fast": svi.fast_loras() is not None,
            "maeve_lora": (svi.RUNTIME / "models/loras" / svi.MAEVE_LOW).is_file(),
            "min_seconds": MIN_SECONDS, "max_seconds": MAX_SECONDS, "default_seconds": DEFAULT_SECONDS,
            "startup": STARTUP, "per_second": PER_SECOND, "size": [svi.WIDTH, svi.HEIGHT], "fps": svi.FPS}


# ----- the gallery: every clip folder in both profiles -----

class VideoJob(studio.Job):
    """A clip folder. Chat clips only have clip.json; Studio clips also have job.json."""

    def __init__(self, folder, data, profile):
        super().__init__(folder, data)
        self.profile = profile

    @property
    def id(self):
        return f"vid-{self.profile}-{self.folder.name}"


def _read(path):
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _created(folder):
    try:
        return datetime.strptime(folder.name[:22], "%Y%m%d-%H%M%S-%f").timestamp()
    except ValueError:
        return folder.stat().st_mtime


def load(profile, folder):
    folder = Path(folder)
    clip, job = _read(folder / "clip.json"), _read(folder / "job.json")
    if clip is None and job is None:
        return None
    data = {"kind": "video", "profile": profile, "created": _created(folder)}
    if clip is not None:
        motion = clip.get("motion_prompt") or ""
        stream = clip.get("stream") or {}
        when = datetime.fromtimestamp(data["created"]).strftime("%b %d, %H:%M").replace(" 0", " ")
        data.update(title=(motion[:80] or f"Video · {when}"), prompt=motion, state="done", stage="Ready", progress=100,
                    mode=clip.get("mode") or ("fast" if clip.get("fast_loras") else "quality"),
                    clip=clip.get("clip"), poster=clip.get("poster"), used_seed=clip.get("seed"),
                    identity=bool(clip.get("identity_lora")), render_seconds=clip.get("elapsed_seconds"),
                    from_chat=True)
        try:
            data["length"] = round(float(stream["duration"]), 1)
        except (KeyError, TypeError, ValueError):
            pass
        if clip.get("asked_seconds"):
            data["duration"] = clip["asked_seconds"]
    if job is not None:
        data.update(job)
        data["from_chat"] = False
    data["kind"], data["profile"] = "video", profile
    return VideoJob(folder, data, profile)


def all_videos(profiles=PROFILES):
    found = []
    for profile in profiles:
        seen = set()
        for home in all_roots(profile):
            try:
                if not home.is_dir():
                    continue
                folders = [folder for folder in home.iterdir() if folder.is_dir() and not folder.name.startswith(".")]
            except OSError:  # a drive that went away
                continue
            for folder in folders:
                if folder.name not in seen:
                    seen.add(folder.name)
                    found.append(load(profile, folder))
    return sorted((job for job in found if job), key=lambda job: job.data.get("created", 0), reverse=True)


def find(job_id):
    match = VIDEO_ID.fullmatch(str(job_id or ""))
    if not match:
        return None
    for home in all_roots(match.group(1)):
        folder = home / match.group(2)
        if folder.is_dir():
            return load(match.group(1), folder)
    return None


# ----- start pictures -----

def _gallery_pictures(profile):
    homes = [home for home in image_roots(profile) if home.is_dir()]
    pictures = []
    for record_path in [path for home in homes for path in (*home.glob("*/render.json"), *home.glob("*/*/render.json"))]:
        record = _read(record_path) or {}
        name = Path(str(record.get("image") or "")).name
        picture = record_path.parent / name
        if name and picture.suffix.lower() in IMAGE_TYPES and picture.is_file():
            pictures.append(picture)
    return pictures


def sources(profile, limit=80):
    """Start pictures to offer, newest first: Maeve's chat pictures in this profile and finished Studio pictures.
    Maeve's reference picture comes first, apart from the rest."""
    import maeve_appearance

    if profile not in PROFILES:
        raise ValueError("Pick Personal or Professional.")
    found = []
    for picture in _gallery_pictures(profile):
        found.append({"type": "gallery", "ref": Path(maeve_outputs.stored(picture)).as_posix(), "label": "Maeve's picture",
                      "time": picture.stat().st_mtime})
    for job in studio.all_jobs("picture"):
        if job.data.get("state") != "done":
            continue
        for name in job.data.get("pictures") or ():
            if (job.folder / name).is_file():
                found.append({"type": "studio", "ref": f"{job.id}/{name}", "label": job.data.get("title") or "Studio picture",
                              "time": (job.folder / name).stat().st_mtime})
    found.sort(key=lambda item: item["time"], reverse=True)
    reference = maeve_appearance.reference_for(profile)
    first = [{"type": "reference", "ref": "", "label": "Maeve's reference picture", "time": 0}] if reference.is_file() else []
    return first + found[:limit]


def resolve_source(profile, kind, ref=""):
    """(picture path, whether Maeve's face LoRA suits it, a short description). Only pictures Maeve made in this
    profile, Studio pictures, the profile's reference, or the last frame of a clip in this profile."""
    import maeve
    import maeve_appearance

    if profile not in PROFILES:
        raise ValueError("Pick Personal or Professional.")
    ref = str(ref or "")
    if kind == "latest":
        found = [item for item in sources(profile, limit=1) if item["type"] != "reference"]
        if not found:
            raise ValueError("There's no picture yet. Pick or drop one.")
        return resolve_source(profile, found[0]["type"], found[0]["ref"])
    if kind == "reference":
        return maeve_appearance.reference_for(profile), True, "Maeve's reference picture"
    if kind == "gallery":
        picture = (ROOT / ref).resolve()
        if not picture.is_file():
            picture = (maeve_outputs.locate(picture) or picture).resolve()
        if not any(picture.is_relative_to(home.resolve()) for home in image_roots(profile)) \
                or maeve_outputs.owner(picture) in (("pictures", other) for other in PROFILES if other != profile) \
                or picture.suffix.lower() not in IMAGE_TYPES \
                or not picture.is_file():
            raise ValueError("Choose a picture from the selected Maeve profile.")
        return picture, not maeve.photo_has_partner(picture), "Maeve's picture"
    if kind == "studio":
        job_id, _, name = ref.partition("/")
        job = studio.find(job_id)
        if job is None or job.kind != "picture" or Path(name).name != name or name not in (job.data.get("pictures") or ()) \
                or not (job.folder / name).is_file():
            raise ValueError("That Studio picture isn't there any more.")
        return job.folder / name, bool(job.data.get("settings", {}).get("maeve")), f"Studio picture: {job.data.get('title', '')}"
    if kind == "frame":
        video = find(ref)
        if video is None or video.profile != profile or not (video.folder / "last-frame.png").is_file():
            raise ValueError("That clip's last frame isn't there. Press Use last frame again.")
        return video.folder / "last-frame.png", bool(video.data.get("identity")), "Last frame of an earlier clip"
    raise ValueError("Pick a start picture.")


def thumb(profile, kind, ref):
    """A small JPEG of a start picture (cached in data/studio-video-thumbs)."""
    import maeve_picture_studio

    picture = resolve_source(profile, kind, ref)[0]
    stamp = f"{picture.resolve()}|{picture.stat().st_mtime_ns}"
    target = THUMBS / (hashlib.sha1(stamp.encode("utf-8")).hexdigest()[:20] + ".jpg")
    if not target.is_file():
        Image, _, ImageOps = maeve_picture_studio._pil()
        THUMBS.mkdir(parents=True, exist_ok=True)
        with Image.open(picture) as opened:
            small = ImageOps.exif_transpose(opened).convert("RGB")
            small.thumbnail((320, 320), Image.Resampling.LANCZOS)
            small.save(target, quality=85)
    return target


# ----- making a job -----

def _number(value, low, high, default):
    try:
        return max(low, min(high, int(float(value))))
    except (TypeError, ValueError):
        return default


def clean_settings(raw):
    raw = raw or {}
    seed = raw.get("seed")
    seed = None if seed in (None, "", -1, "-1") else _number(seed, 0, 2 ** 32 - 1, None)
    return {
        "profile": raw.get("profile") if raw.get("profile") in PROFILES else "personal",
        "mode": raw.get("mode") if raw.get("mode") in MODES else "fast",
        "duration": _number(raw.get("duration"), MIN_SECONDS, MAX_SECONDS, DEFAULT_SECONDS),
        "seed": seed,
        "keep_face": raw.get("keep_face") if raw.get("keep_face") in FACES else "auto",
    }


def motion_text(mode, seconds, prompt):
    """What generate_clip reads: a leading mode word and a length, then the motion."""
    return f"{mode} {int(seconds)}s {' '.join(str(prompt or '').split())}".strip()


def _folder(profile):
    home = roots()[profile]
    folder = home / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    while folder.exists():
        time.sleep(0.001)
        folder = home / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    return folder


def new_job(*, prompt="", settings=None, source=None, image_bytes=None, name=""):
    """A Video job. source {"type": latest|reference|gallery|studio|frame, "ref": ...}, or image_bytes for an upload."""
    settings = clean_settings(settings)
    profile = settings["profile"]
    prompt = " ".join(str(prompt or "").split())  # no length limit (Dec 10)
    source = source or {}
    if image_bytes:
        picture, auto, described = None, False, "Uploaded picture"
    else:
        picture, auto, described = resolve_source(profile, source.get("type"), source.get("ref"))
    identity = {"on": True, "off": False}.get(settings["keep_face"], auto)
    title = (" ".join(str(name or "").split()) or prompt or "Maeve video")[:80]
    folder = _folder(profile)
    try:
        studio._picture(image_bytes if image_bytes else picture.read_bytes(), folder / "start.png")
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    data = {"kind": "video", "title": title, "prompt": prompt, **settings, "identity": identity,
            "source": described, "studio": True, "estimate": estimate(settings["mode"], settings["duration"]),
            "state": "queued", "stage": "Waiting its turn", "progress": 0, "created": time.time(),
            "tags": studio.auto_tags("video", title, prompt)}
    job = VideoJob(folder, data, profile)
    job.save()
    return job


def again(job):
    """The same clip once more from the same start picture (a fixed seed stays fixed)."""
    data = job.data
    start = next((job.folder / name for name in ("start.png", "input/photo.png") if (job.folder / name).is_file()), None)
    if start is None:
        raise ValueError("That clip's start picture isn't there.")
    settings = {"profile": job.profile, "mode": data.get("mode", "fast"),
                "duration": data.get("duration") or round(data.get("length") or DEFAULT_SECONDS),
                "seed": data.get("seed"), "keep_face": "on" if data.get("identity") else "off"}
    return new_job(prompt=data.get("prompt", ""), settings=settings, image_bytes=start.read_bytes(),
                   name=data.get("title", "") if data.get("studio") else "")


def last_frame(job):
    """Write the clip's last frame to last-frame.png in its folder (the start of a longer take)."""
    from tools import maeve_video

    clip = job.folder / str(job.data.get("clip") or "")
    if not job.data.get("clip") or not clip.is_file():
        raise ValueError("That clip isn't finished.")
    target = job.folder / "last-frame.png"
    try:
        import maeve_watermark

        clean = maeve_watermark.clean(clip)  # continue from the clean clip, without the watermark
        subprocess.run([str(maeve_video.FFMPEG), "-nostdin", "-v", "error", "-y", "-sseof", "-1", "-i", str(clean),
                        "-map", "0:v:0", "-update", "1", "-pix_fmt", "rgb24", str(target)],
                       check=True, capture_output=True, text=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"Couldn't read the last frame. {error.stderr.strip()}") from error
    if not target.is_file():
        raise RuntimeError("Couldn't read the last frame.")
    return target


# ----- making the clip -----

def _clock(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds >= 60 else f"{seconds} s"


def make(job, update, cancelled, *, generate=None):
    """Run a Video job (called by maeve_studio3d.run_job, which holds the GPU). Returns job.json changes."""
    if generate is None:
        from tools import svi_pro_benchmark as svi

        generate = svi.generate_clip
    data = job.data
    expected = max(30, data.get("estimate") or estimate(data["mode"], data["duration"]))
    started = time.monotonic()
    shown = [0.0]

    def check():
        if cancelled():
            raise RuntimeError("Stopped.")
        now = time.monotonic()
        if now - shown[0] >= 2:
            shown[0] = now
            spent = now - started
            left = expected - spent
            update(stage=f"Making the video · about {_clock(left)} left" if left > 10 else "Making the video · nearly done",
                   progress=min(96, 4 + int(92 * spent / expected)))

    update(stage="Starting the video engine", progress=4)
    clip = generate(job.folder / "start.png", motion_text(data["mode"], data["duration"], data.get("prompt")), check,
                    output=job.folder, use_maeve_identity=bool(data.get("identity")), seed=data.get("seed"))
    import maeve_watermark

    maeve_watermark.mark_video(Path(clip))  # The user's watermark (Dec 12); the clean clip is archived
    info = _read(job.folder / "clip.json") or {}
    result = {"clip": Path(clip).name, "poster": info.get("poster", "poster.png"), "used_seed": info.get("seed"),
              "identity_lora": info.get("identity_lora"), "render_seconds": info.get("elapsed_seconds")}
    try:
        result["length"] = round(float(info["stream"]["duration"]), 1)
    except (KeyError, TypeError, ValueError):
        pass
    return result
