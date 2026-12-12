"""Test a web page or browser game headless (hidden Microsoft Edge), for Maeve's test_web_game tool.

Nothing opens on the user's screen and no keys go to his windows: the page runs in a hidden Edge with its own
throwaway profile, keys are sent to the page itself, and the result comes back as text plus a screenshot file.

Steps (one per line):
    key ArrowLeft          press a key in the page (ArrowLeft/Right/Up/Down, Space, Enter, Escape, a letter...)
    key ArrowLeft x5       press it 5 times
    wait 500               let 500 ms of game time pass (timers and animation run)
    js <expression>        run JavaScript in the page and report its value, e.g. js window.blockGame.getState()
Script errors (uncaught errors, console.error, failed promises) are always reported. Hidden Edge runs no
animation frames, so requestAnimationFrame runs on a 16 ms timer here.

Added 2026-12-12 after the falling-block game test: Maeve had tested a game by sending real keypresses to whatever
window was in front, which also reached the user's own apps.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import html
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

EDGE_PATHS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]

KEYS = {"arrowleft": ("ArrowLeft", "ArrowLeft", 37), "arrowup": ("ArrowUp", "ArrowUp", 38),
        "arrowright": ("ArrowRight", "ArrowRight", 39), "arrowdown": ("ArrowDown", "ArrowDown", 40),
        "left": ("ArrowLeft", "ArrowLeft", 37), "up": ("ArrowUp", "ArrowUp", 38), "right": ("ArrowRight", "ArrowRight", 39),
        "down": ("ArrowDown", "ArrowDown", 40), "space": (" ", "Space", 32), " ": (" ", "Space", 32),
        "enter": ("Enter", "Enter", 13), "escape": ("Escape", "Escape", 27), "esc": ("Escape", "Escape", 27),
        "shift": ("Shift", "ShiftLeft", 16), "tab": ("Tab", "Tab", 9), "backspace": ("Backspace", "Backspace", 8)}

CATCH = ("""<script>window.__errors = [];
window.requestAnimationFrame = function (cb) { return setTimeout(function () { cb(performance.now()); }, 16); };
window.cancelAnimationFrame = function (id) { clearTimeout(id); };
window.addEventListener('error', function (e) { window.__errors.push(String(e.message || e) + (e.lineno ? ' (line ' + e.lineno + ')' : '')); });
window.addEventListener('unhandledrejection', function (e) { window.__errors.push('Unhandled promise: ' + e.reason); });
(function () { var o = console.error; console.error = function () { window.__errors.push('console.error: ' + Array.prototype.join.call(arguments, ' ')); o.apply(console, arguments); }; })();</script>""").replace("\n", " ")

RUNNER = """<script>
(function () {
var STEPS = %s, out = [];
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function press(k) {
  ['keydown', 'keyup'].forEach(function (type) {
    var e = new KeyboardEvent(type, {key: k[0], code: k[1], bubbles: true, cancelable: true});
    Object.defineProperty(e, 'keyCode', {get: function () { return k[2]; }});
    Object.defineProperty(e, 'which', {get: function () { return k[2]; }});
    var t = document.activeElement && document.activeElement !== document.body ? document.activeElement : document.body;
    t.dispatchEvent(e);
  });
}
function show(v) { try { var s = JSON.stringify(v); return s === undefined ? String(v) : s; } catch (e) { return String(v); } }
async function run() {
  await sleep(300);
  for (var i = 0; i < STEPS.length; i++) {
    var s = STEPS[i], before = window.__errors.length;
    if (s.kind === 'key') { for (var n = 0; n < s.times; n++) press(s.key); out.push(s.line + ' -> pressed'); }
    else if (s.kind === 'wait') { await sleep(s.ms); out.push(s.line + ' -> waited'); }
    else { try { out.push(s.line + ' -> ' + show((0, eval)(s.code))); } catch (e) { out.push(s.line + ' -> ERROR ' + e); } }
    if (window.__errors.length > before) out.push('   ! script error after this step: ' + window.__errors.slice(before).join(' | '));
  }
  await sleep(200);
}
function done() { var p = document.createElement('pre'); p.id = '__webtest'; p.style.display = 'none'; p.textContent = JSON.stringify({out: out, errors: window.__errors}); document.body.appendChild(p); }
function start() { run().catch(function (e) { out.push('test stopped: ' + e); }).then(done); }
if (document.readyState === 'complete') start(); else window.addEventListener('load', start);
})();
</script>"""


class WebTestError(RuntimeError):
    pass


def edge():
    for path in EDGE_PATHS:
        if Path(path).exists():
            return path
    found = shutil.which("msedge")
    if not found:
        raise WebTestError("Microsoft Edge wasn't found.")
    return found


def _run(command, timeout):
    """Run hidden Edge; if the page hangs, stop it and its helper processes. Returns its output, or None."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                               errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        return process.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        process.communicate()
        return None


def parse_steps(text):
    steps, total_wait = [], 0
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        word, _, rest = line.partition(" ")
        word, rest = word.casefold(), rest.strip()
        if word == "key":
            match = re.fullmatch(r"(.+?)(?:\s+x(\d+))?", rest)
            name = match.group(1).strip() if match else rest
            key = KEYS.get(name.casefold()) or ((name, "Key" + name.upper(), ord(name.upper())) if len(name) == 1 else None)
            if not key:
                raise WebTestError(f"Unknown key in step '{line}'. Use ArrowLeft, Space, Enter, Escape or one letter.")
            steps.append({"kind": "key", "key": list(key), "times": min(100, int(match.group(2) or 1)), "line": line})
        elif word == "wait":
            ms = int(re.sub(r"\D", "", rest) or 0)
            total_wait += ms
            steps.append({"kind": "wait", "ms": ms, "line": line})
        elif word == "js":
            steps.append({"kind": "js", "code": rest, "line": line})
        else:
            raise WebTestError(f"Unknown step '{line}'. Steps are: key <name> [xN], wait <ms>, js <expression>.")
    return steps, total_wait


def _prepare(page, steps):
    text = page.read_text(encoding="utf-8", errors="replace")
    work = Path(tempfile.mkdtemp(prefix="maeve-webtest-"))
    for item in page.parent.iterdir():
        if item.is_file() and item != page:
            shutil.copy2(item, work / item.name)
    head = re.search(r"<head[^>]*>", text, re.IGNORECASE)
    text = (text[:head.end()] + CATCH + text[head.end():]) if head else CATCH + text
    runner = RUNNER % json.dumps(steps).replace("</", "<\\/")
    end = text.lower().rfind("</body>")
    text = (text[:end] + runner + text[end:]) if end >= 0 else text + runner
    (work / page.name).write_text(text, encoding="utf-8")
    return work, work / page.name


def test_page(path, steps_text="", screenshot=None, width=1000, height=900):
    """Run the steps in a hidden Edge. Returns (report text, screenshot path or None)."""
    page = Path(path)
    if page.is_dir():
        page = page / "index.html"
    if not page.is_file():
        raise WebTestError(f"{page} doesn't exist.")
    steps, waited = parse_steps(steps_text)
    budget = 3000 + waited + 2000
    work, tested = _prepare(page, steps)
    try:
        base = [edge(), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                "--allow-file-access-from-files", f"--virtual-time-budget={budget}"]
        out = _run(base + [f"--user-data-dir={work / 'profile'}", "--dump-dom", tested.as_uri()], 60)
        found = re.search(r'<pre id="__webtest"[^>]*>(.*?)</pre>', out or "", re.DOTALL)
        lines = [f"Tested {page} in a hidden Edge window."]
        if out is None:
            lines.append("The page hung: it never finished the steps within 60 seconds. Look for an endless loop (a "
                         "while loop that can't end, such as a drop loop that never moves the piece).")
        elif not found:
            lines.append("The page never finished the steps (it may have crashed).")
        else:
            data = json.loads(html.unescape(found.group(1)))
            lines += data["out"] or ["(no steps: the page was only loaded)"]
            errors = data["errors"]
            lines.append("Script errors: " + (" | ".join(errors[:8]) if errors else "none"))
        shot = None
        if screenshot:
            shot = Path(screenshot)
            shot.parent.mkdir(parents=True, exist_ok=True)
            _run(base + [f"--user-data-dir={work / 'profile2'}", f"--window-size={width},{height}",
                         f"--screenshot={shot}", tested.as_uri()], 60)
            if shot.is_file():
                lines.append(f"Screenshot after the steps: {shot} (look_at_image to see it)")
            else:
                shot = None
        return "\n".join(lines), shot
    finally:
        shutil.rmtree(work, ignore_errors=True)
