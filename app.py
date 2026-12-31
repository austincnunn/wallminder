"""Wallminder: serves the page and a small JSON API over one SQLite file.

Who may use it is up to auth.py.
"""
import asyncio
import base64
import calendar as names_of
import hashlib
import html
import http.client
import json
import os
import re
import resource
import secrets
import shutil
import signal
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from datetime import date, datetime, timedelta
from email.message import Message
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit
from zoneinfo import ZoneInfo

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

import alerts
import artfeeds
import auth
import backup
import caldav
import maps
import net
import tv
import typed
import webcal

VERSION = "1.5.0"
API, OLDEST_APP = 2, 1  # raise API when an app needs something new here, and OLDEST_APP when older apps stop working
SCHEMA = 6  # raise it with every change to the tables, which also has to work on an older board

DB = os.environ.get("DB_PATH", "data/board.db")
PORT = int(os.environ.get("PORT") or 8020)
NAME = os.environ.get("BOARD_NAME") or "Wallminder"  # on the page's title
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/leave.mjs": ("leave.mjs", "text/javascript; charset=utf-8"), "/tv.mjs": ("tv.mjs", "text/javascript; charset=utf-8"),
         "/qr.mjs": ("qr.mjs", "text/javascript; charset=utf-8"), "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
         **{f"/icon-{n}.png": (f"icons/icon-{n}.png", "image/png") for n in (180, 192, 512)},
         "/themes.json": ("themes.json", "application/json"),
         **{f"/fonts/{f}.woff2": (f"fonts/{f}.woff2", "font/woff2")
            for f in (f"{name}-{part}" for name in ("figtree", "gabarito", "atkinson", "lexend", "bitter", "shantell") for part in ("latin", "latin-ext"))}}
SERVER_ZONE = os.environ.get("TZ")
CLOCK = "12"  # or "24", from the settings saved on the page
GROUP = {"once": "day", "day": "day", "week": "week", "month": "month"}

# Parts of the day a chore can wait for, and when each starts. The page and the apps have the same list.
PARTS = (("08:00", "Morning"), ("12:00", "Afternoon"), ("17:00", "Evening"), ("20:00", "Night"))

DAY_STARTS = 4  # o'clock. A chore ticked after midnight still counts for the evening before. The iPhone app has the same hour.

# Open to everyone, since this is how they sign in. Everything else under /api/ needs a signed-in device.
DOOR = {("GET", "/api/session"), ("POST", "/api/setup"), ("POST", "/api/login"), ("POST", "/api/join"), ("POST", "/api/logout"),
        ("GET", "/api/sso/start"), ("GET", "/api/sso/callback")}
ACCESS = {("GET", "/api/access"), ("POST", "/api/code"), ("POST", "/api/sso"), ("POST", "/api/password"), ("POST", "/api/account"), ("POST", "/api/authenticator"),
          ("POST", "/api/people"), ("POST", "/api/family")}
# What is for the whole board, or shows the data of everyone. Only the owner gets to these.
OWNERS = {("POST", "/api/settings"), ("POST", "/api/tv"), ("POST", "/api/tv/feeds"), ("POST", "/api/sso"), ("POST", "/api/password"), ("POST", "/api/people"),
          ("POST", "/api/family"), ("POST", "/api/restore")}

wake = threading.Event()  # set to refresh the calendar and travel times now
art_wake = threading.Event()  # set to look for new pictures now
reset_code = None  # setup_code as last seen, so reset-password in another process reloads settings


class Database(sqlite3.Connection):
    person = None  # whose chores, calendars and settings this connection is for. Until it is set, it can't read or save any


def connect(path=None):
    db = sqlite3.connect(path or DB, factory=Database)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA secure_delete = ON")  # a removed password or key doesn't stay readable in the file
    return db


def init():
    prepare(DB, backup.keep)
    with closing(connect()) as db:
        load_settings(db)
    os.chmod(DB, 0o600)  # it holds the Google key


class Newer(ValueError):
    pass


def prepare(path, keep=None, connect=connect):
    """Bring a database to this version's layout, all or nothing. `keep` saves a copy of an existing one first."""
    with closing(connect(path)) as db:
        def current():
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA:
                raise Newer("This data is from a newer version of Wallminder. Update this board first.")
            return version == SCHEMA

        if current():
            return
        if keep and db.execute("SELECT 1 FROM sqlite_master WHERE name = 'items'").fetchone():
            keep(path)
        try:
            db.execute("BEGIN IMMEDIATE")
            if current():  # another process was faster
                return db.rollback()
            tables(db)  # must not commit, or a failure can't be undone
            db.execute(f"PRAGMA user_version = {SCHEMA}")
            db.commit()
        except BaseException:
            db.rollback()
            if keep:
                print("The update failed. Your data is as it was before, so go back to the version you had.", file=sys.stderr, flush=True)
            raise


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        freq TEXT NOT NULL CHECK (freq IN ('once', 'day', 'week', 'month')),
        done_at INTEGER,
        prev_done_at INTEGER)""")
    # days: the weekdays a chore repeats on, as digits from 0 for Monday, or nothing. due: the next such day it is wanted, or the day of a one-off.
    # later: hidden until this day.
    # dismiss: a weekday chore that was missed waits for its next day instead of staying on Today.
    # at: when the part of the day it is for starts (see PARTS), or nothing.
    # skips: how often in a row Later was pressed, for Pookie Mode.
    # uid: the chore's name between the board and a phone that keeps its own copy. A phone can make one up before the board has seen the chore.
    have = {c["name"] for c in db.execute("PRAGMA table_info(items)")}
    for name, kind in (("due", "TEXT"), ("later", "TEXT"), ("dismiss", "INTEGER NOT NULL DEFAULT 0"), ("at", "TEXT"), ("days", "TEXT"), ("skips", "INTEGER NOT NULL DEFAULT 0"), ("uid", "TEXT")):
        if name not in have:
            db.execute(f"ALTER TABLE items ADD COLUMN {name} {kind}")
    db.execute("UPDATE items SET uid = lower(hex(randomblob(16))) WHERE uid IS NULL")
    # When something last changed, in milliseconds, so that of two changes to the same thing the newer one wins.
    db.execute("CREATE TABLE IF NOT EXISTS stamps (what TEXT PRIMARY KEY, at INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS drives (home TEXT, address TEXT, minutes INTEGER, PRIMARY KEY (home, address))")
    # account: whose it is. In settings, 0 is for the whole board (see auth.OWN).
    for table, name, kind in (("travel", "title", "minutes INTEGER NOT NULL"), ("settings", "name", "value TEXT NOT NULL")):
        old = {c["name"] for c in db.execute(f"PRAGMA table_info({table})")}
        if old and "account" not in old:
            db.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
        db.execute(f"CREATE TABLE IF NOT EXISTS {table} (account INTEGER NOT NULL, {name} TEXT NOT NULL, {kind}, PRIMARY KEY (account, {name}))")
        if old and "account" not in old:
            db.execute(f"INSERT INTO {table} SELECT 0, {name}, {kind.split()[0]} FROM {table}_old WHERE {name} IS NOT NULL")
            db.execute(f"DROP TABLE {table}_old")
    auth.init(db)
    # shared: for everyone, while the board is a family's.
    for name, kind in (("account", "INTEGER NOT NULL DEFAULT 0"), ("shared", "INTEGER NOT NULL DEFAULT 0")):
        if name not in have:
            db.execute(f"ALTER TABLE items ADD COLUMN {name} {kind}")
    # From before there were several people: all of it is the owner's.
    first = auth.owner(db)["id"]
    db.execute("UPDATE items SET account = ? WHERE account = 0", (first,))
    db.execute("UPDATE travel SET account = ? WHERE account = 0", (first,))
    db.execute(f"UPDATE settings SET account = ? WHERE account = 0 AND name IN ({','.join('?' * len(auth.OWN))})", (first, *auth.OWN))


def load_settings(db):
    global CLOCK, reset_code
    saved = dict(db.execute("SELECT name, value FROM settings WHERE account = 0").fetchall())
    reset_code = saved.get("setup_code")
    own = {name: {r["account"]: json.loads(r["value"]) for r in db.execute("SELECT account, value FROM settings WHERE name = ? AND account != 0 ORDER BY account", (name,))}
           for name in ("webcals", "accounts", "whose")}
    maps.HOME, maps.GOOGLE_KEY = saved.get("home", ""), saved.get("google_key", "")
    maps.FINDER, maps.ROUTER = saved.get("finder", ""), saved.get("router", "")
    CLOCK = saved.get("clock") or "12"
    use_zone(saved.get("zone") or SERVER_ZONE)
    webcal.feeds[:] = [f | {"person": person} for person, feeds in own["webcals"].items() for f in feeds]
    artfeeds.feeds[:] = json.loads(saved.get("artfeeds", "[]"))
    caldav.accounts[:] = [a | {"person": auth.owner(db)["id"]} for a in caldav.from_env()] + [a | {"person": person} for person, some in own["accounts"].items() for a in some]
    caldav.whose = own["whose"]


def each(db):
    """Every person on the board, with `db` set to them meanwhile."""
    before = db.person
    try:
        for a in auth.people(db):
            db.person = a["id"]
            yield a
    finally:
        db.person = before


def use_zone(name):
    """Days, weeks and Done times follow this time zone."""
    if name != os.environ.get("TZ"):
        os.environ.pop("TZ", None)
        if name:
            os.environ["TZ"] = name
        time.tzset()


def settings(db):
    """What Settings shows. Where home is and how it is found are only for the owner."""
    hidden = {} if db.person == auth.owner(db)["id"] else {"home": "", "google_key": False, "finder": "", "router": "", "art_feeds": []}
    return {"home": maps.HOME, "google_key": bool(maps.GOOGLE_KEY),  # the key itself never leaves the server
            "finder": maps.FINDER, "router": maps.ROUTER, "clock": CLOCK,
            "zone": os.environ.get("TZ") or "", "version": VERSION, "calendars": webcal.listing(db.person), "accounts": caldav.listing(db.person),
            "art_feeds": artfeeds.listing(art_folder())} | hidden


def hold(db, me=None):
    """Take hold of the database just before a change, after any slow step. Refuses a device that was removed meanwhile."""
    if me:
        auth.still(db, me)
    else:
        db.execute("BEGIN IMMEDIATE")


def new_id(db, used):
    """Never one that was used before, so what was read for a removed calendar can't show up under a new one."""
    n = max([int(auth.get(db, "last_id") or 0)] + used) + 1
    auth.put(db, "last_id", str(n))
    return n


def change_calendars(db, body, me=None):
    """Add a web calendar by its link, remove one, or choose whose it is and whether its events get travel times."""
    chosen = {k: body[k] for k in ("travel", "mine") if k in body} if isinstance(body, dict) else {}
    if not all(isinstance(v, bool) for v in chosen.values()):
        raise ValueError("travel and mine must be true or false")
    if not isinstance(body, dict):
        raise ValueError("Expected a link")
    if not (isinstance(body.get("url"), str) or type(body.get("id")) is int and chosen or type(body.get("remove")) is int):
        raise ValueError("Expected a link")
    new = webcal.new_feed(body["url"], db.person) if isinstance(body.get("url"), str) else None
    hold(db, me)
    feeds = auth.saved(db, "webcals", "[]")
    if new:
        if any(f["url"] == new["url"] for f in feeds):
            raise ValueError("That calendar is already here")
        if len(feeds) >= 20:
            raise ValueError("That's the most calendars the board can hold")
        feeds.append({"id": new_id(db, [f["id"] for f in feeds])} | new | {"travel": True, "mine": True} | chosen)
    elif chosen:
        feeds = [f | chosen if f["id"] == body["id"] else f for f in feeds]
    else:
        feeds = [f for f in feeds if f["id"] != body["remove"]]
    auth.put(db, "webcals", json.dumps(feeds))
    db.commit()
    load_settings(db)
    wake.set()


def change_accounts(db, body, me=None):
    """Add a calendar account, remove one, or choose whose one of its calendars is."""
    if not isinstance(body, dict):
        raise ValueError("Expected an account")
    choosing = isinstance(body.get("calendar"), str) and isinstance(body.get("mine"), bool)
    adding = not choosing and type(body.get("remove")) is not int
    if choosing and body["calendar"] not in [c["key"] for a in caldav.listing(db.person) for c in a["calendars"]]:
        raise ValueError("Unknown calendar")
    if adding:
        new, found = caldav.new_account(body, db.person)
    hold(db, me)
    accounts, whose = auth.saved(db, "accounts", "[]"), auth.saved(db, "whose", "{}")  # without the one from .env, which stays there
    if choosing:
        whose[body["calendar"]] = body["mine"]
    elif adding:
        if any((a["user"], a["url"]) == (new["user"], new["url"]) for a in accounts):
            raise ValueError("That account is already here")
        if len(accounts) >= 10:
            raise ValueError("That's the most accounts the board can hold")
        new["id"] = new_id(db, [a["id"] for a in accounts])
        accounts.append(new)
        caldav.got[db.person, new["id"]] = found
    elif body["remove"]:
        accounts = [a for a in accounts if a["id"] != body["remove"]]
        whose = {k: v for k, v in whose.items() if not k.startswith(f"{body['remove']}|")}
    auth.put(db, "accounts", json.dumps(accounts))
    auth.put(db, "whose", json.dumps(whose))
    db.commit()
    load_settings(db)
    wake.set()


def server(address, now):
    """The address of the owner's own map server. It gets event addresses, so not over an open line."""
    address = address.rstrip("/")
    if address != now:
        if not like_server(address):
            raise ValueError("That doesn't look like the address of a server")
        net.check_line(address)
    return address


def like_server(address):
    try:
        urlsplit(address).port
    except ValueError:
        return False
    return re.fullmatch(r"https?://[^\s?#@/]+(/[^\s?#@]*)?", address) and len(address) <= 300 and not address.endswith("/")


def save_settings(db, body, me=None):
    """Save what is present, but only once it is known to work. An empty value removes it.
    Returns a new home address as the map service knows it, so that its owner can see whether it is the right place."""
    names = {"home": maps.HOME, "google_key": maps.GOOGLE_KEY, "finder": maps.FINDER, "router": maps.ROUTER, "clock": CLOCK, "zone": os.environ.get("TZ") or ""}
    if not isinstance(body, dict) or not all(isinstance(v, str) for v in body.values()) or not body.keys() <= names.keys():
        raise ValueError("Unknown setting")
    new = {name: value.strip() for name, value in body.items()}
    want = names | new
    if want["clock"] not in ("12", "24"):
        raise ValueError("The clock must be 12 or 24")
    if "zone" in new:
        try:
            ZoneInfo(new["zone"])
        except (KeyError, ValueError, OSError):
            raise ValueError("Unknown time zone")
    home, key, found = want["home"], new.get("google_key"), ""
    try:
        if want["finder"] not in ("", "google", "off"):
            new["finder"] = want["finder"] = server(want["finder"], maps.FINDER)
        if want["router"] not in ("", "off"):
            new["router"] = want["router"] = server(want["router"], maps.ROUTER)
        if want["finder"] == "google" and not want["google_key"]:
            raise ValueError("To find addresses with Google, add a Google Maps key too")
        moved = any(want[n] != names[n] for n in ("home", "finder"))
        if len(home) > 300:
            raise ValueError("That address is too long")
        if home and want["finder"] not in ("google", "off") and (moved or want["router"] not in ("off", maps.ROUTER)):
            place, found = maps.find(home, want["finder"]) or ("", "")
            if not place and want["finder"]:
                raise ValueError("Your address finder doesn't know that home address")
            if not place:
                raise ValueError("That address wasn't found. The free address finder knows only full US street addresses, with city, state and ZIP. "
                                 "For anywhere else, open Map services below and choose Google or your own server. Or turn the finder off and set travel times by hand.")
            if want["router"] not in ("", "off", maps.ROUTER):
                maps.route(place, place, want["router"])
        if key:
            if not re.fullmatch(r"[\w-]{20,200}", key, re.ASCII):
                raise ValueError("That doesn't look like a Google key. Check that all of it was copied.")
            if problem := maps.key_problem(key):
                raise ValueError("Google refused that key: " + problem)
    except OSError:
        raise ValueError("Couldn't reach the map service to check that. Try again in a minute.")
    except (LookupError, TypeError, json.JSONDecodeError, http.client.HTTPException):
        raise ValueError("That map server's answer wasn't understood. Check its address.")
    hold(db, me)
    for name, value in new.items():
        auth.put(db, name, value)
    if any(want[n] != names[n] for n in ("finder", "router")):
        db.execute("DELETE FROM drives")  # another service may know other addresses
    db.commit()
    load_settings(db)
    maps.live.clear()
    maps.guesses.clear()
    maps.failed.clear()
    wake.set()
    return found if moved else ""


def chore_day(when):
    return (when - timedelta(hours=DAY_STARTS)).date()


def is_done(freq, done_at, today, due=None, days=None):
    """A tick counts until its day, week (from Monday) or month is over, so nothing has to reset it."""
    if done_at is None:
        return False
    d = chore_day(datetime.fromtimestamp(done_at))
    if due and days:  # a tick moves this to the next time, so a late or early one still counts for the right week
        next_one = date.fromisoformat(due)
        if next_one <= today:
            return False
        # Ticked today, or early for a day that isn't over. With one day a week it also stays ticked until the week ends.
        return d == today or today <= before(days, next_one) or len(days) == 1 and d.isocalendar()[:2] == today.isocalendar()[:2]
    return {
        "once": True,
        "day": d == today,
        "week": d.isocalendar()[:2] == today.isocalendar()[:2],
        "month": (d.year, d.month) == (today.year, today.month),
    }[freq]


def upcoming(days, day):
    """The first of these weekdays on or after a day."""
    return day + timedelta(min((int(n) - day.weekday()) % 7 for n in days))


def before(days, day):
    """The last of these weekdays before a day."""
    return day - timedelta(min((day.weekday() - int(n) - 1) % 7 for n in days) + 1)


def day_names(days):
    names = [names_of.day_name[int(n)] for n in days]
    return names[0] if len(names) == 1 else ", ".join(n[:3] for n in names[:-1]) + " and " + names[-1][:3]


def vacation(db):
    """{"from": day, "until": day or None} while vacation mode is on, otherwise None."""
    return auth.saved(db, "vacation", "null")


def set_vacation(db, body, today=None):
    today = today or chore_day(datetime.now())
    if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
        raise ValueError("on must be true or false")
    away, until = vacation(db), body.get("until")
    if not body["on"]:
        return end_vacation(db, away, today) if away else None
    try:
        good = until is None or until == date.fromisoformat(until).isoformat() and until > today.isoformat()
    except (TypeError, ValueError):
        good = False
    if not good:
        raise ValueError("The end date must be tomorrow or later")
    auth.put(db, "vacation", json.dumps({"from": away["from"] if away else today.isoformat(), "until": until}))


def end_vacation(db, away, day):
    """Weekday chores that came up while away start again from this day. One already late before then stays late, and so does one for everyone,
    since the others were there."""
    for r in db.execute("SELECT id, due, days FROM items WHERE due >= ? AND due < ? AND days IS NOT NULL AND account = ? AND NOT (shared AND ?)",
                        (away["from"], day.isoformat(), db.person, auth.family(db))).fetchall():
        db.execute("UPDATE items SET due = ? WHERE id = ?", (upcoming(r["days"], day).isoformat(), r["id"]))
    auth.drop(db, "vacation")


def finish_vacation(db, today=None):
    """Turn vacation mode off once its end date comes."""
    away = vacation(db)
    is_over = lambda: away and away["until"] and away["until"] <= (today or chore_day(datetime.now())).isoformat()
    if is_over() and not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
        away = vacation(db)  # someone may just have changed it
    if is_over():
        end_vacation(db, away, date.fromisoformat(away["until"]))


def hides_all_day(db):
    return auth.get(db, "hide_all_day") is not None


def set_all_day(db, body):
    if not isinstance(body, dict) or not isinstance(body.get("hide"), bool):
        raise ValueError("hide must be true or false")
    if body["hide"]:
        auth.put(db, "hide_all_day", "yes")
    else:
        auth.drop(db, "hide_all_day")


POOKIE = {"on": False, "text": "POOKIE WILL BE DISAPPOINTED IN YOU IF YOU SKIP THIS AGAIN", "after": 3}  # after: the skip in a row that it shows up on


def good_pookie(p):
    return (isinstance(p, dict) and p.keys() == POOKIE.keys() and isinstance(p["on"], bool) and isinstance(p["text"], str) and 1 <= len(p["text"]) <= 200
            and type(p["after"]) is int and 1 <= p["after"] <= 10)


def set_pookie(db, body):
    if isinstance(body, dict) and isinstance(body.get("text"), str):
        body = body | {"text": body["text"].strip() or POOKIE["text"]}  # left empty, the first text comes back
    if not good_pookie(body):
        raise ValueError("Pookie needs a text of up to 200 characters, and a number of skips from 1 to 10")
    auth.put(db, "pookie", json.dumps(body))


def wall_tv(db):
    return tv.FIRST | auth.saved(db, "tv", "{}")


def art_folder():
    return Path(DB).parent / "art"


def change_art_feeds(db, body, me=None):
    """Add a feed with pictures for the wall TVs by its link, or remove one."""
    if not isinstance(body, dict) or not (isinstance(body.get("url"), str) or type(body.get("remove")) is int):
        raise ValueError("Expected a link")
    new = artfeeds.new_feed(body["url"]) if isinstance(body.get("url"), str) else None
    hold(db, me)
    feeds = auth.saved(db, "artfeeds", "[]")
    if new:
        if any(f["url"] == new["url"] for f in feeds):
            raise ValueError("That feed is already here")
        if len(feeds) >= artfeeds.MOST:
            raise ValueError("That's the most feeds the board can hold")
        feeds.append({"id": new_id(db, [f["id"] for f in feeds])} | new)
    else:
        feeds = [f for f in feeds if f["id"] != body["remove"]]
    auth.put(db, "artfeeds", json.dumps(feeds))
    db.commit()
    load_settings(db)
    art_wake.set()


def set_tv(db, body):
    if not tv.good(body):
        raise ValueError("Choose when the TV goes dark, with two different times, and which pictures it may show")
    auth.put(db, "tv", json.dumps(body))
    wake.set()  # to look up where home is
    art_wake.set()


def set_family(db, body, me):
    """Turning it on shows on TVs what everyone has, so that takes the password."""
    if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
        raise ValueError("on must be true or false")
    auth.sure(db, body, me) if body["on"] else auth.still(db, me)
    if body["on"]:
        auth.put(db, "family", "yes")
    else:
        auth.drop(db, "family")


def due_day(r, today):
    """The day a weekday chore is wanted, or None. Auto-dismiss skips a missed one, after the day Later moved it to."""
    if r["days"] and r["dismiss"] and today.isoformat() > max(r["due"], r["later"] or ""):
        return upcoming(r["days"], today).isoformat()
    return r["due"]


def ago(days):
    if days <= 1:
        return "yesterday" if days == 1 else "today"
    if days < 14:
        return f"{days} days ago"
    return f"{days // 7} weeks ago" if days < 60 else f"{days // 30} months ago"


def clock_words(d):
    return f"{d:%H:%M}" if CLOCK == "24" else f"{d.hour % 12 or 12}:{d:%M} {'am' if d.hour < 12 else 'pm'}"


def one_day(d, today):
    """When a one-off is wanted."""
    if d == today:
        return "today"
    if d == today + timedelta(1):
        return "tomorrow"
    word = f"{d:%A}" if abs((d - today).days) < 7 else f"{d:%b} {d.day}" + (f", {d.year}" if d.year != today.year else "")
    return ("on " if d > today else "since ") + word


def note(freq, done_at, today, due=None, later=None, days=None):
    if not is_done(freq, done_at, today, due, days):
        if later and later > today.isoformat():
            return "Moved to tomorrow"
        if due and not days:
            return "Just once, " + one_day(date.fromisoformat(due), today)
        if due:
            d = date.fromisoformat(due)
            return f"Since {d:%A}" if 0 < (today - d).days < 7 else "Every " + day_names(days)
    if done_at is None:
        return {"once": "Just once", "day": "Every day", "week": "Every week", "month": "Every month"}[freq]
    d = datetime.fromtimestamp(done_at)
    day = chore_day(d)
    if not is_done(freq, done_at, today, due, days):
        return "Last done " + ago((today - day).days)
    if day == today:
        return f"Done at {clock_words(d)}"
    return f"Done {day:%A}" if freq == "week" else f"Done {day:%b} {day.day}"


# What can change on its own, as what is sent and what is stored. A change to one kind leaves the others alone.
KINDS = {"name": ("name", "name"), "repeat": ("freq weekdays due", "freq days due"), "at": ("at", "at"), "done": ("done", "done_at"),
         "later": ("later", "later"), "dismiss": ("dismiss", "dismiss"), "shared": ("shared", "shared")}
UID = re.compile("[0-9A-Za-z-]{16,64}")


def seen(db):
    """Which chores someone sees and may change, as a condition and its values: their own, and in a family also those for everyone."""
    return "(account = ? OR shared AND ?)", (db.person, auth.family(db))


def listing(db, today=None, now=None):
    clock = datetime.now()
    today = today or chore_day(clock)
    now = now or (f"{clock:%H:%M}" if clock.hour >= DAY_STARTS else "24:00")  # after midnight every part of the day has come
    out, away, family, (some, whom) = [], vacation(db), auth.family(db), seen(db)
    for r in db.execute(f"SELECT * FROM items WHERE {some} ORDER BY id", whom):
        shared = bool(r["shared"] and family)
        due = due_day(r, today)
        if away and not shared and r["days"] and away["from"] <= due < today.isoformat():  # missed while away, so not late
            due = upcoming(r["days"], today).isoformat()
        done = is_done(r["freq"], r["done_at"], today, due, r["days"])
        if r["freq"] == "once" and done and chore_day(datetime.fromtimestamp(r["done_at"])) != today:
            continue  # finished one-offs leave the board the next day
        came = not due or due <= today.isoformat()  # a weekday chore waits for its day
        later = not done and (r["later"] or "") > today.isoformat()
        group = GROUP[r["freq"]]
        if due and (came or done and chore_day(datetime.fromtimestamp(r["done_at"])) == today):
            group = "day"
        elif due and not r["days"]:
            group = "ahead"
        wanted, at = came and not done and not later and not away, r["at"]
        # One left over from an earlier day is already late, whatever its time.
        # shortcut: a missed one-off waits for its time again, save the day it was added if that annoys
        late = due and due < today.isoformat() and r["later"] != today.isoformat()
        words = note(r["freq"], r["done_at"], today, due, r["later"], r["days"]) + "."
        if at and not done:
            words = f"{dict(PARTS)[at]}. {words}"
        out.append({"id": r["id"], "name": r["name"], "freq": r["freq"], "group": group, "done": done,
                    "weekdays": [int(n) for n in r["days"]] if r["days"] else None,
                    "dismiss": bool(r["dismiss"]), "shared": shared, "now": wanted, "later": later, "due": due,
                    "skips": r["skips"], "at": at, "wait": bool(wanted and at and at > now and not late), "note": words})
    return in_order(out)


def in_order(items):
    """Chores whose time has come go first, the ones still waiting for theirs go last. Those for a later day go by day."""
    return sorted(items, key=lambda i: (2 if i["wait"] else 0 if i["now"] and i["at"] else 1, i["now"] and i["at"] or "", i["group"] == "ahead" and i["due"] or ""))


def fields(body):
    """Validate the editable fields that are present."""
    if not isinstance(body, dict):
        raise ValueError("Expected an object")
    out = {}
    if "name" in body:
        name = body["name"].strip() if isinstance(body["name"], str) else ""
        if not 1 <= len(name) <= 200:
            raise ValueError("Name must be 1 to 200 characters")
        out["name"] = name
    if "freq" in body:
        if body["freq"] not in ("once", "day", "week", "month"):
            raise ValueError("Unknown frequency")
        out["freq"] = body["freq"]
    if "weekdays" in body:
        days = body["weekdays"]
        if days is not None and (not isinstance(days, list) or not days or not all(type(n) is int and 0 <= n <= 6 for n in days)):
            raise ValueError("weekdays must be a list of 0 (Monday) to 6, or null")
        out["days"] = days and "".join(str(n) for n in sorted(set(days)))
    if "due" in body:
        try:
            good = body["due"] is None or is_day(body["due"])
        except ValueError:
            good = False
        if not good:
            raise ValueError("due must be a day such as 2027-01-31, or null")
        out["due"] = body["due"]
    if "at" in body:
        if body["at"] not in [None, *dict(PARTS)]:
            raise ValueError("at must be when a part of the day starts, or null")
        out["at"] = body["at"]
    for name in ("done", "later", "dismiss", "shared"):
        if name in body:
            if not isinstance(body[name], bool):
                raise ValueError(f"{name} must be true or false")
            out[name] = body[name]
    return out


def not_past(day, today):
    if day and day < today.isoformat():
        raise ValueError("Pick today or a later day")
    return day


def add(db, body, today=None, uid=None):
    f, today = fields(body), today or chore_day(datetime.now())
    if "name" not in f or "freq" not in f:
        raise ValueError("Name and frequency are required")
    room(db, "items")
    days = f.get("days") if f["freq"] == "week" else None
    due = upcoming(days, today).isoformat() if days else not_past(f.get("due"), today) if f["freq"] == "once" else None
    db.execute("INSERT INTO items (name, freq, days, due, dismiss, at, account, shared, uid) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (f["name"], f["freq"], days, due, bool(days) and f.get("dismiss", False), f.get("at"), db.person, for_all(db, f), uid or secrets.token_hex(16)))


def read_typed(body, clock=None):
    """What a typed chore says about when, for the form to show before it is saved."""
    clock, f = clock or datetime.now(), fields(body)
    if "name" not in f:
        raise ValueError("Name is required")
    today = chore_day(clock)
    read = typed.read(f["name"], f"{clock:%H:%M}" if clock.hour >= DAY_STARTS else "24:00", today, PARTS, f.get("freq"))
    if read:  # in the words of the list, since a phone's keyboard can cover the menus
        due = upcoming(read["weekdays"], today).isoformat() if read["weekdays"] else read["due"]
        said = [dict(PARTS).get(read["at"]), read["freq"] and note(read["freq"], None, today, due, None, read["weekdays"])]
        read["note"] = " ".join(f"{s}." for s in said if s)
    return {"read": read}


def room(db, table):
    """Nobody can fill the board so far that its backups can't be restored any more (see check_rows)."""
    if db.execute(f"SELECT count(*) FROM {table} WHERE account = ?", (db.person,)).fetchone()[0] >= 20_000 // auth.PEOPLE:
        raise ValueError("That's the most the board can hold for you. Delete something first.")


def for_all(db, f):
    if f.get("shared") and not auth.family(db):
        raise ValueError("Chores can only be for everyone on a family's board")
    return f.get("shared", False)


def change(db, item_id, body, now=None):
    f = fields(body)
    now = now or time.time()
    at, now = int(now * 1000), int(now)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    some, whom = seen(db)
    r = db.execute(f"SELECT * FROM items WHERE id = ? AND {some}", (item_id, *whom)).fetchone()
    if r is None:
        raise KeyError(item_id)
    today = chore_day(datetime.fromtimestamp(now))
    done_at, prev, due, later, skips = r["done_at"], r["prev_done_at"], due_day(r, today), r["later"], r["skips"]
    done = is_done(r["freq"], done_at, today, due, r["days"])
    # Ignoring a repeated tick keeps "last done" right when two devices tick the same thing.
    if "done" in f and f["done"] != done:
        done = f["done"]
        done_at, prev, later = (now, done_at, None) if done else (prev, None, None)
        skips = 0
        if r["days"]:
            d = date.fromisoformat(due)
            due = (upcoming(r["days"], max(today, d) + timedelta(1)) if done else before(r["days"], d)).isoformat()
    if "later" in f:  # only today's chore moves, never the days it repeats on
        was = (later or "") > today.isoformat()  # a second device can press it too, and that is still one skip
        later = (today + timedelta(1)).isoformat() if f["later"] and not done and (not due or due <= today.isoformat()) else None
        skips = max(0, skips + bool(later) - was)
    freq = f.get("freq", r["freq"])
    if freq == "once" and not done:
        done_at = prev = None  # an old "last done" would make it look finished
    days = f.get("days", r["days"]) if freq == "week" else None
    if freq == "once":
        was, due = due, f.get("due", due if r["freq"] == "once" else None)
        if due and due != was:  # another day starts over
            not_past(due, today)
            done_at = prev = later = None
    elif not days:
        due = None
    elif days != r["days"] and not (r["days"] and due <= today.isoformat() and str(date.fromisoformat(due).weekday()) in days):
        start = today + timedelta(done_at is not None and chore_day(datetime.fromtimestamp(done_at)) == today)
        if r["days"]:  # a day already ticked early stays ticked
            start = max(start, before(r["days"], date.fromisoformat(due)) + timedelta(1))
        due, later = upcoming(days, start).isoformat(), None
    db.execute("UPDATE items SET name = ?, freq = ?, done_at = ?, prev_done_at = ?, days = ?, due = ?, later = ?, dismiss = ?, at = ?, skips = ? WHERE id = ?",
               (f.get("name", r["name"]), freq, done_at, prev, days, due, later, bool(days) and f.get("dismiss", r["dismiss"]),
                f.get("at", r["at"]), skips, item_id))
    if "shared" in f and f["shared"] != bool(r["shared"]):  # one that is no longer for everyone goes back to whoever added it
        db.execute("UPDATE items SET shared = ? WHERE id = ?", (for_all(db, f), item_id))
    new = db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    for kind, (sent, kept) in KINDS.items():  # the page sends the whole form, so only what is different counts as changed
        if any(n in body for n in sent.split()) and any(new[c] != r[c] for c in kept.split()):
            stamp(db, f"{r['uid']} {kind}", at)


def delete(db, item_id, at=None):
    """Says whether there was one to delete. It is remembered, so that a phone can't add it again."""
    some, whom = seen(db)
    r = db.execute(f"SELECT uid FROM items WHERE id = ? AND {some}", (item_id, *whom)).fetchone()
    if r:
        db.execute("DELETE FROM items WHERE id = ?", (item_id,))
        db.executemany("DELETE FROM stamps WHERE what = ?", [(f"{r['uid']} {kind}",) for kind in KINDS])
        stamp(db, f"{r['uid']} gone", at or time.time_ns() // 1_000_000)
    return bool(r)


def stamp(db, what, at):
    db.execute("INSERT INTO stamps (what, at) VALUES (?, ?) ON CONFLICT (what) DO UPDATE SET at = max(at, excluded.at)", (what, at))


def newer(db, what, at):
    r = db.execute("SELECT at FROM stamps WHERE what = ?", (what,)).fetchone()
    return r is None or at >= r["at"]


def setting_name(db, kind, body):
    """What a change to someone's setting is stamped as. A travel time is its event's own, and only a digest of the title is kept."""
    if kind == "travel":
        return f"{db.person} travel {hashlib.sha256(str(isinstance(body, dict) and body.get('title')).encode()).hexdigest()}"
    return f"{db.person} {kind}"


def apply(db, one, clock, ahead):
    """One change from a phone, made at `time` by the phone's clock. One that something newer has overtaken does nothing,
    and neither does one that was applied before."""
    if not isinstance(one, dict) or type(one.get("time")) is not int:
        raise ValueError("A change needs a time")
    what = [k for k in ("add", "change", "delete", "vacation", "all_day", "travel") if k in one]
    if len(what) != 1:
        raise ValueError("A change must say one thing to do")
    what, body = what[0], one[what[0]]
    at = min(one["time"] - ahead, clock)  # by the board's clock, so that a phone whose clock is off neither always wins nor always loses
    if at <= 0:
        raise ValueError("A change needs a time")
    when = datetime.fromtimestamp(at / 1000)
    if what in ("vacation", "all_day", "travel"):
        name = setting_name(db, what, body)
        if not newer(db, name, at):
            return
        if what == "vacation":
            set_vacation(db, body, chore_day(when))
        else:
            (set_all_day if what == "all_day" else set_travel)(db, body)
        return stamp(db, name, at)
    uid = one.get("uid")
    if not isinstance(uid, str) or not UID.fullmatch(uid):
        raise ValueError("A chore needs an ID")
    if what == "add":
        if not (db.execute("SELECT 1 FROM items WHERE uid = ?", (uid,)).fetchone() or db.execute("SELECT 1 FROM stamps WHERE what = ?", (f"{uid} gone",)).fetchone()):
            add(db, body, chore_day(when), uid)
        return
    some, whom = seen(db)
    r = db.execute(f"SELECT id FROM items WHERE uid = ? AND {some}", (uid, *whom)).fetchone()
    if r is None:  # gone, and that wins
        return
    if what == "delete":  # it wins over any edit, older or newer
        return delete(db, r["id"], at)
    if not isinstance(body, dict):
        raise ValueError("Expected an object")
    kinds, fresh = [], {}
    for kind, (sent, _) in KINDS.items():
        some_fields = {n: body[n] for n in sent.split() if n in body}
        if some_fields and newer(db, f"{uid} {kind}", at):
            kinds.append(kind)
            fresh |= some_fields
    if fresh:
        change(db, r["id"], fresh, at / 1000)
        for kind in kinds:  # also one that changed nothing, so that an older change can't undo what this one meant
            stamp(db, f"{uid} {kind}", at)


def sync(db, body):
    """Takes the changes a phone made on its own, in the order it made them, and answers with everything it keeps.
    A question can be 10,000 bytes, so a long list comes in several. Sending one again does no harm."""
    changes, now = (body.get("changes"), body.get("now")) if isinstance(body, dict) else (None, None)
    if not isinstance(changes, list) or type(now) is not int:
        raise ValueError("changes must be a list, and now the time")
    clock, refused = time.time_ns() // 1_000_000, []
    # Only a clock that is plainly off is corrected. Otherwise the time on the way would move a change's time each time it is sent,
    # and one that arrives late could then undo a newer one.
    ahead = now - clock if abs(now - clock) > 30_000 else 0
    for n, one in enumerate(changes):
        db.execute("SAVEPOINT one")
        try:
            apply(db, one, clock, ahead)
        except ValueError as e:  # the phone hears about it, and the changes after it still count
            db.execute("ROLLBACK TO one")
            refused.append({"change": n, "error": str(e)})
        db.execute("RELEASE one")
    finish_vacation(db)
    family, (some, whom) = auth.family(db), seen(db)
    return {"refused": refused, "family": family, "vacation": vacation(db), "hide_all_day": hides_all_day(db),
            "travel": dict(db.execute("SELECT title, minutes FROM travel WHERE account = ?", (db.person,)).fetchall()),
            "chores": [{"uid": r["uid"], "id": r["id"], "name": r["name"], "freq": r["freq"], "weekdays": r["days"] and [int(n) for n in r["days"]],
                        "due": r["due"], "later": r["later"], "at": r["at"], "dismiss": bool(r["dismiss"]), "shared": bool(r["shared"] and family),
                        "skips": r["skips"], "done_at": r["done_at"], "prev_done_at": r["prev_done_at"]}
                       for r in db.execute(f"SELECT * FROM items WHERE {some} ORDER BY id", whom)]}


def everything(person):
    """The events of all of someone's accounts and web calendars. Someone else's carry the name of their calendar."""
    own = {f["id"]: {"drives": f.get("travel", True)} | ({} if f.get("mine", True) else {"shared": f["name"]}) for f in webcal.feeds if f["person"] == person}  # one just removed is gone at once
    found = [e | own[n] for (whose, n), g in webcal.got.copy().items() if whose == person and n in own for e in g["events"]]
    once = {}
    for e in found + [e | {"drives": True} for e in caldav.combined(person)[1]]:
        key = e["start"], e["title"], e["end"], e["shared"]  # one meeting can be on two calendars, and either can say no to drives
        once[key] = e | {"drives": e["drives"] and once.get(key, e)["drives"]}
    return [once[k] for k in sorted(once)]


def state(person):
    """How reading someone's calendars went. Without an account, the web calendars decide."""
    accounts, feeds = caldav.combined(person)[0], [f for f in webcal.feeds if f["person"] == person]
    if accounts != "off" or not feeds:
        return accounts
    tried = [webcal.got.get((person, f["id"])) for f in feeds]
    return "loading" if None in tried else "ok" if any(t["ok"] for t in tried) else "error"


def calendar(db):
    # A time set by hand belongs to the event's name, so it covers every later visit and beats the automatic one.
    manual = dict(db.execute("SELECT title, minutes FROM travel WHERE account = ?", (db.person,)).fetchall())
    auto = maps.drives(db)
    away, hide = vacation(db), hides_all_day(db)
    # old: a web calendar failed. Kept apart from state, which the iPhone's alerts wait for.
    # backup_failed: Settings says why, to the owner.
    events = [e | {"manual": manual.get(e["title"]), "auto": auto.get(e["address"]) if e["drives"] else None,
                   "live": maps.live.get((e["address"], e["start"])) if e["drives"] else None} for e in everything(db.person) if not (hide and e["all_day"])]
    return {"backup_failed": db.person == auth.owner(db)["id"] and bool(backup.state(db)["error"]), "state": state(db.person), "old": not all(f["ok"] for f in webcal.listing(db.person)) or bool(caldav.cache["checked"]) and time.time() * 1000 - caldav.cache["checked"] > 1_200_000, "checked": caldav.cache["checked"], "cushion": maps.CUSHION, "clock": CLOCK,
            "dates": True,  # for the apps: this board knows one-offs for a day
            "typed": True,  # and can read the day and time out of what someone types
            "drives_by": "google" if maps.FINDER == "google" else "osm",
            "vacation": {"on": bool(away), "until": away and away["until"]}, "hide_all_day": hide, "pookie": auth.saved(db, "pookie", json.dumps(POOKIE)),
            "family": auth.family(db), "tv": on_tv(db, events), "events": events}


def on_tv(db, events):
    return tv.shown(wall_tv(db), maps.home_place() or tv.city(os.environ.get("TZ") or ""), events, maps.CUSHION, datetime.now(), art_folder())


# A family's wall TV. The names are part of the text, so that every app shows them.

def names(some, everyone):
    """In front of what is only for some of them."""
    return "" if len(some) == len(everyone) else (", ".join(some[:-1]) + " and " if some[1:] else "") + some[-1] + ": "


def all_items(db):
    """Everyone's chores, in turns, since a TV shows only the first few. One for all of them is there once, and wanted as long as someone is home."""
    everyone, out = [a["name"] for a in auth.people(db)], {}
    for a in each(db):
        for n, i in enumerate(listing(db)):
            if i["id"] not in out or i["now"]:
                out[i["id"]] = n, i if i["shared"] else i | {"name": names([a["name"]], everyone) + i["name"]}
    return in_order(i for _, i in sorted(out.values(), key=lambda turn: turn[0]))


def all_calendars(db):
    """Everyone's events. One that several of them have is there once, and not again under a calendar that one of them shares with another."""
    everyone, each_one = [a["name"] for a in auth.people(db)], [(a["name"], calendar(db)) for a in each(db)]
    own, whose, theirs = {}, {}, {}
    for name, cal in each_one:
        for e in cal["events"]:
            key = e["start"], e["title"], e["end"]
            if e["shared"]:
                theirs[key + (e["shared"],)] = e
            elif name not in whose.setdefault(key, []):
                whose[key].append(name)
                own[key] = max(own.get(key, e), e, key=lambda e: alerts.travel(e, maps.CUSHION))  # nobody is told to leave too late
    events = [e | {"title": names(whose[key], everyone) + e["title"]} for key, e in own.items()] + [e for key, e in theirs.items() if key[:3] not in own]
    events.sort(key=lambda e: (e["start"], e["title"]))
    cals = [cal for _, cal in each_one]
    states, away = [c["state"] for c in cals], [c["vacation"] for c in cals]
    return cals[0] | {"state": next(s for s in ("error", "loading", "ok", "off") if s in states), "old": any(c["old"] for c in cals),
                      "vacation": away[0] if all(v["on"] for v in away) else {"on": False, "until": None}, "tv": on_tv(db, events), "events": events}


def reload_if_reset(db):
    """Reload settings if reset-password ran in another process."""
    code = auth.get(db, "setup_code")
    if code and code != reset_code:
        load_settings(db)
        maps.live.clear()
        maps.guesses.clear()
        maps.failed.clear()
        auth.forget_friends()


def check():
    caldav.refresh()
    webcal.refresh()
    with closing(connect()) as db:
        reload_if_reset(db)
        soon = sorted((e for a in auth.people(db) for e in everything(a["id"])), key=lambda e: e["start"])
        maps.fill(db, [e["address"] for e in soon if e["drives"] and not e["shared"] and not e["all_day"]])
        maps.check_traffic([e for _ in each(db) for e in calendar(db)["events"]
                            if e["auto"] and e["manual"] is None and not e["shared"] and not e["all_day"]])
        if wall_tv(db)["night"] in ("sun", "art"):
            maps.settle()


def keep_fresh():
    while True:
        try:
            check()
        except Exception as e:  # nothing may end this loop, or the calendar would freeze without a word
            caldav.cache["failed"] = True
            print("Check failed:", type(e).__name__, e, file=sys.stderr, flush=True)
        caldav.cache["checked"] = int(time.time() * 1000)
        wake.wait(300)
        wake.clear()


def keep_backups():
    while True:
        try:
            with closing(connect()) as db:
                backup.check(db, DB)
        except Exception as e:  # the next round may work
            print("Backup check failed:", type(e).__name__, e, file=sys.stderr, flush=True)
        time.sleep(60)


def keep_art():
    """New pictures for the wall TVs, one at a time until all are here."""
    artfeeds.load(art_folder())
    read = None
    while True:
        wait = 300
        try:
            with closing(connect()) as db:
                s = wall_tv(db)
            if (s["art"] or s["night"] == "art") and (read is None or time.monotonic() - read > 7200 or any(f["url"] not in artfeeds.got for f in artfeeds.feeds)):
                artfeeds.refresh()
                read = time.monotonic()
            artfeeds.save(art_folder())
            wait = tv.fetch(s, art_folder(), datetime.now()) or 300
        except Exception as e:  # the pictures that are here stay, and the next round may work
            wait = 1800
            print("Downloading a picture failed:", type(e).__name__, e, file=sys.stderr, flush=True)
        art_wake.wait(wait)
        art_wake.clear()


def keep_proxies():
    while auth.PROXY:
        auth.find_proxies()
        time.sleep(15)


def alert(db):
    """One person's alerts. What goes wrong with them doesn't keep the others from getting theirs."""
    try:
        finish_vacation(db)
        db.commit()
        now, cal, items = datetime.now(), calendar(db)["events"], listing(db)
        alerts.check(db, now, lambda choice: alerts.coming(cal, items, maps.CUSHION, DAY_STARTS, choice, now, clock_words))
    except Exception as e:
        db.rollback()
        print("Alerts failed:", type(e).__name__, e, file=sys.stderr, flush=True)


def keep_alerting():
    while True:
        try:
            with closing(connect()) as db:
                for _ in each(db):
                    alert(db)
        except Exception as e:  # the next round may work
            print("Alert check failed:", type(e).__name__, e, file=sys.stderr, flush=True)
        time.sleep(30)


def change_alerts(db, path, body, me):
    """Alerts on this device or through another service, or a test of either."""
    if not isinstance(body, dict):
        raise ValueError("Expected an object")
    if path == "/api/alerts/test":
        alerts.test(db, me, body)
    elif path == "/api/alerts/device":
        hold(db, me)
        alerts.set_push(db, me, body)
    elif (name := path.rpartition("/")[2]) in alerts.SERVICES:
        try:
            address = "" if body.get("off") is True or name == "pushover" else server(auth.word(body, "server", 300).strip(), None)
        except (OSError, UnicodeError):
            raise ValueError("Couldn't find that address. Check it, or use the number address, such as http://192.168.1.30:8123")
        hold(db, me)
        alerts.set_service(db, name, body, address)
    return alerts.about(db, me, body.get("endpoint"))


def good_setting(name, value):
    """Whether a setting from a backup is one that this version could have saved itself."""
    texts = lambda d, *keys: isinstance(d, dict) and all(isinstance(d.get(k), str) and len(d[k]) <= 2000 for k in keys)
    ids = lambda items: len({i["id"] for i in items}) == len(items) and all(type(i["id"]) is int and 0 < i["id"] < 10**15 for i in items)
    if name == "home":
        return len(value) <= 300
    if name == "google_key":
        return re.fullmatch(r"([\w-]{20,200})?", value, re.ASCII)
    if name in ("finder", "router"):
        return value in ("", "off") or value == "google" and name == "finder" or like_server(value) and like_link(value)  # maps.py checks the line before each question
    if name == "clock":
        return value in ("12", "24")
    if name == "zone":
        return ZoneInfo(value)
    if name in ("hide_all_day", "family"):
        return value == "yes"
    if name == "last_id":
        return 0 <= int(value) < 10**15
    value = json.loads(value)
    if name == "vacation":
        return is_day(value["from"]) and (value["until"] is None or is_day(value["until"]))
    if name == "backup":
        return backup.good_schedule(value)
    if name == "pookie":
        return good_pookie(value)
    if name == "tv":
        return tv.good(value)
    if name == "webcals":
        return len(value) <= 100 and all(texts(f, "url", "name") and like_link(f["url"])
                                        and all(isinstance(f.get(k, True), bool) for k in ("travel", "mine")) for f in value) and ids(value)
    if name == "artfeeds":
        return len(value) <= 100 and all(texts(f, "url", "name") and like_link(f["url"]) for f in value) and ids(value)
    if name == "accounts":  # caldav.py checks where a password goes before each question
        return len(value) <= 100 and all(texts(a, "url", "home", "user", "password") and like_link(a["url"]) for a in value) and ids(value)
    if name == "whose":
        return isinstance(value, dict) and len(value) <= 1000 and all(isinstance(v, bool) for v in value.values())


KNOWN = {"family", "home", "google_key", "finder", "router", "clock", "zone", "hide_all_day", "last_id", "vacation", "backup", "webcals", "accounts", "whose", "pookie", "tv", "artfeeds"}


def like_link(url):
    return urlsplit(url).scheme in ("http", "https") and bool(urlsplit(url).hostname)


def is_day(text):
    return isinstance(text, str) and date.fromisoformat(text).isoformat() == text


def check_rows(rows):
    """Raises unless every row is one that this version could have saved itself. A setting that isn't is left out, so it can't keep the
    owner from the chores. Says which."""
    whole = lambda n, low, high: type(n) is int and low <= n <= high
    text = lambda t, longest: isinstance(t, str) and len(t) <= longest
    good = all(len(rows[t]) <= 20_000 for t in rows)
    people = sorted(rows["accounts"], key=lambda a: a["id"])
    ids = {a["id"] for a in people}
    good = (good and 0 < len(people) <= auth.PEOPLE and all(whole(a["id"], 1, 10**15) and text(a["name"], 60) and (a is people[0] or a["name"].strip()) for a in people)
            and len({a["name"].casefold() for a in people}) == len(people) and all(r["account"] in ids for t in ("items", "travel") for r in rows[t]))
    for r in rows["items"]:
        f = fields({"name": r["name"], "freq": r["freq"], "at": r["at"]})  # raises on its own
        good = (good and f["name"] == r["name"] and whole(r["id"], 1, 10**15) and isinstance(r["uid"], str) and bool(UID.fullmatch(r["uid"])) and whole(r["dismiss"], 0, 1) and whole(r["shared"], 0, 1) and whole(r["skips"], 0, 10**6)
                and all(r[t] is None or whole(r[t], 0, 2**32) for t in ("done_at", "prev_done_at")) and all(r[d] is None or is_day(r[d]) for d in ("due", "later"))
                and (r["days"] is None and (r["due"] is None or r["freq"] == "once") or r["freq"] == "week" and r["due"] and isinstance(r["days"], str) and re.fullmatch("[0-6]{1,7}", r["days"], re.ASCII)))
    good = good and len({r["uid"] for r in rows["items"]}) == len(rows["items"])
    good = good and all(text(r["title"], 1000) and whole(r["minutes"], 0, 240) for r in rows["travel"])
    if not good:
        raise ValueError("a row is wrong")

    def fine(r):
        try:
            return isinstance(r["value"], str) and (r["account"] in ids if r["name"] in auth.OWN else r["account"] == 0) and good_setting(r["name"], r["value"])
        except Exception:
            return False

    known = [r for r in rows["settings"] if r["name"] in KNOWN]
    rows["settings"] = [r for r in known if fine(r)]
    return sorted({r["name"] for r in known if r not in rows["settings"]})


def restore(db, source, held):
    """Put a backup's data in place of the board's, all or nothing. `held` takes hold of the database, once the file turned out to be good.
    Returns the servers that the restored settings talk to, so the owner can see if one is a stranger's, the settings left out, and who is new here."""
    wrong = "That file isn't a Wallminder backup, or it is damaged. Nothing was changed."
    with backup.workspace(DB) as work:
        new = os.path.join(work, "new.db")
        shutil.copyfile(source, new)
        try:
            backup.check_file(new)
            prepare(new, connect=backup.carefully)  # it may come from an older version
            rows = backup.read(new, {t: [c["name"] for c in db.execute(f"PRAGMA table_info({t})")] for t in backup.TABLES})
            left_out = check_rows(rows)
        except Newer:
            raise
        except Exception:  # a hostile file can fail in many ways
            raise ValueError(wrong)
        backup.keep(DB)
        held()
        try:
            new = backup.replace(db, rows)
            load_settings(db)
            for _ in each(db):
                json.dumps([listing(db), calendar(db), settings(db)])
            db.commit()
        except Exception as e:
            print("Restore failed:", type(e).__name__, e, file=sys.stderr, flush=True)
            db.rollback()
            load_settings(db)
            raise e if isinstance(e, backup.TooMany) else ValueError(wrong)
    webcal.got.clear()  # what was read for the calendars from before
    caldav.got.clear()
    maps.live.clear()
    maps.guesses.clear()
    maps.failed.clear()
    wake.set()
    addresses = [maps.FINDER, maps.ROUTER] + [a["url"] for a in caldav.accounts] + [f["url"] for f in webcal.feeds + artfeeds.feeds]
    return {"servers": sorted({urlsplit(a).hostname or a for a in addresses if "://" in a}), "left_out": left_out, "new_people": new}


def set_travel(db, body):
    title, minutes = (body.get("title"), body.get("minutes")) if isinstance(body, dict) else (None, None)
    if not isinstance(title, str) or not 1 <= len(title) <= 1000:
        raise ValueError("Unknown event")
    if minutes is None:  # back to automatic
        db.execute("DELETE FROM travel WHERE account = ? AND title = ?", (db.person, title))
        return
    if type(minutes) is not int or not 0 <= minutes <= 240:
        raise ValueError("Travel time must be 0 to 240 minutes")
    if not db.execute("SELECT 1 FROM travel WHERE account = ? AND title = ?", (db.person, title)).fetchone():
        db.execute("DELETE FROM travel WHERE account = ? AND rowid NOT IN (SELECT rowid FROM travel WHERE account = ? ORDER BY rowid DESC LIMIT ?)",
                   (db.person, db.person, 20_000 // auth.PEOPLE - 1))  # the oldest make room, since nobody can look through them
    db.execute("INSERT OR REPLACE INTO travel (account, title, minutes) VALUES (?, ?, ?)", (db.person, title, minutes))


class Handler:
    """One question to the board. `answer` has the status, headers and data once it is dealt with."""
    answer = None

    def __init__(self, command, path, headers, peer):
        self.command, self.path, self.headers, self.peer = command, path, headers, peer
        self.visitor = auth.visitor(peer, ",".join(headers.get_all("X-Forwarded-For", [])))
        self.upload = command == "POST" and path == "/api/restore" and headers.get_content_type() == "application/octet-stream"
        self.data = b""
        if not auth.known_host(headers.get("Host", "")):
            self.reply(421, b"This board doesn't know the name you opened it by. Open it by its number address, or add the name to HOSTS in its compose.yaml or .env file "
                            b"and run docker compose up -d.\n", "text/plain; charset=utf-8")
        elif command not in ("GET", "POST", "PATCH", "DELETE"):
            self.reply(405, {"error": "Not allowed"})

    def room(self):
        """How many bytes may come along. A backup is large, so only for someone who is let in."""
        if not self.upload:
            return 10_000
        with closing(connect()) as db:
            return backup.LARGEST if auth.is_owner(db, auth.who(db, self.headers)) else 0

    def handle(self):
        try:
            self.do_GET() if self.command == "GET" else self.handle_api()
        except Exception:
            complain(traceback.format_exc())
            self.reply(500, {"error": "Something went wrong. The board's log says what."})

    def reply(self, status, body, kind="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.answer = status, [
            ("Content-Type", kind), ("Content-Length", str(len(data))),
            ("Cache-Control", "private, max-age=2592000" if kind.startswith("image/") and self.path.startswith("/api/art/") else "max-age=604800" if kind == "font/woff2" else "no-store"),
            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
            ("X-Robots-Tag", "noindex"),  # search engines leave it out
            ("Connection", "close"),  # one question each, so nobody can hide a second one in the first
            *headers], data

    def cookie(self, name, value, seconds, path="/"):
        # The proxy in front says whether the browser came over HTTPS. A made-up answer only affects whoever sent it.
        secure = "; Secure" if auth.proto(self.headers) == "https" else ""
        return "Set-Cookie", f"{name}={value}; Path={path}; Max-Age={seconds}; HttpOnly; SameSite=Lax{secure}"

    def body(self):
        if isinstance(self.sent, ValueError):
            raise self.sent
        return self.sent

    def read_body(self):
        # Requiring JSON makes browsers block other websites from posting here.
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Expected JSON")
        if not self.data:
            raise ValueError("Body is empty or too large")
        return json.loads(self.data)

    def handle_api(self):
        # All of it has arrived before anyone is let in, so a device can't be removed halfway and still finish.
        path, _, query = self.path.partition("?")
        if not path.startswith("/api/"):
            return self.reply(404, {"error": "Not found"})
        needs_body = self.command in ("POST", "PATCH") and not self.upload or self.command == "DELETE" and path.startswith("/api/devices/")
        try:
            self.sent = self.read_body() if needs_body else None
        except ValueError as e:
            self.sent = e
        except RecursionError:
            self.sent = ValueError("Body is nested too deep")
        try:
            with closing(connect()) as db, db:
                reload_if_reset(db)
                me = auth.who(db, self.headers)
                db.commit()
                if me and not me["look"]:
                    auth.remember_friend(self.visitor)
                if (self.command, path) in DOOR:
                    return self.reply(*self.door(db, me, path, query))
                if not me:
                    raise auth.Refused(401, "Sign in first")
                if self.command == "GET" and path.startswith("/api/art/"):
                    return self.art(path.removeprefix("/api/art/"))
                if me["look"] and (self.command, self.path) not in {("GET", "/api/items"), ("GET", "/api/calendar")}:
                    raise auth.Refused(403, "This device can only look")
                if ((self.command, self.path) in OWNERS or self.path.startswith("/api/backup")) and not auth.is_owner(db, me):
                    raise auth.Refused(403, "Only the owner of this board can do that")
                db.person = me["account"]
                self.board(db, me)
        except auth.Refused as e:
            self.reply(e.status, {"error": str(e)}, headers=[("Retry-After", str(e.wait))] if e.wait else ())
        except ValueError as e:
            self.reply(400, {"error": str(e)})
        except KeyError:
            self.reply(404, {"error": "That item is gone"})

    def art(self, name):
        if name in {p["id"] for p in tv.pictures()}:
            return self.reply(200, (tv.ART / f"{name}.webp").read_bytes(), "image/webp")
        if artfeeds.NAME.fullmatch(name) or name in {p["id"] for p in tv.more()}:
            with suppress(FileNotFoundError):
                data = (art_folder() / name).read_bytes()
                if data and (kind := artfeeds.kind(data)):
                    return self.reply(200, data, kind)
        self.reply(404, {"error": "Not found"})

    def door(self, db, me, path, query):
        """Signing in and out, the only part of the API that is open to everyone."""
        if path == "/api/session":
            return 200, auth.session(db, me) | {"readable": auth.readable(self.headers, self.peer), "api": API, "oldest_app": OLDEST_APP}
        name, look, alone = None, False, False
        if path == "/api/sso/start":
            to, secret = auth.sso_start(db)
            return 302, b"", "text/plain", [("Location", to), self.cookie(auth.FLOW, secret, 600, "/api/sso")]
        if path == "/api/sso/callback":
            over = self.cookie(auth.FLOW, "", 0, "/api/sso")
            try:
                account, name = auth.sso_finish(db, dict(parse_qsl(query)), self.headers, self.visitor)
            except Exception as e:  # whatever the service sent, nobody gets in
                complain("Sign-in with the other service failed:", type(e).__name__, e)
                problem = "list" if isinstance(e, auth.Refused) and e.status == 403 else "wait" if isinstance(e, auth.Refused) else "failed"
                return 302, b"", "text/plain", [("Location", "/?problem=" + problem), over]
            key = auth.add_device(db, self.headers, "sso", account, name=f"{auth.device_name(self.headers.get('User-Agent', ''))}, {name}")
            db.commit()  # before the browser comes back with it
            return 302, b"", "text/plain", [("Location", "/"), over, self.cookie(auth.COOKIE, key, auth.KEEP)]
        body = self.body()
        if path == "/api/logout":
            if me:
                db.execute("DELETE FROM devices WHERE id = ?", (me["id"],))
                db.commit()
            return 200, {}, "application/json", [self.cookie(auth.COOKIE, "", 0)]
        if path == "/api/setup" and me and isinstance(body, dict) and "code" not in body:
            auth.choose_again(db, body, me)
            return 200, {}
        if path == "/api/setup":
            account = auth.setup(db, body, self.visitor)
        elif path == "/api/login":
            account = auth.login(db, body, self.visitor)
            if not account:
                return 200, {"code": True}  # the password was right, and the page asks for this too
        else:
            account, look, alone = auth.join(db, body, self.visitor)
            name = body["name"].strip() if isinstance(body.get("name"), str) else None
        key = auth.add_device(db, self.headers, "code" if path == "/api/join" else "password", account, look, name, alone)
        db.commit()
        if path == "/api/setup":
            auth.fresh = auth.digest(key), time.time()
            load_settings(db)  # a password reset, which is another program, may have changed them
        if path == "/api/join" and body.get("app") is True:  # an app keeps its key itself; a page never sees its own
            return 200, {"key": key, "look": look}
        return 200, {}, "application/json", [self.cookie(auth.COOKIE, key, auth.KEEP)]

    def access(self, db, me):
        """Devices and ways to sign in."""
        more = {}
        gone = re.fullmatch(r"/api/devices/(\d{1,18})", self.path)
        if self.path not in ("/api/code", "/api/sso", "/api/password", "/api/account", "/api/authenticator", "/api/people", "/api/family") and not (self.command == "DELETE" and gone):  # these check after a slow step
            auth.still(db, me)
        if self.command == "DELETE" and gone:
            auth.sure(db, self.body(), me)
            shared = int(auth.is_owner(db, me) and auth.family(db))
            db.execute("DELETE FROM devices WHERE id = ? AND (account = ? OR ? AND look AND NOT alone)", (int(gone[1]), me["account"], shared))
            db.execute("DELETE FROM codes WHERE account = ?", (me["account"],))  # it may have made one to come back with
            auth.forget_friends()
        elif self.path == "/api/code":
            return {"code": auth.new_code(db, self.body(), me), "minutes": auth.CODE_MINUTES}
        elif self.path == "/api/sso":
            auth.set_sso(db, self.body(), me)
        elif self.path == "/api/password":
            auth.set_password_login(db, self.body(), me)
        elif self.path == "/api/account":
            auth.change_account(db, self.body(), me)
        elif self.path == "/api/authenticator":
            more = {"spare": auth.set_authenticator(db, self.body(), me)}
        elif self.path == "/api/people":
            code = auth.change_people(db, self.body(), me)
            more = {"code": code, "minutes": auth.CODE_MINUTES}
        elif self.path == "/api/family":
            set_family(db, self.body(), me)
        peer = auth.number(self.peer)
        unnamed = "X-Forwarded-For" in self.headers and not auth.is_proxy(peer)  # the owner's own visit came through it, so it isn't a stranger's
        return auth.access(db, me) | {"proxy": str(peer) if unnamed else None} | more

    def copy_named(self, name):
        try:
            if isinstance(name, str) and backup.NAME.fullmatch(name):
                return backup.contents(DB, name)
        except KeyError:
            pass
        raise ValueError("That copy is gone")

    def backups(self, db, me):
        more = {}
        if self.command == "POST" and self.path == "/api/backup/download":  # not a GET, or any website could put one in Downloads
            body = self.body()
            auth.sure(db, body, me)
            db.rollback()  # release the write lock before reading or copying the database
            name = body.get("copy") if isinstance(body, dict) else ""
            if name is None:
                name = f"wallminder-{datetime.now():%Y-%m-%d-%H%M%S}.db"
                with backup.workspace(DB) as work:
                    backup.make(DB, Path(work) / name)
                    data = (Path(work) / name).read_bytes()
            else:
                data = self.copy_named(name)
            return self.reply(200, data, "application/octet-stream", [("Content-Disposition", f'attachment; filename="{name}"')])
        if self.command == "POST" and self.path == "/api/backup":
            backup.set_schedule(db, self.body())
        elif self.command == "POST" and self.path == "/api/backup/now":
            self.body()  # only to refuse other websites
            if problem := backup.run(db, DB, by_hand=True):
                raise ValueError("That didn't work: " + problem)
        elif self.command == "POST" and self.path == "/api/restore":
            body = {"password": unquote(self.headers.get("X-Password", ""))} if self.sent is None else self.body()
            before = auth.verify_password(db, body, me)
            with tempfile.NamedTemporaryFile(dir=Path(DB).resolve().parent, prefix=backup.WORK) as file:
                if self.sent is None:
                    if not self.data:
                        raise ValueError("That file is empty or too large")
                    file.write(self.data)
                else:
                    file.write(self.copy_named(body.get("copy") if isinstance(body, dict) else None))
                file.flush()
                more = restore(db, file.name, lambda: auth.confirm(db, me, before))
        elif self.path != "/api/backup/about":
            return self.reply(404, {"error": "Not found"})
        db.commit()
        self.reply(200, backup.about(db, DB) | more)

    def board(self, db, me):
        if (self.command, self.path) in ACCESS or self.command == "DELETE" and self.path.startswith("/api/devices/"):
            result = self.access(db, me)
            db.commit()
            if self.path == "/api/people":
                load_settings(db)  # the calendars of someone who was removed are gone
            return self.reply(200, result)
        if self.path.startswith("/api/backup") or self.path == "/api/restore":
            return self.backups(db, me)
        if self.command == "POST" and self.path in ("/api/alerts", "/api/alerts/device", "/api/alerts/test", *(f"/api/alerts/{name}" for name in alerts.SERVICES)):
            result = change_alerts(db, self.path, self.body(), me)
            db.commit()
            return self.reply(200, result)
        cal = {("GET", "/api/calendar"), ("POST", "/api/travel"), ("POST", "/api/vacation"), ("POST", "/api/all-day"), ("POST", "/api/pookie"), ("POST", "/api/tv"), ("POST", "/api/tv/feeds"), ("POST", "/api/refresh"), ("POST", "/api/typed"), ("POST", "/api/sync"), ("POST", "/api/calendars"), ("POST", "/api/accounts"), ("GET", "/api/settings"), ("POST", "/api/settings")}
        m = re.fullmatch(r"/api/items(?:/(\d{1,18}))?", self.path)
        action = (self.command, bool(m and m[1]))
        if (self.command, self.path) not in cal and (not m or action not in {("GET", False), ("POST", False), ("PATCH", True), ("DELETE", True)}):
            return self.reply(404, {"error": "Not found"})
        if self.path == "/api/typed":
            return self.reply(200, read_typed(self.body()))
        finish_vacation(db)
        db.commit()  # change() starts its own
        slow = {"/api/calendars": change_calendars, "/api/accounts": change_accounts, "/api/tv/feeds": change_art_feeds}
        if self.command != "GET" and self.path not in (*slow, "/api/settings"):  # those hold the database themselves, after a slow step
            hold(db, me)
        everyones = me["look"] and not me["alone"] and auth.family(db)
        if self.path in slow:
            slow[self.path](db, self.body(), me)
            result = settings(db)
        elif self.path == "/api/sync":
            result = sync(db, self.body())
        elif self.path == "/api/settings":
            found = save_settings(db, self.body(), me) if self.command == "POST" else ""
            result = settings(db) | {"found": found}
        elif not m:
            if self.path == "/api/refresh":
                self.body()  # only to refuse other websites
                wake.set()
            elif self.path == "/api/all-day":
                set_all_day(db, self.body())
            elif self.path == "/api/pookie":
                set_pookie(db, self.body())
            elif self.path == "/api/tv":
                set_tv(db, self.body())
            elif self.path == "/api/vacation":
                set_vacation(db, self.body())
            elif self.command == "POST":
                set_travel(db, self.body())
            changed = {"/api/all-day": "all_day", "/api/vacation": "vacation", "/api/travel": "travel"}.get(self.path)
            if changed:  # so that an older change from a phone doesn't undo it
                stamp(db, setting_name(db, changed, self.body()), time.time_ns() // 1_000_000)
            result = all_calendars(db) if everyones else calendar(db)
        elif self.command == "POST":
            add(db, self.body())
        elif self.command == "PATCH":
            change(db, int(m[1]), self.body())
        elif self.command == "DELETE":
            delete(db, int(m[1]))
        if m:
            result = all_items(db) if everyones else listing(db)
        db.commit()
        self.reply(200, result)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/manifest.json":  # what a phone or computer needs to install the board as an app
            return self.reply(200, {"id": "/", "start_url": "/", "name": NAME, "short_name": NAME, "display": "standalone", "background_color": "#ffcfc0", "theme_color": "#ffcfc0",
                                    "icons": [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any maskable"} for n in (192, 512)]}, "application/manifest+json")
        if path not in FILES:
            return self.handle_api()
        name, kind = FILES[path]
        file = Path(__file__).parent / name
        data, headers = ready(file, file.stat().st_mtime_ns, NAME)
        self.reply(200, data, kind, headers)


@lru_cache(50)
def ready(file, changed, title):
    """A file for the browser. Kept, so that many visitors who read slowly don't each take up memory for a copy."""
    data = file.read_bytes()
    if file.name != "index.html":
        return data, ()
    return data.replace(b"<title>Wallminder<", f"<title>{html.escape(title)}<".encode()), [("Content-Security-Policy", policy(data))]


def policy(page):
    """Lets the browser run only the page's own code, talk only to this server, and never show the page inside another site."""
    own = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(code).digest()).decode()}'" for code in re.findall(rb"<script[^>]*>(.*?)</script>", page, re.S))
    return (f"default-src 'none'; script-src 'self' {own}; style-src 'unsafe-inline'; font-src 'self'; img-src 'self' data:; manifest-src 'self'; connect-src 'self'; "
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


complaints = auth.Limit(30, 60)


def complain(*words):
    """Into the log, but not without end, since strangers can cause these."""
    with suppress(auth.Refused):
        complaints.take(words[0][:20])  # each kind has its own limit, so failed sign-ins can't hide an error
        print(*words, file=sys.stderr, flush=True)


# The web server is uvicorn. It waits for slow visitors without using a thread for each, so they can't keep the others out.

ARRIVING = 15  # seconds for a question to come in
LONGEST = 180  # seconds for a backup to come in, and until an answer is ready. The slowest check of a setting needs less
READING, PACE = 30, 20_000  # an answer has to be read within so many seconds, plus one for so many bytes
MOST, EACH = 10_000, 1000  # connections at once, about 12 kB each: from everyone, and from one address
SLICE = 4000  # bytes to read at a time. A longer question has to say how long it is
workers = ThreadPoolExecutor(64)
crowd = Counter()  # connections by address


class Connection(H11Protocol):
    """Lets go of a visitor who takes too long, which uvicorn leaves to a proxy in front."""

    def connection_made(self, transport):
        super().connection_made(transport)
        peer = (self.client or ("",))[0]
        self.had, self.address = 0, auth.visitor(peer)
        crowd[self.address] += 1
        self.limits = [self.loop.call_later(ARRIVING, lambda: self.cycle or transport.abort()), self.loop.call_later(LONGEST, transport.abort)]
        if len(self.connections) > MOST or crowd[self.address] > EACH and not auth.is_proxy(auth.number(peer)):
            transport.abort()

    def data_received(self, data):
        """A question in thousands of tiny pieces takes long to read, and everyone waits meanwhile. Browsers never send one."""
        for at in range(0, len(data), SLICE):
            if self.had > SLICE and self.cycle and any(name == b"transfer-encoding" for name, _ in self.headers):
                self.transport.abort()
            if self.transport.is_closing():
                return
            part = data[at:at + SLICE]
            self.had += len(part)
            super().data_received(part)

    def on_response_complete(self):
        super().on_response_complete()
        self.limits.pop().cancel()
        self.limits.append(self.loop.call_later(READING + self.transport.get_write_buffer_size() / PACE, self.transport.abort))

    def connection_lost(self, exc):
        for limit in self.limits:
            limit.cancel()
        crowd[self.address] -= 1
        if not crowd[self.address]:
            del crowd[self.address]
        super().connection_lost(exc)


async def read(receive, room):
    """What comes along with a question, or nothing if that is more than fits."""
    data, more = bytearray(), True
    while more:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise ConnectionError
        data += message.get("body", b"")
        if len(data) > room:
            return b""
        more = message.get("more_body")
    return bytes(data)


async def serve(scope, receive, send):
    """Each question, by the ASGI rules between a web server and a Python program."""
    headers = Message()
    for name, value in scope["headers"]:
        headers[name.decode("latin-1")] = value.decode("latin-1")
    path = scope["raw_path"] + (b"?" + scope["query_string"] if scope["query_string"] else b"")
    asked, run = Handler(scope["method"], path.decode("latin-1"), headers, (scope["client"] or ("",))[0]), asyncio.get_running_loop().run_in_executor
    if not asked.answer:
        room = await run(workers, asked.room)
        try:
            async with asyncio.timeout(LONGEST if asked.upload else ARRIVING):
                asked.data = await read(receive, room) if room else b""
        except TimeoutError:
            asked.reply(408, {"error": "That took too long"})
        except ConnectionError:
            return  # it just left
    if not asked.answer:
        await run(workers, asked.handle)
    status, headers, data = asked.answer
    await send({"type": "http.response.start", "status": status, "headers": [(n.encode("latin-1"), v.encode("latin-1")) for n, v in headers]})
    await send({"type": "http.response.body", "body": data})


def web_server():
    # Its own reading of X-Forwarded-For is off, since that can't follow a proxy whose address changes. auth.py does it.
    return uvicorn.Server(uvicorn.Config(serve, loop="asyncio", http=Connection, ws="none", lifespan="off", log_config=None, log_level="critical",
                                         access_log=False, server_header=False, proxy_headers=False, timeout_graceful_shutdown=2))


if __name__ == "__main__":
    os.umask(0o077)  # what the board writes is for nobody else on this computer
    signal.signal(signal.SIGTERM, lambda *a: os._exit(0))  # without waiting for a slow server that a worker is asking. The database undoes what isn't finished
    try:
        init()
    except ValueError as e:
        sys.exit(str(e))
    if sys.argv[1:] == ["reset-password"]:
        with closing(connect()) as db, db:
            code = auth.reset(db)
        print(f"The owner is signed out everywhere. Open the board and enter this setup code: {code}")
        sys.exit()
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    with suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, min(hard, 65536)) if hard != resource.RLIM_INFINITY else 65536, hard))  # each connection takes one
    board = socket.create_server(("", PORT), backlog=1024)  # first, so a second one started by mistake stops here
    backup.tidy(DB)
    with closing(connect()) as db, db:
        if words := auth.start(db):
            print(words, flush=True)
            reset_code = auth.get(db, "setup_code")
    threading.Thread(target=keep_fresh, daemon=True).start()
    threading.Thread(target=keep_backups, daemon=True).start()
    threading.Thread(target=keep_art, daemon=True).start()
    threading.Thread(target=keep_alerting, daemon=True).start()
    threading.Thread(target=keep_proxies, daemon=True).start()
    if os.environ.get("LOGIN"):
        print("LOGIN isn't used any more. Everyone signs in.", flush=True)
    web_server().run(sockets=[board])
