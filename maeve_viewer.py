"""Maeve's 3D view, connected to chat.

A small loopback web server shows Maeve's 3D companion (assets/viewer) in an Edge app window. The chat window sends
her state to it (thinking, replying, done) so she reacts while you talk, and Maeve's show_model tool loads any .glb
she made into a turntable beside her, takes a snapshot of it and looks at the snapshot so she can talk about it.
Everything stays on 127.0.0.1.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlparse
import base64

ROOT = Path(__file__).resolve().parent
VIEWER = ROOT / "assets/viewer"
SNAPSHOTS = ROOT / "outputs/viewer-snapshots"
BROWSER_PROFILE = ROOT / "runtime/viewer-browser"
MODEL_TYPES = {".glb": "model/gltf-binary", ".gltf": "model/gltf+json"}


class _Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.listeners = []
        self.models = {}
        self.snapshots = {}
        self.server = None
        self.window = None
        self.last_state = "idle"

    # ----- server -----
    def start(self):
        with self.lock:
            if self.server is None:
                handler = partial(_Handler, directory=str(VIEWER), service=self)
                self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
                self.server.daemon_threads = True
                threading.Thread(target=self.server.serve_forever, daemon=True, name="maeve-viewer").start()
        return f"http://127.0.0.1:{self.server.server_port}/"

    def open_window(self):
        """Open (or bring back) the 3D view in an Edge app window. Returns False when Edge isn't installed."""
        url = self.start()
        if self.window is not None and self.window.poll() is None and self.connected():
            return True
        edge = _edge()
        if edge is None:
            import webbrowser
            webbrowser.open(url)
            return True
        BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
        self.window = subprocess.Popen(
            [str(edge), f"--app={url}", "--window-size=1180,760", f"--user-data-dir={BROWSER_PROFILE}",
             "--no-first-run", "--no-default-browser-check", "--disable-sync"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True

    def connected(self):
        with self.lock:
            return bool(self.listeners)

    # ----- events to the page -----
    def send(self, kind, **data):
        if kind == "state":
            self.last_state = data.get("value", "idle")
        message = json.dumps({"type": kind, **data})
        with self.lock:
            for listener in list(self.listeners):
                listener.put(message)

    def state(self, value):
        """thinking, working, replying, done or idle. Ignored when the 3D view isn't open."""
        if self.server is not None and value != self.last_state:
            self.send("state", value=value)

    def show_model(self, path, wait=25):
        """Show a .glb/.gltf in the 3D view and return the path of a snapshot of it (None if none arrived)."""
        path = Path(path).resolve()
        if path.suffix.lower() not in MODEL_TYPES or not path.is_file():
            raise ValueError("Show a .glb or .gltf file that exists.")
        self.open_window()
        deadline = time.monotonic() + 20
        while not self.connected() and time.monotonic() < deadline:
            time.sleep(0.2)
        if not self.connected():
            raise RuntimeError("The 3D view didn't open.")
        token = secrets.token_urlsafe(12)
        ready = threading.Event()
        with self.lock:
            self.models[token] = path
            self.snapshots[token] = (ready, None)
        self.send("show_model", url=f"/models/{token}/{path.name}", name=path.stem, snapshot=token)
        ready.wait(wait)
        with self.lock:
            return self.snapshots.pop(token, (None, None))[1]

    def clear_model(self):
        if self.server is not None:
            self.send("clear_model")

    # ----- requests from the page -----
    def listen(self):
        listener = queue.Queue()
        with self.lock:
            self.listeners.append(listener)
        listener.put(json.dumps({"type": "state", "value": self.last_state}))
        return listener

    def forget(self, listener):
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def save_snapshot(self, token, data):
        with self.lock:
            entry = self.snapshots.get(token)
        if entry is None or not data.startswith(b"data:image/png;base64,"):
            return False
        SNAPSHOTS.mkdir(parents=True, exist_ok=True)
        target = SNAPSHOTS / f"{time.strftime('%Y%m%d-%H%M%S')}-{token[:6]}.png"
        target.write_bytes(base64.b64decode(data.split(b",", 1)[1]))
        with self.lock:
            self.snapshots[token] = (entry[0], target)
        entry[0].set()
        return True


class _Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".glb": "model/gltf-binary",
                      ".js": "text/javascript", ".json": "application/json"}

    def __init__(self, *args, service, **kwargs):
        self.service = service
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def list_directory(self, path):
        self.send_error(404)
        return None

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def do_GET(self):
        route = urlparse(self.path).path
        if route == "/events":
            return self.events()
        if route.startswith("/models/"):
            parts = route.split("/")
            with self.service.lock:
                path = self.service.models.get(parts[2] if len(parts) > 2 else "")
            if path is None:
                return self.send_error(404)
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", MODEL_TYPES[path.suffix.lower()])
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return None
        return super().do_GET()

    def do_POST(self):
        route = urlparse(self.path)
        if route.path != "/snapshot":
            return self.send_error(404)
        length = min(int(self.headers.get("Content-Length") or 0), 40_000_000)
        token = parse_qs(route.query).get("id", [""])[0]
        ok = self.service.save_snapshot(token, self.rfile.read(length))
        self.send_response(204 if ok else 400)
        self.end_headers()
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
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.service.forget(listener)


def _edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base and (path := Path(base) / "Microsoft/Edge/Application/msedge.exe").is_file():
            return path
    found = shutil.which("msedge")
    return Path(found) if found else None


SERVICE = _Service()
