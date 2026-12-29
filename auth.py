"""Who may use the board: an account for each person with a password and an optional authenticator app, codes for phones and TVs, and an
optional OpenID Connect service. The first account is the owner's, who alone changes what is for the whole board and invites the others.

Every signed-in browser, phone or TV is a row in `devices`, which keeps only a hash of its key and says whose it is. Look-only ones
can't change anything. Codes and passwords are never written to the log, except the setup code, which is how the owner gets it.
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from contextlib import contextmanager
from urllib.parse import quote, urlencode, urlsplit

import net

COOKIE = f"board-{os.environ.get('PORT') or 8020}"  # browsers share cookies between ports, so two boards need two names
FLOW = COOKIE + "-sso"
HOSTS = {name.lower() for name in re.split(r"[\s,]+", os.environ.get("HOSTS", "")) if name}  # names the owner uses for this board
PROXY = [name for name in re.split(r"[\s,]+", os.environ.get("PROXY", "")) if name]  # the owner's reverse proxy, by address, network or name
KEEP = 400 * 86400  # seconds: how long an unused device stays signed in, and the longest browsers keep a cookie
CODE_MINUTES = 10
CODES = 5  # waiting at once, so that guessing stays hopeless
PEOPLE = 20
OWN = {"vacation", "hide_all_day", "pookie", "webcals", "accounts", "whose", "pushes", "alerted", "ntfy", "pushover", "hass"}  # settings that each person has


class Refused(Exception):
    def __init__(self, status, message, wait=None):
        super().__init__(message)
        self.status, self.wait = status, wait


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS devices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        look INTEGER NOT NULL,
        via TEXT NOT NULL,
        seen INTEGER NOT NULL)""")  # via: password, code or sso
    db.execute("CREATE TABLE IF NOT EXISTS codes (code TEXT PRIMARY KEY, look INTEGER NOT NULL, expires INTEGER NOT NULL)")
    # name: empty when it comes from a version without names. Whoever signs in first then chooses it.
    # totp: the secret shared with an authenticator app, or nothing. totp_last: when the last code used was made, so it works once.
    # spare: hashes of the recovery codes that are left.
    db.execute("""CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        password TEXT NOT NULL,
        totp TEXT,
        totp_last INTEGER NOT NULL DEFAULT 0,
        spare TEXT NOT NULL DEFAULT '[]')""")
    # alone: a TV that shows only the person it belongs to, also while the board is a family's.
    # password: empty until someone who was invited, or whose sign-in was reset, chooses one. sso: their name or address at the other service.
    for table, name, kind in (("devices", "account", "INTEGER"), ("codes", "account", "INTEGER"), ("devices", "alone", "INTEGER NOT NULL DEFAULT 0"),
                              ("codes", "alone", "INTEGER NOT NULL DEFAULT 0"), ("accounts", "sso", "TEXT NOT NULL DEFAULT ''")):
        if name not in {c["name"] for c in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
    if password := get(db, "password"):  # one for the whole home, before there were accounts
        id = db.execute("INSERT INTO accounts (name, password) VALUES ('', ?)", (password,)).lastrowid
        db.execute("UPDATE devices SET account = ?", (id,))
        db.execute("UPDATE codes SET account = ?", (id,))
        drop(db, "password")
    if not owner(db):  # there always is one, so that everything on the board belongs to someone. Without a password, the board isn't set up yet
        db.execute("INSERT INTO accounts (name, password) VALUES ('', '')")


def owner(db):
    """The first account. It can't be removed, so it stays the same one."""
    return db.execute("SELECT * FROM accounts ORDER BY id LIMIT 1").fetchone()


def is_owner(db, me):
    return bool(me and not me["look"] and me["account"] == owner(db)["id"])


def person(db, id):
    return db.execute("SELECT * FROM accounts WHERE id = ?", (id,)).fetchone()


def named(db, name):
    """The account with this name, however it is written."""
    return next((a for a in people(db) if a["name"].casefold() == name.casefold()), None)


def people(db):
    return db.execute("SELECT * FROM accounts ORDER BY id").fetchall()


def family(db):
    """Whether chores can be for everyone and a TV shows everyone. Off, nobody sees anything of the others."""
    return get(db, "family") == "yes"


def number(text):
    """An address as a number, or None."""
    try:
        ip = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def host_in(header):
    found = re.fullmatch(r"(?:\[([\da-f:.]+)\]|([\w.-]+))(?::\d+)?", header.lower(), re.ASCII)
    return (found[1] or found[2]).rstrip(".") if found else ""


def known_host(header):
    """Whether a request came to a number address, localhost or a name of the owner's. A bad website can point a name of its
    own at this server, and the visitor's browser would then let that website read the board."""
    host = host_in(header)
    return bool(number(host)) or host == "localhost" or host in HOSTS


def proto(headers):
    """How the browser came to the first proxy, as it says."""
    return headers.get("X-Forwarded-Proto", "").partition(",")[0].strip().lower()


def readable(headers, peer):
    """Whether others on the way could read what is sent, as far as the board can tell. A home network counts as private."""
    host, visitor = number(host_in(headers.get("Host", ""))), number(peer)
    # At home, a version 6 address looks like one on the internet, so a visitor's own says nothing.
    far = host and host.is_global or visitor and visitor.version == 4 and visitor.is_global
    return proto(headers) == "http" or proto(headers) != "https" and bool(far)


# Behind a reverse proxy, everyone seems to come from the proxy. It says who it is for in X-Forwarded-For, but so can anyone else, so
# that only counts from a proxy the owner named.

proxies = []


def find_proxies():
    """A name, such as that of a container, can get another address when it restarts, so this runs every now and then."""
    found = []
    for name in PROXY:
        try:
            found.append(ipaddress.ip_network(name, strict=False))
        except ValueError:
            try:
                seen = {ip for item in socket.getaddrinfo(name, None) if (ip := number(item[4][0]))}
                found += [ipaddress.ip_network(ip) for ip in seen]
            except (OSError, UnicodeError):
                pass  # it isn't running yet
    proxies[:] = found


def is_proxy(ip):
    return bool(ip) and any(ip in network for network in proxies)


def visitor(peer, passed_on=""):
    """Who a request counts for, in every limit. A home can have a whole /56 of the newer addresses, so that counts as one."""
    ip = number(peer)
    if ip and is_proxy(ip):
        for hop in reversed(passed_on.split(",")):  # each proxy adds at the end, and what is before that can be made up
            found = number(hop) or number(host_in(hop.strip()))  # some add a port
            if not found:
                break
            if not is_proxy(found):
                ip = found
                break
    return str(ipaddress.ip_network((ip, 56), strict=False)) if ip and ip.version == 6 else str(ip or peer)


def whose(db, name):
    """Who a setting belongs to: 0 for the whole board, or the person that `db` is for."""
    if name in OWN and not db.person:
        raise RuntimeError(f"Whose {name}?")  # a mistake in the code, which must not show or save someone else's
    return db.person if name in OWN else 0


def get(db, name):
    row = db.execute("SELECT value FROM settings WHERE account = ? AND name = ?", (whose(db, name), name)).fetchone()
    return row and row[0]


def put(db, name, value):
    db.execute("INSERT OR REPLACE INTO settings (account, name, value) VALUES (?, ?, ?)", (whose(db, name), name, value))


def saved(db, name, empty):
    """A list or dict from the settings as it is now, which another request may just have changed."""
    return json.loads(get(db, name) or empty)


def drop(db, *names):
    for name in names:
        db.execute("DELETE FROM settings WHERE account = ? AND name = ?", (whose(db, name), name))


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


# Guessing

class Limit:
    """Allows `burst` tries at once, then one more every `every` seconds."""

    def __init__(self, burst, every):
        self.burst, self.every, self.used, self.lock = burst, every, {}, threading.Lock()

    def left(self, key):
        used, at = self.used.get(key, (0, 0))
        return max(0, used - (time.monotonic() - at) / self.every)

    def take(self, key):
        with self.lock:
            used = self.left(key)
            if used + 1 > self.burst:
                wait = int((used + 1 - self.burst) * self.every) + 1
                raise Refused(429, f"Too many tries. Wait {wait} seconds, then try again.", wait)
            if len(self.used) > 1000:
                self.used = {k: v for k, v in self.used.items() if self.left(k)}
            self.used[key] = used + 1, time.monotonic()

    def give(self, key):
        with self.lock:
            self.used[key] = max(0, self.left(key) - 1), time.monotonic()


per_address, everyone = Limit(10, 60), Limit(30, 6)
FRIEND_TTL = 86400  # seconds a signed-in device's address stays trusted without being seen again
friends = {}  # address -> monotonic time last seen, not counting TVs. Strangers with many addresses can use up `everyone`, but not for these
friends_lock = threading.Lock()
service = Limit(10, 5)  # codes from a service can't be guessed. This keeps one visitor from taking all the places in `asking`
asking = threading.BoundedSemaphore(8)  # so that a slow service can't keep the whole board busy
six_digits = Limit(10, 3600)  # a year of guessing has a chance of 1 in 40. Only someone who has the password gets this far


def remember_friend(address):
    now = time.monotonic()
    with friends_lock:
        if len(friends) > 1000:
            cutoff = now - FRIEND_TTL
            for k in [k for k, at in friends.items() if at <= cutoff]:
                friends.pop(k, None)
            while len(friends) > 1000:
                friends.pop(min(friends, key=friends.get))
        friends[address] = now


def is_friend(address):
    now = time.monotonic()
    with friends_lock:
        at = friends.get(address)
        if at is None:
            return False
        if now - at > FRIEND_TTL:
            friends.pop(address, None)
            return False
        return True


def forget_friends():
    with friends_lock:
        friends.clear()


@contextmanager
def guess(way, address):
    """Counts a try before it is checked, so many at once can't slip through, and forgets it if it was right.
    Each way in has its own limit, so wrong passwords can't lock out the others."""
    if stranger := not is_friend(address):
        everyone.take(way)  # first, so someone who has to wait because of others doesn't use up tries of their own
    try:
        per_address.take((way, address))
    except Refused:
        if stranger:
            everyone.give(way)
        raise
    yield
    per_address.give((way, address))
    if stranger:
        everyone.give(way)


# Checking a password or asking another service takes a moment, in which someone may have been thrown out.

def ways(db, account=None):
    """How someone can sign in, to notice a change. Only their own account counts, or someone else who keeps changing theirs could hold up the owner."""
    a = person(db, account)
    return [account, a and (a["name"], a["password"], a["totp"]), get(db, "password_off"), get(db, "sso")]


def unchanged(db, before):
    """Holds the database from here on, and refuses if the ways to sign in changed since."""
    db.execute("BEGIN IMMEDIATE")
    if ways(db, before[0]) != before:
        raise Refused(403, "Sign-in was just changed. Try again.")


def still(db, me):
    """Holds the database from here on, and refuses if this device was removed since."""
    db.execute("BEGIN IMMEDIATE")
    if not db.execute("SELECT 1 FROM devices WHERE id = ?", (me["id"],)).fetchone():
        raise Refused(401, "Sign in first")


def verify_password(db, body, me):
    """Checks the current password before any slow step, and returns the sign-in state as it was."""
    if not isinstance(body, dict) or not body.get("password"):
        raise ValueError("Enter your current password too")
    before, account = ways(db, me["account"]), person(db, me["account"])
    if not account["password"]:
        raise ValueError("First choose a password, under Your account")
    password = word(body, "password")
    with guess("change", me["id"]):  # by device, since a stolen one can come from many addresses
        if not right_password(account["password"], password):
            raise Refused(403, "That isn't your current password")
    return before


def confirm(db, me, before):
    """Holds the database from here on, and refuses if this device or sign-in changed since."""
    still(db, me)
    if ways(db, before[0]) != before:
        raise Refused(403, "Sign-in was just changed. Try again.")


def sure(db, body, me):
    """The current password, before the account changes, so nobody can take the board over from a phone that was left unlocked.
    Holds the database from here on."""
    confirm(db, me, verify_password(db, body, me))


# The account

stretching = threading.Lock()  # each check takes 32 MB, so one at a time


def stretch(password, salt):
    with stretching:
        return hashlib.scrypt(unicodedata.normalize("NFC", password).encode(), salt=salt, n=2**15, r=8, p=3, maxmem=2**26, dklen=32)


def scrambled(password):
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{stretch(password, salt).hex()}"


def first_account(db, name, password):
    """Gives the owner's account its name and password, and returns its number."""
    id = owner(db)["id"]
    db.execute("UPDATE accounts SET name = ? WHERE id = ?", (name, id))
    set_password(db, id, password)
    return id


def set_password(db, account, password):
    db.execute("UPDATE accounts SET password = ? WHERE id = ?", (scrambled(password), account))


def new_password(body, name="password"):
    password = word(body, name)
    if len(password) < 8:
        raise ValueError("Use at least 8 characters")
    return password


def account_name(body):
    return unicodedata.normalize("NFC", word(body, "name", 60)).strip()


def free_name(db, name, me=None):
    """Refuses a name that someone else has, since people sign in with it."""
    other = named(db, name)
    if other and other["id"] != me:
        raise ValueError("Someone on this board already has that name")
    return name


def right_password(saved, password):
    salt, saved = map(bytes.fromhex, (saved or "00:00").split(":"))  # without one it is never right, but takes as long
    return hmac.compare_digest(stretch(password, salt), saved)


def word(body, name, longest=1000):
    value = body.get(name) if isinstance(body, dict) else None
    if not isinstance(value, str) or not value.strip() or len(value) > longest:
        raise ValueError(f"{name} is missing or too long")
    return value


def new_setup_code(db):
    code = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(12))
    put(db, "setup_code", digest(code))
    return "-".join(re.findall("....", code))


def start(db):
    """Printed when the server starts."""
    if not owner(db)["password"]:
        return f"To set up this board, open it in a browser and enter this setup code: {new_setup_code(db)}"


def reset(db):
    """Signs the owner out and forgets their password, the other service, their alerts and any map server of someone's own, since an intruder may have
    changed them, and starts over with a new setup code. Chores, other settings and the other people stay."""
    drop(db, "password_off", "sso")
    db.execute("UPDATE settings SET value = 'off' WHERE name IN ('finder', 'router') AND value LIKE 'http%'")
    lock_out(db, owner(db)["id"])
    db.execute("DELETE FROM drives")  # found by that map server
    forget_friends()
    return new_setup_code(db)


def lock_out(db, account):
    """Signs someone out everywhere and forgets their password, authenticator app and alerts. What they have on the board stays."""
    db.execute("UPDATE accounts SET password = '', totp = NULL, totp_last = 0, spare = '[]' WHERE id = ?", (account,))
    db.execute("DELETE FROM settings WHERE account = ? AND name IN ('pushes', 'ntfy', 'pushover', 'hass')", (account,))
    db.execute("DELETE FROM devices WHERE account = ?", (account,))
    db.execute("DELETE FROM codes WHERE account = ?", (account,))
    forget_friends()


def setup(db, body, address):
    """Gives the owner a name and password, and returns the number of their account."""
    code, name = word(body, "code"), account_name(body)
    if owner(db)["password"]:
        raise Refused(403, "This board is already set up")
    with guess("setup", address):
        if not hmac.compare_digest(digest(bare(code)), get(db, "setup_code") or ""):
            raise Refused(403, "That isn't the setup code. Use the newest one: a restart or a password reset makes a new code.")
    password = new_password(body)
    free_name(db, name, owner(db)["id"])
    # Only one of two people setting it up at once may win.
    if not db.execute("DELETE FROM settings WHERE name = 'setup_code' AND value = ?", (digest(bare(code)),)).rowcount:
        raise Refused(403, "This board is already set up")
    return first_account(db, name, password)


fresh = ("", 0)  # the key of the device that set the board up, and when


def is_fresh(me):
    return bool(me and me["key"] == fresh[0] and time.time() - fresh[1] <= 3600)


def choose_again(db, body, me):
    """Another password, for someone who goes back in the setup. Only that same device may, for an hour. Or the first one of someone who was invited."""
    if me["look"] or not is_fresh(me) and person(db, me["account"])["password"]:
        raise Refused(403, "It's too late to change the password here. Do it in Settings, under Devices and sign-in.")
    password = new_password(body)
    still(db, me)
    if not is_fresh(me) and person(db, me["account"])["password"]:  # another device of theirs was faster
        raise Refused(403, "You already have a password. Change it in Settings, under Devices and sign-in.")
    set_password(db, me["account"], password)
    db.execute("DELETE FROM devices WHERE via = 'password' AND account = ? AND id != ?", (me["account"], me["id"]))  # whoever used the other one
    db.execute("DELETE FROM codes WHERE account = ?", (me["account"],))  # which may have made one to come back with
    forget_friends()


def login(db, body, address):
    """The number of the account, or None if only the code from its authenticator app is missing."""
    name, password, first = account_name(body), word(body, "password"), owner(db)
    if not any(a["password"] for a in people(db)):
        raise Refused(403, "This board isn't set up yet")
    account = named(db, name) or (None if first["name"] else first)  # who has no name yet chooses it now
    before = ways(db, account and account["id"])
    if get(db, "password_off"):
        raise Refused(403, "Password sign-in is turned off")
    with guess("password", address):
        if not right_password(account and account["password"], password):  # also for a wrong name, or the time it takes would tell
            raise Refused(403, "That name or password is wrong")
    if account["totp"] and "code" not in body:
        return None
    unchanged(db, before)
    if account["totp"]:
        use_code(db, account["id"], word(body, "code", 40), address)
    if not account["name"]:
        db.execute("UPDATE accounts SET name = ? WHERE id = ?", (name, account["id"]))
    return account["id"]


def change_account(db, body, me):
    """Another name or password. `others` signs out every other device too."""
    name, new = account_name(body), new_password(body, "new") if body.get("new") else None
    if not isinstance(body.get("others"), bool):
        raise ValueError("others must be true or false")
    sure(db, body, me)
    free_name(db, name, me["account"])
    db.execute("UPDATE accounts SET name = ? WHERE id = ?", (name, me["account"]))
    if new:
        set_password(db, me["account"], new)
    if body["others"]:
        db.execute("DELETE FROM devices WHERE account = ? AND id != ?", (me["account"], me["id"]))
        forget_friends()
    db.execute("DELETE FROM codes WHERE account = ?", (me["account"],))  # one of them may have made one to come back with


# The other people. Only the owner gets to these.

def change_people(db, body, me):
    """Invites someone, gives them a new way in, says who they are at the other service, or removes them with all they have on the board.
    Returns a code for them, if they need one."""
    if not isinstance(body, dict):
        raise ValueError("Expected a person")
    id, service = body.get("id"), body.get("sso")
    if service is not None and (not isinstance(service, str) or len(service) > 300):
        raise ValueError("That name is too long")
    name = account_name(body) if id is None else None
    sure(db, body, me)
    if name:
        if len(people(db)) >= PEOPLE:
            raise ValueError("That's the most people the board can hold")
        id = db.execute("INSERT INTO accounts (name, password) VALUES (?, '')", (free_name(db, name),)).lastrowid
        return make_code(db, id)
    if type(id) is not int or id == me["account"] or not person(db, id):
        raise ValueError("That person is gone")
    if service is not None:
        service = service.strip()
        if service and any(a["sso"].casefold() == service.casefold() and a["id"] != id for a in people(db)):
            raise ValueError("Someone else on this board already has that name there")
        db.execute("UPDATE accounts SET sso = ? WHERE id = ?", (service, id))
        db.execute("DELETE FROM codes")
        db.execute("DELETE FROM devices WHERE via = 'sso' AND id != ?", (me["id"],))  # they may have come in as someone else
        forget_friends()
        return None
    lock_out(db, id)
    if body.get("remove") is not True:
        return make_code(db, id)
    if family(db):  # what is for everyone stays
        db.execute("UPDATE items SET account = ? WHERE account = ? AND shared", (me["account"], id))
    for table in ("items", "travel", "settings"):
        db.execute(f"DELETE FROM {table} WHERE account = ?", (id,))
    db.execute("DELETE FROM accounts WHERE id = ?", (id,))


# Codes from an authenticator app, by RFC 6238

def six(secret, step):
    mark = hmac.digest(base64.b32decode(secret), struct.pack(">Q", step), "sha1")
    return f"{(int.from_bytes(mark[mark[-1] & 15:][:4]) & 0x7fffffff) % 10**6:06d}"


def step_of(secret, typed, last=0):
    """Which half minute a code is from, if it is a new one and at most one too early or too late. Clocks are never quite the same."""
    now = int(time.time()) // 30
    return next((s for s in (now, now - 1, now + 1) if s > last and hmac.compare_digest(six(secret, s), typed)), None)


def bare(code):
    return re.sub(r"[\s-]", "", code).lower()


def use_code(db, account, typed, address):
    """A code from the app, or one of the recovery codes. Each works once. The database is already held."""
    saved, typed = db.execute("SELECT * FROM accounts WHERE id = ?", (account,)).fetchone(), bare(typed)
    if re.fullmatch(r"\d{6}", typed, re.ASCII):
        known = account, address if is_friend(address) else ""  # so that someone else who has the password can't keep the owner out at home
        six_digits.take(known)
        step = step_of(saved["totp"], typed, saved["totp_last"])
        if not step:
            raise Refused(403, "That code is wrong or was used before. Wait for the next one in your app.")
        six_digits.give(known)
        db.execute("UPDATE accounts SET totp_last = ? WHERE id = ?", (step, account))
    else:
        with guess("spare", address):
            left = json.loads(saved["spare"])
            if digest(typed) not in left:
                raise Refused(403, "That code is wrong or was used before")
            left.remove(digest(typed))
        db.execute("UPDATE accounts SET spare = ? WHERE id = ?", (json.dumps(left), account))


def set_authenticator(db, body, me):
    """Turns it off, or on with a secret that the page made up and a first code that proves the app has it. Returns new recovery codes."""
    if isinstance(body, dict) and body.get("off") is True:
        sure(db, body, me)
        db.execute("UPDATE accounts SET totp = NULL, totp_last = 0, spare = '[]' WHERE id = ?", (me["account"],))
        return []
    secret, typed = word(body, "secret", 32), bare(word(body, "code", 40))
    if not re.fullmatch("[A-Z2-7]{32}", secret):
        raise ValueError("That isn't a good secret")
    sure(db, body, me)
    step = typed.isascii() and step_of(secret, typed)
    if not step:
        raise ValueError("That code doesn't match. Check that the clocks of your phone and the board's computer are right, then enter the newest code.")
    spare = ["-".join("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(5)) for _ in range(2)) for _ in range(8)]
    db.execute("UPDATE accounts SET totp = ?, totp_last = ?, spare = ? WHERE id = ?",
               (secret, step, json.dumps([digest(bare(s)) for s in spare]), me["account"]))
    return spare


# Devices

def device_name(agent):
    system = next((name for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                          ("Macintosh", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux")) if key in agent), "")
    browser = next((name for key, name in (("Edg", "Edge"), ("Firefox", "Firefox"), ("FxiOS", "Firefox"), ("Chrom", "Chrome"),
                                           ("CriOS", "Chrome"), ("Safari", "Safari")) if key in agent), "")
    return " on ".join(filter(None, (browser, system))) or "Unknown device"


def key_in(headers):
    bearer = re.fullmatch(r"Bearer ([\w-]{20,100})", headers.get("Authorization", ""), re.ASCII)
    cookie = re.search(rf"(?:^|;\s*){COOKIE}=([\w-]+)", headers.get("Cookie", ""), re.ASCII)
    found = bearer or cookie
    return found and found[1]


def who(db, headers):
    """The device asking, or None."""
    key, now = key_in(headers), int(time.time())
    me = key and db.execute("SELECT * FROM devices WHERE key = ? AND seen > ?", (digest(key), now - KEEP)).fetchone()
    if me and now - me["seen"] >= 60:
        db.execute("UPDATE devices SET seen = ? WHERE id = ?", (now, me["id"]))
    return me or None


def add_device(db, headers, via, account, look=False, name=None, alone=False):
    """A new key, which only the device itself keeps."""
    now = int(time.time())
    if old := key_in(headers):  # signing in again replaces the last time
        db.execute("DELETE FROM devices WHERE key = ?", (digest(old),))
    db.execute("DELETE FROM devices WHERE seen <= ?", (now - KEEP,))
    key = secrets.token_urlsafe(32)
    db.execute("INSERT INTO devices (key, name, look, via, seen, account, alone) VALUES (?, ?, ?, ?, ?, ?, ?)",
               (digest(key), (name or device_name(headers.get("User-Agent", "")))[:80], int(look), via, now, account, int(alone)))
    return key


def new_code(db, body, me):
    if not isinstance(body, dict) or not isinstance(body.get("look"), bool):
        raise ValueError("look must be true or false")
    look, alone = body["look"], body.get("alone", False)
    if not isinstance(alone, bool):
        raise ValueError("alone must be true or false")
    if not look and not is_fresh(me) or look and not alone and family(db):
        sure(db, body, me)
    else:
        still(db, me)
        if look and not alone and family(db):
            raise Refused(403, "Sign-in was just changed. Try again.")
    return make_code(db, me["account"], look, alone)


def make_code(db, account, look=False, alone=False):
    now = int(time.time())
    db.execute("DELETE FROM codes WHERE expires <= ?", (now,))
    db.execute("DELETE FROM codes WHERE code NOT IN (SELECT code FROM codes ORDER BY expires DESC LIMIT ?)", (CODES - 1,))
    code = f"{secrets.randbelow(10**8):08d}"
    db.execute("INSERT OR REPLACE INTO codes (code, look, expires, account, alone) VALUES (?, ?, ?, ?, ?)", (digest(code), int(look), now + CODE_MINUTES * 60, account, int(alone)))
    return f"{code[:4]} {code[4:]}"


def join(db, body, address):
    """Trades a code, once, for the account it is from, whether the new device may only look, and whether it shows only that person."""
    code = bare(word(body, "code"))
    with guess("code", address):
        found = db.execute("DELETE FROM codes WHERE code = ? AND expires > ? RETURNING account, look, alone", (digest(code), int(time.time()))).fetchone()
        if not found:
            raise Refused(403, "That code is wrong or too old. Make a new one in Settings on a signed-in device.")
    return found["account"], bool(found["look"]), bool(found["alone"])


# Signing in with another service, by OpenID Connect

class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # a redirect could carry the secret somewhere else


def ask(url, form=None, headers={}):
    req = urllib.request.Request(url, data=form and urlencode(form).encode(), headers={"Accept": "application/json", **headers})
    with urllib.request.build_opener(NoRedirects).open(req, timeout=10) as r:
        answer = json.loads(net.receive(r, 1_000_000))
    if not isinstance(answer, dict):
        raise ValueError("unexpected answer")
    return answer


def private_line(url):
    """HTTPS, which stands in for checking the token's signature, or this computer itself."""
    if re.search(r"[\s\x00-\x1f\x7f]", url):  # these could add headers to an answer
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname or parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")


def sso(db):
    return json.loads(get(db, "sso") or "null")


def set_sso(db, body, me):
    """Save the service once its description was read, or remove it. Takes the password, since whoever is on its list gets in."""
    if isinstance(body, dict) and body.get("off") is True:
        sure(db, body, me)
        drop(db, "sso", "password_off")  # the password is the only way in again
        db.execute("UPDATE accounts SET sso = ''")
    else:
        old = sso(db) or {}
        new = {name: word(body, name, 300).strip() for name in ("name", "address", "client", "board")}
        new["secret"] = word(body, "secret", 500).strip() if body.get("secret") else old.get("secret")
        for name in ("people", "groups"):
            if not isinstance(body.get(name), list) or not all(isinstance(v, str) for v in body[name]):
                raise ValueError(f"{name} must be a list")
            new[name] = [v.strip() for v in body[name] if v.strip()]
        if not new["secret"]:
            raise ValueError("The client secret is missing")
        if not new["people"] and not new["groups"]:
            raise ValueError("Name at least one person or group, or nobody could get in")
        if not re.fullmatch(r"https?://[^/?#\s\\@]+", new["board"]):
            raise ValueError("The board's address should look like https://board.example.com")
        if not known_host(new["board"].partition("//")[2]):
            raise ValueError("The board doesn't answer to that address yet. Add its name to HOSTS in compose.yaml, then run docker compose up -d.")
        if not private_line(new["address"]):
            raise ValueError("The service's address must start with https://")
        if old and new["address"].rstrip("/") != old["address"].rstrip("/") and not body.get("secret"):
            raise ValueError("Enter the client secret again for a different service")  # never send it to a new address unasked
        before = verify_password(db, body, me)
        try:
            about = ask(new["address"].rstrip("/") + "/.well-known/openid-configuration")
        except (OSError, ValueError):
            raise ValueError("Couldn't read that service. Check its address, and that OpenID Connect is on.")
        ends = {name: about.get(name + "_endpoint") for name in ("authorization", "token", "userinfo")}
        if (not isinstance(about.get("issuer"), str) or about["issuer"].rstrip("/") != new["address"].rstrip("/")
                or not all(isinstance(v, str) and private_line(v) for n, v in ends.items() if v or n != "userinfo")):
            raise ValueError("That service's description doesn't match its address")
        # shortcut: the service's own addresses are kept as they were, save again if it ever moves them
        known = about.get("scopes_supported")
        methods = about.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        new |= ends | {"issuer": about["issuer"],
                       "scope": " ".join(["openid"] + [s for s in ("profile", "email", "groups") if known is None or s in known]),
                       "post": "client_secret_basic" not in methods}
        confirm(db, me, before)
        put(db, "sso", json.dumps(new))
        if old and new["issuer"] != old["issuer"]:
            db.execute("UPDATE accounts SET sso = ''")  # the same name can be someone else there
    # The guest list may have changed, so the others sign in again. A device that joined with a code stays, and the page says so.
    db.execute("DELETE FROM codes")
    db.execute("DELETE FROM devices WHERE via = 'sso' AND id != ?", (me["id"],))
    forget_friends()


def set_password_login(db, body, me):
    if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
        raise ValueError("on must be true or false")
    sure(db, body, me)
    if body["on"]:
        return drop(db, "password_off")
    if not sso(db) or me["via"] != "sso":
        raise ValueError("First sign in with the other service here, to be sure that it works")
    put(db, "password_off", "yes")


def flow(secret):
    """What one sign-in sends along, all from one secret that only that browser has."""
    b64 = lambda text: base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).decode().rstrip("=")
    return {"state": b64("state" + secret), "nonce": b64("nonce" + secret), "challenge": b64(secret)}


def sso_start(db):
    """(where to send the browser, the secret it keeps meanwhile)."""
    s = sso(db)
    if not s:
        raise Refused(404, "Not found")
    secret = secrets.token_urlsafe(48)
    f = flow(secret)
    query = urlencode({"response_type": "code", "client_id": s["client"], "redirect_uri": s["board"] + "/api/sso/callback", "scope": s["scope"],
                       "state": f["state"], "nonce": f["nonce"], "code_challenge": f["challenge"], "code_challenge_method": "S256"})
    return s["authorization"] + ("&" if "?" in s["authorization"] else "?") + query, secret


def sso_finish(db, query, headers, address):
    """The account of the person coming back from the service, and their name there. Raises when anything is off."""
    if not asking.acquire(blocking=False):
        raise Refused(429, "Too many are signing in right now")
    try:
        return come_back(db, query, headers, address)
    finally:
        asking.release()


def come_back(db, query, headers, address):
    before = ways(db)
    s = json.loads(before[-1] or "null")
    cookie = re.search(rf"(?:^|;\s*){FLOW}=([\w-]+)", headers.get("Cookie", ""), re.ASCII)
    if not s or not cookie:
        raise ValueError("no sign-in was started here")
    f = flow(cookie[1])
    if not hmac.compare_digest(query.get("state", "").encode(), f["state"].encode()):
        raise ValueError("state doesn't match")
    if not query.get("code"):
        raise ValueError("the service sent no code")
    service.take(address)
    form = {"grant_type": "authorization_code", "code": query["code"], "redirect_uri": s["board"] + "/api/sso/callback", "code_verifier": cookie[1]}
    if s["post"]:
        form |= {"client_id": s["client"], "client_secret": s["secret"]}
        extra = {}
    else:
        pair = f'{quote(s["client"], safe="")}:{quote(s["secret"], safe="")}'
        extra = {"Authorization": "Basic " + base64.b64encode(pair.encode()).decode()}
    answer = ask(s["token"], form, extra)
    claims = check_token(answer.get("id_token"), s, f["nonce"])
    if s["userinfo"]:  # Authelia puts names and groups only here
        more = ask(s["userinfo"], headers={"Authorization": f'Bearer {answer["access_token"]}'})
        if more.get("sub") != claims["sub"]:
            raise ValueError("the answers are about different people")
        if "email" in more and "email_verified" not in more:
            claims.pop("email_verified", None)
        claims |= more
    unchanged(db, before)
    first = owner(db)["id"]
    account, name = guest(claims, s, [a for a in people(db) if a["id"] != first])
    return account or first, name


def check_token(token, s, nonce):
    """The rules of OpenID Connect Core 3.1.3.7. The token came straight from the service over HTTPS."""
    body = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    meant = claims.get("aud")
    meant = meant if isinstance(meant, list) else [meant]
    if claims.get("iss") != s["issuer"]:
        raise ValueError("token from another service")
    if s["client"] not in meant or (len(meant) > 1 or "azp" in claims) and claims.get("azp") != s["client"]:
        raise ValueError("token for another app")
    if claims["exp"] < time.time() - 60:
        raise ValueError("token too old")
    if claims.get("nonce") != nonce:
        raise ValueError("nonce doesn't match")
    if not claims.get("sub") or not isinstance(claims["sub"], str):
        raise ValueError("token names nobody")
    return claims


def guest(claims, s, others=()):
    """Their account and name. The names that the owner gave the `others` go first. Whoever is on the service's own list gets in as the owner, which is None.
    An address counts only when the service has checked it, so a user name that looks like an address doesn't count at all."""
    name, raw_mail, groups = claims.get("preferred_username"), claims.get("email"), claims.get("groups")
    mail = raw_mail if claims.get("email_verified") is True and isinstance(raw_mail, str) and raw_mail.isascii() else None
    groups = groups if isinstance(groups, list) else []
    named = isinstance(name, str) and "@" not in name
    mailed = lambda names: bool(mail and mail.lower() in [n.lower() for n in names])
    # Capitals don't matter in a person's name, but only between plain ASCII ones, since "\u017fam" also folds to "sam". Turning away folds everything.
    theirs = lambda sso: named and (name == sso or name.isascii() and sso.isascii() and name.lower() == sso.lower()) or mailed([sso])
    listed = named and name in s["people"] or mailed(s["people"])  # as written, since this list opens the owner's account
    same = lambda text, names: bool(text and text.casefold() in [n.casefold() for n in names if n])
    found = next((a["id"] for a in others if a["sso"] and theirs(a["sso"])), None)
    if not found:
        seen = [v for v in (name, raw_mail) if isinstance(v, str)]
        if any(same(v, [a["sso"]]) for a in others if a["sso"] for v in seen):
            raise Refused(403, "not on the list")
        if not listed and any(same(v, [a["name"]]) for a in others if "name" in a.keys() and a["name"] for v in seen):
            raise Refused(403, "not on the list")
    if found or listed or any(g in s["groups"] for g in groups if isinstance(g, str)):
        return found, name if isinstance(name, str) else mail or claims["sub"]
    raise Refused(403, "not on the list")


# What the page shows

def session(db, me):
    s = sso(db)
    return {"role": me and ("look" if me["look"] else "full"), "setup": not owner(db)["password"], "owner": is_owner(db, me),
            "choose": bool(me and not me["look"] and me["via"] == "code" and not person(db, me["account"])["password"] and not get(db, "password_off")),  # a password
            "password": not get(db, "password_off"), "sso": s and {"name": s["name"], "start": s["board"] + "/api/sso/start"} or None}


def access(db, me):
    """What someone sees of their own sign-in, and the owner of everyone's."""
    first, account = is_owner(db, me), person(db, me["account"])
    s = sso(db) if first else None
    seen = dict(db.execute("SELECT account, max(seen) FROM devices GROUP BY account"))
    by = {a["id"]: a["name"] for a in people(db)}
    shared = int(first and family(db))
    return {"account": {"name": account["name"], "password": bool(account["password"]), "authenticator": bool(account["totp"]), "left": len(json.loads(account["spare"]))},
            "family": family(db), "owner": first,
            "people": [{"id": a["id"], "name": a["name"], "ready": bool(a["password"] or a["id"] in seen), "sso": a["sso"], "seen": seen.get(a["id"], 0) * 1000}
                       for a in people(db) if a["id"] != me["account"]] if first else [],
            "devices": [{"id": r["id"], "name": r["name"], "look": bool(r["look"]), "alone": bool(r["alone"]), "seen": r["seen"] * 1000, "this": r["id"] == me["id"],
                         **({"by": by[r["account"]]} if r["account"] != me["account"] else {})}
                        for r in db.execute("SELECT * FROM devices WHERE account = ? OR ? AND look AND NOT alone ORDER BY seen DESC, id DESC", (me["account"], shared))],
            "sso": s and {k: s[k] for k in ("name", "address", "client", "board", "people", "groups")},  # the secret never leaves the server
            "password": not get(db, "password_off")}
