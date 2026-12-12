"""Local Hub Archives chats, separate from the index and MaeveAI conversations."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


DATABASE = Path(__file__).resolve().parent / "data" / "maeve-archives-history.sqlite3"
PROFILES = ("professional", "personal")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS hub_archive_threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile TEXT NOT NULL CHECK (profile IN ('professional', 'personal')),
    title TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS hub_archive_profile_threads ON hub_archive_threads(profile, updated_at, id);
CREATE TABLE IF NOT EXISTS hub_archive_turns (
    id INTEGER PRIMARY KEY,
    thread_id INTEGER NOT NULL REFERENCES hub_archive_threads(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    sources TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS hub_archive_thread_turns ON hub_archive_turns(thread_id, id);
"""


@dataclass(frozen=True)
class HistoryThread:
    id: int
    title: str
    updated_at: str


@dataclass(frozen=True)
class HistoryTurn:
    question: str
    answer: str
    sources: tuple[str, ...]
    created_at: str


def _check_profile(profile):
    if profile not in PROFILES:
        raise ValueError("The Archives chat profile is invalid.")


def _check_thread(thread_id):
    if type(thread_id) is not int or not 1 <= thread_id <= 2**63 - 1:
        raise ValueError("The Archives chat identifier is invalid.")


def _title(question):
    title = " ".join(question.split())
    return title if len(title) <= 65 else title[:64].rstrip() + "…"


def _source_labels(value):
    labels = json.loads(value)
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        raise ValueError("The saved Archives source labels could not be read.")
    return tuple(labels)


class ArchiveHistory:
    def __init__(self, database=None):
        self.database = (Path(database) if database is not None else DATABASE).absolute()

    @contextmanager
    def _connection(self, *, write=False):
        try:
            if write:
                self.database.parent.mkdir(parents=True, exist_ok=True)
                location = self.database
            elif self.database.is_file():
                location = self.database.as_uri() + "?mode=ro"
            else:
                yield None
                return
            with closing(sqlite3.connect(location, uri=not write, timeout=5)) as db, db:
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("PRAGMA trusted_schema = OFF")
                if write:
                    db.execute("PRAGMA secure_delete = ON")
                    db.executescript(_SCHEMA)
                    db.execute("BEGIN IMMEDIATE")
                else:
                    db.execute("PRAGMA query_only = ON")
                    db.execute("BEGIN")
                    if not db.execute(
                        "SELECT 1 FROM sqlite_schema WHERE name = 'hub_archive_threads' AND type = 'table'"
                    ).fetchone():
                        yield None
                        return
                yield db
        except (OSError, sqlite3.Error) as error:
            raise RuntimeError("The local Archives chat history could not be accessed.") from error

    def list_threads(self, profile):
        _check_profile(profile)
        with self._connection() as db:
            if db is None:
                return ()
            return tuple(HistoryThread(*row) for row in db.execute(
                "SELECT id, title, updated_at FROM hub_archive_threads WHERE profile = ? "
                "ORDER BY updated_at DESC, id DESC",
                (profile,),
            ))

    def load_turns(self, profile, thread_id):
        _check_profile(profile)
        _check_thread(thread_id)
        with self._connection() as db:
            if db is None:
                return ()
            rows = db.execute(
                "SELECT t.question, t.answer, t.sources, t.created_at FROM hub_archive_turns t "
                "JOIN hub_archive_threads h ON h.id = t.thread_id WHERE h.profile = ? AND h.id = ? ORDER BY t.id",
                (profile, thread_id),
            )
            return tuple(HistoryTurn(question, answer, _source_labels(sources), created)
                         for question, answer, sources, created in rows)

    def save_turn(self, profile, thread_id, question, answer, sources=()):
        """Save only a completed turn and return its new or existing thread."""
        _check_profile(profile)
        if thread_id is not None:
            _check_thread(thread_id)
        if not all(isinstance(text, str) and text.strip() for text in (question, answer)):
            raise ValueError("Only completed Archives turns can be saved.")
        if not isinstance(sources, (list, tuple)) or not all(isinstance(label, str) for label in sources):
            raise ValueError("Archives sources must be citation labels.")
        with self._connection(write=True) as db:
            stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            if thread_id is None:
                title = _title(question)
                cursor = db.execute("INSERT INTO hub_archive_threads(profile, title, updated_at) VALUES (?, ?, ?)",
                                    (profile, title, stamp))
                thread_id = cursor.lastrowid
            else:
                row = db.execute("SELECT title FROM hub_archive_threads WHERE id = ? AND profile = ?",
                                 (thread_id, profile)).fetchone()
                if row is None:
                    raise ValueError("This Archives chat is no longer available in the current profile.")
                title, = row
                db.execute("UPDATE hub_archive_threads SET updated_at = ? WHERE id = ? AND profile = ?",
                           (stamp, thread_id, profile))
            db.execute("INSERT INTO hub_archive_turns(thread_id, question, answer, sources, created_at) "
                       "VALUES (?, ?, ?, ?, ?)",
                       (thread_id, question, answer, json.dumps(sources, ensure_ascii=False), stamp))
        return HistoryThread(thread_id, title, stamp)

    def delete_thread(self, profile, thread_id):
        _check_profile(profile)
        _check_thread(thread_id)
        if not self.database.is_file():
            return False
        with self._connection(write=True) as db:
            result = db.execute("DELETE FROM hub_archive_threads WHERE id = ? AND profile = ?",
                                (thread_id, profile))
            return result.rowcount > 0
