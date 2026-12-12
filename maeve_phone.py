"""Maeve on your phone: a small private web app served from this PC.

The phone page is the same Maeve: her chats in both profiles (Secret behind a PIN), her pictures, your music and
her voice. Everything runs here on the PC (her models, the GPU, Whisper, Pocket TTS); the phone only shows results.

Private by design:
- It listens on 127.0.0.1 only. Tailscale Serve carries it to your phone over your own tailnet with HTTPS, so it is
  never on the open internet. "Home Wi-Fi" can also be turned on from the PC page if you want plain LAN access.
- Every request needs the phone's login (a code shown only on this PC). Private Maeve also needs her PIN.
- The PC page (/pair) only opens on this PC, with a key that lives in data/phone/settings.json.

Run: Start-MaevePhone.cmd, the Hub's "Phone" button, or python maeve_phone.py [--port 8765] [--open].
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import argparse
import dataclasses
from contextlib import ExitStack, closing
import hashlib
import hmac
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "assets/phone"
DATA = ROOT / "data/phone"
SETTINGS_FILE = DATA / "settings.json"
THUMBS = DATA / "thumbs"
UPLOADS = DATA / "uploads"
VOICE = DATA / "voice"
LOG = DATA / "phone.log"
DEFAULT_PORT = 8765
VERSION = "1.0"
PROFILES = ("professional", "personal")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: easy to type from the PC screen
SECRET_IDLE = 20 * 60  # Private Maeve locks again after this long without use
COOKIE = "maeve_phone"
MAX_UPLOAD = 25 * 1024 * 1024
MAX_AUDIO = 12 * 1024 * 1024
MAX_TRAIN = 160 * 1024 * 1024  # Studio Train: up to 80 pictures in one request (Dec 11)
MAX_LORA = 12 * 1024 ** 3  # a LoRA dropped on Studio Pictures from the phone (streamed to a temp file)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STATIC = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/app.css": "app.css",
          "/sw.js": "sw.js", "/manifest.webmanifest": "manifest.webmanifest", "/pair": "pair.html",
          "/pair.js": "pair.js", "/qrcode.js": "qrcode.js", "/icon-192.png": "icon-192.png",
          "/icon-512.png": "icon-512.png", "/apple-touch-icon.png": "apple-touch-icon.png",
          "/core.png": "core.png"}
# Maeve's own app windows that also open on the phone. Each runs its small server inside this process on 127.0.0.1;
# the phone reaches it at /<name>/ after signing in, and this server passes requests on with that server's key.
APPS = {"tales": ("maeve_tales", "X-Tales-Key"), "studio": ("maeve_studio3d", "X-Studio-Key")}
PASS_HEADERS = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition",
                "Last-Modified", "ETag")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".webmanifest": "application/manifest+json", ".png": "image/png",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".mp4": "video/mp4",
         ".wav": "audio/wav", ".gif": "image/gif"}


def log(message):
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as file:
            file.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message.rstrip() + "\n")
    except OSError:
        pass


# ----- settings, login and the Secret PIN -----

def new_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(12))


def pretty_code(code):
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Locked(Exception):
    """Private Maeve is asked for while she is locked on this phone."""


class Settings:
    """data/phone/settings.json: the login code, the PC page key, signed-in phones, the PIN hash and switches."""

    def __init__(self, path=SETTINGS_FILE):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.data = {}
        self.load()

    def load(self):
        with self.lock:
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.data = {}
            changed = False
            for name, make in (("code", new_code), ("admin", lambda: secrets.token_urlsafe(24))):
                if not self.data.get(name):
                    self.data[name] = make()
                    changed = True
            self.data.setdefault("sessions", {})
            self.data.setdefault("port", DEFAULT_PORT)
            self.data.setdefault("lan", False)
            self.data.setdefault("autostart", False)
            self.data.setdefault("pin", None)
            if changed:
                self.save()

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".json")
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(self.data, file, indent=2)
            os.replace(temporary, self.path)

    def get(self, name, default=None):
        with self.lock:
            return self.data.get(name, default)

    def set(self, name, value):
        with self.lock:
            self.data[name] = value
            self.save()

    # login
    def code_matches(self, typed):
        typed = re.sub(r"[^A-Z0-9]", "", (typed or "").upper())
        return bool(typed) and hmac.compare_digest(typed, self.get("code"))

    def new_session(self, label):
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.data["sessions"][_hash(token)] = {"created": int(time.time()), "seen": int(time.time()),
                                                   "label": label[:80]}
            self.save()
        return token

    def session(self, token):
        if not token:
            return None
        key = _hash(token)
        with self.lock:
            found = self.data["sessions"].get(key)
            if found is not None and time.time() - found.get("seen", 0) > 3600:
                found["seen"] = int(time.time())
                self.save()
        return key if found is not None else None

    def end_session(self, key):
        with self.lock:
            if self.data["sessions"].pop(key, None) is not None:
                self.save()

    def reset_code(self):
        """A new login code signs out every phone."""
        with self.lock:
            self.data["code"] = new_code()
            self.data["sessions"] = {}
            self.save()

    # the Secret PIN
    def set_pin(self, pin):
        pin = (pin or "").strip()
        if not re.fullmatch(r"\d{4,12}", pin):
            raise ValueError("Use 4 to 12 digits for the PIN.")
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()
        self.set("pin", {"salt": salt, "hash": digest})

    def pin_matches(self, pin):
        saved = self.get("pin")
        if not saved or not pin:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", str(pin).encode(), bytes.fromhex(saved["salt"]), 200_000).hex()
        return hmac.compare_digest(digest, saved["hash"])


class Throttle:
    """Slows down guessing: after `limit` misses in `window` seconds, refuse for `window` seconds."""

    def __init__(self, limit, window):
        self.limit, self.window = limit, window
        self.misses = []
        self.lock = threading.Lock()

    def blocked(self):
        with self.lock:
            now = time.time()
            self.misses = [moment for moment in self.misses if now - moment < self.window]
            return len(self.misses) >= self.limit

    def miss(self):
        with self.lock:
            self.misses.append(time.time())

    def clear(self):
        with self.lock:
            self.misses.clear()


# ----- Tailscale -----

def tailscale_exe():
    for candidate in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale/tailscale.exe",
                      shutil.which("tailscale")):
        try:
            if candidate and Path(candidate).is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def tailscale(*arguments, timeout=20):
    exe = tailscale_exe()
    if exe is None:
        raise RuntimeError("Tailscale isn't installed on this PC yet.")
    result = subprocess.run([exe, *arguments], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout, creationflags=NO_WINDOW)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def tailscale_serve(arguments, wait=20):
    """Run `tailscale serve ...`. When the tailnet still needs HTTPS/Serve switched on, Tailscale prints a
    login.tailscale.com link and waits: hand that link back right away (code None) and leave it waiting, so it
    finishes by itself once the link is approved."""
    exe = tailscale_exe()
    if exe is None:
        raise RuntimeError("Tailscale isn't installed on this PC yet.")
    process = subprocess.Popen([exe, *arguments], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    lines = []

    def read():
        for line in process.stdout:
            lines.append(line)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    deadline = time.time() + wait
    while time.time() < deadline:
        if process.poll() is not None:
            reader.join(2)
            return process.returncode, "".join(lines)
        if "login.tailscale.com" in "".join(lines):
            time.sleep(0.3)
            return None, "".join(lines)
        time.sleep(0.2)
    return None, "".join(lines)


def tailscale_info(port):
    """What the PC page shows: installed? signed in? this PC's private name? is Serve on for Maeve?"""
    info = {"installed": tailscale_exe() is not None, "running": False, "name": None, "serving": False,
            "url": None, "note": ""}
    if not info["installed"]:
        return info
    try:
        code, output = tailscale("status", "--json", timeout=8)
        status = json.loads(output[output.find("{"):]) if "{" in output else {}
        info["running"] = status.get("BackendState") == "Running"
        name = ((status.get("Self") or {}).get("DNSName") or "").rstrip(".")
        info["name"] = name or None
        if info["running"] and name:
            info["url"] = f"https://{name}/"
            code, output = tailscale("serve", "status", "--json", timeout=8)
            info["serving"] = f"127.0.0.1:{port}" in output or f"localhost:{port}" in output
        elif not info["running"]:
            info["note"] = "Open Tailscale on this PC and sign in."
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        info["note"] = f"Couldn't read Tailscale's status: {error}"
    return info


def lan_addresses():
    found = set()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = item[4][0]
            if ipaddress.ip_address(address).is_private and not address.startswith("127."):
                found.add(address)
    except OSError:
        pass
    return sorted(found)


def private_client(address):
    """Home network or tailnet only, even when Home Wi-Fi access is on."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return (ip.is_loopback or ip.is_private or ip.is_link_local
            or ip in ipaddress.ip_network("100.64.0.0/10") or ip in ipaddress.ip_network("fd7a:115c:a1e0::/48"))


# ----- Maeve herself -----

class Job:
    def __init__(self, profile):
        self.id = secrets.token_urlsafe(9)
        self.profile = profile
        self.events = []
        self.lock = threading.Lock()
        self.done = False
        self.cancel = threading.Event()
        self.approvals = {}
        self.finished_at = None
        self.partial = ""

    def add(self, kind, **values):
        with self.lock:
            self.events.append({"n": len(self.events), "type": kind, **values})

    def set_partial(self, text):
        # Her reply as it streams in: only the newest text is kept, the phone polls for it.
        self.partial = str(text)

    def since(self, number):
        with self.lock:
            return self.events[number:], self.done

    def approve(self, tool, description):
        """Called from Maeve's agent when she wants to run, write or edit something: the phone asks you."""
        ask = {"event": threading.Event(), "answer": False}
        number = secrets.token_hex(4)
        self.approvals[number] = ask
        self.add("approval", id=number, tool=tool, description=str(description)[:6000])
        deadline = time.time() + 600
        while not ask["event"].wait(0.25):
            if self.cancel.is_set() or time.time() > deadline:
                return False
        return ask["answer"]

    def answer(self, number, allowed):
        ask = self.approvals.pop(number, None)
        if ask is not None:
            ask["answer"] = bool(allowed)
            ask["event"].set()
            self.add("approved" if allowed else "denied", id=number)
        return ask is not None


class Maeve:
    """The phone's way into maeve.py: the same ChatSession, databases, picture folders and voice as the desktop."""

    def __init__(self, backend=None):
        if backend is None:
            import maeve as backend
        self.backend = backend
        self.server = ExitStack()
        self.sessions = {profile: backend.ChatSession(self.server, profile=profile) for profile in PROFILES}
        self.busy = threading.Lock()  # one reply at a time from the phone (her GPU lock covers the desktop app)
        self.jobs = {}
        self.recognizer = None
        self.voice_lock = threading.Lock()

    # databases and folders
    def database(self, profile):
        backend = self.backend
        return backend.open_database(backend.profile_database(profile), profile=profile)

    def media_roots(self, profile):
        # Every folder this profile's pictures and videos were saved in (The user can choose other drives).
        appearance = self.backend.maeve_appearance
        roots = [*appearance.image_roots_for(profile), *appearance.video_roots_for(profile)]
        return [Path(root).resolve() for root in roots]

    def media_url(self, profile, path):
        if not path:
            return None
        try:
            relative = Path(path).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            relative = Path(path).resolve().as_posix()  # saved in a folder the user chose outside MaeveAI
        return f"/media/{profile}/" + quote(relative)

    def media_file(self, profile, relative):
        import maeve_outputs

        path = (ROOT / unquote(relative)).resolve()
        if not path.is_file():
            path = (maeve_outputs.locate(path) or path).resolve()
        if path.suffix.lower() not in TYPES or not path.is_file():
            return None
        if not any(root == path or root in path.parents for root in self.media_roots(profile)):
            return None
        return path

    # chats
    def message(self, profile, user, reply):
        return {"user": user, "text": reply.text, "image": self.media_url(profile, reply.image),
                "video": self.media_url(profile, reply.video), "created": reply.created, "turn": reply.turn_id,
                "favorite": getattr(reply, "favorite", False)}

    def chats(self, profile):
        with closing(self.database(profile)) as db:
            rows = self.backend.list_conversations(db, "conversation")
        return [{"id": row[0], "title": row[1] or "New chat", "active": row[2], "pinned": bool(row[4]),
                 "hidden": bool(row[3])} for row in rows]

    def hide_chat(self, profile, conversation_id, hidden):
        with closing(self.database(profile)) as db:
            self.backend.set_conversation_hidden(db, int(conversation_id), bool(hidden), workspace="conversation")

    def delete_chat(self, profile, conversation_id):
        if self.busy.locked() and self.sessions[profile].conversation_id == int(conversation_id):
            raise RuntimeError("Wait for Maeve to finish answering in that chat first.")
        with closing(self.database(profile)) as db:
            exists = db.execute("SELECT 1 FROM conversations WHERE id = ? AND workspace = 'conversation'",
                                (int(conversation_id),)).fetchone()
            if not exists:
                raise ValueError("That chat is already gone.")
            self.backend.delete_conversation(db, int(conversation_id))
        if self.sessions[profile].conversation_id == int(conversation_id):
            self.sessions[profile].conversation_id = None

    def chat(self, profile, conversation_id):
        with closing(self.database(profile)) as db:
            return [self.message(profile, user, reply) for user, reply in
                    self.backend.turn_history(db, int(conversation_id), workspace="conversation")]

    def start(self, profile, conversation_id, text, attachment=None, style="", reference=None, motion=""):
        text = (text or "").strip()
        if not text and attachment is None:
            raise ValueError("Type a message first.")
        if not self.busy.acquire(blocking=False):
            raise RuntimeError("Maeve is still answering your last message.")
        job = Job(profile)
        self.jobs[job.id] = job
        for old in [key for key, value in self.jobs.items() if value.done and time.time() - value.finished_at > 900]:
            self.jobs.pop(old, None)
        threading.Thread(target=self._run, args=(job, conversation_id, text, attachment, style, reference, motion),
                         name="maeve-phone-reply", daemon=True).start()
        return job

    def _run(self, job, conversation_id, text, attachment, style="", reference=None, motion=""):
        backend = self.backend
        # The phone's Style picker works like the desktop's Style ▾ menu (a style typed in the message still wins).
        # Replies run one at a time here, and the desktop app is a separate process with its own setting.
        if hasattr(backend, "PICTURE_STYLE"):
            backend.PICTURE_STYLE["value"] = style
        session = self.sessions[job.profile]
        status = lambda message: job.add("status", text=str(message))  # noqa: E731
        try:
            with closing(self.database(job.profile)) as db:
                session.workspace = "conversation"
                if conversation_id:
                    exists = db.execute("SELECT 1 FROM conversations WHERE id = ? AND workspace = 'conversation'",
                                        (int(conversation_id),)).fetchone()
                    session.conversation_id = int(conversation_id) if exists else None
                else:
                    session.conversation_id = None
                command = text.partition(" ")[0]
                user = text
                options = dict(cancelled=job.cancel.is_set)
                if attachment is not None and reference:
                    # Private Maeve's "Recreate with Maeve" (and "…and animate"), same as on the PC: the message is
                    # the photo direction, and motion is the optional video direction.
                    user, reply = session.recreate_reference(db, attachment, text, status, video=reference == "video",
                                                             motion=motion, **options)
                elif attachment is not None:
                    # A photo from the phone goes the same way as one dropped on the desktop chat.
                    if backend.agent_mode() != "off":
                        user, reply = session.act_on_files(
                            db, [attachment], text, status, on_partial=lambda part: job.set_partial(part),
                            on_activity=lambda part: job.add("activity", text=str(part)), approve=job.approve,
                            **options)
                    else:
                        user, reply = session.inspect_files(db, [attachment], text, status, **options)
                elif command.casefold() == "/archives":
                    question = text.partition(" ")[2].strip()
                    if not question:
                        raise ValueError("Type a question after /archives.")
                    reply = session.answer_archives(db, question, status, **options)
                elif command == "/video":
                    reply = session.make_video(db, text, status, **options)
                elif command.casefold() == "/earlier":
                    job.add("notice", text=backend.earlier_answers(db, session.conversation_id))
                    return
                elif text.startswith("/") and command not in ("/image", "/agent"):
                    job.add("notice", text=backend.handle_command(db, text))
                    return
                else:
                    try:
                        reply = session.reply(
                            db, text, status, explicit_image=command == "/image",
                            on_partial=lambda part: job.set_partial(part),
                            on_activity=lambda part: job.add("activity", text=str(part)), approve=job.approve,
                            **options)
                    except backend.ReplyCancelled:
                        job.add("notice", text="Stopped.")
                        return
                if session.last_turn_id and getattr(reply, "turn_id", None) is None:
                    reply = dataclasses.replace(reply, turn_id=session.last_turn_id)
                job.add("reply", conversation=session.conversation_id,
                        message=self.message(job.profile, user, reply))
        except Exception as error:  # noqa: BLE001 - every failure reaches the phone as a message
            log(traceback.format_exc())
            text = str(error) or error.__class__.__name__
            if "already using the GPU" in text:
                text = "Maeve is busy with something on the PC right now. Try again when it finishes."
            job.add("error", text=text)
        finally:
            job.done = True
            job.finished_at = time.time()
            job.add("done")
            self.busy.release()

    # pictures
    def gallery(self, profile, offset=0, limit=60):
        import maeve_qol

        pictures = maeve_qol.gallery_pictures(self.backend.profile_database(profile), self.backend, profile,
                                              limit=offset + limit + 1)
        rows = []
        for picture in pictures[offset:offset + limit]:
            url = self.media_url(profile, picture.path)
            if url:
                rows.append({"url": url, "thumb": url + "?thumb=1", "title": picture.title, "chat":
                             picture.conversation_id, "created": picture.created, "style": picture.style,
                             "name": picture.path.name})
        return {"pictures": rows, "more": len(pictures) > offset + limit}

    @staticmethod
    def thumbnail(path, side=480):
        THUMBS.mkdir(parents=True, exist_ok=True)
        stat = path.stat()
        target = THUMBS / (hashlib.sha1(f"{path}|{stat.st_mtime_ns}|{side}".encode()).hexdigest() + ".jpg")
        if not target.is_file():
            from PIL import Image

            with Image.open(path) as image:
                image.thumbnail((side, side))
                image.convert("RGB").save(target, "JPEG", quality=82, optimize=True)
        return target

    # voice
    def transcribe(self, audio):
        """Your recorded voice note (webm/ogg/mp4 from the phone) to text with her local Whisper."""
        from tools import maeve_stt

        with self.voice_lock:
            if self.recognizer is None:
                self.recognizer = maeve_stt.VoiceRecognizer()
            np, av = self.recognizer._local_audio()
            samples = []
            with av.open(io.BytesIO(audio)) as container:
                resampler = av.AudioResampler(format="s16", layout="mono", rate=16_000)
                for frame in container.decode(audio=0):
                    for piece in resampler.resample(frame):
                        samples.append(piece.to_ndarray().reshape(-1))
                for piece in resampler.resample(None):
                    samples.append(piece.to_ndarray().reshape(-1))
            if not samples:
                return ""
            signal = np.concatenate(samples).astype(np.float32) / 32768.0
            return self.recognizer._transcribe(signal, threading.Event())

    def speak(self, profile, text):
        """Her reply as a WAV in her own voice for this profile: her GPU voice on the PC (Pocket as fallback)."""
        from tools import maeve_voice_gpu, maeve_voice_playback, pocket_speech
        from tools.maeve_voice_profiles import GPU_PRESET, pocket_preset

        text = re.sub(r"\n\n\[Tools used:.*", "", text or "", flags=re.S)
        text = re.sub(r"[*`#_>]+|^\s*[-•]\s+", "", text, flags=re.M).strip()[:2500]
        if not text:
            raise ValueError("There's nothing to read aloud.")
        with closing(self.database(profile)) as db:
            preset = self.backend.voice_preset(db)
        gpu = preset == GPU_PRESET and maeve_voice_gpu.installed()
        if not gpu and (preset == "zira" or not pocket_speech.executable()):
            raise RuntimeError("Her Pocket TTS voice isn't installed on the PC.")
        VOICE.mkdir(parents=True, exist_ok=True)
        # The engine is part of the name, so replies cached in an older engine's voice are not replayed.
        engine = maeve_voice_gpu.active_engine() if gpu else ""
        target = VOICE / (hashlib.sha1(f"{preset}|{engine}|{text}".encode()).hexdigest() + ".wav")
        if not target.is_file():
            with self.voice_lock:
                partial = target.with_suffix(".part.wav")
                if gpu:
                    # Same engines and fallback chain as the desktop: Qwen small, Chatterbox Turbo, Pocket, Windows.
                    if not maeve_voice_playback.render_wave(text, preset, partial, threading.Event()):
                        raise RuntimeError("Her voice produced no audio.")
                else:
                    pocket_speech.render(text, pocket_preset(preset), partial)
                os.replace(partial, target)
        old = sorted(VOICE.glob("*.wav"), key=lambda item: item.stat().st_mtime)
        for stale in old[:-40]:
            try:
                stale.unlink()
            except OSError:
                pass
        return target


# ----- the web server -----

class PhoneServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows it would let a second copy share the port

    def __init__(self, address, settings, maeve):
        self.settings = settings
        self.maeve = maeve
        self.unlocked = {}  # session key -> Private Maeve unlocked until (seconds)
        self.login_throttle = Throttle(8, 600)
        self.pin_throttle = Throttle(5, 300)
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "MaevePhone/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    # plumbing
    @property
    def route(self):
        return urlparse(self.path).path

    @property
    def query(self):
        return {key: values[0] for key, values in parse_qs(urlparse(self.path).query).items()}

    def send(self, status, body=b"", kind="application/json", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if "Cache-Control" not in dict(headers):
            self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data, status=200, headers=()):
        self.send(status, json.dumps(data).encode("utf-8"), headers=headers)

    def fail(self, status, message):
        self.json({"error": message}, status)

    def body(self, limit=1024 * 1024):
        if len(self._body) > limit:
            raise ValueError("That's too big to send.")
        return self._body

    def body_json(self):
        try:
            return json.loads(self.body() or b"{}")
        except ValueError:
            return {}

    def send_file(self, path, kind=None, cache="private, max-age=86400"):
        kind = kind or TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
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
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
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
        except (OSError, ConnectionError):
            pass

    # who is asking
    def forwarded(self):
        return any(self.headers.get(name) for name in ("X-Forwarded-For", "Tailscale-User-Login", "Forwarded",
                                                        "X-Forwarded-Host"))

    def on_this_pc(self):
        return ipaddress.ip_address(self.client_address[0].split("%")[0]).is_loopback and not self.forwarded()

    def secure(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host.endswith(".ts.net") or self.headers.get("X-Forwarded-Proto") == "https"

    def session(self):
        jar = cookies.SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie") or "")
        except cookies.CookieError:
            return None
        token = jar[COOKIE].value if COOKIE in jar else self.headers.get("X-Maeve-Session")
        return self.server.settings.session(token)

    def unlocked(self, key):
        until = self.server.unlocked.get(key, 0)
        if until > time.time():
            self.server.unlocked[key] = time.time() + SECRET_IDLE
            return True
        self.server.unlocked.pop(key, None)
        return False

    def profile(self, key, value):
        profile = "professional"  # JaegerAI has one profile; the PIN only guards private pictures
        if profile == "personal" and not self.unlocked(key):
            raise Locked("Private Maeve is locked.")
        return profile

    def admin(self):
        given = self.query.get("admin") or self.headers.get("X-Maeve-Admin") or ""
        return self.on_this_pc() and hmac.compare_digest(given, self.server.settings.get("admin"))

    # routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.get()
        except Locked as error:
            self.fail(403, str(error))
        except (ConnectionError, TimeoutError):
            pass
        except Exception as error:  # noqa: BLE001
            log(traceback.format_exc())
            self.fail(500, str(error) or "Something went wrong on the PC.")

    def do_POST(self):
        # Always read the whole body first, so a kept-alive connection never mistakes leftovers for a request.
        length = int(self.headers.get("Content-Length") or 0)
        lora_upload = urlparse(self.path).path == "/studio/api/lora-upload"  # Studio's "Add a LoRA" (big files)
        if lora_upload and self.session() is None:
            self.close_connection = True
            return self.fail(401, "Sign in first.")
        # Studio Train sends its pictures in one request (Dec 11): allowed bigger, once signed in
        big_studio = urlparse(self.path).path == "/studio/api/generate" and length > max(MAX_UPLOAD, MAX_AUDIO)
        if big_studio and self.session() is None:
            self.close_connection = True
            return self.fail(401, "Sign in first.")
        if length > (MAX_LORA if lora_upload else MAX_TRAIN if big_studio else max(MAX_UPLOAD, MAX_AUDIO)):
            self.close_connection = True
            return self.fail(413, "That's too big to send.")
        if lora_upload:  # spooled to disk, not held in memory
            self._body = tempfile.TemporaryFile()
            left = length
            while left:
                chunk = self.rfile.read(min(left, 4 << 20))
                if not chunk:
                    self.close_connection = True
                    return self.fail(400, "The upload stopped partway.")
                self._body.write(chunk)
                left -= len(chunk)
            self._body.seek(0)
        else:
            self._body = self.rfile.read(length) if length > 0 else b""
        try:
            self.post()
        except Locked as error:
            self.fail(403, str(error))
        except ValueError as error:
            self.fail(400, str(error))
        except RuntimeError as error:
            self.fail(409, str(error))
        except (ConnectionError, TimeoutError):
            pass
        except Exception as error:  # noqa: BLE001
            log(traceback.format_exc())
            self.fail(500, str(error) or "Something went wrong on the PC.")

    def get(self):
        route = self.route
        if route in STATIC:
            if route == "/pair" and not self.admin():
                return self.send(403, b"This page only opens on Maeve's PC, from the Hub's Phone button.",
                                 "text/plain; charset=utf-8")
            path = PAGE / STATIC[route]
            if not path.is_file():
                return self.fail(404, "Missing page file.")
            return self.send_file(path, cache="no-cache")
        if route == "/api/ping":
            return self.json({"maeve_phone": True, "version": VERSION})
        if route.startswith("/api/admin/"):
            if not self.admin():
                return self.fail(403, "PC only.")
            return self.admin_get(route)
        key = self.session()
        if route == "/api/me":
            settings = self.server.settings
            return self.json({"signed_in": key is not None, "pin_set": bool(settings.get("pin")),
                              "unlocked": bool(key) and self.unlocked(key), "version": VERSION})
        if app := self.app_for(route):
            return self.pass_to_app(key, *app)
        if key is None:
            return self.fail(401, "Sign in first.")
        maeve = self.server.maeve
        query = self.query
        if route == "/api/chats":
            return self.json({"chats": maeve.chats(self.profile(key, query.get("profile")))})
        if route == "/api/chat":
            return self.json({"messages": maeve.chat(self.profile(key, query.get("profile")), query.get("id", 0))})
        if route == "/api/job":
            job = maeve.jobs.get(query.get("id", ""))
            if job is None:
                return self.fail(404, "That reply is gone.")
            self.profile(key, job.profile)
            events, done = job.since(int(query.get("since", 0)))
            return self.json({"events": events, "done": done, "partial": job.partial})
        if route == "/api/styles":
            import maeve_styles

            return self.json({"styles": [{"name": style["name"], "lora": bool(style.get("lora") or style.get("preset"))}
                                         for style in maeve_styles.all_styles() if style.get("name")]})
        if route == "/api/gallery":
            profile = self.profile(key, query.get("profile"))
            return self.json(maeve.gallery(profile, int(query.get("offset", 0)), min(120, int(query.get("limit", 60)))))
        if route.startswith("/media/"):
            _, _, profile, relative = route.split("/", 3)
            profile = self.profile(key, profile)
            path = maeve.media_file(profile, relative)
            if path is None:
                return self.fail(404, "Not found.")
            if query.get("thumb") and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                return self.send_file(maeve.thumbnail(path), "image/jpeg")
            return self.send_file(path)
        if route == "/api/portrait":
            profile = self.profile(key, query.get("profile"))
            path = Path(self.server.maeve.backend.maeve_appearance.portrait_for(profile))
            return self.send_file(path) if path.is_file() else self.send_file(PAGE / "core.png")
        if route.startswith("/voice/"):
            path = VOICE / Path(route).name
            if re.fullmatch(r"[0-9a-f]{40}\.wav", path.name) and path.is_file():
                return self.send_file(path, "audio/wav")
            return self.fail(404, "Not found.")
        if route == "/api/music/library" or route.startswith("/music/") or route.startswith("/api/music/"):
            return self.music(key, route, query)
        return self.fail(404, "Not found.")

    def post(self):
        route = self.route
        settings = self.server.settings
        if route == "/api/login":
            if self.server.login_throttle.blocked():
                return self.fail(429, "Too many wrong codes. Wait 10 minutes and try again.")
            if not settings.code_matches(self.body_json().get("code")):
                self.server.login_throttle.miss()
                return self.fail(403, "That code doesn't match. Check the Phone page on your PC.")
            self.server.login_throttle.clear()
            token = settings.new_session((self.headers.get("User-Agent") or "phone")[:80])
            flags = "; Secure" if self.secure() else ""
            cookie = f"{COOKIE}={token}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax{flags}"
            log(f"Phone signed in from {self.client_address[0]}")
            return self.json({"ok": True, "session": token}, headers=[("Set-Cookie", cookie)])
        if route.startswith("/api/admin/"):
            if not self.admin():
                return self.fail(403, "PC only.")
            return self.admin_post(route)
        key = self.session()
        if app := self.app_for(route):
            return self.pass_to_app(key, *app)
        if key is None:
            return self.fail(401, "Sign in first.")
        maeve = self.server.maeve
        if route == "/api/logout":
            settings.end_session(key)
            return self.json({"ok": True}, headers=[("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0")])
        if route == "/api/unlock":
            if not settings.get("pin"):
                return self.fail(409, "Set a Secret PIN on your PC first (Hub > Phone).")
            if self.server.pin_throttle.blocked():
                return self.fail(429, "Too many wrong PINs. Wait 5 minutes.")
            if not settings.pin_matches(str(self.body_json().get("pin", ""))):
                self.server.pin_throttle.miss()
                return self.fail(403, "Wrong PIN.")
            self.server.pin_throttle.clear()
            self.server.unlocked[key] = time.time() + SECRET_IDLE
            return self.json({"ok": True})
        if route == "/api/lock":
            self.server.unlocked.pop(key, None)
            return self.json({"ok": True})
        if route == "/api/send":
            data = self.body_json()
            profile = self.profile(key, data.get("profile"))
            attachment = None
            if data.get("upload"):
                attachment = UPLOADS / Path(str(data["upload"])).name
                if not re.fullmatch(r"[A-Za-z0-9_-]+\.(jpg|png|webp)", attachment.name) or not attachment.is_file():
                    raise ValueError("That photo upload expired. Attach it again.")
            reference = data.get("reference") if data.get("reference") in ("photo", "video") else None
            if reference and (attachment is None or profile != "personal"):
                raise ValueError("Recreating a reference works with Private Maeve and an attached photo.")
            job = maeve.start(profile, data.get("conversation"), str(data.get("text", ""))[:24000], attachment,
                              style=str(data.get("style") or "")[:80], reference=reference,
                              motion=str(data.get("motion") or "")[:3000])
            return self.json({"job": job.id})
        if route in ("/api/chat/hide", "/api/chat/delete"):
            data = self.body_json()
            profile = self.profile(key, data.get("profile"))
            if route.endswith("hide"):
                maeve.hide_chat(profile, data.get("id"), data.get("hidden", True))
            else:
                maeve.delete_chat(profile, data.get("id"))
            return self.json({"ok": True})
        if route == "/api/cancel":
            job = maeve.jobs.get(self.body_json().get("job", ""))
            if job is not None:
                job.cancel.set()
            return self.json({"ok": True})
        if route == "/api/approve":
            data = self.body_json()
            job = maeve.jobs.get(data.get("job", ""))
            if job is None or not job.answer(str(data.get("id")), data.get("allow")):
                return self.fail(404, "That question already closed.")
            return self.json({"ok": True})
        if route == "/api/upload":
            kind = (self.headers.get("Content-Type") or "").split(";")[0]
            suffix = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(kind)
            if suffix is None:
                raise ValueError("Send a JPEG, PNG or WebP photo.")
            data = self.body(MAX_UPLOAD)
            UPLOADS.mkdir(parents=True, exist_ok=True)
            for stale in UPLOADS.glob("*"):
                if time.time() - stale.stat().st_mtime > 7 * 86400:
                    try:
                        stale.unlink()
                    except OSError:
                        pass
            name = time.strftime("phone-%Y%m%d-%H%M%S-") + secrets.token_hex(3) + suffix
            (UPLOADS / name).write_bytes(data)
            return self.json({"upload": name})
        if route == "/api/transcribe":
            text = maeve.transcribe(self.body(MAX_AUDIO))
            return self.json({"text": text})
        if route == "/api/speak":
            data = self.body_json()
            path = maeve.speak(self.profile(key, data.get("profile")), str(data.get("text", "")))
            return self.json({"url": "/voice/" + path.name})
        return self.fail(404, "Not found.")

    # music: your library on the PC, streamed to the phone
    def music(self, key, route, query):
        import maeve_music

        private = not self.unlocked(key)
        with closing(maeve_music.connect()) as db:
            if route == "/api/music/library":
                data = maeve_music.library(db, private)
                return self.json({"albums": data["albums"], "tracks": data["tracks"],
                                  "playlists": data["playlists"]})
            parts = [unquote(part) for part in route.split("/")]
            if len(parts) == 4 and parts[1:3] == ["music", "track"] and parts[3].isdigit():
                row = db.execute("SELECT path FROM tracks WHERE id = ?", (int(parts[3]),)).fetchone()
                path = Path(row["path"]) if row else None
                if path and path.is_file():
                    return self.send_file(path, maeve_music.AUDIO.get(path.suffix.lower()))
            if len(parts) == 5 and parts[1:4] == ["api", "music", "lyrics"] and parts[4].isdigit():
                return self.json(maeve_music.track_lyrics(db, int(parts[4])))
            if len(parts) == 4 and parts[1:3] == ["music", "art"] and re.fullmatch(r"\d+\.\w+", parts[3]):
                path = maeve_music.ART / parts[3]
                if path.is_file():
                    return self.send_file(path)
            if len(parts) >= 5 and parts[1:3] == ["music", "maeve"] and parts[3].isdigit():
                folder = (maeve_music.COVERS / parts[3]).resolve()
                path = (folder / "/".join(parts[4:])).resolve()
                if folder in path.parents and path.is_file() and path.suffix.lower() in maeve_music.IMAGES:
                    return self.send_file(path)
        return self.fail(404, "Not found.")

    # Tales and Studio on the phone
    @staticmethod
    def app_for(route):
        """("tales", "/rest/of/path") for /tales/..., or None."""
        parts = route.split("/", 2)
        if len(parts) >= 2 and parts[1] in APPS:
            return parts[1], "/" + (parts[2] if len(parts) > 2 else "")
        return None

    def pass_to_app(self, key, name, path):
        """Hand the request to Tales or Studio (started here on first use) and stream its answer back."""
        import http.client
        import importlib

        if key is None:  # not signed in: pages go to the sign-in screen, calls get the usual answer
            if path in ("/", "/index.html") and self.command in ("GET", "HEAD"):
                return self.send(302, headers=[("Location", "/")])
            return self.fail(401, "Sign in first.")
        if path == "/" and not self.route.endswith("/"):
            return self.send(302, headers=[("Location", f"/{name}/")])
        module_name, key_header = APPS[name]
        service = importlib.import_module(module_name).SERVICE
        service.start()
        query = urlparse(self.path).query
        target = path + (f"?{query}" if query else "")
        headers = {key_header: service.secret}
        if name == "studio":
            # The Pictures tab holds Private Maeve's pictures, so on the phone it follows the Secret PIN lock.
            headers["X-Studio-Pictures"] = "open" if self.unlocked(key) else "locked"
        for header in ("Content-Type", "Range", "Accept", "X-File-Name"):
            if self.headers.get(header):
                headers[header] = self.headers[header]
        body = self._body if self.command == "POST" else None
        if body is not None and not isinstance(body, bytes):  # a spooled LoRA upload: say its size up front
            headers["Content-Length"] = str(os.fstat(body.fileno()).st_size)
        connection = http.client.HTTPConnection("127.0.0.1", service.server.server_port, timeout=600)
        try:
            connection.request(self.command, target, body=body, headers=headers)
            answer = connection.getresponse()
            streaming = (answer.getheader("Content-Type") or "").startswith("text/event-stream")
            self.send_response(answer.status)
            for header in PASS_HEADERS:
                if value := answer.getheader(header):
                    self.send_header(header, value)
            self.send_header("Cache-Control", "no-store" if streaming else "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if streaming or answer.getheader("Content-Length") is None:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if self.command == "HEAD":
                return None
            if streaming:
                connection.sock.settimeout(None)  # Tales/Studio send a keepalive every 15 s
            while True:
                chunk = answer.read1(65536) if streaming else answer.read(1 << 20)
                if not chunk:
                    break
                self.wfile.write(chunk)
                if streaming:
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            connection.close()
        return None

    # the PC page
    def admin_info(self):
        settings = self.server.settings
        port = self.server.server_address[1]
        info = tailscale_info(port)
        code = settings.get("code")
        lan = [f"http://{address}:{port}/" for address in lan_addresses()] if settings.get("lan") else []
        return {"code": pretty_code(code), "raw_code": code, "port": port, "tailscale": info, "lan": settings.get("lan"),
                "lan_urls": lan, "autostart": settings.get("autostart"), "pin_set": bool(settings.get("pin")),
                "phones": len(settings.get("sessions") or {}),
                "restart_needed": bool(settings.get("lan")) != (self.server.server_address[0] != "127.0.0.1")}

    def admin_get(self, route):
        if route == "/api/admin/info":
            return self.json(self.admin_info())
        return self.fail(404, "Not found.")

    def admin_post(self, route):
        settings = self.server.settings
        data = self.body_json()
        port = self.server.server_address[1]
        if route == "/api/admin/pin":
            settings.set_pin(str(data.get("pin", "")))
            return self.json({"ok": True, "message": "Secret PIN saved."})
        if route == "/api/admin/reset":
            settings.reset_code()
            self.server.unlocked.clear()
            return self.json({"ok": True, "message": "New code made. Every phone was signed out."})
        if route == "/api/admin/lan":
            settings.set("lan", bool(data.get("on")))
            return self.json({"ok": True, "message": "Saved. Press Restart phone access to apply it."})
        if route == "/api/admin/restart":
            # Start a fresh copy that waits for this one to let go of the port, then stop this one.
            subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()), "--after", str(os.getpid())],
                             cwd=ROOT, creationflags=NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0))
            threading.Timer(0.5, self.server.shutdown).start()
            return self.json({"ok": True, "message": "Restarting phone access…"})
        if route == "/api/admin/autostart":
            settings.set("autostart", bool(data.get("on")))
            return self.json({"ok": True})
        if route == "/api/admin/tailscale":
            on = bool(data.get("on"))
            arguments = ["serve", "--bg", "--https=443", f"http://127.0.0.1:{port}"]
            if not on:
                arguments = ["serve", "--https=443", f"http://127.0.0.1:{port}", "off"]
            try:
                code, output = tailscale_serve(arguments)
            except (OSError, RuntimeError) as error:
                return self.json({"ok": False, "message": str(error)})
            log("tailscale " + " ".join(arguments) + f" -> {code}: {output.strip()[-600:]}")
            link = re.search(r"https://login\.tailscale\.com/\S+", output)
            if code is None:
                if link:
                    return self.json({"ok": False, "link": link[0], "message": "Tailscale is waiting for your OK."})
                return self.json({"ok": False, "message": "Tailscale didn't answer in time:\n" + output.strip()[-600:]})
            return self.json({"ok": code == 0, "message": output.strip()[-800:] or ("Done." if code == 0 else
                              "Tailscale said no."), "link": link[0] if link else None})
        return self.fail(404, "Not found.")


def running(port=DEFAULT_PORT, timeout=1.5):
    from urllib.request import ProxyHandler, build_opener

    try:
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as answer:
            return json.loads(answer.read()).get("maeve_phone") is True
    except (OSError, ValueError):
        return False


def pair_url(settings=None):
    settings = settings or Settings()
    return f"http://127.0.0.1:{settings.get('port', DEFAULT_PORT)}/pair?admin={settings.get('admin')}"


def serve(port=None, *, open_page=False, backend=None):
    settings = Settings()
    port = int(port or settings.get("port") or DEFAULT_PORT)
    host = "0.0.0.0" if settings.get("lan") else "127.0.0.1"
    maeve = Maeve(backend)
    server = PhoneServer((host, port), settings, maeve)
    if host != "127.0.0.1":
        # Home Wi-Fi access: still only home and tailnet addresses.
        original = server.verify_request
        server.verify_request = lambda request, address: private_client(address[0]) and original(request, address)
    log(f"Maeve phone server on {host}:{port}")
    if open_page:
        import webbrowser

        threading.Timer(0.6, lambda: webbrowser.open(pair_url(settings))).start()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        maeve.server.close()


def main():
    parser = argparse.ArgumentParser(description="Serve Maeve to your phone, privately.")
    parser.add_argument("--port", type=int)
    parser.add_argument("--open", action="store_true", help="Open the PC page (QR code, PIN, Tailscale) when ready.")
    parser.add_argument("--after", type=int, help=argparse.SUPPRESS)  # restarting: wait for the old copy to stop
    arguments = parser.parse_args()
    port = arguments.port or Settings().get("port") or DEFAULT_PORT
    if arguments.after:
        deadline = time.time() + 15
        while running(port, timeout=0.5) and time.time() < deadline:
            time.sleep(0.3)
    if running(port):
        if arguments.open:
            import webbrowser

            webbrowser.open(pair_url())
        return
    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        import maeve_activity
        import maeve_tray

        maeve_activity.register_app("phone")
        maeve_tray.ensure_running()  # Maeve's icon in the notification area
    except Exception:  # noqa: BLE001 - the phone server runs fine without it
        pass
    try:
        serve(port, open_page=arguments.open)
    except OSError as error:
        log(f"Could not start: {error}")
        raise SystemExit(f"Maeve's phone server couldn't start on port {port}. {error}")


if __name__ == "__main__":
    main()
