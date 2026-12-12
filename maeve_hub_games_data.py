"""Discover local game installs and launch selected games without a command shell."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
import json
import msvcrt
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import NamedTemporaryFile
from urllib.parse import quote
import winreg
from xml.etree import ElementTree

from maeve_archives import _local_drive


MANUAL_LIBRARY = Path(__file__).resolve().parent / "data" / "hub-games.json"
MAX_MANIFEST = 2 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_MANUAL = 500
STEAM_ID = re.compile(r"[1-9][0-9]{0,9}\Z")
EPIC_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}\Z")
AUMID = re.compile(r"[A-Za-z0-9.-]{1,80}_[a-z0-9]{13}![A-Za-z0-9_.-]{1,64}\Z")
VDF_TOKEN = re.compile(r'\s+|//[^\r\n]*|[{}]|"(?:\\.|[^"\\])*"|[^\s{}"/]+')
NO_LOCAL_FILE = (
    stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE | 0x40000 | 0x400000
)
STEAM_NON_GAMES = {"Steamworks Common Redistributables", "Steam Linux Runtime", "Proton"}
STEAM_ASSET_CACHE_ID = re.compile(r"[a-f0-9]{40}\Z", re.I)
MAX_COVER_BYTES = 12 * 1024 * 1024
PROGRAMDATA = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
POWERSHELL = SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"
EXPLORER = SYSTEM32.parent / "explorer.exe"


@dataclass(frozen=True)
class Game:
    title: str
    platform: str
    id: str
    summary: str = ""
    target: str = ""


def _local(path, *, directory=False):
    if (not path.is_absolute() or not _local_drive(path)
            or any(part == ".." or ":" in part or part.endswith((" ", ".")) for part in path.parts[1:])):
        return False
    try:
        for folder in reversed(path.parents):
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & NO_LOCAL_FILE:
                return False
        info = path.lstat()
        valid_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        return valid_type and not getattr(info, "st_file_attributes", 0) & NO_LOCAL_FILE
    except OSError:
        return False


def _bytes(path, limit=MAX_MANIFEST):
    if not _local(path):
        raise FileNotFoundError(path)
    with path.open("rb") as input_file:
        content = input_file.read(limit + 1)
    if len(content) > limit:
        raise ValueError("The local game manifest is too large.")
    return content


def _title(value):
    if isinstance(value, str):
        return " ".join("".join(char for char in value if char.isprintable() or char.isspace()).split())[:160]
    return ""


def _registry(hive, key, value):
    try:
        with winreg.OpenKey(hive, key) as regkey:
            result, kind = winreg.QueryValueEx(regkey, value)
        if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(result, str):
            return os.path.expandvars(result)
    except OSError:
        pass
    return ""


def _registered_protocol(scheme):
    return bool(_registry(winreg.HKEY_CLASSES_ROOT, rf"{scheme}\shell\open\command", ""))


def _vdf_tokens(data):
    end = 0
    for match in VDF_TOKEN.finditer(data):
        if match.start() != end:
            raise ValueError("Invalid VDF token.")
        end = match.end()
        text = match.group()
        if not text.isspace() and not text.startswith("//"):
            if text[0] == '"':
                yield re.sub(r'\\(["\\])', r"\1", text[1:-1]), False
            else:
                yield text, text in ("{", "}")
    if end != len(data):
        raise ValueError("Invalid VDF token.")


def _read_vdf(path):
    tokens = iter(_vdf_tokens(_bytes(path).decode("utf-8-sig", errors="replace")))

    def read_entries(depth):
        if depth > 16:
            raise ValueError("VDF nesting is too deep.")
        result = {}
        for key, special in tokens:
            if special:
                if key == "}" and depth:
                    return result
                raise ValueError("Invalid VDF nesting.")
            value, special = next(tokens, ("}", True))
            if special:
                if value != "{":
                    raise ValueError("Incomplete VDF entry.")
                value = read_entries(depth + 1)
            result[key.casefold()] = value
        if depth:
            raise ValueError("Incomplete VDF object.")
        return result

    return read_entries(0)


def _children(folder, pattern):
    if not _local(folder, directory=True):
        return ()
    try:
        return tuple(islice(folder.glob(pattern), MAX_ENTRIES))
    except OSError:
        return ()


def _steam_installations():
    installations = (
        _registry(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        _registry(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        _registry(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        str(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"),
    )
    return tuple(dict.fromkeys(Path(value) for value in installations if value and _local(Path(value) / "steam.exe")))


def _steam_roots():
    if not _registered_protocol("steam"):
        return ()
    installs = _steam_installations()
    roots = set(installs)
    for root in installs:
        for path in (root / "steamapps/libraryfolders.vdf", root / "config/libraryfolders.vdf"):
            try:
                libraries = _read_vdf(path).get("libraryfolders", {})
                for index, item in libraries.items():
                    library = item.get("path") if isinstance(item, dict) else item
                    if index.isdecimal() and isinstance(library, str) and len(roots) < 64:
                        candidate = Path(library)
                        if _local(candidate / "steamapps", directory=True):
                            roots.add(candidate)
            except (AttributeError, OSError, ValueError):
                continue
    return tuple(sorted(roots))


def _steam_game(path):
    try:
        game = _read_vdf(path).get("appstate")
        app_id = game.get("appid", "")
        title = _title(game.get("name"))
        directory = game.get("installdir", "")
        if (not STEAM_ID.fullmatch(app_id) or path.stem.casefold() != f"appmanifest_{app_id}"
                or not int(game.get("stateflags", 0)) & 4 or not title
                or not isinstance(directory, str) or Path(directory).name != directory
                or directory in ("", ".", "..", "Steamworks Shared")
                or title in STEAM_NON_GAMES or "soundtrack" in title.casefold()):
            return None
        install = path.parent / "common" / directory
        if _local(install, directory=True):
            return Game(title, "Steam", app_id, "Steam installation", str(path)), install
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return None


def _steam():
    for root in _steam_roots():
        for path in _children(root / "steamapps", "appmanifest_*.acf"):
            if game := _steam_game(path):
                yield game[0]


def _epic_manifest_folders():
    if not _registered_protocol("com.epicgames.launcher"):
        return ()
    locations = {PROGRAMDATA / "Epic/EpicGamesLauncher/Data/Manifests"}
    key = r"SOFTWARE\WOW6432Node\Epic Games\EpicGamesLauncher"
    if extra := _registry(winreg.HKEY_LOCAL_MACHINE, key, "AppDataPath"):
        locations.add(Path(extra) / "Manifests")
    return tuple(sorted(locations))


def _epic_game(path):
    try:
        game = json.loads(_bytes(path).decode("utf-8-sig"))
        title = _title(game.get("DisplayName"))
        namespace = game.get("CatalogNamespace", "")
        catalog_id = game.get("CatalogItemId", "")
        artifact = game.get("AppName", "")
        install = Path(game.get("InstallLocation", ""))
        executable = Path(game.get("LaunchExecutable", ""))
        if (not title or not EPIC_ID.fullmatch(artifact)
                or not EPIC_ID.fullmatch(namespace) or not EPIC_ID.fullmatch(catalog_id)
                or game.get("bIsApplication") is False or game.get("bIsIncompleteInstall")
                or game.get("MainGameAppName") not in (None, "", artifact)
                or executable.drive or executable.root or ".." in executable.parts
                or executable.suffix.casefold() != ".exe" or not _local(install / executable)):
            return None
        item = Game(title, "Epic", f"{namespace}:{catalog_id}:{artifact}", "Epic Games Launcher installation",
                    str(path))
        return item, install
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _epic():
    for folder in _epic_manifest_folders():
        for path in _children(folder, "*.item"):
            if game := _epic_game(path):
                yield game[0]


def _xbox_roots():
    for volume in os.listdrives():
        drive = Path(volume)
        if not _local_drive(drive):
            continue
        try:
            marker = _bytes(drive / ".GamingRoot", 4096)
            if not marker.startswith(b"RGBX\x01\x00\x00\x00"):
                continue
            location = Path(marker[8:].decode("utf-16-le").rstrip("\x00"))
            if (not location.parts or location.drive or location.root
                    or any(part in (".", "..") or ":" in part for part in location.parts)):
                continue
            root = drive / location
        except FileNotFoundError:
            root = drive / "XboxGames"
        except (OSError, ValueError):
            continue
        if _local(root, directory=True):
            yield root


def _xml(path):
    data = _bytes(path, 256 * 1024)
    if b"<!doctype" in data.replace(b"\x00", b"").lower():
        raise ValueError("Unexpected game manifest declaration.")
    return ElementTree.fromstring(data)


def _start_apps():
    command = ("$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
               "ConvertTo-Json -InputObject @(Get-StartApps | Select-Object Name,AppID) -Compress")
    try:
        result = subprocess.run([str(POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, encoding="utf-8", errors="replace", timeout=8,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
        apps = json.loads(result.stdout)
        return {row["AppID"]: _title(row["Name"]) for row in apps
                if isinstance(row.get("AppID"), str) and AUMID.fullmatch(row["AppID"])}
    except (AttributeError, KeyError, OSError, subprocess.SubprocessError, TypeError, ValueError):
        return {}


def _xbox_candidates(identity_filter=None, app_id_filter=None):
    for root in _xbox_roots():
        for folder in _children(root, "*"):
            for content in (folder / "Content", folder):
                try:
                    appx = _xml(content / "appxmanifest.xml")
                    identity = appx.find("./{*}Identity").get("Name")
                    if not identity or identity_filter is not None and identity.casefold() != identity_filter:
                        continue
                    game = _xml(content / "MicrosoftGame.config")
                    if identity != game.find("./{*}Identity").get("Name"):
                        continue
                    for application in appx.findall("./{*}Applications/{*}Application"):
                        app_id = application.get("Id", "").casefold()
                        if app_id and (app_id_filter is None or app_id == app_id_filter):
                            visuals = application.find("./{*}VisualElements")
                            logo = visuals.get("Square150x150Logo", "") if visuals is not None else ""
                            yield (identity.casefold(), app_id), folder, content, logo
                    break
                except (AttributeError, OSError, ValueError, ElementTree.ParseError):
                    continue


def _xbox():
    candidates = {}
    for key, folder, _, _ in _xbox_candidates():
        candidates.setdefault(key, folder.name)
    if not candidates:
        return
    for aumid, name in _start_apps().items():
        family, app_id = aumid.split("!", 1)
        key = family.rsplit("_", 1)[0].casefold(), app_id.casefold()
        if key in candidates:
            yield Game(name or candidates[key], "Xbox", aumid, "Windows-registered Xbox game", aumid)


def _manual_id(path):
    return os.path.normcase(str(path))


def _manual_entries():
    if not MANUAL_LIBRARY.exists():
        return ()
    try:
        records = json.loads(_bytes(MANUAL_LIBRARY, 1024 * 1024).decode("utf-8"))
        if not isinstance(records, list) or len(records) > MAX_MANUAL:
            raise ValueError
        entries = []
        for row in records:
            title = _title(row["title"])
            path = Path(row["path"])
            if not title or not path.is_absolute() or path.suffix.casefold() != ".exe":
                raise ValueError
            exists = _local(path)
            summary = f"Local executable · {path.name}" if exists else f"Executable missing · {path.name}"
            entries.append(Game(title, "Manual", _manual_id(path), summary, str(path)))
        return tuple(entries)
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise RuntimeError("The manually added games list could not be read.") from error


@contextmanager
def _edit_manual():
    MANUAL_LIBRARY.parent.mkdir(parents=True, exist_ok=True)
    lock = MANUAL_LIBRARY.with_suffix(".lock")
    with lock.open("a+b") as stream:
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("Another Hub window is updating the game list.") from error
        try:
            entries = list(_manual_entries())
            yield entries
            temporary = None
            try:
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=MANUAL_LIBRARY.parent,
                                        prefix=".hub-games-", suffix=".json", delete=False) as file:
                    temporary = Path(file.name)
                    json.dump([{"title": entry.title, "path": entry.target} for entry in entries], file,
                              ensure_ascii=False, indent=2)
                os.replace(temporary, MANUAL_LIBRARY)
            finally:
                if temporary:
                    temporary.unlink(missing_ok=True)
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def add_manual(path, title=None):
    path = Path(path)
    if path.suffix.casefold() != ".exe" or not _local(path):
        raise ValueError("Choose an existing game executable on a local drive.")
    name = _title(title) or _title(path.stem)
    if not name:
        raise ValueError("Enter a name for this game.")
    game = Game(name, "Manual", _manual_id(path), f"Local executable · {path.name}", str(path))
    with _edit_manual() as entries:
        entries[:] = [entry for entry in entries if entry.id != game.id]
        if len(entries) == MAX_MANUAL:
            raise RuntimeError("Remove a manually added game before adding another.")
        entries.append(game)
    return game


def remove_manual(game):
    if not isinstance(game, Game) or game.platform != "Manual":
        raise ValueError("Only manually added games can be removed here.")
    with _edit_manual() as entries:
        entries[:] = [entry for entry in entries if entry.id != game.id]


def list_games():
    distinct = {}
    for installed in (_steam(), _epic(), _xbox(), _manual_entries()):
        for game in installed:
            distinct.setdefault((game.platform, game.id.casefold()), game)
    return tuple(sorted(distinct.values(), key=lambda game: (game.title.casefold(), game.platform, game.id)))


def _manifest_game(game):
    path = Path(game.target)
    if game.platform == "Steam" and path.parent in {root / "steamapps" for root in _steam_roots()}:
        result = _steam_game(path)
    elif game.platform == "Epic" and path.suffix.casefold() == ".item" and path.parent in _epic_manifest_folders():
        result = _epic_game(path)
    else:
        return None
    return result if result and result[0].id == game.id else None


def _xbox_data(game):
    if game.id != game.target or not AUMID.fullmatch(game.id):
        return None
    family, app_id = game.id.split("!", 1)
    identity = family.rsplit("_", 1)[0].casefold()
    return next(_xbox_candidates(identity, app_id.casefold()), None)


def installation_folder(game):
    """Return a local installation folder for the selected, currently available game."""
    if not isinstance(game, Game):
        return None
    if game.platform in ("Steam", "Epic"):
        result = _manifest_game(game)
        return result[1] if result else None
    if game.platform == "Xbox":
        result = _xbox_data(game) if game.id in _start_apps() else None
        return result[1] if result and _local(result[1], directory=True) else None
    if game.platform == "Manual":
        path = Path(game.target)
        if _local(path) and any(entry.id == game.id and entry.target == game.target for entry in _manual_entries()):
            return path.parent
    return None


def _valid_cover(path):
    if not _local(path):
        return False
    try:
        return 0 < path.stat().st_size <= MAX_COVER_BYTES
    except OSError:
        return False


def _steam_cover(game, wide):
    if not STEAM_ID.fullmatch(game.id):
        return None
    covers = ("library_capsule.jpg", "library_600x900.jpg", "library_capsule.png", "library_600x900.png")
    heroes = ("library_hero.jpg", "library_hero.png", "library_header.jpg", "header.jpg")
    names = (*heroes, *covers) if wide else (*covers, *heroes)
    for install in _steam_installations():
        cache = install / "appcache/librarycache"
        folder = cache / game.id
        nested = tuple(path for path in _children(folder, "*") if STEAM_ASSET_CACHE_ID.fullmatch(path.name)
                       and _local(path, directory=True))
        for name in names:
            for path in (folder / name, *(child / name for child in nested), cache / f"{game.id}_{name}"):
                if _valid_cover(path):
                    return path
    return None


def cover_path(game, *, wide=False):
    """Use Steam's cached art or a registered Xbox package's local logo when available."""
    if not isinstance(game, Game):
        return None
    if game.platform == "Steam":
        return _steam_cover(game, wide)
    if game.platform == "Xbox" and (data := _xbox_data(game)):
        _, _, content, logo = data
        relative = Path(logo)
        if not relative.drive and not relative.root and relative.suffix.casefold() == ".png":
            logo_path = content / relative
            if _valid_cover(logo_path):
                return logo_path
    return None


def launch(game):
    if not isinstance(game, Game):
        raise ValueError("Choose a game from the library.")
    inventory = {"Steam": _steam, "Epic": _epic, "Xbox": _xbox, "Manual": _manual_entries}.get(game.platform)
    if inventory is None:
        raise ValueError("Choose a game from the library.")
    current = next((entry for entry in inventory() if entry.id == game.id and entry.target == game.target), None)
    if current is None:
        raise RuntimeError("This game moved or is no longer installed. Refresh the library.")
    try:
        if current.platform == "Steam":
            os.startfile(f"steam://rungameid/{current.id}")
        elif current.platform == "Epic":
            os.startfile(f"com.epicgames.launcher://apps/{quote(current.id, safe='')}?action=launch")
        elif current.platform == "Xbox":
            subprocess.Popen([str(EXPLORER), rf"shell:AppsFolder\{current.id}"])
        else:
            path = Path(current.target)
            if not _local(path):
                raise RuntimeError("The selected executable is no longer available on this device.")
            subprocess.Popen([str(path)], cwd=path.parent)
    except OSError as error:
        raise RuntimeError(f"Windows could not start {current.title}.") from error
