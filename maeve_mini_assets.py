"""Load Mini Maeve's Aseprite pack and render it with local PixiJS."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import base64
from collections import OrderedDict
from collections.abc import Sequence
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from urllib.parse import urlsplit
from weakref import WeakValueDictionary


ASSETS = Path(__file__).resolve().parent / "assets" / "mini-maeve"
FRAME_SIZE = 512
SUPPORTED_FRAME_SIZES = (128, FRAME_SIZE)
LOCAL_FILES = frozenset({
    "atlas.json", "atlas.png", "renderer.js", "preview.html", "preview.css", "preview.js",
    "raster.html", "raster.js", "vendor/pixi.min.js",
})
PAGE_NAME = re.compile(r"atlas(?:-[1-9][0-9]*)?\.png")
MAX_FLAT_RASTER_FRAMES = 256
# Resized frames kept ready for drawing (pixels across all sizes, about 24 MB).
SCALED_BUDGET = 6_000_000
PAGE_CACHES = WeakValueDictionary()
PAGE_CACHES_LOCK = Lock()


def _sheet_images(meta):
    images = meta.get("images", [meta["image"]])
    if (not isinstance(images, list) or not images or not all(
            isinstance(name, str) and PAGE_NAME.fullmatch(name) for name in images)
            or len(set(images)) != len(images) or images[0] != meta["image"]):
        raise ValueError("Mini Maeve's atlas pages must be unique local PNG files")
    return tuple(images)


def _raster_fits(sheet):
    # The desktop uses its Pillow renderer for large/paged atlases. Reading
    # back every full tile in one browser canvas can allocate hundreds of MiB.
    return len(_sheet_images(sheet["meta"])) == 1 and len(sheet["frames"]) <= MAX_FLAT_RASTER_FRAMES


def load_pillow():
    """Find Pillow in the existing toolkit when using Maeve's bundled interpreter."""
    try:
        from PIL import Image
    except ModuleNotFoundError as error:
        if error.name != "PIL":
            raise
        toolkit_packages = str(ASSETS.parents[1] / "ai-toolkit/.venv/Lib/site-packages")
        if toolkit_packages not in sys.path:
            sys.path.append(toolkit_packages)
        from PIL import Image
    return Image


class AssetServer:
    def __init__(self, directory=ASSETS):
        directory = Path(directory)
        try:
            metadata = json.loads((directory / "atlas.json").read_text(encoding="utf-8"))["meta"]
            files = LOCAL_FILES.union(_sheet_images(metadata))
        except (OSError, KeyError, TypeError, ValueError):
            files = LOCAL_FILES

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                name = urlsplit(self.path).path.removeprefix("/")
                if name not in files:
                    self.send_error(404)
                    return
                try:
                    data = (directory / name).read_bytes()
                except OSError:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(name)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class RasterResult(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.capture = False
        self.parts = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "pre" and ("id", "result") in attrs:
            self.capture = True

    def handle_endtag(self, tag):
        if tag == "pre":
            self.capture = False

    def handle_data(self, data):
        if self.capture:
            self.parts.append(data)


def chromium_path():
    for command in ("msedge", "chrome", "chromium"):
        if executable := shutil.which(command):
            return executable
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if root := os.getenv(key):
            for application in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
                executable = Path(root) / application
                if executable.is_file():
                    return str(executable)
    return None


def rasterize_atlas(directory=ASSETS):
    """Run a short-lived PixiJS renderer without attaching to the user's browser."""
    directory = Path(directory)
    try:
        sheet = json.loads((directory / "atlas.json").read_text(encoding="utf-8"))
        if not _raster_fits(sheet):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    browser = chromium_path()
    if not browser:
        return None
    try:
        server = AssetServer(directory)
    except OSError:
        return None
    try:
        output = ""
        for _ in range(2):
            with TemporaryDirectory(prefix="maeve-pixi-", ignore_cleanup_errors=True) as profile:
                result = subprocess.run(
                    [browser, "--headless=new", "--no-first-run", "--disable-extensions",
                     "--disable-background-networking", "--disable-component-update", "--disable-sync",
                     "--no-default-browser-check", "--disable-breakpad", "--enable-unsafe-swiftshader",
                     "--use-gl=angle", "--use-angle=swiftshader",
                     f"--user-data-dir={profile}", "--dump-dom", "--virtual-time-budget=8000",
                     server.url + "raster.html"],
                    capture_output=True, timeout=18, check=True, encoding="utf-8",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            output = "".join(RasterResult(result.stdout).parts)
            if output:
                break
        data = json.loads(output)
        if "error" in data or data["frameSize"] not in SUPPORTED_FRAME_SIZES:
            return None
        prefix = "data:image/png;base64,"
        if not data["png"].startswith(prefix):
            return None
        return data, base64.b64decode(data["png"][len(prefix):], validate=True)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None
    finally:
        server.close()


class _FrameCache:
    def __init__(self):
        self.cells = OrderedDict()
        self.pages = OrderedDict()
        self.lock = Lock()


def _shared_cache(paths, native_size):
    # The intro and room can overlap briefly. Reuse their bitmap cache when
    # both read the same installed pages, and let it go with the last holder.
    version = []
    for path in paths:
        info = path.stat()
        version.append((path.resolve(), info.st_size, info.st_mtime_ns))
    key = tuple(version), native_size
    with PAGE_CACHES_LOCK:
        cache = PAGE_CACHES.get(key)
        if cache is None:
            cache = _FrameCache()
            PAGE_CACHES[key] = cache
    return cache


class _SpriteFrames(Sequence):
    """Rebuild on demand, sharing the decoded motion pages within one process."""

    def __init__(self, image_class, paths, records, native_size):
        self.image_class = image_class
        self.paths = paths
        self.records = records
        self.native_size = native_size
        self.cache = _shared_cache(paths, native_size)
        self.lock, self.cells, self.pages = self.cache.lock, self.cache.cells, self.cache.pages

    def __len__(self):
        return len(self.records)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[item] for item in range(*index.indices(len(self)))]
        cell = self.records[index]
        with self.lock:
            if cell in self.cells:
                self.cells.move_to_end(cell)
                return self.cells[cell]
        page, rect, origin = cell
        frame = self._page_bitmap(page).crop(rect)
        if frame.size != (self.native_size, self.native_size):
            full = self.image_class.new("RGBA", (self.native_size, self.native_size))
            full.paste(frame, origin)
            frame = full
        alpha = frame.getchannel("A")
        bounds = alpha.getbbox()
        if not bounds or min(bounds[0], bounds[1], self.native_size - bounds[2], self.native_size - bounds[3]) < 1:
            raise ValueError("Mini Maeve's frames need visible art and transparent padding")
        with self.lock:
            self.cells[cell] = frame
            self.cells.move_to_end(cell)
            if len(self.cells) > 24:
                self.cells.popitem(last=False)
        return frame

    def _page_bitmap(self, page):
        with self.lock:
            if page in self.pages:
                self.pages.move_to_end(page)
                return self.pages[page]
        with self.image_class.open(self.paths[page]) as source:
            bitmap = source.convert("RGBA")
        with self.lock:
            # Warmup happens off Tk's thread. Concurrent lookups may decode
            # the same page, but the retained copy is shared by both callers.
            bitmap = self.pages.setdefault(page, bitmap)
            self.pages.move_to_end(page)
            if len(self.pages) > 6:
                self.pages.popitem(last=False)
            return bitmap

    def warm(self):
        for page in range(len(self.paths)):
            self._page_bitmap(page)


def _motion_frames(meta, name, count):
    sequences = meta.get(name, {})
    if not isinstance(sequences, dict) or any(not isinstance(sequence, list) or not sequence
            or any(type(index) is not int or not 0 <= index < count for index in sequence)
            for sequence in sequences.values()):
        raise ValueError(f"Mini Maeve's {name} timelines refer to missing frames")
    return {tag: tuple(sequence) for tag, sequence in sequences.items()}


class MiniAssets:
    def __init__(self, directory=ASSETS):
        directory = Path(directory)
        Image = load_pillow()
        with (directory / "atlas.json").open(encoding="utf-8") as stream:
            sheet = json.load(stream)
        meta = sheet["meta"]
        paths = tuple(directory / name for name in _sheet_images(meta))
        entries = sheet["frames"]
        if isinstance(entries, dict):
            entries = list(entries.values())
        if not entries:
            raise ValueError("Mini Maeve's atlas needs at least one frame")
        self.native_size = entries[0].get("sourceSize", entries[0]["frame"])["w"]
        if self.native_size not in SUPPORTED_FRAME_SIZES:
            raise ValueError("Mini Maeve requires 512×512 frames or a compatible 128×128 archive")
        default_anchor = {"x": self.native_size // 2, "y": self.native_size * 117 // 128}
        self.anchor = tuple(meta.get("anchor", default_anchor)[key] for key in ("x", "y"))
        if not all(isinstance(coord, int) and 0 <= coord < self.native_size for coord in self.anchor):
            raise ValueError("Mini Maeve needs an anchor inside the frame")
        self.tags = {}
        self.durations = []
        self.mode = "software"
        self.flat_raster = _raster_fits(sheet)
        page_sizes = []
        for path in paths:
            with Image.open(path, formats=["PNG"]) as image:
                if "images" in meta and max(image.size) > 4096:
                    raise ValueError("Mini Maeve's paged textures must fit within 4096×4096")
                page_sizes.append(image.size)
        cells = []
        for entry in entries:
            rect = entry["frame"]
            x, y, w, h = (rect[key] for key in ("x", "y", "w", "h"))
            duration = entry["duration"]
            source_size = entry.get("sourceSize", {"w": w, "h": h})
            placement = entry.get("spriteSourceSize", {"x": 0, "y": 0, "w": w, "h": h})
            px, py = placement["x"], placement["y"]
            page = entry.get("page", 0)
            if (entry.get("rotated") or (source_size["w"], source_size["h"]) != (self.native_size,) * 2
                    or (placement["w"], placement["h"]) != (w, h)
                    or any(type(v) is not int for v in (page, x, y, w, h, px, py, duration))
                    or not 0 <= page < len(paths) or min(w, h, duration) <= 0
                    or not 0 <= px <= self.native_size - w or not 0 <= py <= self.native_size - h):
                raise ValueError(f"Mini Maeve requires {self.native_size}×{self.native_size} logical frames")
            width, height = page_sizes[page]
            if not (0 <= x <= width - w and 0 <= y <= height - h):
                raise ValueError("Mini Maeve's frame metadata is out of range")
            cells.append((page, (x, y, x + w, y + h), (px, py)))
            self.durations.append(duration)
        self.frames = _SpriteFrames(Image, paths, cells, self.native_size)
        for tag in meta["frameTags"]:
            first, last = tag["from"], tag["to"]
            if not 0 <= first <= last < len(self.frames):
                raise ValueError("Mini Maeve's animation tag is out of range")
            frames = tuple(range(first, last + 1))
            direction = tag.get("direction", "forward")
            if direction in {"reverse", "pingpong_reverse"}:
                frames = frames[::-1]
            if direction in {"pingpong", "pingpong_reverse"}:
                frames += frames[-2:0:-1]
            self.tags[tag["name"]] = frames
        if "idle" not in self.tags:
            raise ValueError("Mini Maeve needs an idle animation tag")
        self.samples24 = _motion_frames(meta, "samples24", len(self.frames))
        self.transitions24 = _motion_frames(meta, "transitions24", len(self.frames))
        positions = meta.get("climbPhases24", {})
        if not isinstance(positions, dict) or any(
            tag not in self.samples24 or not isinstance(phase, list) or len(phase) != len(self.samples24[tag])
            or any(type(point) not in (int, float) or not math.isfinite(point) for point in phase)
            for tag, phase in positions.items()
        ):
            raise ValueError("Mini Maeve's climb timelines need one position per motion frame")
        self.climb_phases24 = {tag: tuple(phase) for tag, phase in positions.items()}
        self.scaled = OrderedDict()
        self.scaled_pixels = 0
        self.scaled_lock = Lock()

    def install_raster(self, result):
        from PIL import Image

        if result is None or not self.flat_raster:
            return False
        data, png = result
        mode = data.get("mode", "software")
        columns = data["columns"]
        if (not mode.startswith("pixi") or not 0 < columns <= len(self.frames)
                or data["frameSize"] != self.native_size or data["frameCount"] != len(self.frames)):
            return False
        rows = (len(self.frames) + columns - 1) // columns
        size = self.native_size
        with Image.open(BytesIO(png)) as raster:
            if raster.size != (columns * size, rows * size):
                return False
            atlas = raster.convert("RGBA")
        rendered = []
        for index, source in enumerate(self.frames):
            x, y = index % columns * size, index // columns * size
            frame = atlas.crop((x, y, x + size, y + size))
            if frame.getchannel("A").tobytes() != source.getchannel("A").tobytes():
                return False
            rendered.append(frame)
        self.frames = rendered
        self.mode = mode
        with self.scaled_lock:
            self.scaled.clear()
            self.scaled_pixels = 0
        return True

    def duration(self, index):
        return self.durations[index]

    def warm_motion(self):
        """Decode a high-rate pack on a worker before visible motions begin."""
        if self.samples24 and isinstance(self.frames, _SpriteFrames):
            self.frames.warm()

    def frame(self, index, size, flipped, opacity):
        """Return a resized frame, reusing one made earlier (callers must not modify it)."""
        key = index, size, flipped, opacity
        with self.scaled_lock:
            cached = self.scaled.get(key)
            if cached is not None:
                self.scaled.move_to_end(key)
                return cached
        frame = self._scaled_frame(index, size, flipped, opacity)
        with self.scaled_lock:
            if key not in self.scaled:
                self.scaled[key] = frame
                self.scaled_pixels += size * size
                while self.scaled_pixels > SCALED_BUDGET and len(self.scaled) > 1:
                    old, _ = self.scaled.popitem(last=False)
                    self.scaled_pixels -= old[1] * old[1]
            return self.scaled[key]

    def prescale(self, indices, size, flipped, opacity):
        """Resize a whole move ahead of time, off Tk's thread."""
        for index in dict.fromkeys(indices):
            try:
                self.frame(index, size, flipped, opacity)
            except (OSError, ValueError):
                return

    def _scaled_frame(self, index, size, flipped, opacity):
        from PIL import Image, ImageOps

        frame = self.frames[index]
        if flipped:
            frame = ImageOps.mirror(frame)
        if size != self.native_size:
            resampling = (
                Image.Resampling.LANCZOS
                if self.native_size == FRAME_SIZE and size < self.native_size
                else Image.Resampling.NEAREST
            )
            frame = frame.resize((size, size), resampling)
        if opacity < 1:
            frame = frame.copy()
            frame.putalpha(frame.getchannel("A").point(lambda alpha: round(alpha * opacity)))
        return frame
