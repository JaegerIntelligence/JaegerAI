"""Watch the user play-test a game: screenshots every few seconds and the game's own log, while he plays.

Maeve's model is unloaded from the GPU while he plays so the game runs smoothly; she looks at the pictures and the
log afterwards (maeve_agent.Agent.watch_me_play) and writes down the bugs she finds.

  python maeve_playwatch.py <game.exe or process name or "unreal"> [minutes]   record only, for testing
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import base64
from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "outputs" / "playtest"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PROBLEM = re.compile(r"error|exception|fatal|crash|assert|nullreference|missing|failed|accessed none|warning",
                     re.IGNORECASE)
NOISE = re.compile(r"LogStreaming|LogShaderCompilers|LogD3D|LogRHI|LogTemp: Warning: Display|deprecated|info queue interface", re.IGNORECASE)


def running(name):
    """Is a process with this image name (game.exe) running?"""
    found = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH"], capture_output=True, text=True,
                           creationflags=NO_WINDOW)
    return name.lower() in found.stdout.lower()


def unreal_playing():
    import maeve_unreal

    ok, text = maeve_unreal.run("print('PLAYING' if unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)"
                                ".is_in_play_in_editor() else 'IDLE')", timeout=20)
    return ok and "PLAYING" in text


WINDOW_SHOT = r"""
Add-Type -AssemblyName System.Drawing
Add-Type 'using System; using System.Runtime.InteropServices; public static class WatchWin {
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  public struct RECT { public int Left, Top, Right, Bottom; } }'
$p = Get-Process -Name '{name}' -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $p -or [WatchWin]::IsIconic($p.MainWindowHandle)) { exit 3 }
$r = New-Object WatchWin+RECT
[void][WatchWin]::GetWindowRect($p.MainWindowHandle, [ref]$r)
$w = $r.Right - $r.Left; $h = $r.Bottom - $r.Top
if ($w -lt 50 -or $h -lt 50) { exit 3 }
$i = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($i)
$g.CopyFromScreen($r.Left, $r.Top, 0, 0, $i.Size)
$i.Save('{path}', [System.Drawing.Imaging.ImageFormat]::Png)
"""


def screenshot(path, width=1280, window_of=None):
    """Save a screenshot: just the game's window when window_of (Game.exe) has one on screen, else the screen."""
    if window_of:
        script = WINDOW_SHOT.replace("{name}", Path(window_of).stem.replace("'", "")).replace("{path}", str(path))
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, creationflags=NO_WINDOW, timeout=30)
        if done.returncode == 0 and path.is_file():
            return path
    import maeve_selfdev

    path.write_bytes(base64.b64decode(maeve_selfdev.screenshot(width)))
    return path


def logs_since(started, extra=()):
    """Problem lines from game logs written while he played: Unity (LocalLow/.../Player.log), packaged Unreal
    (<game folder>/<Name>/Saved/Logs) and the Unreal editor (<project>/Saved/Logs)."""
    places = [Path(os.environ.get("USERPROFILE", "")) / "AppData/LocalLow", *map(Path, extra)]
    found = []
    for place in places:
        if not place.is_dir():
            continue
        for log in place.rglob("*.log"):
            try:
                if log.stat().st_mtime >= started - 5 and "playtest" not in log.parts:
                    found.append(log)
            except OSError:
                continue
    lines = []
    for log in found[:6]:
        try:
            text = log.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        hits = [line.strip() for line in text if PROBLEM.search(line) and not NOISE.search(line)]
        seen, unique = set(), []
        for line in hits:
            key = re.sub(r"^\[[^\]]*\]\[[^\]]*\]", "", line)[:160]
            if key not in seen:
                seen.add(key)
                unique.append(line[:300])
        if unique:
            lines.append(f"{log} ({len(unique)} problem lines):\n" + "\n".join(unique[-40:]))
    return lines


def record(game=None, minutes=20, every=5, cancelled=lambda: False, status=lambda _text: None, launch=True):
    """Record a play session. game: a game .exe (launched unless it's already running), a running process name
    (Game.exe), "unreal" for Play In Editor, or None to watch the screen for the given minutes.
    Returns (folder, [screenshots with seconds], log lines, how it ended)."""
    folder = OUT / f"watch-{datetime.now():%Y%m%d-%H%M%S}"
    folder.mkdir(parents=True, exist_ok=True)
    started = time.time()
    deadline = time.monotonic() + max(1, min(float(minutes or 20), 120)) * 60
    process = None
    check = lambda: True  # noqa: E731 - still playing?
    game_text = str(game or "").strip()
    if game_text.lower() in ("unreal", "unreal editor", "pie"):
        status("Waiting for you to press Play in Unreal Editor…")
        wait_until = time.monotonic() + 180
        while not unreal_playing():
            if cancelled() or time.monotonic() > wait_until:
                return folder, [], [], "Play wasn't pressed in Unreal Editor within 3 minutes."
            time.sleep(2)
        check = unreal_playing
    elif game_text.lower().endswith(".exe") and Path(game_text).is_file():
        name = Path(game_text).name
        if launch and not running(name):
            process = subprocess.Popen([game_text], cwd=str(Path(game_text).parent))
            time.sleep(3)
        check = (lambda: process.poll() is None) if process else (lambda: running(name))
    elif game_text.lower().endswith(".exe"):
        if not running(game_text):
            return folder, [], [], f"{game_text} isn't running. Start the game first, or give its full path."
        check = lambda: running(game_text)  # noqa: E731
    window = Path(game_text).name if game_text.lower().endswith(".exe") else None
    shots, ended = [], "time ran out"
    last = 0.0
    while True:
        if cancelled():
            ended = "you stopped the watch"
            break
        if time.monotonic() > deadline:
            break
        if not check():
            ended = "the game closed"
            break
        if time.monotonic() - last >= every:
            last = time.monotonic()
            seconds = int(time.time() - started)
            try:
                shots.append((screenshot(folder / f"shot{len(shots):03d}.png", window_of=window), seconds))
            except (OSError, subprocess.SubprocessError):
                pass
            status(f"Watching you play ({seconds // 60}:{seconds % 60:02d}, {len(shots)} screenshots). "
                   "Close the game or press Stop when you're done.")
        time.sleep(0.5)
    extra = []
    if game_text.lower().endswith(".exe") and Path(game_text).is_file():
        extra.append(Path(game_text).parent)
    elif check is unreal_playing:
        import maeve_unreal

        extra += [Path(node["project_root"]) / "Saved" / "Logs" for node in maeve_unreal.nodes(2)
                  if node.get("project_root")]
    return folder, shots, logs_since(started, extra), ended


def pick(shots, count=8):
    """Spread out picks across the session, always including the last screenshot."""
    if len(shots) <= count:
        return list(shots)
    step = (len(shots) - 1) / (count - 1)
    return [shots[round(i * step)] for i in range(count)]


if __name__ == "__main__":
    folder, shots, logs, ended = record(sys.argv[1] if len(sys.argv) > 1 else None,
                                        float(sys.argv[2]) if len(sys.argv) > 2 else 1, status=print)
    print(folder, len(shots), ended)
    print("\n\n".join(logs) or "no problem lines in logs")
