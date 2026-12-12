"""Project workspaces: one folder, notes file and memory for each big project (a game, a long task).

Each project lives in projects/<name>/ with:
  project.json   its name, goal, and the folder its files are in (the project folder itself, or one elsewhere)
  NOTES.md       Maeve's working notes: the goal, where things stand, decisions, next steps, and a dated log
  DESIGN.md      for a big game: the short design plan the user reads and tweaks before she builds, then builds from

Maeve opens a project in a chat (open_project), which loads its notes into her context every turn of that chat and
makes its folder her default folder, so she can pick up big projects across days. When a chat with an open project
ends, its chat summary is added to the project's log.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from datetime import datetime
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
PROJECTS = ROOT / "projects"
NOTES_LIMIT = 6000  # her context is 32k tokens: the rest is one read_file away

TEMPLATE = """# {name}

## Goal
{goal}

## Where things stand
Just started.

## Decisions

## Next steps

## Log
- {date}: Project started.
"""


def slug(name):
    text = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    if not text:
        raise ValueError("Give the project a name with letters or numbers.")
    return text[:60]


def _folder(name):
    return PROJECTS / slug(name)


def load(name):
    folder = _folder(name)
    info = folder / "project.json"
    if not info.is_file():
        return None
    data = json.loads(info.read_text(encoding="utf-8"))
    data["slug"] = folder.name
    data["home"] = str(folder)
    data.setdefault("folder", str(folder / "files"))
    return data


def all_projects():
    found = []
    if PROJECTS.is_dir():
        for info in sorted(PROJECTS.glob("*/project.json")):
            project = load(info.parent.name)
            if project:
                found.append(project)
    return found


def find(name):
    """A project by its name or slug, or by a close match."""
    if not name:
        return None
    project = load(name)
    if project:
        return project
    wanted = slug(name)
    for project in all_projects():
        if wanted in project["slug"] or project["slug"] in wanted:
            return project
    return None


def create(name, goal, folder=None):
    home = _folder(name)
    if (home / "project.json").exists():
        raise ValueError(f"A project called {name} already exists. Open it instead.")
    work = Path(folder).expanduser().resolve() if folder else home / "files"
    work.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    data = {"name": str(name).strip(), "goal": str(goal).strip(), "folder": str(work),
            "created": datetime.now().isoformat(timespec="seconds")}
    (home / "project.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (home / "NOTES.md").write_text(TEMPLATE.format(name=data["name"], goal=data["goal"] or "(not set yet)",
                                                   date=_today()), encoding="utf-8")
    return load(name)


def notes(project):
    path = Path(project["home"]) / "NOTES.md"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _today():
    now = datetime.now()
    return f"{now:%b} {now.day}, {now:%Y}"


def update_notes(project, section, text):
    """Replace one section of NOTES.md (Goal, Where things stand, Decisions, Next steps), or add a dated line
    to Log."""
    path = Path(project["home"]) / "NOTES.md"
    current = notes(project)
    text = str(text).strip()
    if not text:
        raise ValueError("Write something to put in the notes.")
    section = str(section or "Log").strip()
    sections = re.split(r"(?m)^## ", current)
    head, parts = sections[0], sections[1:]
    names = [part.split("\n", 1)[0].strip() for part in parts]
    match = next((i for i, existing in enumerate(names) if existing.lower() == section.lower()), None)
    if section.lower() == "log":
        # She sometimes dates the line herself; keep only one date.
        text = re.sub(r"^(?:[A-Z][a-z]{2} \d{1,2}, \d{4}|\d{4}-\d{2}-\d{2})\s*[:\-–]\s*", "", text) or text
        line = f"- {_today()}: {text}"
        if match is None:
            parts.append(f"Log\n{line}\n")
        else:
            parts[match] = parts[match].rstrip("\n") + f"\n{line}\n"
    else:
        body = f"{names[match] if match is not None else section}\n{text}\n\n"
        if match is None:
            log = next((i for i, existing in enumerate(names) if existing.lower() == "log"), len(parts))
            parts.insert(log, body)
        else:
            parts[match] = body
    path.write_text(head + "".join(f"## {part}" for part in parts), encoding="utf-8")
    return notes(project)


DESIGN_LIMIT = 6000


def design_path(project):
    """The project's design plan: DESIGN.md beside its notes, or the file project.json names as design_file
    (Starfall keeps its game bible in its own game folder)."""
    if project.get("design_file"):
        return Path(project["design_file"])
    return Path(project["home"]) / "DESIGN.md"


def design(project):
    path = design_path(project)
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def write_design(project, text):
    text = str(text).strip()
    if not text:
        raise ValueError("Write the design plan to save.")
    if not text.startswith("#"):
        text = f"# {project['name']}: design\n\n{text}"
    path = design_path(project)
    existed = path.is_file()
    note = ""
    if existed:
        # Every earlier version is kept, so a revision that drops something can be compared and undone.
        old = path.read_text(encoding="utf-8")
        history = Path(project["home"]) / "design-history"
        history.mkdir(parents=True, exist_ok=True)
        (history / f"DESIGN-{datetime.now():%Y%m%d-%H%M%S}.md").write_text(old, encoding="utf-8")
        if len(text) < 0.6 * len(old):
            note = (f" It is much shorter than before ({len(old)} -> {len(text)} characters); the old version is "
                    "in design-history.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    update_notes(project, "Log", "Design plan " + ("revised." if existed else "written.") + note)
    return path


def context(project):
    text = notes(project)
    if len(text) > NOTES_LIMIT:
        text = (text[:2000] + f"\n…(older notes cut: read_file {Path(project['home']) / 'NOTES.md'} for all of "
                "them)…\n" + text[-(NOTES_LIMIT - 2000):])
    return (f"\n\nOpen project: {project['name']}. Its files are in {project['folder']} (your default folder for "
            f"this chat); its notes file is {Path(project['home']) / 'NOTES.md'}. Keep the notes current with "
            f"update_project_notes as you work: where things stand, decisions, and next steps. Current notes:\n{text}"
            + _design_context(project))


def _design_context(project):
    plan = design(project)
    if not plan:
        return ("\n\nThis project has no design plan yet. If it's a game or another big build, write one with "
                "write_design_doc before building, and save any plan you discuss with the user there, not only in "
                "your reply.")
    if len(plan) > DESIGN_LIMIT:
        plan = plan[:DESIGN_LIMIT] + f"\n…(the rest of the plan is in {design_path(project)}: read_file it when you need it)…"
    return (f"\n\nDesign plan ({design_path(project)}). The user may have edited it himself, so build from what it "
            "says now. When he asks for a change, save the whole revised plan with write_design_doc before doing "
            f"anything else:\n{plan}")


# ----- which project is open in which chat (stored in that profile's database) -----

def _key(conversation_id):
    return f"project:{conversation_id}"


def active(db, conversation_id):
    if conversation_id is None:
        return None
    row = db.execute("SELECT value FROM settings WHERE name = ?", (_key(conversation_id),)).fetchone()
    return load(row[0]) if row else None


def set_active(db, conversation_id, project):
    if conversation_id is None:
        return
    with db:
        if project is None:
            db.execute("DELETE FROM settings WHERE name = ?", (_key(conversation_id),))
        else:
            db.execute("INSERT INTO settings (name, value) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = "
                       "excluded.value", (_key(conversation_id), project["slug"]))


def summary():
    projects = all_projects()
    if not projects:
        return "No projects yet. Start one with start_project."
    lines = []
    for project in projects:
        stand = re.search(r"(?ms)^## Where things stand\n(.*?)(?=^## |\Z)", notes(project))
        lines.append(f"- {project['name']} (files in {project['folder']}): {project.get('goal') or ''}"
                     + (f" Now: {' '.join(stand.group(1).split())[:200]}" if stand else ""))
    return "\n".join(lines)


# ----- projects in plain chat (no tools): load the project, and save decisions as they are made -----

def mentioned(text):
    """The project a message names (its name or one of its aliases in project.json), or None."""
    lowered = f" {str(text or '').lower()} "
    for project in all_projects():
        names = [project["name"], project["slug"].replace("-", " "), *project.get("aliases", [])]
        if any(len(name) >= 4 and re.search(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z0-9])", lowered)
               for name in names if isinstance(name, str)):
            return project
    return None


def chat_context(project, history_turns):
    """What a plain chat turn needs to work on an open project: the notes and design plan (the source of truth),
    and the facts about what the chat itself remembers."""
    return (f"\n\nThis chat is working on the project {project['name']}. Its notes and design plan below are kept in "
            f"files ({Path(project['home']) / 'NOTES.md'} and {design_path(project)}) and are loaded with every "
            f"message, so they are the full record of what has been decided. The chat itself only carries its last "
            f"{history_turns} messages, so anything that matters later has to be in these files. When an earlier "
            "decision below and something newer in the chat disagree, the newer one is the current decision; "
            "saved memory notes about this project can be out of date, and these files win over them. "
            "When this message settles or changes a decision, list it in project_decisions so the app saves it "
            "to the notes (with replaces naming the earlier decision it changes), and put what should happen next "
            "in next_step."
            + context(project).replace("\n\nOpen project:", "\n\nProject:", 1))


DECISION_SCHEMA = {"type": "array", "items": {
    "type": "object", "properties": {"decision": {"type": "string"}, "replaces": {"type": "string"}},
    "required": ["decision", "replaces"]}}


def _section(text, name):
    match = re.search(rf"(?ms)^## {re.escape(name)}\n(.*?)(?=^## |\Z)", text)
    return match.group(1) if match else ""


def save_decisions(project, decisions, next_step=""):
    """Add decisions made in chat to the Decisions section (moving any decision they replace to the log), and
    set Next steps. Returns the number of decisions saved."""
    current = notes(project)
    lines = [line for line in _section(current, "Decisions").splitlines() if line.strip()]
    saved = 0
    changed = []
    for item in (decisions or [])[:8]:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("decision") or "").split())[:400]
        if len(text) < 8:
            continue
        old = " ".join(str(item.get("replaces") or "").split()).lower()
        if len(old) >= 8:
            words = set(re.findall(r"[a-z0-9]+", old))
            for line in list(lines):
                have = set(re.findall(r"[a-z0-9]+", line.lower()))
                if old in line.lower() or (words and len(words & have) >= max(3, int(0.7 * len(words)))):
                    lines.remove(line)
                    changed.append(f"Changed: {line.lstrip('- ').strip()} -> {text}")
        if not any(text.lower() in line.lower() for line in lines):
            lines.append(f"- ({_today()}) {text}")
            saved += 1
    if saved or changed:
        update_notes(project, "Decisions", "\n".join(lines) or "(none yet)")
        for line in changed:
            update_notes(project, "Log", line[:500])
    step = " ".join(str(next_step or "").split())
    if len(step) >= 8:
        # One "Right now" line on top; the longer to-do list under it stays as it is.
        rest = [line for line in _section(notes(project), "Next steps").splitlines()
                if line.strip() and not line.startswith("- Right now:")]
        update_notes(project, "Next steps", "\n".join([f"- Right now: {step[:500]}", *rest]))
    return saved
