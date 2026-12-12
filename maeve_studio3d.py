"""Maeve Studio: 3D models, music and sound effects, and animated characters, all made on this PC, offline.

Models: text first becomes a concept picture with Maeve's own picture model (Krea, no identity adapter), then
Hunyuan3D 2 (runtime/hunyuan3d, its own Python and models, run as a separate process so the GPU is free again
afterwards) shapes and paints it. A model can also come from one picture, from several sides of the same object
(front plus left, back or right; Hunyuan3D-2mv), or be repainted from one of the user's saved picture styles. Blender
renders thumbnails and, when asked, tidies a model for games.

Music and sounds: ACE-Step 1.5 (runtime/audio/ACE-Step-1.5) writes music, with or without lyrics; AudioLDM 2 makes
sound effects. Animations: Make-It-Animatable gives a humanoid model a Mixamo skeleton, and the Mixamo moves already
on this PC (Mizamo Animations, read only) are put onto it (tools/rigging/rig.py).

Every result is a job folder (outputs/3d-studio, outputs/sound-studio, outputs/animation-studio) with a job.json that
also carries its tags, so the studio doubles as an asset library Maeve searches and reuses in games.

The studio page (assets/studio3d) is served on 127.0.0.1 in an Edge app window like the 3D view. Every API call
carries a per-run secret so no other page can start jobs. Maeve's agent calls make_model(), make_audio(),
animate() and find_assets() directly.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import base64
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlparse
import zipfile

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "assets/studio3d"
THREE = ROOT / "assets/viewer/vendor/three"
STUDIO = ROOT / "outputs/3d-studio"
SOUNDS = ROOT / "outputs/sound-studio"
ANIMATIONS = ROOT / "outputs/animation-studio"
PICTURES = ROOT / "outputs/picture-studio"  # the Pictures tab (maeve_picture_studio)
TRAINING = ROOT / "outputs/lora-training"  # the Train tab (maeve_lora_trainer, Dec 11)
HOMES = {"model": STUDIO, "sound": SOUNDS, "music": SOUNDS, "animation": ANIMATIONS, "picture": PICTURES,
         "training": TRAINING}  # the usual places; the user can send each kind elsewhere (maeve_outputs)
# Job kind -> (maeve_outputs kind, part). Training runs stay in outputs.
OUTPUT_PARTS = {"model": ("models", "studio"), "animation": ("models", "animations"), "sound": ("sounds", "studio"),
                "music": ("sounds", "studio"), "picture": ("pictures", "studio")}


def _home(kind):
    """Where a new job of this kind goes: the chosen folder, else outputs (or a folder a test put in HOMES)."""
    import maeve_outputs

    part = OUTPUT_PARTS.get(kind)
    if part is None or HOMES[kind] != maeve_outputs.default(*part):
        return HOMES[kind]
    return maeve_outputs.folder(*part)


def _homes(kind):
    """Every folder this kind of job was saved in, current first."""
    import maeve_outputs

    part = OUTPUT_PARTS.get(kind)
    if part is None or HOMES[kind] != maeve_outputs.default(*part):
        return [HOMES[kind]]
    return maeve_outputs.existing(*part) or [maeve_outputs.folder(*part)]


def _all_homes(kinds=None):
    found, seen = [], set()
    for kind in kinds or HOMES:
        for home in _homes(kind):
            key = os.path.normcase(os.path.abspath(home))
            if key not in seen:
                seen.add(key)
                found.append(Path(home))
    return found
TRASH = ".removed"
ENGINE = ROOT / "runtime/hunyuan3d"
PYTHON = ENGINE / "venv/Scripts/python.exe"
WORKER = ROOT / "tools/hunyuan3d/make3d.py"
MUSIC_ENGINE = ROOT / "runtime/audio/ACE-Step-1.5"
MUSIC_PYTHON = MUSIC_ENGINE / ".venv/Scripts/python.exe"
MUSIC_WORKER = ROOT / "tools/audio/make_music.py"
SOUND_MODEL = ROOT / "runtime/audio/models/audioldm2"
SOUND_WORKER = ROOT / "tools/audio/make_sound.py"
RIG_ENGINE = ROOT / "runtime/rigging"
RIG_PYTHON = RIG_ENGINE / "venv/Scripts/python.exe"
RIG_WORKER = ROOT / "tools/rigging/rig.py"
MIXAMO = ROOT / "Mizamo Animations"  # The user's Mixamo downloads; only read
MIXAMO_PACKS = RIG_ENGINE / "mixamo-packs"  # the .zip packs, unpacked once
BLENDER_SCRIPT = ROOT / "tools/studio3d_blender.py"
BROWSER_PROFILE = ROOT / "runtime/studio3d-browser"
FILE_NAME = re.compile(r"[\w][\w .()+-]*\.(glb|fbx|png|wav|ogg|flac|mp4)", re.I)
QUALITIES = ("fast", "balanced", "detailed", "hyper")
SIDES = ("left", "back", "right")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CONCEPT = ("{prompt}. A single object shown whole and centred, three-quarter view, plain pure white background, "
           "soft even studio lighting, no cast shadow, no text, no frame, crisp detailed 3D game asset concept art")
COMMON = set("a an the and or of with in on to for from at by into over under very some its it this that as is are "
             "be has have plus up down out low high".split())


def installed():
    return PYTHON.is_file() and WORKER.is_file() and (ENGINE / "models/tencent/Hunyuan3D-2mini").is_dir()


def engines():
    return {"model": installed(), "multiview": (ENGINE / "models/tencent/Hunyuan3D-2mv").is_dir(),
            "music": MUSIC_PYTHON.is_file() and (MUSIC_ENGINE / "checkpoints/acestep-v15-turbo").is_dir(),
            "sound": PYTHON.is_file() and SOUND_MODEL.is_dir(),
            "animation": RIG_PYTHON.is_file() and (RIG_ENGINE / "Make-It-Animatable/output/best/new").is_dir()
            and (RIG_ENGINE / "Make-It-Animatable/data/Mixamo/bones.fbx").is_file(),
            "picture": _pictures().installed(), "video": _video_ready(), "training": _trainer().ready()}


def _trainer():
    """The Train tab (maeve_lora_trainer): Krea 2 LoRAs trained from the user's pictures, offline."""
    import maeve_lora_trainer

    return maeve_lora_trainer


def _pictures():
    import maeve_picture_studio

    return maeve_picture_studio


def _videos():
    """The Video tab (maeve_video_studio): clips live in Maeve's own video folders, not under HOMES."""
    import maeve_video_studio

    return maeve_video_studio


def _video_ready():
    try:
        from tools import svi_pro_benchmark

        return svi_pro_benchmark.available()
    except Exception:  # noqa: BLE001  (a missing runtime only means the tab can't make clips)
        return False


def blender():
    bundled = sorted(ROOT.glob("runtime/blender/blender-*-windows-x64/blender.exe"))
    if bundled:
        return bundled[-1]
    found = sorted(Path(r"C:\Program Files\Blender Foundation").glob("Blender */blender.exe"))
    return found[-1] if found else None


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40] or "asset"


def auto_tags(kind, *texts):
    words = []
    for text in texts:
        for word in re.findall(r"[a-z][a-z'-]{2,}", str(text or "").lower()):
            word = word.strip("'-")
            if word not in COMMON and word not in words:
                words.append(word)
    return [kind] + words[:7]


def clean_tags(tags):
    if isinstance(tags, str):
        tags = tags.split(",")
    found = []
    for tag in tags or ():
        tag = re.sub(r"\s+", " ", str(tag).strip().lower())[:30]
        if tag and tag not in found:
            found.append(tag)
    return found[:16]


# ----- jobs -----

class Job:
    def __init__(self, folder, data):
        self.folder = Path(folder)
        self.data = data

    @classmethod
    def load(cls, folder):
        try:
            return cls(folder, json.loads((Path(folder) / "job.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None

    @property
    def id(self):
        return self.folder.name

    @property
    def kind(self):
        return self.data.get("kind", "model")

    def save(self, **changes):
        self.data.update(changes)
        (self.folder / "job.json").write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def files(self):
        return sorted(path.name for path in self.folder.iterdir() if path.is_file() and FILE_NAME.fullmatch(path.name))

    def view(self):
        files = {name: f"/files/{quote(self.id)}/{quote(name)}" for name in self.files()}
        data = dict(self.data)
        data.setdefault("kind", "model")
        data.setdefault("tags", auto_tags(data["kind"], data.get("title"), data.get("prompt")))
        return {"id": self.id, **data, "files": files}

    @property
    def best(self):
        """The main file: the model to use, the sound to play, or the rigged character."""
        for name in {"model": ("clean.glb", "model.glb", "shape.glb"), "sound": ("sound.wav",),
                     "music": ("music.ogg", "music.flac"), "animation": ("rigged.glb",),
                     "picture": tuple(self.data.get("pictures") or ()),
                     "video": tuple(name for name in (self.data.get("clip"),) if name),
                     "training": ("thumb.png",)}[self.kind]:
            if (self.folder / name).is_file():
                return self.folder / name
        return None

    @property
    def tags(self):
        return self.view()["tags"]


def all_jobs(kind=None):
    jobs = []
    for home in _all_homes([k for k in HOMES if kind in (None, k) or (kind == "audio" and k in ("sound", "music"))]):
        try:
            if home.is_dir():
                jobs += [Job.load(folder) for folder in home.iterdir()
                         if folder.is_dir() and not folder.name.startswith(".")]
        except OSError:  # a chosen drive that went away
            continue
    jobs = [job for job in jobs if job and (kind in (None, job.kind) or (kind == "audio" and job.kind in ("sound", "music")))]
    return sorted(jobs, key=lambda job: job.data.get("created", 0), reverse=True)


def find(job_id):
    job_id = re.sub(r"[^\w-]", "", str(job_id or ""))
    if job_id.startswith("vid-"):
        return _videos().find(job_id)
    for home in _all_homes():
        if job_id and (home / job_id / "job.json").is_file():
            return Job.load(home / job_id)
    return None


def _picture(data, path):
    from io import BytesIO

    from maeve_pictures import _pillow
    import maeve_watermark

    data = maeve_watermark.clean_bytes(data)  # a watermarked picture dropped in comes back clean (Dec 12)
    try:
        picture = _pillow()[0].open(BytesIO(data))
        picture.load()
        picture.save(path)
    except (OSError, ValueError) as error:
        raise ValueError("That picture couldn't be read. Try a PNG or JPG.") from error


def _new_folder(kind, title):
    folder = _home(kind) / f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(title)}"
    while folder.exists():
        folder = folder.with_name(folder.name + "-2")
    folder.mkdir(parents=True)
    return folder


def _start(folder, kind, title, **data):
    job = Job(folder, {"kind": kind, "title": title, **data, "state": "queued", "stage": "Waiting its turn",
                       "progress": 0, "created": time.time(),
                       "tags": auto_tags(kind, title, data.get("prompt"))})
    job.save()
    return job


def new_job(*, mode, prompt="", image_bytes=None, name="", quality="balanced", texture=True, views=None,
            source=None, style=None):
    """A 3D model job. mode: text, image, multiview (image_bytes is the front, views {side: bytes}) or repaint
    (source: a finished model job, style: a saved picture style name)."""
    if quality not in QUALITIES:
        raise ValueError(f"Quality is one of {', '.join(QUALITIES)}.")
    if mode == "text" and not prompt.strip():
        raise ValueError("Describe the model you want.")
    if mode in ("image", "multiview") and not image_bytes:
        raise ValueError("Choose a picture" + (" for the front." if mode == "multiview" else "."))
    if mode == "multiview" and not any((views or {}).get(side) for side in SIDES):
        raise ValueError("Add at least one more side (left, back or right), or use Image to 3D.")
    original = None
    if mode == "repaint":
        import maeve_styles

        original = find(source)
        if original is None or original.kind != "model" or original.data.get("state") != "done":
            raise ValueError("Pick a finished model to repaint.")
        if not maeve_styles.load(style or ""):
            raise ValueError("Pick one of your saved picture styles.")
        style = maeve_styles.load(style)["name"]
        base = original.data["title"]
        base = base if len(base) <= 50 else base[:50].rsplit(" ", 1)[0] + "…"
        name = name or f"{base} ({style} style)"
        prompt = original.data.get("prompt", "")
    title = (name or prompt or "Picture to 3D").strip()[:80]
    folder = _new_folder("model", title)
    try:
        if image_bytes:
            _picture(image_bytes, folder / "input.png")
        for side in SIDES:
            if mode == "multiview" and (views or {}).get(side):
                _picture(views[side], folder / f"{side}.png")
        if original is not None:
            source_picture = next(original.folder / name for name in ("concept.png", "input.png")
                                  if (original.folder / name).is_file())
            shutil.copyfile(source_picture, folder / "source.png")
            shutil.copyfile(original.folder / "shape.glb", folder / "shape.glb")
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    extra = {"source": original.id, "style": style} if original is not None else {}
    return _start(folder, "model", title, mode=mode, prompt=prompt.strip(), quality=quality, texture=bool(texture),
                  **extra)


def new_audio_job(*, kind, prompt, name="", seconds=None, lyrics="", bpm=0, takes=3):
    if kind not in ("sound", "music"):
        raise ValueError("Make a sound or music.")
    if not prompt.strip():
        raise ValueError("Describe the " + ("sound." if kind == "sound" else "music."))
    if kind == "sound":
        seconds = max(1.0, min(float(seconds or 4), 10.0))
        extra = {"takes": max(1, min(int(takes or 3), 4))}
    else:
        seconds = max(10.0, min(float(seconds or 60), 240.0))
        extra = {"lyrics": lyrics.strip()[:4000], "bpm": int(bpm or 0) or None}
    title = (name or prompt).strip()[:80]
    folder = _new_folder(kind, title)
    return _start(folder, kind, title, prompt=prompt.strip()[:500], seconds=seconds, **extra)


def moves():
    """The Mixamo moves on this PC: loose .fbx files and the packs (zips, unpacked once into runtime)."""
    found = []
    if MIXAMO.is_dir():
        for archive in sorted(MIXAMO.glob("*.zip")):
            target = MIXAMO_PACKS / _slug(archive.stem)
            if not target.is_dir():
                try:
                    with zipfile.ZipFile(archive) as pack:
                        for member in pack.namelist():
                            name = Path(member).name
                            if name.lower().endswith(".fbx") and FILE_NAME.fullmatch(name):
                                target.mkdir(parents=True, exist_ok=True)
                                (target / name).write_bytes(pack.read(member))
                except (OSError, zipfile.BadZipFile):
                    continue
            for path in sorted(target.glob("*.fbx")):
                found.append({"pack": archive.stem, "path": path})
        for path in sorted(MIXAMO.glob("*.fbx")):
            found.append({"pack": "Your moves", "path": path})
    listed = []
    for item in found:
        stem = item["path"].stem
        if stem.lower() in ("x bot", "y bot"):  # the packs' bare characters, not moves
            continue
        listed.append({"id": f"{_slug(item['pack'])}/{item['path'].name}", "name": stem[:1].upper() + stem[1:],
                       "pack": item["pack"], "path": item["path"]})
    return listed


def move_path(move_id):
    for move in moves():
        if move["id"] == move_id or move["name"].lower() == str(move_id).lower():
            return move["path"]
    return None


def new_animation_job(*, source=None, glb_bytes=None, picks=(), name="", in_place=True):
    model = None
    if source:
        model = find(source)
        if model is None or model.kind != "model" or model.best is None:
            raise ValueError("Pick a finished model to animate.")
    elif not glb_bytes:
        raise ValueError("Pick one of your models, or drop a .glb character.")
    chosen = []
    for pick in picks or ():
        path = move_path(pick)
        if path is None:
            raise ValueError(f"There's no move called {pick}.")
        chosen.append(pick)
    title = (name or (model.data["title"] if model else "Character")).strip()[:80]
    folder = _new_folder("animation", title)
    if model is not None:
        shutil.copyfile(model.best, folder / "character.glb")
        for picture in ("thumb.png",):
            if (model.folder / picture).is_file():
                shutil.copyfile(model.folder / picture, folder / "source-thumb.png")
    else:
        (folder / "character.glb").write_bytes(glb_bytes)
    names = ", ".join(Path(pick).stem for pick in chosen)
    return _start(folder, "animation", title, source=model.id if model else None, moves=chosen,
                  in_place=bool(in_place), prompt=names)


# ----- running jobs -----

def _hold_gpu(update, cancelled):
    import maeve

    update(state="waiting", stage="Waiting for Maeve to finish on the GPU", progress=1)
    while True:
        slot = maeve.inference_slot()
        try:
            slot.__enter__()
            return slot
        except RuntimeError:
            if cancelled():
                raise RuntimeError("Stopped.")
            time.sleep(2)


def _worker(job, command, *, update, cancelled, cwd, base=4, span=0.92):
    """Run one engine process, turning its JSON progress lines into job updates. Returns its final message."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    env.pop("PYTHONPATH", None)
    result = {}
    with (job.folder / "engine.log").open("w", encoding="utf-8") as log, subprocess.Popen(
            [str(part) for part in command], stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
            errors="replace", cwd=str(cwd), env=env, creationflags=NO_WINDOW) as process:
        for line in process.stdout:
            # engines (Blender above all) print their own text, sometimes on the same line as a progress message
            start = line.find('{"')
            try:
                message = json.loads(line[start:]) if start >= 0 else None
            except ValueError:
                message = None
            if not isinstance(message, dict):
                continue
            if cancelled():
                process.kill()
                raise RuntimeError("Stopped.")
            if "error" in message:
                raise RuntimeError(message["error"])
            if message.get("done"):
                result = message
            elif "stage" in message:
                update(stage=message["stage"], progress=int(base + message.get("progress", 0) * span))
        process.wait()
    if process.returncode != 0 or not result:
        raise RuntimeError("The engine stopped without finishing. See engine.log in the job folder.")
    return result


def _restyle(job, cancelled, update):
    """Redraw the model's picture in a saved style, with Maeve's picture model (as in her chat)."""
    import maeve
    import maeve_edits
    import maeve_styles

    style = maeve_styles.load(job.data["style"])
    with maeve.local_ollama():
        chat = lambda payload: maeve.request("/api/chat", payload, timeout=300)

        def check():
            if cancelled():
                raise RuntimeError("Stopped.")

        made = maeve_edits.restyle(chat, maeve.MODEL, job.folder / "source.png", style, job.folder / ".restyle",
                                   status=lambda text: update(stage=text.rstrip("…")),
                                   check_cancelled=check)
        maeve.release_ollama_gpu()
    shutil.copyfile(made, job.folder / "input.png")


def run_job(job, *, report=None, hold_slot=True, cancelled=None):
    """Make whatever the job asks for. report(job) is called on every change. With hold_slot False the caller
    already holds Maeve's GPU slot (her agent does). Returns the main file's path."""
    import maeve

    report = report or (lambda _job: None)
    cancelled = cancelled or (lambda: False)

    def update(**changes):
        job.save(**changes)
        report(job)

    kind = job.kind
    ready = engines()
    needed = {"model": "model", "sound": "sound", "music": "music", "animation": "animation", "picture": "picture",
              "video": "video", "training": "training"}[kind]
    if not ready[needed] or (job.data.get("mode") == "multiview" and not ready["multiview"]):
        update(state="failed", stage="Didn't finish", error=f"The {needed} engine isn't installed.")
        raise RuntimeError(job.data["error"])
    started = time.time()
    try:
        slot = _hold_gpu(update, cancelled) if hold_slot else None
        try:
            update(state="working", stage="Freeing the GPU", progress=2)
            maeve.release_ollama_gpu()
            if kind == "model":
                result = _make_model(job, update, cancelled)
            elif kind in ("sound", "music"):
                result = _make_audio(job, update, cancelled)
            elif kind == "picture":
                result = _pictures().make(job, update, cancelled)
            elif kind == "video":
                result = _videos().make(job, update, cancelled)
            elif kind == "training":
                result = _trainer().make(job, update, cancelled)
            else:
                result = _make_animation(job, update, cancelled)
        finally:
            if slot is not None:
                slot.__exit__(None, None, None)
        if kind in ("model", "animation"):
            update(stage="Rendering a preview", progress=97)
            blender_run(job.best, thumb=job.folder / "thumb.png")
        update(state="done", stage="Ready", progress=100, seconds=round(time.time() - started), error=None, **result)
        return job.best
    except Exception as error:  # noqa: BLE001  (every failure is shown on the job card)
        update(state="failed", stage="Didn't finish", error=str(error)[:600])
        raise


def _make_model(job, update, cancelled):
    import maeve

    mode = job.data["mode"]
    image = job.folder / "input.png"
    if mode == "text":
        update(stage="Drawing a concept picture", progress=4)
        drawn = maeve.generate_image(CONCEPT.format(prompt=job.data["prompt"].rstrip(".")),
                                     output_root=job.folder / ".concept", profile="professional",
                                     use_maeve_identity=False, size=(1024, 1024), check_cancelled=cancelled)
        shutil.copyfile(drawn, job.folder / "concept.png")
        image = job.folder / "concept.png"
    elif mode == "repaint":
        update(stage=f"Redrawing it in the {job.data['style']} style", progress=4)
        _restyle(job, cancelled, update)
    command = [PYTHON, WORKER, "--image", image, "--out", job.folder, "--quality", job.data["quality"],
               "--seed", secrets.randbelow(2 ** 31)]
    if not job.data["texture"] and mode != "repaint":
        command.append("--no-texture")
    if mode == "multiview":
        command += ["--views", json.dumps({side: str(job.folder / f"{side}.png") for side in SIDES
                                           if (job.folder / f"{side}.png").is_file()})]
    if mode == "repaint":
        command += ["--shape", job.folder / "shape.glb"]
    slow_start = mode in ("text", "repaint")
    result = _worker(job, command, update=update, cancelled=cancelled, cwd=ENGINE,
                     base=12 if slow_start else 4, span=0.85 if slow_start else 0.92)
    return {"faces": result.get("faces")}


def _make_audio(job, update, cancelled):
    out = job.folder
    if job.kind == "sound":
        command = [PYTHON, SOUND_WORKER, "--prompt", job.data["prompt"], "--duration", job.data["seconds"],
                   "--takes", job.data.get("takes", 3), "--out", out]
        result = _worker(job, command, update=update, cancelled=cancelled, cwd=ROOT)
    else:
        command = [MUSIC_PYTHON, MUSIC_WORKER, "--prompt", job.data["prompt"], "--duration", job.data["seconds"],
                   "--out", out]
        if job.data.get("lyrics"):
            command += ["--lyrics", job.data["lyrics"]]
        else:
            command.append("--instrumental")
        if job.data.get("bpm"):
            command += ["--bpm", job.data["bpm"]]
        result = _worker(job, command, update=update, cancelled=cancelled, cwd=MUSIC_ENGINE)
    return {"length": result.get("length"), **({"bpm": result["bpm"]} if result.get("bpm") else {}),
            **({"key": result["key"]} if result.get("key") else {})}


def _make_animation(job, update, cancelled):
    picks = [str(move_path(pick)) for pick in job.data.get("moves", []) if move_path(pick)]
    command = [RIG_PYTHON, RIG_WORKER, "--glb", job.folder / "character.glb", "--out", job.folder,
               "--anims", json.dumps(picks)]
    if job.data.get("in_place", True):
        command.append("--inplace")
    result = _worker(job, command, update=update, cancelled=cancelled, cwd=ROOT)
    return {"clips": [{"name": clip["name"], "glb": Path(clip["glb"]).name, "fbx": Path(clip["fbx"]).name}
                      for clip in result.get("animations", [])]}


def blender_run(model, *, thumb=None, clean=None, height=0.0, faces=0):
    tool = blender()
    if tool is None or model is None:
        return ""
    command = [str(tool), "--background", "--factory-startup", "--python", str(BLENDER_SCRIPT), "--",
               "--glb", str(model)]
    if thumb:
        command += ["--thumb", str(thumb)]
    if clean:
        command += ["--clean", str(clean), "--height", str(height), "--faces", str(faces)]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=600, creationflags=NO_WINDOW)
    notes = [line[7:] for line in done.stdout.splitlines() if line.startswith("MAEVE: ")]
    if done.returncode != 0 or (clean and not Path(clean).is_file()):
        raise RuntimeError("Blender couldn't finish: " + (done.stderr or done.stdout)[-800:])
    return "; ".join(notes)


def tidy(job, height=0.0, faces=0):
    """One object standing on the ground at the origin, merged doubles, fixed normals, optional height and face
    budget. Writes clean.glb next to the original and a new thumbnail."""
    source = job.folder / ("model.glb" if (job.folder / "model.glb").is_file() else "shape.glb")
    note = blender_run(source, clean=job.folder / "clean.glb", thumb=job.folder / "thumb.png",
                       height=float(height or 0), faces=int(faces or 0))
    job.save(cleaned=note)
    return job.folder / "clean.glb"


def pick_take(job, name):
    """Make one of a sound's other takes the main sound (the old main becomes that take)."""
    take = job.folder / name
    if job.kind != "sound" or not re.fullmatch(r"take\d\.wav", name) or not take.is_file():
        raise ValueError("That take isn't there.")
    main = job.folder / "sound.wav"
    swap = job.folder / ".swap.wav"
    main.replace(swap)
    take.replace(main)
    swap.replace(take)


def remove(job):
    """Move a job out of the studio (into <its folder>/.removed); nothing is deleted."""
    trash = job.folder.parent / TRASH
    trash.mkdir(parents=True, exist_ok=True)
    shutil.move(str(job.folder), str(trash / job.folder.name))


def recycle(job):
    """Send a job's folder to the Windows Recycle Bin (restorable from there), for the gallery's Delete."""
    folder = str(job.folder.resolve())
    script = ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory("
              "$env:MAEVE_RECYCLE, 'OnlyErrorDialogs', 'SendToRecycleBin')")
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                          text=True, timeout=120, env={**os.environ, "MAEVE_RECYCLE": folder},
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode or job.folder.exists():
        raise RuntimeError(f"Couldn't move {job.data.get('title') or job.id} to the Recycle Bin.")


def job_files(job):
    """The finished files a job would be saved as (every picture of a picture job)."""
    if job.kind == "picture":
        return [job.folder / name for name in job.data.get("pictures") or () if (job.folder / name).is_file()]
    return [job.best] if job.best and Path(job.best).is_file() else []


def save_to(jobs, folder):
    """Copy the finished files of some jobs into a folder; returns how many were copied."""
    target = Path(folder)
    if not target.is_dir():
        raise ValueError("That folder isn't there.")
    copied = 0
    for job in jobs:
        files = job_files(job)
        stem = re.sub(r"[^\w .()-]+", "", str(job.data.get("title") or job.id)).strip()[:60] or job.id
        for number, source in enumerate(files, 1):
            name = f"{stem}{f' {number}' if len(files) > 1 else ''}"
            out, extra = target / f"{name}{source.suffix}", 2
            while out.exists():
                out, extra = target / f"{name} ({extra}){source.suffix}", extra + 1
            shutil.copy2(source, out)
            copied += 1
    return copied


def pick_folder():
    """Ask for a folder with the normal Windows folder picker; '' when cancelled."""
    code = ("import tkinter as t, tkinter.filedialog as f; r = t.Tk(); r.withdraw(); r.attributes('-topmost', True); "
            "print(f.askdirectory(title='Save the selected pictures to...', mustexist=True) or '')")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600)
    return done.stdout.strip()


# ----- for Maeve's agent -----

def _run_for_agent(job, hold_slot, status, cancelled):
    last = [None]

    def report(changed):
        stage = changed.data.get("stage")
        if status is not None and stage != last[0]:
            last[0] = stage
            status(f"Studio: {stage}…")
        SERVICE.push(changed)

    SERVICE.push(job)
    return job, run_job(job, report=report, hold_slot=hold_slot, cancelled=cancelled)


def make_model(*, description=None, picture=None, quality="balanced", texture=True, name="", views=None,
               hold_slot=False, status=None, cancelled=None):
    """Make a model from words, a picture file, or a picture plus other sides ({side: path}); (job, glb path)."""
    if picture and views:
        job = new_job(mode="multiview", image_bytes=Path(picture).read_bytes(), prompt=description or "",
                      name=name or Path(picture).stem, quality=quality, texture=texture,
                      views={side: Path(path).read_bytes() for side, path in views.items() if side in SIDES and path})
    elif picture:
        job = new_job(mode="image", image_bytes=Path(picture).read_bytes(), prompt=description or "",
                      name=name or Path(picture).stem, quality=quality, texture=texture)
    else:
        job = new_job(mode="text", prompt=description or "", name=name, quality=quality, texture=texture)
    return _run_for_agent(job, hold_slot, status, cancelled)


def repaint_model(*, source, style, quality="balanced", name="", hold_slot=False, status=None, cancelled=None):
    job = new_job(mode="repaint", source=source, style=style, quality=quality, name=name)
    return _run_for_agent(job, hold_slot, status, cancelled)


def make_audio(*, kind, description, seconds=None, lyrics="", name="", hold_slot=False, status=None, cancelled=None):
    job = new_audio_job(kind=kind, prompt=description, seconds=seconds, lyrics=lyrics, name=name)
    return _run_for_agent(job, hold_slot, status, cancelled)


def animate(*, source=None, glb=None, picks=(), name="", in_place=True, hold_slot=False, status=None, cancelled=None):
    job = new_animation_job(source=source, glb_bytes=Path(glb).read_bytes() if glb else None, picks=picks, name=name,
                            in_place=in_place)
    return _run_for_agent(job, hold_slot, status, cancelled)


def find_assets(query="", kind=None, limit=20):
    """Finished studio assets whose title, description or tags match every word of the query, best first."""
    words = [word for word in re.findall(r"[a-z0-9']+", str(query or "").lower()) if word not in COMMON]
    scored = []
    for job in all_jobs(None if kind in (None, "", "any") else kind):
        if job.data.get("state") != "done":
            continue
        tags = job.tags
        text = " ".join([job.data.get("title", ""), job.data.get("prompt", ""), " ".join(tags)]).lower()
        if words and not all(word in text for word in words):
            continue
        score = sum(3 if word in tags else 1 for word in words) + job.data.get("created", 0) / 1e10
        scored.append((score, job))
    return [job for _, job in sorted(scored, key=lambda pair: pair[0], reverse=True)[:limit]]


# ----- the studio page and its server -----

class _Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.listeners = []
        self.server = None
        self.window = None
        self.secret = secrets.token_urlsafe(18)
        self.queue = queue.Queue()
        self.worker = None
        self.cancel = set()

    def start(self):
        with self.lock:
            if self.server is None:
                handler = partial(_Handler, directory=str(PAGE), service=self)
                self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
                self.server.daemon_threads = True
                threading.Thread(target=self.server.serve_forever, daemon=True, name="maeve-studio").start()
            if self.worker is None:
                self.worker = threading.Thread(target=self.work, daemon=True, name="maeve-studio-jobs")
                self.worker.start()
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
            [str(edge), f"--app={url}", "--window-size=1500,920", f"--user-data-dir={BROWSER_PROFILE}",
             "--no-first-run", "--no-default-browser-check", "--disable-sync",
             "--autoplay-policy=no-user-gesture-required"], creationflags=NO_WINDOW)
        return url

    def close(self):
        if self.window is not None and self.window.poll() is None:
            self.window.terminate()

    # events
    def listen(self):
        listener = queue.Queue()
        with self.lock:
            self.listeners.append(listener)
        return listener

    def forget(self, listener):
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def push(self, job):
        message = json.dumps({"type": "job", "job": job.view()})
        with self.lock:
            for listener in self.listeners:
                listener.put(message)

    # job queue
    def submit(self, job):
        self.push(job)
        self.queue.put(job)

    def work(self):
        while True:
            job = self.queue.get()
            if job.id in self.cancel:
                job.save(state="failed", stage="Stopped", error="Stopped before it started.")
                self.push(job)
                continue
            try:
                run_job(job, report=self.push, cancelled=lambda: job.id in self.cancel)
            except Exception:  # noqa: BLE001  (shown on the card)
                pass


SERVICE = _Service()


def _data_bytes(value, prefix="data:"):
    value = str(value or "")
    return base64.b64decode(value.split(",", 1)[1]) if value.startswith(prefix) and "," in value else None


class _Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".glb": "model/gltf-binary"}
    KINDS = {".glb": "model/gltf-binary", ".png": "image/png", ".wav": "audio/wav", ".ogg": "audio/ogg",
             ".flac": "audio/flac", ".fbx": "application/octet-stream", ".mp4": "video/mp4", ".jpg": "image/jpeg"}
    PRIVATE = ("picture", "video", "training")  # kinds a locked phone doesn't see (they hold Private Maeve's pictures)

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
        return secrets.compare_digest(query.get("key", [""])[0] or self.headers.get("X-Studio-Key", ""),
                                      self.service.secret)

    def _pictures_locked(self):
        """True for a phone whose Private Maeve is locked (the phone server says so); the PC page is never locked."""
        return self.headers.get("X-Studio-Pictures") == "locked"

    def _json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, kind):
        size = path.stat().st_size
        wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        if wanted and size and (wanted.group(1) or wanted.group(2)):  # video players (Safari above all) ask in parts
            first, last = wanted.groups()
            start, end = (int(first), min(int(last or size - 1), size - 1)) if first else (max(0, size - int(last)), size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with path.open("rb") as file:
                file.seek(start)
                data = file.read(end - start + 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            data = path.read_bytes()
            self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        route = urlparse(self.path).path
        if route.startswith("/three/"):
            target = (THREE / route[len("/three/"):]).resolve()
            if THREE.resolve() in target.parents and target.is_file():
                return self._file(target, "text/javascript")
            return self.send_error(404)
        if route.startswith(("/api/", "/files/")) and not self._allowed():
            return self.send_error(403)
        locked = self._pictures_locked()
        if route == "/api/jobs":
            jobs = all_jobs() + _videos().all_videos()
            return self._json({"jobs": [job.view() for job in jobs if not (locked and job.kind in self.PRIVATE)],
                               "pictures_locked": locked, "installed": installed(),
                               "engines": engines()})
        if route == "/api/moves":
            return self._json({"moves": [{key: move[key] for key in ("id", "name", "pack")} for move in moves()]})
        if route == "/api/styles":
            import maeve_styles

            return self._json({"styles": [style["name"] for style in maeve_styles.all_styles() if style.get("name")]})
        if route == "/api/train-options":
            if locked:
                return self._json({"error": "Unlock Private Maeve to train LoRAs.", "locked": True}, 403)
            return self._json(_trainer().options())
        if route == "/api/picture-options":
            if locked:
                return self._json({"error": "Unlock Private Maeve to use Pictures.", "locked": True}, 403)
            return self._json(_pictures().options())
        if route.startswith("/api/video-"):
            if locked:
                return self._json({"error": "Unlock Private Maeve to use Video.", "locked": True}, 403)
            query = {name: values[0] for name, values in parse_qs(urlparse(self.path).query).items()}
            try:
                if route == "/api/video-options":
                    return self._json(_videos().options())
                if route == "/api/video-sources":
                    return self._json({"sources": _videos().sources(query.get("profile", "personal"))})
                if route == "/api/video-thumb":
                    return self._file(_videos().thumb(query.get("profile", "personal"), query.get("type"),
                                                      query.get("ref", "")), "image/jpeg")
            except (OSError, ValueError) as error:
                return self._json({"error": str(error)[:300]}, 404)
            return self.send_error(404)
        if route == "/api/events":
            return self.events(hide_pictures=locked)
        if route.startswith("/files/"):
            parts = [unquote(part) for part in route.split("/")]
            if len(parts) == 4 and FILE_NAME.fullmatch(parts[3]):
                job = find(parts[2])
                if job is not None and locked and job.kind in self.PRIVATE:
                    return self.send_error(403)
                if job is not None and (job.folder / parts[3]).is_file():
                    path = job.folder / parts[3]
                    return self._file(path, self.KINDS.get(path.suffix.lower(), "application/octet-stream"))
            return self.send_error(404)
        return super().do_GET()

    def do_POST(self):
        route = urlparse(self.path).path
        if not self._allowed():
            return self.send_error(403)
        if route == "/api/lora-upload":  # a .safetensors file dropped on Pictures' "Add a LoRA" box (raw body)
            if self._pictures_locked():
                return self._json({"error": "Unlock Private Maeve to add LoRAs.", "locked": True}, 403)
            return self._lora_upload()
        length = min(int(self.headers.get("Content-Length") or 0), 400_000_000)  # Train: up to 80 pictures
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json({"error": "Bad request."}, 400)
        try:
            if self._pictures_locked() and (
                    route in ("/api/picture-preset", "/api/bulk", "/api/pick-folder", "/api/lora-install",
                              "/api/lora-cancel", "/api/lora-remove", "/api/character-portrait",
                              "/api/character-icon")
                    or (route == "/api/generate" and body.get("kind") in self.PRIVATE)
                    or getattr(find(body.get("id")), "kind", None) in self.PRIVATE):
                return self._json({"error": "Unlock Private Maeve to use Pictures and Video.", "locked": True}, 403)
            if route == "/api/generate":
                kind = body.get("kind", "model")
                if kind == "model":
                    views = {side: _data_bytes(body.get("views", {}).get(side), "data:image/") for side in SIDES}
                    job = new_job(mode=body.get("mode", "text"), prompt=str(body.get("prompt") or ""),
                                  image_bytes=_data_bytes(body.get("image"), "data:image/"),
                                  name=str(body.get("name") or ""), quality=body.get("quality", "balanced"),
                                  texture=bool(body.get("texture", True)), views=views,
                                  source=body.get("source"), style=body.get("style"))
                elif kind in ("sound", "music"):
                    job = new_audio_job(kind=kind, prompt=str(body.get("prompt") or ""),
                                        name=str(body.get("name") or ""), seconds=body.get("seconds"),
                                        lyrics=str(body.get("lyrics") or ""), bpm=body.get("bpm") or 0,
                                        takes=body.get("takes") or 3)
                elif kind == "picture":
                    job = _pictures().new_job(mode=body.get("mode", "text"), prompt=str(body.get("prompt") or ""),
                                              settings=body.get("settings") or {},
                                              image_bytes=_data_bytes(body.get("image"), "data:image/"),
                                              mask_bytes=_data_bytes(body.get("mask"), "data:image/"),
                                              scene_bytes=_data_bytes(body.get("scene"), "data:image/"),
                                              source=body.get("source"), picture=str(body.get("picture") or ""),
                                              name=str(body.get("name") or ""))
                elif kind == "video":
                    source = body.get("source") if isinstance(body.get("source"), dict) else {}
                    job = _videos().new_job(prompt=str(body.get("prompt") or ""), settings=body.get("settings") or {},
                                            source=source, image_bytes=_data_bytes(body.get("image"), "data:image/"),
                                            name=str(body.get("name") or ""))
                elif kind == "training":
                    pictures = [_data_bytes(item, "data:image/") for item in (body.get("pictures") or [])]
                    job = _trainer().new_job(name=str(body.get("name") or ""), kind=str(body.get("train_kind") or "character"),
                                             pictures=[item for item in pictures if item],
                                             level=str(body.get("level") or "normal"),
                                             preset=str(body.get("preset") or "auto"),
                                             trigger=str(body.get("trigger") or ""), notes=str(body.get("notes") or ""),
                                             strength=body.get("strength"))
                elif kind == "animation":
                    job = new_animation_job(source=body.get("source"), glb_bytes=_data_bytes(body.get("glb")),
                                            picks=[str(pick) for pick in body.get("moves") or []][:12],
                                            name=str(body.get("name") or ""), in_place=body.get("in_place", True))
                else:
                    return self._json({"error": "Unknown kind."}, 400)
                self.service.submit(job)
                return self._json({"job": job.view()})
            if route == "/api/picture-preset":
                if body.get("delete"):
                    _pictures().delete_preset(str(body.get("delete")))
                    return self._json({"presets": _pictures().presets()})
                preset = _pictures().save_preset(body.get("name"), body.get("settings") or {})
                return self._json({"preset": preset, "presets": _pictures().presets()})
            if route == "/api/character-portrait":  # draw (or redraw) a character's picker icon (Dec 12)
                job = _pictures().portrait_job(str(body.get("character") or ""), retry=bool(body.get("retry")))
                self.service.submit(job)
                return self._json({"job": job.view()})
            if route == "/api/character-icon":  # The user approved a portrait: it becomes the picker icon
                return self._json(_pictures().approve_icon(str(body.get("id") or ""), str(body.get("picture") or "")))
            if route in ("/api/lora-install", "/api/lora-cancel", "/api/lora-remove"):
                import maeve_lora_install as lora

                if route == "/api/lora-remove":
                    return self._json({"message": lora.remove(str(body.get("id") or ""))})
                upload = lora.INBOX / Path(str(body.get("file") or "")).name
                if not upload.name.endswith(".safetensors") or not upload.is_file():
                    return self._json({"error": "That upload is gone; drop the file again."}, 404)
                if route == "/api/lora-cancel":
                    upload.unlink(missing_ok=True)
                    return self._json({"ok": True})
                strength = body.get("strength")
                try:
                    result = lora.install(upload, mode=str(body.get("mode") or "slider"), name=str(body.get("name") or ""),
                                          strength=None if strength in (None, "") else float(strength),
                                          trigger=None if body.get("trigger") is None else str(body["trigger"]),
                                          recipe=str(body.get("recipe") or ""))
                except lora.LoraError as error:
                    return self._json({"error": str(error)}, 400)
                return self._json(result)
            if route == "/api/pick-folder":
                return self._json({"folder": pick_folder()})
            if route == "/api/bulk":
                jobs = [job for job in (find(i) for i in (body.get("ids") or [])[:500]) if job is not None]
                what = body.get("action")
                if what == "save":
                    return self._json({"copied": save_to(jobs, str(body.get("folder") or ""))})
                if what not in ("archive", "delete"):
                    return self._json({"error": "Unknown action."}, 400)
                gone = []
                for job in jobs:
                    if job.data.get("state") not in ("done", "failed"):
                        continue  # never pull a job out from under the worker
                    (remove if what == "archive" else recycle)(job)
                    gone.append(job.id)
                return self._json({"gone": gone})
            job = find(body.get("id"))
            if job is None:
                return self._json({"error": "That isn't in the studio any more."}, 404)
            action = body.get("action")
            if action == "tidy":
                tidy(job, body.get("height") or 0, body.get("faces") or 0)
                self.service.push(job)
            elif action == "tags":
                job.save(tags=clean_tags(body.get("tags")))
                self.service.push(job)
            elif action == "pick":
                pick_take(job, str(body.get("take") or ""))
                self.service.push(job)
            elif action == "show":
                from maeve_viewer import SERVICE as VIEW

                threading.Thread(target=VIEW.show_model, args=(job.best,), daemon=True).start()
            elif action == "folder":
                subprocess.Popen(["explorer", "/select,", str(job.best or job.folder)])
            elif action == "remove":
                remove(job)
            elif action == "stop":
                self.service.cancel.add(job.id)
            elif action == "lastframe":
                if job.kind != "video":
                    return self._json({"error": "Only clips have a last frame."}, 400)
                _videos().last_frame(job)
                return self._json({"file": f"/files/{quote(job.id)}/last-frame.png"})
            elif action == "again":
                again = self._again(job, body)
                self.service.submit(again)
                return self._json({"job": again.view()})
            else:
                return self._json({"error": "Unknown action."}, 400)
            return self._json({"ok": True})
        except Exception as error:  # noqa: BLE001  (always answer the page)
            return self._json({"error": str(error)[:400] or type(error).__name__}, 400)

    def _lora_upload(self):
        """Stream the dropped file into downloads/lora-inbox, then say what it is (nothing is installed yet)."""
        import re

        import maeve_lora_install as lora

        length = int(self.headers.get("Content-Length") or 0)
        name = re.sub(r"[^\w.+-]+", "_", Path(unquote(self.headers.get("X-File-Name") or "")).name)[:120]
        if not name.lower().endswith(".safetensors"):
            self.close_connection = True
            return self._json({"error": "Drop a .safetensors LoRA file."}, 400)
        if not 8 < length <= 12 * 1024 ** 3:
            self.close_connection = True
            return self._json({"error": "That file is empty or too big."}, 400)
        lora.INBOX.mkdir(parents=True, exist_ok=True)
        target = lora.INBOX / name
        partial = target.with_suffix(".partial")
        left = length
        try:
            with partial.open("wb") as file:
                while left:
                    chunk = self.rfile.read(min(left, 4 << 20))
                    if not chunk:
                        raise OSError("The upload stopped partway.")
                    file.write(chunk)
                    left -= len(chunk)
            partial.replace(target)
            info = lora.inspect(target)
            lora.check_usable(info)
        except (OSError, lora.LoraError) as error:
            partial.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            return self._json({"error": str(error)[:400]}, 400)
        info.pop("path", None)
        return self._json({"upload": target.name, "info": info})

    @staticmethod
    def _again(job, body):
        data = job.data
        if job.kind == "picture":
            return _pictures().again(job)
        if job.kind == "video":
            return _videos().again(job)
        if job.kind == "training":
            return _trainer().again(job)
        if job.kind in ("sound", "music"):
            return new_audio_job(kind=job.kind, prompt=data["prompt"], name=data["title"], seconds=data.get("seconds"),
                                 lyrics=data.get("lyrics", ""), bpm=data.get("bpm") or 0, takes=data.get("takes", 3))
        if job.kind == "animation":
            again = new_animation_job(glb_bytes=(job.folder / "character.glb").read_bytes(), picks=data.get("moves", []),
                                      name=data["title"], in_place=data.get("in_place", True))
            again.save(source=data.get("source"))
            return again
        read = lambda name: (job.folder / name).read_bytes() if (job.folder / name).is_file() else None
        if data.get("mode") == "repaint":
            return new_job(mode="repaint", source=data.get("source"), style=data.get("style"), name=data["title"],
                           quality=body.get("quality") or data["quality"])
        return new_job(mode=data["mode"], prompt=data.get("prompt", ""), image_bytes=read("input.png"),
                       name=data.get("title", ""), quality=body.get("quality") or data["quality"],
                       texture=data.get("texture", True), views={side: read(f"{side}.png") for side in SIDES})

    def events(self, hide_pictures=False):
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
                if message is not None and hide_pictures and json.loads(message).get("job", {}).get("kind") in self.PRIVATE:
                    continue
                self.wfile.write(b": keepalive\n\n" if message is None else f"data: {message}\n\n".encode())
                self.wfile.flush()
        except OSError:
            pass
        finally:
            self.service.forget(listener)
