"""Stage exact Python edits and apply a directly approved candidate with a backup."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import codecs
from contextlib import contextmanager
from dataclasses import dataclass, field
import difflib
import hashlib
import io
import json
import msvcrt
import os
from pathlib import Path
import stat
import tempfile
import tokenize
import unicodedata


ROOT = Path(__file__).resolve().parent
EDITABLE_FILES = (
    "maeve_workspaces.py",
    "maeve_art.py",
    "maeve_hub_news.py",
    "maeve_hub_performance.py",
)
MAX_SOURCE_BYTES = 128 * 1024
MAX_DIFF_CHARS = 45_000
MAX_EDITS = 12


class PatchError(ValueError):
    """The proposal is invalid or the current source differs from the review."""


@dataclass(frozen=True)
class SourceSnapshot:
    path: str
    text: str
    sha256: str
    _root: Path = field(repr=False)
    _source: bytes = field(repr=False)


@dataclass(frozen=True)
class ApprovedCandidate:
    relative_path: str
    diff: str
    checks: tuple[str, ...]
    sha256: str
    _snapshot: SourceSnapshot = field(repr=False)
    _replacement: bytes = field(repr=False)


def _checked_stat(path, *, directory):
    info = path.lstat()
    is_reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if is_reparse or not correct_type or (not directory and info.st_nlink != 1):
        raise PatchError(f"Expected a regular {'directory' if directory else 'file'} at {path}.")
    return info


def _project_root(root):
    folder = Path(os.path.abspath(root))
    for parent in reversed(folder.parents):
        _checked_stat(parent, directory=True)
    _checked_stat(folder, directory=True)
    return folder


def _source_path(root, name):
    if name not in EDITABLE_FILES:
        raise PatchError("Choose one of the source files listed in Code Review.")
    return root / name


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _read_source(path):
    before = _checked_stat(path, directory=False)
    with path.open("rb") as handle:
        if not os.path.samestat(before, os.fstat(handle.fileno())):
            raise PatchError("The source file changed while it was being opened.")
        content = handle.read(MAX_SOURCE_BYTES + 1)
    after = _checked_stat(path, directory=False)
    if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns or
            before.st_size != after.st_size):
        raise PatchError("The source file changed while it was being read.")
    if len(content) > MAX_SOURCE_BYTES:
        raise PatchError("The source is too large to review in this workspace.")
    return content


def _check_displayable(text):
    for char in text:
        if char not in "\n\t" and unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            raise PatchError(f"The source contains a hidden or unsupported character U+{ord(char):04X}.")


def _source_text(content):
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(content).readline)
        if encoding not in {"utf-8", "utf-8-sig"}:
            raise PatchError("The source must use UTF-8 encoding.")
        text = content.decode(encoding)
    except (UnicodeError, SyntaxError) as exc:
        raise PatchError("The source must use UTF-8 encoding.") from exc
    normalized = text.replace("\r\n", "\n")
    if "\r" in normalized or ("\r\n" in text and text.count("\n") != text.count("\r\n")):
        raise PatchError("The source uses mixed or unsupported line endings.")
    _check_displayable(normalized)
    return normalized


def capture_source(file_name, *, root=ROOT):
    folder = _project_root(root)
    content = _read_source(_source_path(folder, file_name))
    return SourceSnapshot(file_name, _source_text(content), _digest(content), folder, content)


def _replace_exact(original, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise PatchError(f"Provide between 1 and {MAX_EDITS} exact edits.")
    changes = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"old", "new"}:
            raise PatchError("Each edit must have an old snippet and a new snippet.")
        old, new = edit["old"], edit["new"]
        if not isinstance(old, str) or not isinstance(new, str) or not old or old == new:
            raise PatchError("Each edit must replace a nonempty source snippet with different text.")
        if len(old) > MAX_SOURCE_BYTES or len(new) > MAX_SOURCE_BYTES:
            raise PatchError("An edit exceeds the source size limit.")
        _check_displayable(new)
        start = original.find(old)
        if start == -1 or original.find(old, start + 1) != -1:
            raise PatchError("Each old snippet must match exactly once in the captured source.")
        changes.append((start, start + len(old), new))

    pieces = []
    offset = 0
    for start, end, replacement in sorted(changes):
        if start < offset:
            raise PatchError("Edits overlap in the captured source.")
        pieces.extend((original[offset:start], replacement))
        offset = end
    pieces.append(original[offset:])
    return "".join(pieces)


def _encode_like(text, original):
    if b"\r\n" in original:
        text = text.replace("\n", "\r\n")
    encoding = "utf-8-sig" if original.startswith(codecs.BOM_UTF8) else "utf-8"
    content = text.encode(encoding)
    if len(content) > MAX_SOURCE_BYTES:
        raise PatchError("The proposed source is too large to review.")
    return content


def _review_diff(relative_path, before, after):
    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{relative_path}",
        tofile=f"b/{relative_path}",
    )
    patch = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                    for line in lines)
    if not patch or len(patch) > MAX_DIFF_CHARS:
        raise PatchError("The proposed diff is empty or too large to review.")
    return patch


def _compile_source(relative_path, content):
    try:
        compile(content, relative_path, "exec", dont_inherit=True)
    except (SyntaxError, ValueError, OverflowError, RecursionError) as exc:
        if isinstance(exc, SyntaxError):
            detail = f" on line {exc.lineno}: {exc.msg}"
        else:
            detail = f": {exc}"
        raise PatchError(f"Python compilation failed{detail}") from exc


def stage_patch(snapshot, edits):
    _source_path(snapshot._root, snapshot.path)
    before = _source_text(snapshot._source)
    if _digest(snapshot._source) != snapshot.sha256 or before != snapshot.text:
        raise PatchError("The captured source no longer matches its snapshot.")
    after = _replace_exact(before, edits)
    proposed = _encode_like(after, snapshot._source)
    if _source_text(proposed) != after:
        raise PatchError("The proposed Python source encoding changed the displayed text.")
    patch = _review_diff(snapshot.path, before, after)
    _compile_source(snapshot.path, proposed)
    checks = (
        "Scope and exact edit matching passed.",
        "Python compilation passed. No proposed code ran.",
        "Reviewed diff and candidate digest verified.",
    )
    return ApprovedCandidate(snapshot.path, patch, checks, _digest(proposed), snapshot, proposed)


def _backup_parent(root):
    folder = root
    for part in ("data", "code-review"):
        folder = folder / part
        folder.mkdir(exist_ok=True)
        _checked_stat(folder, directory=True)
    return folder


def _write_and_sync(handle, data):
    handle.write(data)
    handle.flush()
    os.fsync(handle.fileno())


def _backup_file(path, data):
    with path.open("xb") as handle:
        _write_and_sync(handle, data)


@contextmanager
def _apply_lock(backup_parent):
    path = backup_parent / "apply.lock"
    try:
        handle = path.open("x+b")
    except FileExistsError:
        _checked_stat(path, directory=False)
        handle = path.open("r+b")
    with handle:
        if not os.path.samestat(_checked_stat(path, directory=False), os.fstat(handle.fileno())):
            raise PatchError("The Code Review lock file changed while it was being opened.")
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise PatchError("Another Code Review apply is running. Try again when it finishes.") from exc
        # Windows releases the byte-range lock when the file handle closes, including after a crash.
        yield


def apply_patch(candidate, *, root=ROOT):
    """Verify the reviewed bytes, back up the original, and replace it atomically."""
    folder = _project_root(root)
    snapshot = candidate._snapshot
    target = _source_path(folder, candidate.relative_path)
    if snapshot.path != candidate.relative_path or snapshot._root != folder:
        raise PatchError("The candidate was staged for a different source file or project.")
    before = _source_text(snapshot._source)
    after = _source_text(candidate._replacement)
    if (snapshot.sha256 != _digest(snapshot._source) or candidate.sha256 != _digest(candidate._replacement)
            or candidate._replacement != _encode_like(after, snapshot._source)
            or candidate.diff != _review_diff(snapshot.path, before, after)):
        raise PatchError("The candidate bytes no longer match the reviewed patch.")
    _compile_source(snapshot.path, candidate._replacement)
    if _read_source(target) != snapshot._source:
        raise PatchError("The source changed after the review began. Draft a new patch from the current file.")

    backup_parent = _backup_parent(folder)
    with _apply_lock(backup_parent):
        return _install_candidate(candidate, target, backup_parent)


def _install_candidate(candidate, target, backup_parent):
    snapshot = candidate._snapshot
    folder = target.parent
    if _read_source(target) != snapshot._source:
        raise PatchError("The source changed after the review began. Draft a new patch from the current file.")
    backup = Path(tempfile.mkdtemp(prefix="change-", dir=backup_parent))
    _backup_file(backup / target.name, snapshot._source)
    _backup_file(backup / "approved.patch", candidate.diff.encode("utf-8"))
    receipt = {
        "file": target.name,
        "before_sha256": snapshot.sha256,
        "after_sha256": candidate.sha256,
        "review_checks": list(candidate.checks),
    }
    _backup_file(backup / "review.json", (json.dumps(receipt, indent=2) + "\n").encode("utf-8"))

    staged_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".maeve-review-", suffix=".tmp", dir=folder,
                                         delete=False) as staged:
            staged_path = Path(staged.name)
            _write_and_sync(staged, candidate._replacement)
        if _project_root(folder) != folder or _read_source(target) != snapshot._source:
            raise PatchError("The source changed while the backup was saved. Draft a new patch.")
        os.replace(staged_path, target)
    finally:
        if staged_path is not None:
            try:
                staged_path.unlink(missing_ok=True)
            except OSError:
                pass
    return backup
