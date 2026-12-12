"""JaegerAI's installer engine: hardware check, downloads from original sources, and per-feature installs.

Used by the setup wizard (Install JaegerAI.exe) and by the app itself (Settings > Features) to add features later.
Standard library only. Every step is resumable: a half-downloaded file continues where it stopped, finished steps
are remembered in custom/jaeger-features.json, and re-running a feature skips what is already done.
"""

import ctypes
import fnmatch
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import jaeger_catalog as catalog

USER_AGENT = "JaegerAI-Installer/1.0"
CHUNK = 1024 * 1024
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STATE_NAME = "custom/jaeger-features.json"


class SetupError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- hardware

def hardware():
    info = {"gpu": "", "nvidia": False, "vram": 0.0, "ram": 0.0, "disk_free": 0.0, "windows": platform.platform(),
            "driver": ""}
    try:
        found = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=15,
                               creationflags=NO_WINDOW)
        if found.returncode == 0 and found.stdout.strip():
            name, memory, driver = [part.strip() for part in found.stdout.strip().splitlines()[0].split(",")[:3]]
            info.update(gpu=name, nvidia=True, vram=round(int(float(memory)) / 1024, 1), driver=driver)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if not info["gpu"] and os.name == "nt":
        try:
            found = subprocess.run(["powershell", "-NoProfile", "-Command",
                                    "(Get-CimInstance Win32_VideoController | Select-Object -First 1).Name"],
                                   capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
            info["gpu"] = found.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        if os.name == "nt":
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            info["ram"] = round(status.ullTotalPhys / 1024**3, 1)
        else:
            info["ram"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3, 1)
    except (OSError, ValueError, AttributeError):
        pass
    return info


def disk_free_gb(path):
    path = Path(path)
    while not path.exists() and path.parent != path:
        path = path.parent
    try:
        return shutil.disk_usage(path).free / 1024**3
    except OSError:
        return 0.0


# ---------------------------------------------------------------- the installer

class Installer:
    """Runs feature steps into `root`. progress(fraction 0..1 or None, text) is called often; cancel() -> bool."""

    def __init__(self, root, *, payload_dir=None, progress=None, cancel=None, log=None, hardware_info=None):
        self.root = Path(root)
        self.payload_dir = Path(payload_dir) if payload_dir else None
        self.progress = progress or (lambda fraction, text: None)
        self.cancel = cancel or (lambda: False)
        self.log_path = Path(log) if log else self.root / "data/install.log"
        self.hw = hardware_info or {}
        self.temp = self.root / "runtime/downloads/.jaeger-temp"
        self.release = self._release_info()
        self.variants = {}          # feature -> "standard" | "small" (the wizard sets these; else picked by hardware)
        self.feature = None

    # -- bookkeeping
    def _release_info(self):
        for base in (self.root, self.payload_dir):
            if base and (base / "jaeger_release.json").is_file():
                try:
                    return json.loads((base / "jaeger_release.json").read_text(encoding="utf-8"))
                except ValueError:
                    pass
        return {}

    def state(self):
        try:
            return json.loads((self.root / STATE_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"installed": {}, "done": {}}

    def _save_state(self, data):
        path = self.root / STATE_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def installed(self):
        return set(self.state().get("installed", {}))

    def log(self, text):
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
        except OSError:
            pass

    def _check(self):
        if self.cancel():
            raise Cancelled()

    def path(self, relative):
        return self.root / relative

    def fill(self, text, extra=None):
        values = {"root": str(self.root), "temp": str(self.temp)}
        values.update(extra or {})
        for key, value in values.items():
            text = text.replace("{" + key + "}", value)
        return text

    # -- features
    def plan(self, wanted):
        """Feature ids in install order, with what they depend on."""
        chosen = set(wanted) | {key for key, item in catalog.FEATURES.items() if item.get("always")}
        changed = True
        while changed:
            changed = False
            for key in list(chosen):
                for dependency in catalog.FEATURES[key].get("depends", []):
                    if dependency not in chosen:
                        chosen.add(dependency)
                        changed = True
        return [key for key in catalog.ORDER if key in chosen]

    def install(self, wanted):
        features = self.plan(wanted)
        self.temp.mkdir(parents=True, exist_ok=True)
        for number, feature in enumerate(features, 1):
            self.install_feature(feature, label=f"({number} of {len(features)}) ")
        shutil.rmtree(self.temp, ignore_errors=True)
        return features

    def install_feature(self, feature, label=""):
        item = catalog.FEATURES[feature]
        self.feature = feature
        data = self.state()
        done = set(data.get("done", {}).get(feature, []))
        steps = item["steps"]
        self.log(f"Installing {feature}")
        for index, step in enumerate(steps):
            key = f"{index}:{step['type']}"
            if key in done:
                continue
            self._check()
            self.step_label = f"{label}{item['title']}"
            try:
                self.run_step(step)
            except Cancelled:
                raise
            except Exception as error:  # noqa: BLE001 - every failure is reported with its step
                if step.get("optional"):
                    self.log(f"Optional step skipped in {feature}: {step} -> {error}")
                else:
                    self.log(f"FAILED {feature} step {index}: {step} -> {error!r}")
                    raise SetupError(f"{item['title']}: {error}") from error
            data = self.state()
            data.setdefault("done", {}).setdefault(feature, [])
            if key not in data["done"][feature]:
                data["done"][feature].append(key)
            self._save_state(data)
        data = self.state()
        data.setdefault("installed", {})[feature] = {"when": time.strftime("%Y-%m-%d %H:%M"),
                                                     "version": self.release.get("version", ""),
                                                     "variant": self.variant(feature)}
        data.get("done", {}).pop(feature, None)
        self._save_state(data)
        self.log(f"Installed {feature}")

    def variant(self, feature=None):
        feature = feature or self.feature
        if feature in self.variants:
            return self.variants[feature]
        return catalog.default_variant(feature, self.hw or {})

    def run_step(self, step):
        handler = getattr(self, "step_" + step["type"])
        if "each" in step:
            (name, values), = step["each"].items()
            for value in values:
                handler(step, {name: value})
        else:
            handler(step)

    def say(self, text, fraction=None):
        self.progress(fraction, f"{getattr(self, 'step_label', '')}: {text}" if getattr(self, "step_label", "") else text)

    # -- network
    def _open(self, url, headers=None, method="GET"):
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})}, method=method)
        return urllib.request.urlopen(request, timeout=60)

    def get_json(self, url):
        for attempt in range(4):
            try:
                with self._open(url, {"Accept": "application/json"}) as response:
                    return json.load(response)
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                if attempt == 3:
                    raise SetupError(f"Could not read {url}: {error}") from error
                time.sleep(2 + attempt * 3)

    def download(self, url, dest, *, size=None, sha256=None, label=None):
        """Download with resume and retries. Skips a finished file whose size (and hash, if given) match."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        label = label or dest.name
        if dest.is_file() and (size is None or dest.stat().st_size == size):
            if sha256 is None or self._sha256(dest, label) == sha256.lower():
                return dest
        part = dest.with_name(dest.name + ".part")
        for attempt in range(8):
            self._check()
            have = part.stat().st_size if part.exists() else 0
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                with self._open(url, headers) as response:
                    if have and response.status != 206:
                        have = 0
                        part.unlink(missing_ok=True)
                    total = response.headers.get("Content-Length")
                    total = int(total) + have if total else size
                    started, seen = time.monotonic(), 0
                    with part.open("ab" if have else "wb") as handle:
                        while True:
                            self._check()
                            chunk = response.read(CHUNK)
                            if not chunk:
                                break
                            handle.write(chunk)
                            have += len(chunk)
                            seen += len(chunk)
                            speed = seen / max(0.5, time.monotonic() - started) / 1024**2
                            text = f"Downloading {label} ({have / 1024**3:.2f}"
                            text += f" of {total / 1024**3:.2f} GB, {speed:.0f} MB/s)" if total else " GB)"
                            self.say(text, have / total if total else None)
                break
            except urllib.error.HTTPError as error:
                if error.code == 416 and size and have >= size:
                    break
                if error.code in (401, 403, 404) or attempt == 7:
                    raise SetupError(f"Download refused ({error.code}) for {url}") from error
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
                if attempt == 7:
                    raise SetupError(f"Download failed for {url}: {error}") from error
            self.say(f"Connection dropped, retrying {label}…")
            time.sleep(min(60, 3 * 2 ** attempt))
        if size is not None and part.stat().st_size != size:
            raise SetupError(f"{label} downloaded as {part.stat().st_size} bytes, expected {size}.")
        if sha256 and self._sha256(part, label) != sha256.lower():
            part.unlink(missing_ok=True)
            raise SetupError(f"{label} failed its checksum; it will download again next time.")
        os.replace(part, dest)
        return dest

    def _sha256(self, path, label):
        digest = hashlib.sha256()
        total, seen = max(1, path.stat().st_size), 0
        with path.open("rb") as handle:
            while chunk := handle.read(8 * CHUNK):
                self._check()
                digest.update(chunk)
                seen += len(chunk)
                if seen % (512 * CHUNK) < 8 * CHUNK:
                    self.say(f"Checking {label}", seen / total)
        return digest.hexdigest()

    # -- archives
    def extract(self, archive, dest, *, kind="zip", strip=0, into=None):
        dest = Path(dest)
        self.say(f"Unpacking {Path(archive).name}")
        work = Path(tempfile.mkdtemp(prefix="unpack-", dir=self.temp))
        try:
            if kind == "zip":
                with zipfile.ZipFile(archive) as bundle:
                    bundle.extractall(work)
            elif kind == "7z":
                seven = self.path("runtime/downloads/7zr.exe")
                if not seven.is_file():
                    self.download("https://www.7-zip.org/a/7zr.exe", seven)
                self._run([str(seven), "x", "-y", f"-o{work}", str(archive)], label="Unpacking")
            else:
                raise SetupError(f"Unknown archive type {kind}")
            source = work
            for _ in range(strip):
                children = [child for child in source.iterdir()]
                if len(children) == 1 and children[0].is_dir():
                    source = children[0]
            if into:
                source = source / into
            self._merge(source, dest)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    @staticmethod
    def _merge(source, dest):
        dest.mkdir(parents=True, exist_ok=True)
        for item in source.iterdir():
            target = dest / item.name
            if item.is_dir():
                Installer._merge(item, target)
            else:
                if target.exists():
                    target.unlink()
                shutil.move(str(item), str(target))

    # -- processes
    def _run(self, args, *, env=None, cwd=None, label=None, timeout=None):
        self.log("run: " + " ".join(str(arg) for arg in args))
        process = subprocess.Popen([str(arg) for arg in args], cwd=cwd, env={**os.environ, **(env or {})},
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                   errors="replace", creationflags=NO_WINDOW)
        lines = []
        for line in process.stdout:
            line = line.rstrip()
            if line:
                lines.append(line)
                del lines[:-40]
                self.say((label + ": " if label else "") + line[-120:])
            if self.cancel():
                process.kill()
                raise Cancelled()
        code = process.wait(timeout=timeout)
        self.log("\n".join(lines[-15:]))
        if code != 0:
            raise SetupError(f"{Path(str(args[0])).name} failed ({code}): {' | '.join(lines[-4:])}")
        return lines

    def uv(self):
        found = sorted(self.path("ai-toolkit/.uv").glob("**/uv.exe")) or sorted(self.path("ai-toolkit/.uv").glob("**/uv"))
        if not found:
            raise SetupError("uv is missing; install the core feature first.")
        return found[0]

    def uv_env(self):
        return {"UV_CACHE_DIR": str(self.path("runtime/downloads/uv-cache")), "UV_NO_PROGRESS": "1",
                "UV_LINK_MODE": "copy", "UV_PYTHON_DOWNLOADS": "automatic"}

    # -- step handlers
    def step_url(self, step):
        dest = self.path(step["dest"])
        if step.get("extract"):
            archive = self.download(step["url"], self.temp / Path(urllib.parse.urlparse(step["url"]).path).name,
                                    size=step.get("size"), sha256=step.get("sha256"))
            self.extract(archive, dest, kind=step["extract"], strip=step.get("strip", 0), into=step.get("into"))
            archive.unlink(missing_ok=True)
        else:
            self.download(step["url"], dest, size=step.get("size"), sha256=step.get("sha256"))

    def github_release(self, repo, tag):
        if tag == "latest":
            return self.get_json(f"https://api.github.com/repos/{repo}/releases/latest")
        return self.get_json(f"https://api.github.com/repos/{repo}/releases/tags/{tag}")

    def step_github_asset(self, step):
        import re

        release = self.github_release(step["repo"], step["tag"])
        assets = release.get("assets", [])
        if "asset_pattern" in step:
            matches = [asset for asset in assets if re.fullmatch(step["asset_pattern"], asset["name"])]
        else:
            matches = [asset for asset in assets if asset["name"] == step["asset"]]
        if not matches:
            raise SetupError(f"{step['repo']} {release.get('tag_name')} has no file {step.get('asset') or step['asset_pattern']}")
        asset = matches[0]
        sha256 = step.get("sha256") or (asset.get("digest") or "").removeprefix("sha256:") or None
        dest = self.path(step["dest"])
        if step.get("extract"):
            keep = dest / asset["name"] if step.get("keep_archive") else self.temp / asset["name"]
            archive = self.download(asset["browser_download_url"], keep, size=asset.get("size"), sha256=sha256)
            self.extract(archive, dest, kind=step["extract"], strip=step.get("strip", 0), into=step.get("into"))
            if not step.get("keep_archive"):
                archive.unlink(missing_ok=True)
        else:
            self.download(asset["browser_download_url"], dest, size=asset.get("size"), sha256=sha256)

    def step_github_source(self, step):
        url = f"https://codeload.github.com/{step['repo']}/zip/{step['commit']}"
        archive = self.download(url, self.temp / f"{step['repo'].replace('/', '-')}-{step['commit'][:12]}.zip",
                                label=step["repo"].split("/")[-1] + " source")
        self.extract(archive, self.path(step["dest"]), strip=1, into=step.get("subdir"))
        archive.unlink(missing_ok=True)

    def hf_tree(self, repo, rev, kind="model"):
        base = f"https://huggingface.co/api/{'spaces' if kind == 'space' else 'models'}/{repo}/tree/{rev}"
        url, files = base + "?recursive=1&expand=1", []
        while url:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=60) as response:
                files += json.load(response)
                link = response.headers.get("Link") or ""
            url = None
            for part in link.split(","):
                if 'rel="next"' in part:
                    url = part.split(";")[0].strip().strip("<>")
        return [item for item in files if item.get("type") == "file"]

    def step_hf(self, step):
        kind = step.get("kind", "model")
        prefix = "spaces/" if kind == "space" else ""
        dest = self.path(step["dest"])
        tree = {item["path"]: item for item in self.hf_tree(step["repo"], step["rev"], kind)}
        if "files" in step:
            pairs = step["files"]
        else:
            include, exclude = step.get("include", ["*"]), step.get("exclude", [])
            pairs = [(path, path) for path in sorted(tree)
                     if any(fnmatch.fnmatch(path, pattern) for pattern in include)
                     and not any(fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(Path(path).name, pattern)
                                 for pattern in exclude)
                     and not path.startswith(".") and Path(path).name != ".gitattributes"]
        swaps = step.get("variants", {}).get(self.variant(), {})
        pairs = [(swaps.get(source, source), target) for source, target in pairs]
        for source, target in pairs:
            info = tree.get(source)
            if info is None:
                raise SetupError(f"{step['repo']} has no {source}")
            lfs = info.get("lfs") or {}
            url = f"https://huggingface.co/{prefix}{step['repo']}/resolve/{step['rev']}/{urllib.parse.quote(source)}"
            self.download(url, dest / target, size=info.get("size"), sha256=lfs.get("oid") if lfs else None,
                          label=Path(source).name)

    def step_weights(self, step):
        manifest = None
        for base in (self.payload_dir, self.root):
            if base and (base / f"installer/{step['manifest']}.json").is_file():
                manifest = json.loads((base / f"installer/{step['manifest']}.json").read_text(encoding="utf-8"))
                break
        if manifest is None:
            raise SetupError(f"The {step['manifest']} list is missing.")
        swaps = step.get("variants", {}).get(self.variant(), {})
        manifest = [dict(item, path=swaps[item["destination"]][0], bytes=swaps[item["destination"]][1],
                         sha256=swaps[item["destination"]][2]) if item["destination"] in swaps else item
                    for item in manifest]
        for item in manifest:
            url = f"https://huggingface.co/{item['repository']}/resolve/{item['revision']}/{urllib.parse.quote(item['path'])}"
            self.download(url, self.path(step["dest"]) / item["destination"], size=item.get("bytes"),
                          sha256=item.get("sha256"), label=Path(item["path"]).name)
        target = self.path(step["dest"]) / "weights.json"
        target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    def step_python(self, step):
        directory = self.path(step["dir"])
        if any(directory.glob(f"cpython-{step['version']}-*/python.exe")):
            return
        self.say(f"Installing Python {step['version']}")
        self._run([self.uv(), "python", "install", step["version"], "--install-dir", directory, "--no-bin"],
                  env=self.uv_env(), label="Python")

    def step_copy_python(self, step):
        source, dest = self.path(step["source"]), self.path(step["dest"])
        if (dest / "python.exe").is_file():
            return
        self.say("Copying Python")
        shutil.copytree(source, dest, dirs_exist_ok=True)

    def step_venv(self, step):
        path = self.path(step["path"])
        if (path / "pyvenv.cfg").is_file():
            return
        self._run([self.uv(), "venv", path, "--python", self.path(step["python"])], env=self.uv_env(), label="Python")

    def lock_file(self, name):
        for base in (self.payload_dir, self.root):
            if base and (base / f"installer/locks/{name}.txt").is_file():
                return base / f"installer/locks/{name}.txt"
        raise SetupError(f"The package list {name} is missing.")

    def step_pip(self, step):
        lock = self.lock_file(step["lock"])
        if step.get("skip"):
            kept = [line for line in lock.read_text(encoding="utf-8").splitlines()
                    if not any(line.casefold().startswith(name.casefold()) for name in step["skip"])]
            lock = self.temp / f"{step['lock']}-filtered.txt"
            lock.write_text("\n".join(kept) + "\n", encoding="utf-8")
        flags = []
        if step.get("extra_index"):
            flags += ["--extra-index-url", step["extra_index"]]
        if step.get("find_links"):
            flags += ["--find-links", step["find_links"]]
        self.say(f"Installing Python packages ({step['lock']})")
        if "system" in step:
            python = self.path(step["system"])
            self._run([python, "-m", "pip", "install", "--no-warn-script-location", "--disable-pip-version-check",
                       "--break-system-packages", "-r", lock, *flags], label="Packages")
            return
        command = [self.uv(), "pip", "install", "-r", lock, "--index-strategy", "unsafe-best-match", *flags]
        if "venv" in step:
            command += ["--python", self.path(step["venv"]) / "Scripts/python.exe"]
        else:
            command += ["--target", self.path(step["target"]), "--python", self.path(step["python"])]
        self._run(command, env=self.uv_env(), label="Packages")

    def step_pip_local(self, step):
        command = [self.uv(), "pip", "install", "--no-deps"]
        command += ["-e", self.path(step["path"])] if step.get("editable") else [self.path(step["path"])]
        command += ["--python", self.path(step["venv"]) / "Scripts/python.exe"]
        self._run(command, env=self.uv_env(), label="Packages")

    def step_prebuilt(self, step):
        repo, version = self.release.get("repo"), self.release.get("version")
        if not repo:
            raise SetupError("This build has no release repository for prebuilt parts.")
        release = self.github_release(repo, f"v{version}" if version else "latest")
        name = f"prebuilt-{step['name']}.zip"
        asset = next((item for item in release.get("assets", []) if item["name"] == name), None)
        if asset is None:
            raise SetupError(f"The release has no {name}")
        archive = self.download(asset["browser_download_url"], self.temp / name, size=asset.get("size"),
                                sha256=(asset.get("digest") or "").removeprefix("sha256:") or None)
        self.extract(archive, self.path(step["dest"]))

    def step_cuda_redist(self, step):
        base = "https://developer.download.nvidia.com/compute/cuda/redist/"
        manifest = self.get_json(f"{base}redistrib_{step['version']}.json")
        for component in step["components"]:
            entry = manifest.get(component, {}).get("windows-x86_64")
            if not entry:
                continue
            archive = self.download(base + entry["relative_path"], self.temp / Path(entry["relative_path"]).name,
                                    size=int(entry["size"]), sha256=entry["sha256"], label=component)
            self.extract(archive, self.path(step["dest"]), strip=1)
            archive.unlink(missing_ok=True)

    def step_pack(self, step):
        source = (self.payload_dir or self.root) / "installer/packs" / step["name"]
        if not source.is_dir():
            raise SetupError(f"The installer is missing {step['name']}")
        shutil.copytree(source, self.path(step["dest"]), dirs_exist_ok=True)

    def step_run(self, step, extra=None):
        args = [self.fill(str(arg), extra) for arg in step["args"]]
        env = {key: self.fill(value, extra) for key, value in step.get("env", {}).items()}
        self.say(step.get("label", "Working"))
        self._run(args, env=env, cwd=self.root, label=step.get("label"))

    # -- Ollama
    def ollama_host(self):
        digest = hashlib.sha256(str(self.root.resolve()).casefold().encode("utf-8")).digest()
        return f"127.0.0.1:{41000 + int.from_bytes(digest[:2], 'big') % 8000}"

    def step_ollama_pull(self, step):
        model = step["model"]
        if model == "auto":
            model = self.chat_model()
        executable = self.path("runtime/ollama/ollama.exe")
        host = self.ollama_host()
        env = {**os.environ, "OLLAMA_HOST": host, "OLLAMA_MODELS": str(self.path("runtime/ollama/models")),
               "OLLAMA_NO_CLOUD": "1"}
        server = subprocess.Popen([str(executable), "serve"], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        try:
            for _ in range(120):
                try:
                    with urllib.request.urlopen(f"http://{host}/api/tags", timeout=2):
                        break
                except (urllib.error.URLError, OSError):
                    time.sleep(0.5)
            for attempt in range(6):
                try:
                    self._pull(host, model)
                    if step["model"] == "auto":
                        self._remember_chat_model(model)
                    return
                except (urllib.error.URLError, OSError, SetupError) as error:
                    if attempt == 5:
                        raise SetupError(f"Could not download {model}: {error}") from error
                    self.say("Connection dropped, resuming the model download…")
                    time.sleep(10 * (attempt + 1))
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()

    def _pull(self, host, model):
        data = json.dumps({"model": model, "stream": True}).encode("utf-8")
        request = urllib.request.Request(f"http://{host}/api/pull", data, {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=600) as response:
            for line in response:
                self._check()
                if not line.strip():
                    continue
                item = json.loads(line)
                if item.get("error"):
                    raise SetupError(item["error"])
                total, completed = item.get("total"), item.get("completed")
                if total and completed:
                    self.say(f"Downloading {model.split('/')[-1]} ({completed / 1024**3:.1f} of "
                             f"{total / 1024**3:.1f} GB)", completed / total)
                else:
                    self.say(item.get("status", "Downloading the model"))
                if item.get("status") == "success":
                    return

    def _remember_chat_model(self, model):
        path = self.path("custom/jaeger.json")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data["chat_model"] = model
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def chat_model(self):
        try:
            saved = json.loads(self.path("custom/jaeger.json").read_text(encoding="utf-8")).get("chat_model")
        except (OSError, ValueError):
            saved = ""
        if saved:
            return saved
        if self.variant("chat") == "standard":
            return f"{catalog.CHAT_REPO}:Q4_K_M"
        hw = self.hw or hardware()
        return catalog.chat_model_for(hw.get("vram"), hw.get("ram"))[0]


def feature_size(features):
    sizes = {key: catalog.FEATURES[key]["size"] for key in features}
    return sum(sizes.values())


if __name__ == "__main__":
    # Add features to an existing install from a console: python jaeger_setup.py pictures video
    root = Path(__file__).resolve().parent
    sys.path.insert(0, str(root))
    # A feature may name its version: video:small or chat:standard.
    wanted, variants = [], {}
    for argument in sys.argv[1:]:
        feature, _, version = argument.partition(":")
        wanted.append(feature)
        if version:
            variants[feature] = version
    installer = Installer(root, progress=lambda fraction, text: print(
        (f"{fraction * 100:5.1f}% " if fraction is not None else "       ") + text, flush=True))
    installer.variants.update(variants)
    try:
        print("Installed:", ", ".join(installer.install(wanted)))
    except (SetupError, Cancelled) as error:
        print(f"\nStopped: {error}\nRun the same install again to continue where it stopped.")
    if os.name == "nt" and sys.stdin and sys.stdin.isatty():
        input("\nPress Enter to close this window.")
