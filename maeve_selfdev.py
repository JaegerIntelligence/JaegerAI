"""Tools that let Maeve safely work on her own code: git checkpoints, undo, self-checks, restart and screenshots."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import base64
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent
MAEVE_PREFIX = "Maeve: "
CHECKPOINT_PREFIX = "Checkpoint before Maeve's edit: "
_restart = threading.Event()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _git(*args, check=True):
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW, timeout=120)
    if check and result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or f"git {args[0]} failed")
    return result.stdout.strip()


def has_repo():
    return (ROOT / ".git").exists() and shutil.which("git") is not None


def inside_maeve(path):
    try:
        return Path(path).resolve().is_relative_to(ROOT)
    except (OSError, ValueError):
        return False


def _ignored(path):
    return subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=ROOT, creationflags=NO_WINDOW).returncode == 0


def checkpoint(task):
    """Commit any pending work so Maeve's next edit can be undone on its own. Returns a short message."""
    if not has_repo():
        return None
    _git("add", "-A")
    if _git("status", "--porcelain"):
        _git("commit", "-q", "-m", CHECKPOINT_PREFIX + task[:120])
        return "Saved a checkpoint first."
    return None


def commit_changes(task, files):
    """Commit Maeve's edits to her own files as one undoable step."""
    tracked = [str(Path(file).resolve()) for file in files if inside_maeve(file) and not _ignored(file)]
    if not tracked or not has_repo():
        return None
    _git("add", "-A", "--", *tracked)
    if not _git("diff", "--cached", "--name-only"):
        return None
    _git("commit", "-q", "-m", MAEVE_PREFIX + " ".join(task.split())[:120])
    return _git("rev-parse", "--short", "HEAD")


def history(limit=10):
    if not has_repo():
        return []
    lines = _git("log", f"-{limit}", "--pretty=format:%h|%ar|%s").splitlines()
    return [line.split("|", 2) for line in lines if line]


def undo():
    """Revert Maeve's most recent self-edit that has not been undone yet."""
    if not has_repo():
        return "There's no git history to undo from."
    reverted = set()
    for commit, _, subject in history(200):
        if subject.startswith('Revert "' + MAEVE_PREFIX):
            reverted.add(subject.removeprefix('Revert "').removesuffix('"'))
            continue
        if subject.startswith(MAEVE_PREFIX):
            if subject in reverted:
                reverted.discard(subject)
                continue
            checkpoint("before undo")
            _git("revert", "--no-edit", commit)
            files = _git("show", "--name-only", "--pretty=format:", commit)
            return f"Undid {subject} ({commit}). Restored: {', '.join(files.split()) or 'no files'}. Restart Maeve if code changed."
    return "I haven't made any edits to myself that can be undone."


def bundled_python():
    found = sorted((ROOT / "ai-toolkit/.uv/python").glob("cpython-3.12.*-windows-x86_64-none/python.exe"))
    return found[-1] if found else Path(sys.executable)


def self_check(launch=True, seconds=15):
    """Compile Maeve's code and, optionally, test-launch the desktop app with copies of her databases."""
    python = str(bundled_python())
    files = [str(path) for path in sorted(ROOT.glob("*.py")) + sorted((ROOT / "tools").glob("*.py"))]
    report = []
    compiled = subprocess.run([python, "-B", "-X", "utf8", "-c",
                               "import sys\nbad=0\nfor f in sys.argv[1:]:\n try: compile(open(f,encoding='utf-8').read(), f, 'exec')\n except Exception as e: bad+=1; print(e)\nprint(f'{len(sys.argv)-1-bad} of {len(sys.argv)-1} files compile')",
                               *files], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              creationflags=NO_WINDOW, timeout=180)
    report.append(compiled.stdout.strip() or compiled.stderr.strip())
    imported = subprocess.run([python, "-B", "-X", "utf8", "-c",
                               "import maeve, maeve_ui, maeve_agent, maeve_config, maeve_selfdev; print('Core modules import')"],
                              cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              creationflags=NO_WINDOW, timeout=180)
    report.append((imported.stdout.strip() + "\n" + imported.stderr.strip()[-2000:]).strip())
    if launch and imported.returncode == 0:
        with tempfile.TemporaryDirectory() as folder:
            pro, personal = Path(folder) / "pro.sqlite3", Path(folder) / "personal.sqlite3"
            for source, target in ((ROOT / "data/maeve-professional.sqlite3", pro), (ROOT / "data/maeve.sqlite3", personal)):
                if source.exists():
                    shutil.copy2(source, target)
            log = Path(folder) / "launch.log"
            with log.open("wb") as output:
                process = subprocess.Popen([python, "-X", "utf8", "-B", "maeve.py", "--gui", "--db", str(pro),
                                            "--personal-db", str(personal)], cwd=ROOT, stdout=output, stderr=output,
                                           env={**os.environ, "MAEVE_SELF_CHECK": "1"})
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline and process.poll() is None:
                    time.sleep(0.25)
                alive = process.poll() is None
                if alive:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                                   creationflags=NO_WINDOW)
                process.wait()
            errors = log.read_text(encoding="utf-8", errors="replace").strip()
            if alive and "Traceback" not in errors:
                report.append(f"Test launch: the desktop app opened and ran for {seconds} seconds without errors.")
            else:
                report.append(f"Test launch FAILED (exit code {process.returncode}).\n{errors[-3000:]}")
    return "\n".join(report)


def request_restart():
    _restart.set()
    return "Restart scheduled. Maeve will close and reopen after this reply."


def restart_requested():
    return _restart.is_set()


def relaunch(argv):
    """Start a fresh copy of Maeve a few seconds after this one closes."""
    python = str(bundled_python())
    args = " ".join(f"'{arg}'" for arg in argv)
    command = f"Start-Sleep -Seconds 4; Set-Location '{ROOT}'; & '{python}' -X utf8 -B {args}"
    base = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    for flags in (base | subprocess.CREATE_BREAKAWAY_FROM_JOB, base):
        try:
            subprocess.Popen(["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", command],
                             creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            continue


def screenshot(max_width=1600):
    """Capture the primary screen as base64 PNG, scaled down to max_width."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "screen.png"
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
            "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
            "$g=[System.Drawing.Graphics]::FromImage($i);$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
            f"$w=[Math]::Min({max_width},$b.Width);$h=[int]($b.Height*$w/$b.Width);"
            "$s=New-Object System.Drawing.Bitmap $i,$w,$h;"
            f"$s.Save('{path}',[System.Drawing.Imaging.ImageFormat]::Png)"
        )
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                       creationflags=NO_WINDOW, timeout=30, check=True)
        return base64.b64encode(path.read_bytes()).decode("ascii")


def encode_image(path, max_width=1600):
    path = Path(path)
    if path.suffix.casefold() not in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"):
        raise ValueError("Choose a PNG, JPEG, BMP, GIF or WebP image.")
    if path.suffix.casefold() == ".webp" or path.stat().st_size > 6_000_000:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "image.png"
            script = (
                "Add-Type -AssemblyName System.Drawing;"
                f"$i=[System.Drawing.Image]::FromFile('{path}');$w=[Math]::Min({max_width},$i.Width);"
                "$h=[int]($i.Height*$w/$i.Width);$s=New-Object System.Drawing.Bitmap $i,$w,$h;"
                f"$s.Save('{target}',[System.Drawing.Imaging.ImageFormat]::Png)"
            )
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, creationflags=NO_WINDOW, timeout=30, check=True)
            return base64.b64encode(target.read_bytes()).decode("ascii")
    return base64.b64encode(path.read_bytes()).decode("ascii")


# ----- self-repair: noticing a fix request, guarding what she may change, checking and rolling back -----

import re  # noqa: E402

_FIX_WORD = re.compile(r"\b(?:fix(?:es|ed|ing)?|troubleshoot\w*|debug\w*|repair\w*|patch\w*|update (?:your|yourself)|"
                       r"look into (?:it|this|that|why)|figure out why)\b", re.I)
_PROBLEM_WORD = re.compile(
    r"\b(?:bugs?|buggy|glitch\w*|broken|break(?:s|ing)?|issues?|problems?|errors?|crash\w*|wrong|"
    r"(?:is|are|was|isn['’]?t|aren['’]?t|not|never) (?:working|keeping|following|maintaining|holding|staying)|"
    r"messing (?:up|it up)|mess(?:es|ed)? up|keeps? (?:on )?(?:messing|getting|doing|making|sending|ignoring|losing|"
    r"changing|forgetting|adding)|ignor\w+|instead of|even though|"
    r"your (?:code|image generation|picture|photo|generation|pipeline|prompts?|voice|app|settings))\b", re.I)
_ABOUT_HER = re.compile(r"\b(?:you|your|yourself|maeve|her code|the app|image generation|generat\w+)\b", re.I)


def is_fix_request(text):
    """True when the user reports something Maeve does wrong and asks her to fix it (or to troubleshoot it).

    These go to her tools, so she inspects and changes her real code instead of only promising to.
    """
    text = text or ""
    if re.search(r"\b(?:troubleshoot|debug)\w*\b", text, re.I) and _ABOUT_HER.search(text):
        return True
    return bool(_FIX_WORD.search(text) and _PROBLEM_WORD.search(text) and _ABOUT_HER.search(text))


_BUILD_WORD = re.compile(r"\b(?:make|build|create|write|code|program|develop|put|save)\b", re.I)
_WINDOWS_PATH = re.compile(r"(?<![\w/])[A-Za-z]:\\")
_BUILD_THING = re.compile(r"\b(?:game|app|program|website|web page|script|tool|html file|project)\b", re.I)
_BUILD_PLACE = re.compile(r"\b(?:file|folder|\.html|\.py|\.exe|on (?:my|this) (?:pc|computer)|desktop)\b", re.I)


def is_build_request(text):
    """True when the user asks her to make something as real files on this PC ("make a game in C:\\...\\index.html").

    These go straight to her tools: answering in chat would only print code (and can claim a file was saved when
    nothing was). Found in the falling-block game test, 2026-12-12."""
    text = text or ""
    if not _BUILD_WORD.search(text):
        return False
    return bool(_WINDOWS_PATH.search(text) or (_BUILD_THING.search(text) and _BUILD_PLACE.search(text)))


# The user's rules: she never changes her personality, her look, or her models, never adds guidelines he didn't
# set, and never deletes art. These are enforced here, not left to the model.
PROTECTED_FILES = {"MAEVE_IDENTITY.md", "AGENTS.md", "custom/instructions.md", "custom/instructions-personal.md",
                   "custom/instructions-professional.md"}
PROTECTED_DIRS = ("References", "assets", "outputs", "ai-toolkit", "runtime", "Maeve-Dataset", "Blender Assets",
                  "1080p Archive", "3d model for body", "Mizamo Animations", "backups", "custom/styles",
                  "custom/skills", ".git")
ART_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".psd", ".blend", ".fbx", ".glb",
                ".gltf", ".obj", ".mp4", ".webm", ".mov", ".wav", ".mp3", ".flac", ".ogg", ".safetensors", ".gguf",
                ".ckpt", ".pt", ".pth", ".onnx", ".bin"}
# The pages of Maeve's own windows are code, not art: she may fix and extend these text files (The user, 2026-12-08:
# Maeve should be able to troubleshoot, repair and add to Maeve Tales on her own while he's offline).
EDITABLE_PAGES = ("assets/tales/", "assets/books/")
PAGE_SUFFIXES = {".html", ".js", ".css", ".json", ".md"}
OUTPUT_CODE_SUFFIXES = PAGE_SUFFIXES | {".txt", ".py", ".cs", ".cpp", ".h", ".ps1", ".cmd", ".bat", ".uproject", ".ini",
                                        ".csv", ".xml", ".yaml", ".yml", ".toml", ".shader", ".gd", ".lua"}
# Lines in her code that hold her persona, her look or her models. A change touching one is refused.
PROTECTED_LINE = re.compile(
    r"PROFESSIONAL_PROMPT|WORKSPACE_PROMPTS|MAEVE_IDENTITY|identity_prompt|^\s*MODEL\s*=|CHAT_MODEL|MAEVE_CHAT_MODEL|CODE_MODEL|MAEVE_CODE_MODEL|"
    r"IMAGE_ADAPTER|PARTNER_ADAPTER|PARTNER_VISUAL|jaegerchar|partnerchar|\.safetensors|\.gguf|hf\.co/|"
    r"SWEATSHIRT\s*=|CORSET_DRESS\s*=|REFERENCES\s*=|PORTRAITS\s*=|KREA_MODELS|^\s*(?:ENCODER|VAE)\s*=|"
    r"\"(?:chat_model|model|vision_model|image_model|lora|adapter)\"\s*:")


def protected_reason(path, before="", after=""):
    """Why Maeve may not make this change to her own files, or "" when she may.

    before/after: the file's text before and after the change, to check the lines that change.
    """
    try:
        file = Path(path).resolve()
    except (OSError, ValueError):
        return ""
    if not inside_maeve(file):
        return ""
    relative = file.relative_to(ROOT).as_posix()
    if relative in PROTECTED_FILES:
        return (f"{relative} holds your identity or the user's own instructions. The user's rule: you never change your "
                "personality or add guidelines he didn't set. Tell him what you'd want changed there instead.")
    editable_page = relative.startswith(EDITABLE_PAGES) and file.suffix.casefold() in PAGE_SUFFIXES
    # Games and other things she builds live in outputs (the game-making skill's default folder): their code is not
    # art, so she may write it. Pictures, models and sounds there stay protected below.
    editable_page = editable_page or (relative.startswith("outputs/") and file.suffix.casefold() in OUTPUT_CODE_SUFFIXES)
    if not editable_page and any(relative == folder or relative.startswith(folder + "/") for folder in PROTECTED_DIRS):
        return (f"{relative} is in {relative.split('/')[0]}, which holds art, models, references or backups. You don't "
                "change those yourself (and art is never deleted). Change code or settings instead.")
    if file.suffix.casefold() in ART_SUFFIXES:
        return f"{relative} is art or a model file. You never change or delete those."
    if before or after:
        import difflib

        old_lines, new_lines = before.splitlines(), after.splitlines()

        def statement(lines, index):
            """The line and the top-level statement it belongs to (a multi-line prompt string's first line)."""
            index = min(index, len(lines) - 1)
            found = [lines[index]] if index >= 0 else []
            while index > 0 and (not lines[index][:1].strip() or lines[index].startswith((")", "]", "}"))):
                index -= 1
                if lines[index][:1].strip() and not lines[index].startswith((")", "]", "}")):
                    found.append(lines[index])
            return found

        matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            touched = [line for index in range(i1, max(i2, i1 + 1)) for line in statement(old_lines, index)]
            touched += [line for index in range(j1, max(j2, j1 + 1)) for line in statement(new_lines, index)]
            for line in touched:
                if PROTECTED_LINE.search(line):
                    return ("this change touches code that sets your persona, your look or your models "
                            f"({line.strip()[:160]}). The user's rule: those stay as they are. Make the fix around it.")
    return ""


_COMMAND_WRITES = re.compile(r"\b(?:Set-Content|Add-Content|Out-File|Remove-Item|Move-Item|Rename-Item|Copy-Item|del|"
                             r"rm|rmdir|erase|ren|move|mv|cp|git\s+(?:checkout|reset|rm|clean|restore))\b|>", re.I)


def protected_command_reason(command):
    """Refuse a command that would write, move or delete a protected file of Maeve's."""
    if not _COMMAND_WRITES.search(command or ""):
        return ""
    lowered = (command or "").replace("\\", "/").casefold()
    for name in [*PROTECTED_FILES, *PROTECTED_DIRS]:
        if (str(ROOT).replace("\\", "/").casefold() + "/" + name.casefold()) in lowered:
            return (f"this command could change or delete {name}, which the user's rules keep as it is. Use "
                    "edit_file on code instead, or tell him what you'd want changed.")
    return ""


def head():
    return _git("rev-parse", "HEAD") if has_repo() else None


def run_tests(pattern="test_*.py", timeout=300):
    """Run Maeve's own tests (tests/test_*.py) with her Python. Returns (passed, output)."""
    folder = ROOT / "tests"
    if not folder.is_dir():
        return True, "There are no tests yet (tests folder is missing)."
    result = subprocess.run([str(bundled_python()), "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "tests",
                             "-t", ".", "-p", pattern or "test_*.py"], cwd=ROOT, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=timeout)
    output = (result.stdout + "\n" + result.stderr).strip()
    return result.returncode == 0, output[-6000:]


def quick_check(files):
    """The check that runs automatically after Maeve changes her own code: compile the changed Python files,
    import the core modules, and run her tests. Returns (passed, report)."""
    python = str(bundled_python())
    report, passed = [], True
    code = [str(Path(file)) for file in files if str(file).endswith(".py") and Path(file).exists()]
    if code:
        compiled = subprocess.run([python, "-B", "-X", "utf8", "-c",
                                   "import sys\nbad=0\nfor f in sys.argv[1:]:\n try: compile(open(f,encoding='utf-8').read(), f, 'exec')\n except Exception as e: bad+=1; print(f'{f}: {e}')\nsys.exit(bad)",
                                   *code], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  creationflags=NO_WINDOW, timeout=180)
        passed &= compiled.returncode == 0
        report.append("Changed files compile." if compiled.returncode == 0 else "Compile errors:\n" + compiled.stdout[-2000:])
    imported = subprocess.run([python, "-B", "-X", "utf8", "-c",
                               "import maeve, maeve_ui, maeve_agent, maeve_config, maeve_selfdev, maeve_appearance"],
                              cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              creationflags=NO_WINDOW, timeout=180)
    passed &= imported.returncode == 0
    report.append("Core modules import." if imported.returncode == 0 else "Import failed:\n" + imported.stderr[-2000:])
    tests_passed, output = run_tests()
    passed &= tests_passed
    last = output.strip().splitlines()[-1] if output.strip() else ""
    report.append(f"Tests: {last}" if tests_passed else "Tests failed:\n" + output[-3000:])
    return passed, "\n".join(report)


def roll_back(start, files):
    """Put Maeve's changed files back the way they were at commit start (before her edits in this task).
    Files she created in this task are moved to backups/rejected-changes, never deleted."""
    restored, moved = [], []
    for file in dict.fromkeys(Path(item).resolve() for item in files):
        if not inside_maeve(file):
            continue
        relative = file.relative_to(ROOT).as_posix()
        existed = start and subprocess.run(["git", "cat-file", "-e", f"{start}:{relative}"], cwd=ROOT,
                                           capture_output=True, creationflags=NO_WINDOW).returncode == 0
        if existed:
            _git("checkout", start, "--", relative)
            restored.append(relative)
        elif file.exists():
            target = ROOT / "backups/rejected-changes" / time.strftime("%Y%m%d-%H%M%S") / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(file), str(target))
            moved.append(f"{relative} (moved to {target.relative_to(ROOT).as_posix()})")
    return restored, moved
