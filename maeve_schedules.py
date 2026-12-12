"""Scheduled jobs: tasks Maeve runs by herself at set times (a morning briefing, an overnight game build...).

Jobs live in custom/schedules.json, which the user (or Maeve, with his approval) edits. Each job runs as an agent task
and its result is saved as a new chat in Maeve's chat list, plus a copy in outputs/schedules/<job>/.

The chat window runs due jobs while it is open. To run them while Maeve is closed, register them with Windows Task
Scheduler:  powershell -NoProfile -ExecutionPolicy Bypass -File tools\\register_schedules.ps1

  python maeve_schedules.py list           show jobs and when each runs next
  python maeve_schedules.py run <name>     run one job now
  python maeve_schedules.py due            run every job that is due (what the chat window and Task Scheduler do)
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import ExitStack, closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
JOBS = ROOT / "custom/schedules.json"
STATE = ROOT / "data/schedule_state.json"
RESULTS = ROOT / "outputs/schedules"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
# Tools a job may always use without anyone there to approve them. Others need the job's "allow" list.
SAFE_TOOLS = {"list_dir", "read_file", "find_files", "search_files", "web_search", "fetch_url", "remember",
              "load_skill", "update_plan", "look_at_image", "search_archives", "bible_passage", "list_jobs"}

EXAMPLE = {
    "_help": ("Maeve's scheduled jobs. time is 24-hour local time; days is \"daily\", \"weekdays\", \"weekends\" or a "
              "list such as [\"mon\", \"thu\"]. profile is professional or personal. allow lists extra tools the job "
              "may use with no one there to approve them (for example write_file, edit_file, run_command). "
              "Set enabled to false to pause a job."),
    "jobs": [
        {
            "name": "morning-briefing",
            "enabled": True,
            "time": "07:30",
            "days": "daily",
            "profile": "professional",
            "task": ("Give the user a short morning briefing for today: the date, the top few news headlines (read "
                     "https://en.wikipedia.org/wiki/Portal:Current_events with fetch_url, and search the web if "
                     "that fails), anything from the chat summaries in your notes worth following up on, and how any "
                     "other job that ran overnight went (reports are in C:\\MaeveAI\\outputs\\schedules). Keep it "
                     "brief and easy to skim."),
            "allow": [],
        },
        {
            "name": "overnight-game-build",
            "enabled": False,
            "time": "02:00",
            "days": "daily",
            "profile": "professional",
            "task": ("Rebuild the Unity game in C:\\MaeveAI\\outputs\\games\\ChestHunt into "
                     "C:\\MaeveAI\\outputs\\games\\ChestHuntBuild, play-test it with the play-test tool, and write a "
                     "short report of what works and what doesn't."),
            "allow": ["write_file", "edit_file", "run_command"],
        },
    ],
}


def jobs():
    if not JOBS.exists():
        JOBS.parent.mkdir(parents=True, exist_ok=True)
        JOBS.write_text(json.dumps(EXAMPLE, indent=2) + "\n", encoding="utf-8")
    data = json.loads(JOBS.read_text(encoding="utf-8"))
    return [job for job in data.get("jobs", []) if isinstance(job, dict) and job.get("name") and job.get("task")]


def _split(value):
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").split(",") if item.strip()]


def merge_job(old, changes):
    """The job `old` with `changes` (schedule_job's arguments) applied, checked."""
    job = {"name": "", "enabled": True, "time": "07:00", "days": "daily", "profile": "professional", "task": "",
           "allow": [], **(old or {})}
    for key, value in changes.items():
        if value is None or value == "":
            continue
        if key == "allow":
            job["allow"] = _split(value)
        elif key == "days":
            text = str(value).strip().lower()
            job["days"] = text if text in ("daily", "weekdays", "weekends") else [day[:3] for day in _split(text)]
        elif key in ("name", "task", "time", "profile", "enabled"):
            job[key] = value
    job["name"] = "-".join(str(job["name"]).lower().split())
    hour, _, minute = str(job["time"]).partition(":")
    if not (hour.isdigit() and minute.isdigit() and int(hour) < 24 and int(minute) < 60):
        raise ValueError("time must be 24-hour HH:MM, such as 07:30.")
    job["time"] = f"{int(hour):02d}:{int(minute):02d}"
    if isinstance(job["days"], list) and (not job["days"] or set(job["days"]) - set(DAYS)):
        raise ValueError("days must be daily, weekdays, weekends or days such as mon,thu.")
    if job["profile"] not in ("professional", "personal"):
        raise ValueError("profile must be professional or personal.")
    if not job["name"] or not str(job["task"]).strip():
        raise ValueError("A job needs a name and a task.")
    return job


def save_job(name, changes):
    jobs()  # creates the file the first time
    data = json.loads(JOBS.read_text(encoding="utf-8"))
    entries = data.setdefault("jobs", [])
    index = next((i for i, job in enumerate(entries) if isinstance(job, dict) and job.get("name") == name), None)
    job = merge_job(entries[index] if index is not None else {}, {**changes, "name": name})
    if index is None:
        entries.append(job)
    else:
        entries[index] = job
    JOBS.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return job


def days_text(job):
    days = job.get("days", "daily")
    return ", ".join(days) if isinstance(days, list) else days


def latest_report(job):
    reports = sorted((RESULTS / job["name"]).glob("*.md"))
    return reports[-1] if reports else None


def summary():
    lines = []
    state = _state()
    for job in jobs():
        upcoming = next_run(job) if job.get("enabled", True) else None
        report = latest_report(job)
        lines.append(
            f"- {job['name']} ({'on' if job.get('enabled', True) else 'paused'}): {days_text(job)} at "
            f"{job.get('time')}, {job.get('profile', 'professional')} profile"
            + (f", next {upcoming:%a %b %d %H:%M}" if upcoming else "")
            + f". Last ran: {state.get(job['name'], 'never')}. Allowed extras: {', '.join(job.get('allow') or []) or 'none'}."
            + (f" Latest report: {report}" if report else "")
            + f"\n  Task: {job['task']}")
    return "\n".join(lines) or "No scheduled jobs yet."


def _state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _runs_on(job, day):
    days = job.get("days", "daily")
    name = DAYS[day.weekday()]
    if days == "daily":
        return True
    if days == "weekdays":
        return day.weekday() < 5
    if days == "weekends":
        return day.weekday() >= 5
    return isinstance(days, list) and name in [str(item).lower()[:3] for item in days]


def _slot(job, day):
    hour, minute = (int(part) for part in str(job.get("time", "07:00")).split(":")[:2])
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def next_run(job, now=None):
    now = now or datetime.now()
    for offset in range(8):
        day = now + timedelta(days=offset)
        slot = _slot(job, day)
        if slot > now and _runs_on(job, day):
            return slot
    return None


def due(now=None, grace=timedelta(hours=6)):
    """Jobs whose latest time slot has passed (within grace) and that haven't run for it yet."""
    now = now or datetime.now()
    state = _state()
    found = []
    for job in jobs():
        if not job.get("enabled", True):
            continue
        for offset in (0, 1):
            day = now - timedelta(days=offset)
            slot = _slot(job, day)
            if slot <= now and now - slot <= grace and _runs_on(job, day):
                if state.get(job["name"], "") < slot.isoformat():
                    found.append((job, slot))
                break
    return found


def run_job(job, slot=None, *, wait_minutes=30):
    """Run one job as an agent task and save the result as a new chat. Returns the reply text."""
    import maeve

    slot = slot or datetime.now()
    profile = job.get("profile", "professional")
    allowed = SAFE_TOOLS | set(job.get("allow") or [])
    log = []

    def approve(tool, description):
        if tool in allowed:
            return "once"
        log.append(f"Not allowed without the user: {tool}")
        return False

    title = f"{job['name'].replace('-', ' ').capitalize()} · {slot:%b} {slot.day}"
    task = (f"(Scheduled job \"{job['name']}\", running by itself at {slot:%H:%M} on {slot:%A, %B} {slot.day}; "
            "The user isn't here to approve anything, so do what you can with the tools allowed.)\n\n" + job["task"])
    deadline = time.monotonic() + wait_minutes * 60
    while True:
        try:
            with closing(maeve.open_database(maeve.profile_database(profile), profile=profile)) as db, \
                    ExitStack() as server:
                session = maeve.ChatSession(server, profile=profile)
                reply = session.run_agent(db, f"⏰ {title}", task, status=lambda message: None,
                                          on_activity=log.append, approve=approve, title=title)
            break
        except RuntimeError as error:
            # Another chat is using the GPU right now; wait for it.
            if "already using the GPU" not in str(error) or time.monotonic() > deadline:
                raise
            time.sleep(60)
    folder = RESULTS / job["name"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slot:%Y-%m-%d-%H%M}.md").write_text(
        f"# {title}\n\n{reply.text}\n\n## What she did\n\n" + "\n".join(f"- {line}" for line in log) + "\n",
        encoding="utf-8")
    state = _state()
    state[job["name"]] = slot.isoformat()
    _save_state(state)
    return reply.text


def run_due(on_done=None):
    for job, slot in due():
        # Claim the slot first, so the chat window and Task Scheduler never both run it.
        state = _state()
        if state.get(job["name"], "") >= slot.isoformat():
            continue
        state[job["name"]] = slot.isoformat()
        _save_state(state)
        try:
            text = run_job(job, slot)
        except Exception as error:  # noqa: BLE001 - one failed job must not stop the others
            text = f"The job failed: {error}"
        if on_done is not None:
            on_done(job, text)


def start_in_app(on_done=None, every=60):
    """Run due jobs in the background while the chat window is open."""
    def loop():
        while True:
            try:
                run_due(on_done)
            except Exception:  # noqa: BLE001 - keep checking
                pass
            time.sleep(every)

    threading.Thread(target=loop, daemon=True, name="maeve-schedules").start()


def main(argv):
    command = argv[1] if len(argv) > 1 else "list"
    if command == "list":
        print(summary())
    elif command == "run" and len(argv) > 2:
        matches = [job for job in jobs() if job["name"] == argv[2]]
        if not matches:
            raise SystemExit(f"No job named {argv[2]}.")
        print(run_job(matches[0]))
    elif command == "due":
        run_due(lambda job, text: print(f"== {job['name']}\n{text}\n"))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
