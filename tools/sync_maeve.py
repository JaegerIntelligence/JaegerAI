"""Share Maeve's memories and skills between this PC and the laptop copy.

Only two things travel: the saved memories of each profile and the skill folders in custom/skills.
Her personality, instructions, settings, chats, pictures and models never leave either machine.

Pick a shared folder both machines can reach (a USB drive, or a synced cloud folder) and run
this on each machine. Each run merges in both directions:

* memories from the shared folder are added to this copy, and this copy's memories are added
  to the shared folder (professional and personal stay separate);
* each skill file travels whichever way is newer.

Nothing is ever deleted. A memory removed on one machine stays on the other until removed there too.

    python tools/sync_maeve.py "E:/Maeve Sync"
    python tools/sync_maeve.py --dry-run
"""

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER_NOTE = "data/sync-folder.txt"
PROFILES = {
    "professional": "data/maeve-professional.sqlite3",
    "personal": "data/maeve.sqlite3",
}
SKILLS = "custom/skills"
SKIP = {"__pycache__", ".DS_Store", "Thumbs.db"}


def saved_folder(root=ROOT):
    try:
        text = (root / FOLDER_NOTE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(text) if text else None


def local_memories(path):
    if not path.exists():
        return None
    with sqlite3.connect(path, timeout=15) as db:
        return {text: source for text, source in db.execute("SELECT text, source FROM memories ORDER BY id")}


def add_memories(path, rows):
    with sqlite3.connect(path, timeout=15) as db:
        before = db.total_changes
        db.executemany("INSERT OR IGNORE INTO memories (text, source) VALUES (?, ?)", rows)
        return db.total_changes - before


def skill_files(base):
    if not base.is_dir():
        return {}
    found = {}
    for path in base.rglob("*"):
        if path.is_file() and not SKIP.intersection(path.relative_to(base).parts):
            found[path.relative_to(base).as_posix()] = path
    return found


def copy(source, target, dry):
    if not dry:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def sync(root, shared, dry=False):
    report = {"memories": {}, "skills": {"to_here": [], "to_shared": []}}
    for profile, relative in PROFILES.items():
        database = root / relative
        mine = local_memories(database)
        if mine is None:
            report["memories"][profile] = "no database here yet"
            continue
        bundle = shared / f"memories-{profile}.json"
        theirs = json.loads(bundle.read_text(encoding="utf-8")) if bundle.exists() else []
        theirs = {row["text"]: row.get("source", "manual") for row in theirs if str(row.get("text", "")).strip()}
        new_here = [(text, source) for text, source in theirs.items() if text not in mine]
        new_shared = [text for text in mine if text not in theirs]
        added = len(new_here) if dry else add_memories(database, new_here)
        if new_shared and not dry:
            merged = {**theirs, **mine}
            bundle.parent.mkdir(parents=True, exist_ok=True)
            temporary = bundle.with_suffix(".tmp")
            temporary.write_text(json.dumps([{"text": t, "source": s} for t, s in merged.items()],
                                            ensure_ascii=False, indent=1), encoding="utf-8")
            temporary.replace(bundle)
        report["memories"][profile] = {"added_here": added, "added_to_shared": len(new_shared)}

    here, there = root / SKILLS, shared / "skills"
    mine, theirs = skill_files(here), skill_files(there)
    for name in sorted(set(mine) | set(theirs)):
        a, b = mine.get(name), theirs.get(name)
        if a and (not b or a.stat().st_mtime > b.stat().st_mtime + 2):
            if not b or a.read_bytes() != b.read_bytes():
                copy(a, there / name, dry)
                report["skills"]["to_shared"].append(name)
        elif b and (not a or b.stat().st_mtime > a.stat().st_mtime + 2):
            if not a or a.read_bytes() != b.read_bytes():
                copy(b, here / name, dry)
                report["skills"]["to_here"].append(name)
    if not dry:
        (shared / "README.txt").write_text(
            "Maeve's shared memories and skills. Run tools/sync_maeve.py on each computer to merge them.\n"
            "Only memories and skill folders are kept here, never her personality or settings.\n"
            f"Last sync: {datetime.now():%Y-%m-%d %H:%M}\n", encoding="utf-8")
    return report


def summary(report):
    lines = []
    for profile, result in report["memories"].items():
        if isinstance(result, str):
            lines.append(f"{profile.title()} memories: {result}.")
        else:
            lines.append(f"{profile.title()} memories: {result['added_here']} new here, "
                         f"{result['added_to_shared']} sent to the sync folder.")
    skills = report["skills"]
    lines.append(f"Skill files: {len(skills['to_here'])} updated here, {len(skills['to_shared'])} sent to the sync folder.")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", nargs="?", help="Shared folder (remembered for next time).")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without changing anything.")
    parser.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = Path(args.root)
    folder = Path(args.folder) if args.folder else saved_folder(root)
    if folder is None:
        parser.error("name the shared folder the first time, for example: sync_maeve.py \"E:/Maeve Sync\"")
    if not args.dry_run:
        folder.mkdir(parents=True, exist_ok=True)
        (root / "data").mkdir(exist_ok=True)
        (root / FOLDER_NOTE).write_text(str(folder), encoding="utf-8")
    print(summary(sync(root, folder, args.dry_run)))


if __name__ == "__main__":
    sys.exit(main())
