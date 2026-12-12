"""JaegerAI self-update from the GitHub releases named in jaeger_release.json.

check() asks GitHub for the newest release; apply(found) downloads jaeger-app-<version>.zip, checks its SHA-256,
archives every file it is about to replace into backups/update-<old version>/, and unpacks the new code over the
install. What the user made stays untouched: her identity, settings, instructions, skills, styles, characters,
chats, memories, pictures, downloads and models. Package lists that changed are reinstalled for the features this
PC has, and her colors are re-applied to the new pages.
Standard library only, so it also runs from a console: python jaeger_update.py [--check]
"""

import hashlib
import json
import re
import shutil
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
USER_AGENT = "JaegerAI-Updater/1.0"

# Never written by an update (relative paths, posix style). custom/ files are only added when missing.
KEEP_PREFIXES = ("data/", "outputs/", "runtime/", "backups/", "ai-toolkit/", "custom/")
KEEP_FILES = {"MAEVE_IDENTITY.md"}


def release_info(root=ROOT):
    try:
        return json.loads((Path(root) / "jaeger_release.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def current_version(root=ROOT):
    return release_info(root).get("version", "0")


def _version_key(text):
    return tuple(int(part) for part in re.findall(r"\d+", str(text))[:4]) or (0,)


def _get_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def check(root=ROOT):
    """The newest release if it is newer than this install, else None. Raises if GitHub can't be reached."""
    info = release_info(root)
    repo = info.get("repo")
    if not repo:
        raise RuntimeError("this copy has no update address")
    latest = _get_json(f"https://api.github.com/repos/{repo}/releases/latest")
    version = str(latest.get("tag_name", "")).lstrip("vV")
    if not version or _version_key(version) <= _version_key(info.get("version", "0")):
        return None
    assets = {item["name"]: item for item in latest.get("assets", [])}
    name = f"jaeger-app-{version}.zip"
    if name not in assets:
        raise RuntimeError(f"release {version} has no {name}")
    sha = assets.get(name + ".sha256")
    return {"version": version, "notes": latest.get("body") or "", "url": assets[name]["browser_download_url"],
            "size": assets[name].get("size"), "sha_url": sha["browser_download_url"] if sha else None,
            "name": name}


def _download(url, dest, progress):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response, open(dest, "wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        have = 0
        while chunk := response.read(1024 * 256):
            handle.write(chunk)
            have += len(chunk)
            progress(have / total if total else None, f"Downloading the update ({have / 1024**2:.1f} MB)")
    return dest


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _kept(relative, root):
    if relative in KEEP_FILES:
        return True
    if relative.startswith("custom/"):
        return (root / relative).exists()        # add new defaults, never overwrite the user's own
    return relative.startswith(KEEP_PREFIXES)


def _lock_hashes(root):
    folder = root / "installer/locks"
    return {path.stem: _sha256(path) for path in folder.glob("*.txt")} if folder.is_dir() else {}


def apply(found, root=ROOT, progress=None):
    """Install `found` (from check()). Returns a short report string."""
    root = Path(root)
    progress = progress or (lambda fraction, text: None)
    old_version = current_version(root)
    work = root / "runtime/downloads/updates"
    work.mkdir(parents=True, exist_ok=True)
    archive = _download(found["url"], work / found["name"], progress)
    if found.get("size") and archive.stat().st_size != found["size"]:
        raise RuntimeError("the update download is incomplete; try again")
    if found.get("sha_url"):
        sha_file = _download(found["sha_url"], work / (found["name"] + ".sha256"), lambda *_: None)
        expected = sha_file.read_text(encoding="utf-8").split()[0].lower()
        if _sha256(archive) != expected:
            archive.unlink(missing_ok=True)
            raise RuntimeError("the update failed its checksum; try again")

    locks_before = _lock_hashes(root)
    backup = root / "backups" / f"update-{old_version}-{time.strftime('%Y%m%d-%H%M%S')}"
    replaced = added = skipped = 0
    with zipfile.ZipFile(archive) as bundle:
        names = [name for name in bundle.namelist() if not name.endswith("/")]
        # Recolored files are rebuilt from their new untouched copies by apply_theme_files() below.
        themed = {"assets/" + name[len("assets/_theme-base/"):] for name in names
                  if name.startswith("assets/_theme-base/")}
        for number, name in enumerate(names, 1):
            relative = name.replace("\\", "/").lstrip("/")
            if ".." in Path(relative).parts:
                continue
            if _kept(relative, root) or relative in themed:
                skipped += 1
                continue
            target = root / relative
            data = bundle.read(name)
            if target.is_file():
                if target.read_bytes() == data:
                    continue
                saved = backup / relative
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
                replaced += 1
            else:
                added += 1
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".jaeger-new")
            temporary.write_bytes(data)
            temporary.replace(target)
            if number % 50 == 0:
                progress(number / len(names), f"Unpacking the update ({number} of {len(names)} files)")
    archive.unlink(missing_ok=True)

    changed_locks = {name for name, digest in _lock_hashes(root).items() if locks_before.get(name) != digest}
    reinstalled = _refresh_packages(root, changed_locks, progress) if changed_locks else []
    try:
        sys.path.insert(0, str(root))
        import jaeger_brand
        jaeger_brand.apply_theme_files()
    except Exception:  # noqa: BLE001 - colors fall back to the default until the next theme change
        pass
    report = f"Updated {old_version} -> {found['version']}: {replaced} files replaced, {added} added"
    if replaced:
        report += f" (old copies in {backup.relative_to(root)})"
    if reinstalled:
        report += f"; refreshed packages for {', '.join(reinstalled)}"
    _log(root, report)
    return report


def _refresh_packages(root, changed_locks, progress):
    """Re-run the pip steps that use a changed package list, for the features this PC has installed."""
    import importlib
    sys.path.insert(0, str(root))
    import jaeger_catalog
    import jaeger_setup
    importlib.reload(jaeger_catalog)
    importlib.reload(jaeger_setup)
    installer = jaeger_setup.Installer(root, progress=progress)
    installer.temp.mkdir(parents=True, exist_ok=True)
    done = []
    for feature in jaeger_catalog.ORDER:
        if feature not in installer.installed():
            continue
        steps = [step for step in jaeger_catalog.FEATURES[feature]["steps"]
                 if step["type"] == "pip" and step.get("lock") in changed_locks]
        for step in steps:
            installer.feature = feature
            installer.step_label = jaeger_catalog.FEATURES[feature]["title"]
            installer.run_step(step)
        if steps:
            done.append(feature)
    return done


def _log(root, text):
    try:
        path = root / "data/install.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


if __name__ == "__main__":
    found = check()
    if not found:
        print(f"Up to date ({current_version()}).")
    elif "--check" in sys.argv:
        print(f"Version {found['version']} is available (you have {current_version()}).")
    else:
        print(apply(found, progress=lambda fraction, text: print(text, flush=True)))
