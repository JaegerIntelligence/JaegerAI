"""Configure and verify the owner passphrase for Hub Code Review."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing
from hashlib import pbkdf2_hmac
from hmac import compare_digest
from pathlib import Path
import re
from secrets import token_bytes
import sqlite3


DATABASE = Path(__file__).resolve().parent / "data" / "maeve-professional.sqlite3"
_OWNER_SETTING = "workspace_unlock"
_PROOF = re.compile(r"([0-9a-f]{32}):([0-9a-f]{64})")
_ITERATIONS = 600_000
MIN_PASSPHRASE = 6
MAX_PASSPHRASE = 200


def _read_record(database):
    path = Path(database) if database is not None else DATABASE
    try:
        if not path.exists():
            return None
        address = path.resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(address, uri=True, timeout=3)) as db:
            db.execute("PRAGMA query_only = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            tables = set(db.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' AND name IN ('profile_identity', 'settings')"
            ))
            if not tables:
                return None
            if tables != {("profile_identity",), ("settings",)} or db.execute(
                "SELECT profile FROM profile_identity WHERE id = 1"
            ).fetchone() != ("professional",):
                raise RuntimeError("The owner passphrase database has an unexpected profile.")
            record = db.execute("SELECT value FROM settings WHERE name = ?", (_OWNER_SETTING,)).fetchone()
    except (OSError, sqlite3.Error) as error:
        raise RuntimeError("The Hub could not read the existing MaeveAI owner passphrase settings.") from error
    if record is None:
        return None
    match = _PROOF.fullmatch(record[0]) if isinstance(record[0], str) else None
    if match is None:
        raise RuntimeError("The existing MaeveAI owner passphrase settings could not be verified.")
    return tuple(bytes.fromhex(value) for value in match.groups())


def owner_configured(*, database=None):
    """Check whether the Professional database has a validly formatted owner credential."""
    return _read_record(database) is not None


def configure_owner(passphrase, *, database=None):
    """Create the first owner credential in the Professional database."""
    if not isinstance(passphrase, str) or not MIN_PASSPHRASE <= len(passphrase) <= MAX_PASSPHRASE:
        raise ValueError(f"Choose an owner passphrase of {MIN_PASSPHRASE} to {MAX_PASSPHRASE} characters.")
    try:
        key = passphrase.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("Choose an owner passphrase with valid text.") from error

    from maeve import open_database

    path = Path(database) if database is not None else DATABASE
    salt = token_bytes(16)
    proof = pbkdf2_hmac("sha256", key, salt, _ITERATIONS)
    try:
        with closing(open_database(path, profile="professional")) as db, db:
            db.execute("PRAGMA trusted_schema = OFF")
            cursor = db.execute(
                "INSERT INTO settings(name, value) VALUES (?, ?) ON CONFLICT(name) DO NOTHING",
                (_OWNER_SETTING, f"{salt.hex()}:{proof.hex()}"),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("An owner passphrase is already configured. Unlock Code Review with that passphrase.")
    except (OSError, sqlite3.Error) as error:
        raise RuntimeError("The Hub could not save the owner passphrase in the Professional database.") from error
    return True


def verify_owner(passphrase, *, database=None):
    """Verify the owner passphrase without setting or changing it."""
    if not isinstance(passphrase, str) or not 1 <= len(passphrase) <= MAX_PASSPHRASE:
        return False
    try:
        key = passphrase.encode("utf-8")
    except UnicodeEncodeError:
        return False
    record = _read_record(database)
    if record is None:
        return False
    salt, proof = record
    # This matches the original persisted Personal workspace verifier in MaeveAI.
    candidate = pbkdf2_hmac("sha256", key, salt, _ITERATIONS)
    return compare_digest(candidate, proof)
