"""Automated check for a falling-block puzzle game made as one offline HTML page.

Usage:  python tools/check_block_game.py <folder or index.html> [--json]

It opens the page in headless Microsoft Edge (nothing to install), plays it through its keyboard controls and its
test hook, and prints one PASS/FAIL line per check plus a final verdict line:
    RESULT: PASS (17/17)      or      RESULT: FAIL (12/17)

The page must follow this contract (it is what "works" means here):
- index.html, one file, no files or links from the internet. A <canvas> shows the game. Its own name in <title>.
- The game starts by itself when the page opens. A 10-column by 20-row well. Pieces fall on their own over time.
- Keys: ArrowLeft / ArrowRight move, ArrowUp rotates, ArrowDown moves down one row, Space drops all the way and
  locks, R starts a new game (also after game over).
- A full row clears and adds to the score and the line count. Game over when a new piece can't fit; after that,
  keys other than R change nothing.
- Test hook on window.blockGame:
    getState() -> {cols: 10, rows: 20, board: 20 arrays of 10 (top row first; 0 or null = empty, anything else
                   = a settled block; the falling piece is NOT in it), piece: the falling piece's 4 cells as
                   [column, row] pairs on the board, score: number, lines: number, gameOver: true/false}
    tick()       -> one gravity step: the falling piece moves down a row, or locks if it can't (then rows
                   clear and the next piece appears)
    setBoard(b)  -> replace the settled blocks with b (same shape as getState().board)
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

EXPECTED = 26  # 3 file checks + 23 play checks; fewer means the run stopped early
RUNS = 3  # the play checks run this many times; each must pass every time

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

CATCH_ERRORS = r"""<script>
// Hidden Edge doesn't run animation frames, so they run on a 16 ms timer here (pages behave as in a visible window).
window.requestAnimationFrame = function (cb) { return setTimeout(function () { cb(performance.now()); }, 16); };
window.cancelAnimationFrame = function (id) { clearTimeout(id); };
window.__checkErrors = [];
window.addEventListener('error', function (e) {
  window.__checkErrors.push(String(e.message || e) + (e.lineno ? ' (line ' + e.lineno + ')' : ''));
});
window.addEventListener('unhandledrejection', function (e) { window.__checkErrors.push('Promise: ' + e.reason); });
(function () { var original = console.error; console.error = function () {
  window.__checkErrors.push('console.error: ' + Array.prototype.join.call(arguments, ' ')); original.apply(console, arguments); }; })();
</script>"""

TESTS = r"""<script>
(function () {
var results = [];
function rec(name, ok, detail) { results.push({name: name, ok: !!ok, detail: detail || ''}); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
var KEYS = {ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, ' ': 32, r: 82};
var CODES = {ArrowLeft: 'ArrowLeft', ArrowUp: 'ArrowUp', ArrowRight: 'ArrowRight', ArrowDown: 'ArrowDown', ' ': 'Space', r: 'KeyR'};
function key(k) {
  ['keydown', 'keyup'].forEach(function (type) {
    var e = new KeyboardEvent(type, {key: k, code: CODES[k], bubbles: true, cancelable: true});
    Object.defineProperty(e, 'keyCode', {get: function () { return KEYS[k]; }});
    Object.defineProperty(e, 'which', {get: function () { return KEYS[k]; }});
    var target = document.activeElement && document.activeElement !== document.body ? document.activeElement : document.body;
    target.dispatchEvent(e);
  });
}
function api() { return window.blockGame; }
function cellsOf(piece) {
  if (!piece) return [];
  var list = Array.isArray(piece) ? piece : (piece.cells || piece.blocks || []);
  return list.map(function (c) { return Array.isArray(c) ? [c[0], c[1]] : [c.x !== undefined ? c.x : c.col, c.y !== undefined ? c.y : c.row]; });
}
function st() {
  var s = api().getState();
  return {cols: s.cols, rows: s.rows, board: s.board, piece: cellsOf(s.piece), score: s.score, lines: s.lines, gameOver: !!s.gameOver};
}
function filled(board) { var n = 0; board.forEach(function (row) { row.forEach(function (v) { if (v) n++; }); }); return n; }
function emptyBoard() { var b = []; for (var r = 0; r < 20; r++) { var row = []; for (var c = 0; c < 10; c++) row.push(0); b.push(row); } return b; }
function key2(cells) { return cells.map(function (c) { return c[0] + ',' + c[1]; }).sort().join(' '); }
function shifted(a, b, dx, dy) {
  if (a.length !== 4 || b.length !== 4) return false;
  return key2(a.map(function (c) { return [c[0] + dx, c[1] + dy]; })) === key2(b);
}
function isSquare(cells) {
  var xs = cells.map(function (c) { return c[0]; }), ys = cells.map(function (c) { return c[1]; });
  return Math.max.apply(null, xs) - Math.min.apply(null, xs) === 1 && Math.max.apply(null, ys) - Math.min.apply(null, ys) === 1;
}
function norm(cells) {
  var mx = Math.min.apply(null, cells.map(function (c) { return c[0]; })), my = Math.min.apply(null, cells.map(function (c) { return c[1]; }));
  return key2(cells.map(function (c) { return [c[0] - mx, c[1] - my]; }));
}
function shapeKey(cells) {  // the same key for every rotation of a shape (not its mirror image)
  var all = [], cur = cells;
  for (var i = 0; i < 4; i++) { all.push(norm(cur)); cur = cur.map(function (c) { return [-c[1], c[0]]; }); }
  return all.sort()[0];
}
var TETROMINOES = [[[0,0],[1,0],[2,0],[3,0]], [[0,0],[1,0],[0,1],[1,1]], [[0,0],[1,0],[2,0],[1,1]], [[1,0],[2,0],[0,1],[1,1]],
  [[0,0],[1,0],[1,1],[2,1]], [[0,0],[1,0],[2,0],[2,1]], [[0,0],[1,0],[2,0],[0,1]]].map(shapeKey);
function centre(cells) {
  var xs = cells.map(function (c) { return c[0]; }), ys = cells.map(function (c) { return c[1]; });
  return [(Math.min.apply(null, xs) + Math.max.apply(null, xs)) / 2, (Math.min.apply(null, ys) + Math.max.apply(null, ys)) / 2];
}
function finish() {
  var pre = document.createElement('pre');
  pre.id = '__check_results';
  pre.textContent = JSON.stringify({results: results, errors: window.__checkErrors || []});
  document.body.appendChild(pre);
}
async function run() {
  await sleep(500);
  var g = api();
  rec('page loads without script errors', (window.__checkErrors || []).length === 0, (window.__checkErrors || []).slice(0, 3).join(' | '));
  if (!g || typeof g.getState !== 'function' || typeof g.tick !== 'function' || typeof g.setBoard !== 'function') {
    rec('window.blockGame has getState, tick and setBoard', false, g ? 'has: ' + Object.keys(g).join(', ') : 'window.blockGame is missing');
    return;
  }
  rec('window.blockGame has getState, tick and setBoard', true);
  var s = st();
  var shapeOk = s.cols === 10 && s.rows === 20 && Array.isArray(s.board) && s.board.length === 20 &&
    s.board.every(function (r) { return Array.isArray(r) && r.length === 10; });
  rec('state is a 10 x 20 board with score, lines and gameOver', shapeOk && typeof s.score === 'number' && typeof s.lines === 'number',
      'cols=' + s.cols + ' rows=' + s.rows + ' board rows=' + (s.board && s.board.length) + ' score=' + s.score + ' lines=' + s.lines);
  if (!shapeOk) return;
  rec('game starts by itself with an empty board and a 4-cell piece', !s.gameOver && filled(s.board) === 0 && s.piece.length === 4,
      'gameOver=' + s.gameOver + ' filled=' + filled(s.board) + ' piece=' + JSON.stringify(s.piece));
  // Gravity on its own
  var before = st().piece; await sleep(3000); var after = st();
  var fell = after.piece.length === 4 && before.length === 4 &&
    Math.max.apply(null, after.piece.map(function (c) { return c[1]; })) > Math.max.apply(null, before.map(function (c) { return c[1]; }));
  rec('pieces fall on their own', fell || filled(after.board) > 0, JSON.stringify(before) + ' -> ' + JSON.stringify(after.piece));
  g.setBoard(emptyBoard()); key('r'); await sleep(50);
  // Moves
  var a = st().piece; key('ArrowLeft'); var b = st().piece;
  rec('ArrowLeft moves the piece one column left', shifted(a, b, -1, 0), JSON.stringify(a) + ' -> ' + JSON.stringify(b));
  a = st().piece; key('ArrowRight'); b = st().piece;
  rec('ArrowRight moves the piece one column right', shifted(a, b, 1, 0), JSON.stringify(a) + ' -> ' + JSON.stringify(b));
  // A piece can't leave the well
  for (var i = 0; i < 12; i++) key('ArrowLeft');
  var wall = st().piece;
  rec('the piece stops at the left wall', wall.length === 4 && Math.min.apply(null, wall.map(function (c) { return c[0]; })) === 0, JSON.stringify(wall));
  // Rotation (skip square pieces)
  var tries = 0;
  while (isSquare(st().piece) && tries < 12) { key(' '); g.setBoard(emptyBoard()); tries++; }
  for (var j = 0; j < 3; j++) key('ArrowRight');
  a = st().piece; key('ArrowUp'); b = st().piece;
  rec('ArrowUp rotates the piece', b.length === 4 && key2(a) !== key2(b) && !isSquare(a), JSON.stringify(a) + ' -> ' + JSON.stringify(b));
  // Soft drop and tick
  a = st().piece; key('ArrowDown'); b = st().piece;
  rec('ArrowDown moves the piece down one row', shifted(a, b, 0, 1), JSON.stringify(a) + ' -> ' + JSON.stringify(b));
  a = st().piece; g.tick(); b = st().piece;
  rec('tick() moves the piece down one row', shifted(a, b, 0, 1), JSON.stringify(a) + ' -> ' + JSON.stringify(b));
  // Hard drop locks the piece
  g.setBoard(emptyBoard()); a = st();
  key(' '); b = st();
  rec('Space drops and locks the piece, and a new piece appears',
      filled(b.board) === 4 && b.piece.length === 4 && Math.max.apply(null, b.piece.map(function (c) { return c[1]; })) <= 3,
      'filled ' + filled(a.board) + ' -> ' + filled(b.board) + ', new piece ' + JSON.stringify(b.piece));
  var lockedBottom = b.board[19].some(function (v) { return v; });
  rec('a dropped piece lands on the bottom row', lockedBottom, JSON.stringify(b.board[19]));
  // All seven 4-block shapes, and every landed piece stays on the board as 4 blocks
  var kinds = {}, lost = [];
  for (var n = 0; n < 80; n++) {
    g.setBoard(emptyBoard());
    var spawn = st().piece;
    if (spawn.length === 4) kinds[shapeKey(spawn)] = 1;
    key(' ');
    var landed = filled(st().board);
    if (landed !== 4 && lost.length < 3) lost.push(JSON.stringify(spawn) + ' left ' + landed + ' blocks');
  }
  var found = Object.keys(kinds).filter(function (k) { return TETROMINOES.indexOf(k) >= 0; });
  rec('all seven different 4-block shapes appear', found.length === 7 && Object.keys(kinds).length === 7,
      found.length + ' of the 7 shapes seen; shapes seen: ' + Object.keys(kinds).join(' / '));
  rec('every dropped piece stays on the board as 4 blocks', lost.length === 0, lost.join('; '));
  // Rotation turns the piece in place: four turns bring it back, and it doesn't wander
  var drift = [];
  for (var m = 0; m < 14 && drift.length < 3; m++) {
    g.setBoard(emptyBoard()); key(' '); g.setBoard(emptyBoard());
    key('ArrowDown'); key('ArrowDown'); key('ArrowDown'); key('ArrowDown');
    var start0 = st().piece, cur = start0;
    if (start0.length !== 4 || isSquare(start0)) continue;
    for (var q = 0; q < 4; q++) {
      key('ArrowUp'); cur = st().piece;
      var dx = Math.abs(centre(cur)[0] - centre(start0)[0]), dy = Math.abs(centre(cur)[1] - centre(start0)[1]);
      if (dx > 1.5 || dy > 1.5) { drift.push(JSON.stringify(start0) + ' turned to ' + JSON.stringify(cur)); break; }
    }
    if (drift.length === 0 && key2(cur) !== key2(start0)) drift.push('after 4 turns ' + JSON.stringify(start0) + ' became ' + JSON.stringify(cur));
  }
  rec('rotating turns the piece in place (4 turns bring it back)', drift.length === 0, drift.join('; '));
  // Line clear: fill the bottom row except under the piece's lowest cells
  g.setBoard(emptyBoard()); key('r'); await sleep(50);
  s = st();
  var low = Math.max.apply(null, s.piece.map(function (c) { return c[1]; }));
  var holes = s.piece.filter(function (c) { return c[1] === low; }).map(function (c) { return c[0]; });
  var board = emptyBoard();
  for (var c = 0; c < 10; c++) board[19][c] = holes.indexOf(c) >= 0 ? 0 : 1;
  g.setBoard(board);
  var score0 = st().score, lines0 = st().lines;
  key(' ');
  s = st();
  rec('a full row clears', filled(s.board) === 4 - holes.length && !s.board[19].every(function (v) { return v; }),
      'holes at ' + JSON.stringify(holes) + ', filled after = ' + filled(s.board) + ', bottom row ' + JSON.stringify(s.board[19]));
  rec('clearing a row adds to lines and score', s.lines === lines0 + 1 && s.score > score0,
      'lines ' + lines0 + ' -> ' + s.lines + ', score ' + score0 + ' -> ' + s.score);
  // Game over
  board = emptyBoard();
  for (var r = 2; r < 20; r++) for (var k = 0; k < 10; k++) board[r][k] = (k === r % 10 || k === (r + 5) % 10) ? 0 : 1;
  g.setBoard(board);
  for (var t = 0; t < 6 && !st().gameOver; t++) { key(' '); await sleep(30); }
  s = st();
  rec('game over when the well fills up', s.gameOver, 'gameOver=' + s.gameOver);
  if (s.gameOver) {
    var frozen = JSON.stringify(st()); key('ArrowLeft'); key('ArrowUp'); key(' '); g.tick(); await sleep(1500);
    rec('nothing moves after game over', JSON.stringify(st()) === frozen, '');
  } else {
    rec('nothing moves after game over', false, 'never reached game over');
  }
  key('r'); await sleep(50); s = st();
  rec('R starts a new game', !s.gameOver && filled(s.board) === 0 && s.score === 0 && s.lines === 0 && s.piece.length === 4,
      'gameOver=' + s.gameOver + ' filled=' + filled(s.board) + ' score=' + s.score + ' lines=' + s.lines);
  // Something is drawn
  await sleep(300);
  var canvas = document.querySelector('canvas'), colours = 0;
  if (canvas) {
    try {
      var data = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data, seen = {};
      for (var p = 0; p < data.length; p += 4 * 13) { seen[data[p] + ',' + data[p + 1] + ',' + data[p + 2] + ',' + data[p + 3]] = 1; }
      colours = Object.keys(seen).length;
    } catch (e) { colours = -1; }
  }
  rec('the game is drawn on a canvas', canvas && colours >= 2, canvas ? colours + ' colours sampled' : 'no <canvas>');
  rec('no script errors while playing', (window.__checkErrors || []).length === 0, (window.__checkErrors || []).slice(0, 3).join(' | '));
}
function start() { run().catch(function (e) { rec('test run finished', false, String(e && e.stack || e)); }).then(finish); }
if (document.readyState === 'complete') start(); else window.addEventListener('load', start);
})();
</script>"""


def edge():
    for path in EDGE_PATHS:
        if Path(path).exists():
            return path
    found = shutil.which("msedge")
    if not found:
        raise SystemExit("Microsoft Edge was not found.")
    return found


def run_edge(command, timeout):
    """Run hidden Edge; on a hang, stop it and all its helper processes. Returns stdout, or None if it hung."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                               errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        out, _ = process.communicate(timeout=timeout)
        return out
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        process.communicate()
        return None


def static_checks(text):
    results = []
    title = re.search(r"<title>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    name = (title.group(1).strip() if title else "")
    results.append({"name": "the page has its own game name in <title>", "ok": bool(name), "detail": name})
    results.append({"name": "an original game (not called Tetris)", "ok": "tetris" not in text.lower(), "detail": ""})
    external = re.findall(r"""(?:src|href)\s*=\s*["'](https?:)?//[^"']+|@import\s+url\(["']?https?:|fetch\(["']https?:""", text, re.IGNORECASE)
    results.append({"name": "works offline (no files from the internet)", "ok": not external, "detail": f"{len(external)} external links"})
    return results


def check(target):
    target = Path(target)
    page = target / "index.html" if target.is_dir() else target
    if not page.exists():
        return [{"name": "index.html exists", "ok": False, "detail": str(page)}], []
    text = page.read_text(encoding="utf-8", errors="replace")
    results = static_checks(text)
    work = Path(tempfile.mkdtemp(prefix="blockcheck-"))
    try:
        # Keep the game's own folder next to it, so any relative files still load.
        for item in page.parent.iterdir():
            if item.is_file() and item != page:
                shutil.copy2(item, work / item.name)
        head = re.search(r"<head[^>]*>", text, re.IGNORECASE)
        text = (text[:head.end()] + CATCH_ERRORS + text[head.end():]) if head else CATCH_ERRORS + text
        end = text.lower().rfind("</body>")
        text = (text[:end] + TESTS + text[end:]) if end >= 0 else text + TESTS
        tested = work / "index.html"
        tested.write_text(text, encoding="utf-8")
        import html as html_lib

        # Pieces come at random, so a bug can hide in one run: play it RUNS times and a check passes only if it
        # passes every time (2026-12-12: a game with a setBoard bug passed 1 run in 5).
        runs = []
        for number in range(RUNS):
            command = [edge(), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                       f"--user-data-dir={work / f'profile{number}'}", "--allow-file-access-from-files",
                       "--virtual-time-budget=20000", "--dump-dom", tested.as_uri()]
            out = run_edge(command, 60)
            if out is None:
                results.append({"name": "the test run finished", "ok": False, "detail": (
                    "the page hung: it never finished within 60 seconds. Look for an endless loop, such as a while "
                    "loop that can't end (a hard drop or row clear that never stops) or a loop that calls itself "
                    "without a timer")})
                return results, []
            found = re.search(r'<pre id="__check_results">(.*?)</pre>', out, re.DOTALL)
            if not found:
                results.append({"name": "the test run finished", "ok": False,
                                "detail": "no results came back (the page may have crashed)"})
                return results, []
            runs.append(json.loads(html_lib.unescape(found.group(1))))
        merged = []
        for index, item in enumerate(runs[0]["results"]):
            same = [run["results"][index] for run in runs if index < len(run["results"])]
            failed = [one for one in same if not one["ok"]]
            if len(same) < len(runs):
                failed.append({"detail": "the test stopped early in another run"})
            detail = failed[0]["detail"] if failed else item["detail"]
            if failed and len(failed) < len(runs):
                detail = f"failed in {len(failed)} of {len(runs)} runs: {detail}"
            merged.append({"name": item["name"], "ok": not failed, "detail": detail})
        errors = [error for run in runs for error in run.get("errors", [])]
        return results + merged, list(dict.fromkeys(errors))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    results, errors = check(args[0])
    if "--json" in sys.argv:
        print(json.dumps({"results": results, "errors": errors}, indent=1))
    else:
        for item in results:
            line = f"{'PASS' if item['ok'] else 'FAIL'}  {item['name']}"
            if not item["ok"] and item.get("detail"):
                line += f"  ({item['detail'][:300]})"
            print(line)
        if errors:
            print("Script errors: " + " | ".join(errors[:5]))
    passed = sum(1 for item in results if item["ok"])
    verdict = "PASS" if passed == len(results) == EXPECTED else "FAIL"
    print(f"RESULT: {verdict} ({passed}/{len(results)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
