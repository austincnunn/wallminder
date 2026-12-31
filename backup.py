"""Copies of the board's data: before every update, when asked, and on a schedule.

A backup holds everyone's chores, settings, calendar passwords and the Google key, but of signing in only people's names. So a leaked password
or a removed device can't come back with an old backup, and the computer it is restored on keeps its own accounts and devices.
"""
import filecmp
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
from contextlib import closing, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path

import alerts
import auth

LOCAL = ("password_off", "setup_code", "sso", "backup_state", "push_key", "pushes", "alerted", *alerts.SERVICES)  # settings that belong to this computer
TABLES = ("accounts", "items", "travel", "settings")  # drives are left out, since the board just looks them up again
NAME = re.compile(r"wallminder-\d{4}-\d\d-\d\d-\d{6}\.db")
MARK = ".wallminder"  # a file in the backup folder, to notice when a drive isn't connected
LARGEST = 50_000_000  # bytes in a file to restore
WORK = "wallminder-tmp-"  # how temporary files next to the data start, so a stopped backup can be cleared away
NEW = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY  # others may be able to write to a backup folder, so never through a file or link of theirs
SCHEDULE = {"every": "day", "at": "03:00", "keep": 7}


def copy(source, target):
    """A whole copy, right even while the board is in use."""
    os.close(os.open(target, NEW, 0o600))
    with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
        a.backup(b)


def keep(path):
    """Before an update or a restore changes the data. The last three stay next to it."""
    folder = Path(path).resolve().parent / "copies"
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"{datetime.now(timezone.utc):%Y-%m-%d-%H%M%S-%f}.db"  # UTC, since the board's zone isn't known yet when it starts
    try:
        copy(path, target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    others = sorted((f for f in folder.glob("*.db") if f != target), key=lambda f: f.stat().st_mtime)
    for old in others[:-2]:
        old.unlink()
    return target


def workspace(path):
    return tempfile.TemporaryDirectory(dir=Path(path).resolve().parent, prefix=WORK)


def tidy(path):
    """When the board starts: what a backup that was cut off left behind."""
    for old in Path(path).resolve().parent.glob(WORK + "*"):
        shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)


def make(path, target):
    """A backup file. Built next to the data, since some network storage can't hold a database that is being written."""
    with workspace(path) as work:
        new = os.path.join(work, "new.db")
        copy(path, new)
        with closing(sqlite3.connect(new)) as db:
            with db:
                db.execute("UPDATE accounts SET password = '', totp = NULL, totp_last = 0, spare = '[]', sso = ''")
                db.execute("DELETE FROM devices")
                db.execute("DELETE FROM codes")
                db.execute("DELETE FROM drives")
                db.execute(f"DELETE FROM settings WHERE name IN ({','.join('?' * len(LOCAL))})", LOCAL)
            db.execute("VACUUM")  # or what was deleted could still be read in the file
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("the copy is damaged")
        part = f"{target}.{secrets.token_hex(8)}.part"
        try:
            with open(new, "rb") as a, open(os.open(part, NEW, 0o600), "wb") as b:
                shutil.copyfileobj(a, b)
                b.flush()
                os.fsync(b.fileno())
            if not filecmp.cmp(new, part, shallow=False):
                raise OSError("what was written isn't what was read back")
            os.replace(part, target)
        finally:
            with suppress(OSError):
                os.unlink(part)


# On a schedule

def folder(path):
    """Where scheduled copies go. In Docker, a drive connected to /app/backups is enough to be used."""
    chosen = os.environ.get("BACKUP_PATH") or ("backups" if os.path.isdir("backups") else None)
    return Path(chosen).resolve() if chosen else Path(path).resolve().parent / "backups"


def schedule(db):
    return SCHEDULE | json.loads(auth.get(db, "backup") or "{}")


def state(db):
    """from: scheduled times up to here are taken care of. ok: when the last one worked. tried, error: the last try. mark: see MARK."""
    return {"from": None, "ok": None, "tried": 0, "error": None, "mark": None} | json.loads(auth.get(db, "backup_state") or "{}")


def good_schedule(body):
    if not isinstance(body, dict) or body.get("every") not in ("off", "day", "week"):
        raise ValueError("every must be off, day or week")
    if not isinstance(body.get("at"), str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", body["at"], re.ASCII):
        raise ValueError("Choose a time")
    if type(body.get("keep")) is not int or not 1 <= body["keep"] <= 365:
        raise ValueError("Keep 1 to 365 copies")
    return True


def set_schedule(db, body):
    good_schedule(body)
    auth.put(db, "backup", json.dumps({k: body[k] for k in SCHEDULE}))
    auth.put(db, "backup_state", json.dumps(state(db) | {"from": time.time(), "error": None}))


def last_time(plan, now):
    """The latest moment up to now that a backup was planned for. Weekly ones are on Sunday."""
    hour, minute = map(int, plan["at"].split(":"))
    when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if when > now:
        when -= timedelta(1)
    return when - timedelta((when.weekday() + 1) % 7 if plan["every"] == "week" else 0)


def due(plan, s, now):
    """A time that passed while the computer was off still counts. A failed one is tried again every hour."""
    return plan["every"] != "off" and s["from"] < last_time(plan, now).timestamp() and now.timestamp() - s["tried"] >= 3600


def contents(path, name):
    """A copy from the backup folder, where others may have put a link or something that never ends."""
    try:
        with open(os.open(folder(path) / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            about = os.fstat(f.fileno())
            if not stat.S_ISREG(about.st_mode) or about.st_size > LARGEST:
                raise KeyError(name)
            return f.read(LARGEST)
    except OSError:
        raise KeyError(name)


def read_mark(file):
    try:
        with open(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            return f.read(100).decode("ascii", "replace") if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else "?"
    except FileNotFoundError:
        return None
    except OSError:  # a link, or something else that isn't ours
        return "?"


def files(path):
    try:
        return sorted((f for f in os.listdir(folder(path)) if NAME.fullmatch(f)), reverse=True)
    except OSError:
        return []


def run(db, path, by_hand=False):
    """Make one copy, clear old ones, and remember how it went. Says what went wrong, or None."""
    s, where, now = state(db), folder(path), datetime.now()
    s["tried"] = now.timestamp()
    try:
        if where == Path(path).resolve().parent / "backups":  # any other folder has to be there already
            where.mkdir(mode=0o700, exist_ok=True)
        if not where.is_dir():
            raise OSError("the backup folder isn't there. Is the drive connected?")
        mark = where / MARK
        found = read_mark(mark)
        if s["mark"] and found != s["mark"] and not by_hand:
            raise OSError('the backup folder isn\'t the one used before. Is the drive connected? If you changed it on purpose, press "Back up now"')
        if found in ("", "?"):  # cut off while it was written, or not ours
            mark.unlink()
            found = None
        if not found:
            found = secrets.token_hex(16)
            with open(os.open(mark, NEW, 0o600), "w") as f:
                f.write(found)
        name = f"wallminder-{now:%Y-%m-%d-%H%M%S}.db"
        make(path, where / name)
        older = [f for f in files(path) if f < name]  # a name from the future isn't one of ours, or the clock was wrong
        for old in older[schedule(db)["keep"] - 1:]:
            with suppress(OSError):  # the new one is safe, and that matters more
                (where / old).unlink()
        for part in where.glob("wallminder-*.part"):  # from a backup that was cut off
            with suppress(OSError):
                if now.timestamp() - part.lstat().st_mtime > 86400:
                    part.unlink()
        s |= {"from": now.timestamp(), "ok": now.timestamp(), "error": None, "mark": found}
    except (OSError, sqlite3.Error, ValueError) as e:
        s["error"] = "the board may not write to the backup folder. Its user is number 1000" if isinstance(e, PermissionError) else str(getattr(e, "strerror", None) or e)
        print("Backup failed:", type(e).__name__, s["error"], file=sys.stderr, flush=True)
    with db:
        auth.put(db, "backup_state", json.dumps(s))
    return s["error"]


def check(db, path):
    s = state(db)
    if s["from"] is None:  # a new board waits for its first planned time
        with db:
            auth.put(db, "backup_state", json.dumps(s | {"from": time.time()}))
    elif due(schedule(db), s, datetime.now()):
        run(db, path)


def about(db, path):
    """What Settings shows."""
    s, where = state(db), folder(path)
    try:
        apart = os.stat(where).st_dev != os.stat(Path(path).resolve().parent).st_dev
    except OSError:
        apart = False
    return schedule(db) | {"folder": str(where), "apart": apart, "ok": s["ok"] and s["ok"] * 1000, "error": s["error"], "files": files(path)}


# Restoring

def carefully(path):
    """A connection to a file that may be hostile. Nothing in it may take long, grow huge or run rules of its own."""
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
    db.execute("PRAGMA ignore_check_constraints = ON")
    until = time.monotonic() + 20
    db.set_progress_handler(lambda: time.monotonic() > until, 100)
    return db


def check_file(path):
    """Refuses a file that isn't plain tables, before anything in it can run. Views and the like can go on forever."""
    with closing(carefully(path)) as db:
        parts = [tuple(p) for p in db.execute("SELECT type, name, tbl_name, sql FROM sqlite_master LIMIT 101")]
        if len(parts) > 100 or not any(p[:2] == ("table", "items") for p in parts):  # an empty file is a good, empty database
            raise ValueError("no chores table, or too many")
        for kind, name, table, sql in parts:
            own = table in TABLES + ("drives", "stamps", "devices", "codes", "sqlite_sequence") or re.fullmatch(r"sqlite_stat\d", table)
            if not own or not (kind == "table" and name == table and "VIRTUAL" not in sql.upper() or kind == "index" and sql is None):
                raise ValueError("unexpected " + kind)
        for table in {p[2] for p in parts}:  # each name was just checked
            if any(c[6] for c in db.execute(f"PRAGMA table_xinfo({table})")):
                raise ValueError("a column that isn't plain")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("damaged")


def read(path, columns):
    """The rows that a restore uses, with these columns of each table."""
    rows, size = {}, 0
    with closing(carefully(path)) as db:
        for table in TABLES:
            rows[table] = []
            for r in db.execute(f"SELECT {','.join(columns[table])} FROM {table}"):
                rows[table].append(dict(r))
                size += sum(len(v) if isinstance(v, (str, bytes)) else 8 for v in tuple(r))
                if size > LARGEST or len(rows[table]) > 20_000:
                    raise ValueError("too much")
    return rows


class TooMany(ValueError):
    pass


def match(db, people):
    """The account here for each one in a backup, and the names of those who had none. Their names decide, and what was the owner's goes to the owner here."""
    here = {a["name"].casefold(): a["id"] for a in auth.people(db)}
    ids, new, first = {}, [], min(a["id"] for a in people)
    for a in people:
        if a["name"].casefold() in here:
            ids[a["id"]] = here[a["name"].casefold()]
    owner = auth.owner(db)["id"]
    if first not in ids and owner not in ids.values():
        ids[first] = owner
    extra = [a for a in people if a["id"] not in ids]
    if len(here) + len(extra) > auth.PEOPLE:
        raise TooMany(f"This backup would put more than {auth.PEOPLE} people on the board. Remove someone first, then try again.")
    used = set(here) | {a["name"].casefold() for a in people if a["name"]}
    for a in extra:
        name = a["name"] or next(n for n in ("Owner", *(f"Owner {i}" for i in range(2, auth.PEOPLE + 2))) if n.casefold() not in used)
        used.add(name.casefold())
        new.append(name)
        ids[a["id"]] = db.execute("INSERT INTO accounts (name, password) VALUES (?, '')", (name,)).lastrowid
    return ids, new


def replace(db, rows):
    """`db` is already held, so nothing else changes meanwhile. The settings of this computer stay, and so does all of someone who isn't in the backup.
    Returns who is new here."""
    ids, new = match(db, rows["accounts"])
    ids[0] = 0  # the settings of the whole board
    last, theirs = int(auth.get(db, "last_id") or 0), ",".join(map(str, ids.values()))
    for table in TABLES[1:]:
        names = [c["name"] for c in db.execute(f"PRAGMA table_info({table})") if c["name"] != "id"]  # a chore gets a new number, since the old one may be in use
        db.execute(f"DELETE FROM {table} WHERE account IN ({theirs})" + (f" AND name NOT IN ({','.join('?' * len(LOCAL))})" if table == "settings" else ""), LOCAL if table == "settings" else ())
        if table == "items":
            db.execute("UPDATE sqlite_sequence SET seq = (SELECT coalesce(max(id), 0) FROM items) WHERE name = 'items'")
        db.executemany(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' * len(names))})",
                       [[ids[r[n]] if n == "account" else r[n] for n in names] for r in rows[table] if table != "settings" or r["name"] not in LOCAL])
    if last > int(auth.get(db, "last_id") or 0):  # or a new calendar could get a number that someone's has
        auth.put(db, "last_id", str(last))
    return new
