"""Reads upcoming events from calendar accounts over CalDAV: Fastmail, iCloud, Nextcloud and others. Never writes to them."""
import base64
import os
import http.client
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import xml.parsers.expat
from datetime import timezone, datetime
from urllib.parse import quote, urljoin, urlsplit

import ics
import net

FASTMAIL = "https://caldav.fastmail.com"
SERVERS = {"fastmail": FASTMAIL, "icloud": "https://caldav.icloud.com/"}  # the others need their own address
LIMIT = 10_000_000  # bytes in one answer
PATIENCE = 120  # seconds for one account
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "s": "http://calendarserver.org/ns/"}

accounts = []  # [{"person", "id", "url", "home", "user", "password"}], from the saved settings and .env
whose = {}     # person -> {"account id|path of a calendar": True for their own, False for someone else's, where they chose}
got = {}       # (person, account id) -> {"calendars": [(path, name, shared)], "events": [(path, event)], "skipped", "ok"}
cache = {"checked": None, "failed": False}  # checked: when the last try ended. failed: it broke off


def fastmail_home(user):
    return f"{FASTMAIL}/dav/calendars/user/{quote(user, safe='@')}/"


def from_env():
    """The one account that can be set in .env instead of on the page."""
    user, password = os.environ.get("FASTMAIL_USER", ""), os.environ.get("FASTMAIL_APP_PASSWORD", "")
    return [{"id": 0, "url": FASTMAIL, "home": fastmail_home(user), "user": user, "password": password}] if user and password else []


def check_same(url, first):
    """iCloud moves accounts between its servers. Anywhere else, a server with another name must not get the password."""
    a, b = urlsplit(url), urlsplit(first)
    port = lambda u: u.port or {"http": 80, "https": 443}.get(u.scheme)
    if a.hostname == b.hostname:
        same = a.scheme == "https" != b.scheme or a.scheme == b.scheme and port(a) == port(b)
    else:
        same = a.scheme == "https" and port(a) == 443 and all((u.hostname or "").endswith(".icloud.com") for u in (a, b))
    if not same:
        raise ValueError("The server sent the board to another one. If that one is yours too, enter its address instead.")


def dav(account, method, url, body, depth):
    """(where the answer came from, the answer)."""
    for _ in range(6):
        check_same(url, account["url"])
        net.check_line(url)
        req = urllib.request.Request(url, data=body.encode(), method=method, headers={
            "Authorization": "Basic " + base64.b64encode(f'{account["user"]}:{account["password"]}'.encode()).decode(),
            "Content-Type": "application/xml; charset=utf-8", "Depth": depth, "User-Agent": "wallminder/1.0 (personal home dashboard)"})
        try:
            with urllib.request.build_opener(*net.local_handlers(urlsplit(url).scheme)).open(req, timeout=20) as r:
                data = net.receive(r, LIMIT)
        except urllib.error.HTTPError as e:  # urllib never follows these for CalDAV's own methods
            with e:
                if e.code not in (301, 302, 307, 308) or not e.headers["Location"]:
                    raise
                url = urljoin(url, e.headers["Location"])
            continue
        return url, tree(data)
    raise ValueError("The server keeps sending the board on")


def tree(data):
    """XML without a document type, since that can make a small answer grow to fill the memory. Event text may well mention one."""
    def refuse(*args):
        raise ValueError("That answer isn't from a calendar server")

    parser = xml.parsers.expat.ParserCreate()
    parser.StartDoctypeDeclHandler = refuse
    try:
        parser.Parse(data, True)
    except xml.parsers.expat.ExpatError as e:
        raise ET.ParseError(str(e))
    return ET.fromstring(data)


def discover(account):
    """Where the account's calendars are, by the steps of RFC 6764 and RFC 4791."""
    want = f'<propfind xmlns="DAV:" xmlns:c="{NS["c"]}"><prop><current-user-principal/><c:calendar-home-set/><resourcetype/></prop></propfind>'
    refused = None
    for start in (account["url"], urljoin(account["url"], "/.well-known/caldav")):
        try:
            where, found = dav(account, "PROPFIND", start, want, "0")
            principal = found.findtext(".//d:current-user-principal/d:href", "", NS).strip()
            home = found.findtext(".//c:calendar-home-set/d:href", "", NS).strip()
            if principal and not home:
                where, found = dav(account, "PROPFIND", urljoin(where, principal), want, "0")
                home = found.findtext(".//c:calendar-home-set/d:href", "", NS).strip()
            if home:
                return urljoin(where, home)
        except (urllib.error.HTTPError, ET.ParseError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403):
                refused = e
    if refused:
        raise refused
    raise ValueError("No calendars were found at that address")


def calendars(account):
    """(address, name, whether it is someone else's) for each calendar with events in it."""
    where, found = dav(account, "PROPFIND", account["home"], f'<propfind xmlns="DAV:" xmlns:c="{NS["c"]}"><prop><displayname/><resourcetype/>'
                       '<c:supported-calendar-component-set/></prop></propfind>', "1")
    out = []
    for r in found.findall("d:response", NS):
        holds = [c.get("name") for c in r.iterfind(".//c:supported-calendar-component-set/c:comp", NS)]
        if r.find(".//d:resourcetype/c:calendar", NS) is not None and (not holds or "VEVENT" in holds):  # iCloud's reminder lists look like calendars
            out.append((urljoin(where, r.findtext("d:href", "", NS).strip()), " ".join(r.findtext(".//d:displayname", "", NS).split())[:100],
                        r.find(".//d:resourcetype/s:shared", NS) is not None))
    return out


def fetch(account):
    first, last = ics.window()
    day = lambda ms: f"{datetime.fromtimestamp(ms / 1000, timezone.utc):%Y%m%dT%H%M%SZ}"
    span = f'start="{day(first)}" end="{day(last)}"'
    query = (f'<c:calendar-query xmlns="DAV:" xmlns:c="{NS["c"]}"><prop><c:calendar-data><c:expand {span}/></c:calendar-data></prop>'
             f'<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:time-range {span}/></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
    found, events, skipped, until = calendars(account), [], 0, time.monotonic() + PATIENCE / 2  # the rest is for the answers
    for url, name, shared in found:
        for data in dav(account, "REPORT", url, query, "1")[1].iterfind(".//c:calendar-data", NS):
            some, odd = ics.read(data.text or "", first, last, until, ics.MOST - len(events))
            skipped += odd
            events += [(urlsplit(url).path, e) for e in some]
    return {"calendars": [(urlsplit(url).path, name, shared) for url, name, shared in found], "events": events, "skipped": skipped, "ok": True}


def is_mine(person, account_id, path, shared):
    return whose.get(person, {}).get(f"{account_id}|{path}", not shared)


def combined(person):
    """How reading someone's accounts went, and all their events, with someone else's calendar carrying its name so the page can keep it apart from their own."""
    now = [(a["id"], got.get((person, a["id"]))) for a in list(accounts) if a["person"] == person]
    events = []
    for n, g in now:
        labels = {path: "" if is_mine(person, n, path, shared) else name or "Shared" for path, name, shared in g["calendars"]} if g else {}
        events += [e | {"shared": labels[path]} for path, e in g["events"]] if g else []
    state = "off" if not now else "error" if cache["failed"] or any(g and not g["ok"] for _, g in now) else "loading" if any(g is None for _, g in now) else "ok"
    return state, sorted(events, key=lambda e: (e["start"], e["title"]))


def refresh():
    """Read every account again. One that fails keeps its last events, and the board says they may be old."""
    # shortcut: one after the other, so slow servers of many people delay each other. Ask several at once if that takes over 5 minutes
    for account in list(accounts):
        key = account["person"], account["id"]
        try:
            got[key] = net.within(PATIENCE, key, fetch, account)
        except Exception as e:
            got[key] = got.get(key, {"calendars": [], "events": [], "skipped": 0}) | {"ok": False}
            print("Calendar refresh failed:", type(e).__name__, e, file=sys.stderr, flush=True)
    for gone in set(got) - {(a["person"], a["id"]) for a in accounts}:
        got.pop(gone, None)
    cache["failed"] = False


def listing(person):
    """What Settings shows. Passwords stay on the server."""
    out = []
    for a in accounts:
        if a["person"] != person:
            continue
        g = got.get((person, a["id"]), {"calendars": [], "skipped": 0, "ok": True})
        out.append({"id": a["id"], "user": a["user"], "server": urlsplit(a["url"]).hostname, "env": a["id"] == 0, "ok": g["ok"], "skipped": g["skipped"],
                    "calendars": [{"key": f'{a["id"]}|{path}', "name": name or "Unnamed", "mine": is_mine(person, a["id"], path, shared)}
                                  for path, name, shared in g["calendars"]]})
    return out


def new_account(body, person):
    """Try an account. Returns it without its id, and what was read, so Settings can show its calendars at once."""
    kind, user, password, url = (body.get(k) or "" for k in ("kind", "user", "password", "url"))
    if not all(isinstance(v, str) and len(v) <= 500 for v in (kind, user, password, url)) or kind not in ("fastmail", "icloud", "nextcloud", "other"):
        raise ValueError("Unknown kind of account")
    user, password, url = user.strip(), password.strip(), SERVERS.get(kind) or url.strip()
    if not user or not password:
        raise ValueError("Enter the user name and the app password")
    if re.search(r"[\s\x00-\x1f\x7f]", url) or ":" in user:
        raise ValueError("That doesn't look right. Check the address and the user name.")
    if "://" not in url:
        url = "https://" + url
    if "@" in urlsplit(url).netloc:  # a password here would end up in the log
        raise ValueError("Leave the name and password out of the address")
    if kind == "nextcloud" and "/remote.php/" not in url:
        url = url.rstrip("/") + "/remote.php/dav/"
    if any(a["user"] == user and urlsplit(a["url"]).hostname == urlsplit(url).hostname for a in accounts if a["person"] == person):
        raise ValueError("That account is already here")
    if sum(a["person"] == person for a in accounts) >= 10:
        raise ValueError("That's the most accounts the board can hold")
    account = {"url": url, "user": user, "password": password}
    try:
        account["home"] = fastmail_home(user) if kind == "fastmail" else net.within(25, url, discover, account)
        found = net.within(55, url, fetch, account)  # the page waits for 90 seconds
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ValueError("The server refused that name or password. Most need an app password, made in the account's security settings.")
        raise ValueError(f"The server answered with error {e.code}. Check the address and the user name.")
    except ET.ParseError:
        raise ValueError("That address doesn't answer like a calendar server")
    except (OSError, UnicodeError, http.client.HTTPException):
        raise ValueError("Couldn't reach that server. Check its address.")
    if not found["calendars"]:
        raise ValueError("That account has no calendars")
    return account, found
