"""Driving time from home to an address: a free estimate, then live traffic shortly before leaving.

Without a choice in Settings, addresses go to the US Census geocoder and only coordinates go to the OpenStreetMap router.
Either can be the owner's own server or off. With Google as the address finder, Google gets the addresses and does it all.
Router rules: at most one request a second, a real user agent, and credit on the page.
https://routing.openstreetmap.de/about.html

Live traffic comes from Google and is optional. It gets coordinates only, and its answers are kept
in memory, never saved, because Google restricts storing them.
"""
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from functools import lru_cache
from urllib.parse import urlencode, urlsplit

import net

HOME = GOOGLE_KEY = ""  # set from the settings saved on the page
FINDER = ""  # empty for the US Census, "google", "off", or the address of a Nominatim server
ROUTER = ""  # empty for OpenStreetMap's, "off", or the address of an OSRM server
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
OSRM = "https://routing.openstreetmap.de/routed-car/route/v1/driving"
GOOGLE = os.environ.get("GOOGLE_URL", "https://routes.googleapis.com/directions/v2:computeRoutes")  # overridden only by local tests
NEW = 20  # addresses to look up in one round, every 5 minutes, so a flood of events can't use up a map service
DAILY = 100  # addresses to ask Google about in a day, since it can cost money
CUSHION = 15  # minutes added to automatic drives, for getting out the door, parking and check-in

PLACE = None, None  # a home address with the service that was asked, and where it is
live = {}  # (address, event start) -> minutes with traffic
failed = {}  # (home, address) -> when a lookup failed, so the others get their turn before it is tried again
asked_at = {}  # (address, event start) -> when Google was last asked about traffic
guesses = {}  # (home, address) -> (minutes from Google without traffic, when it was asked)


def get(url, body=None, headers={}):
    time.sleep(1)
    req = urllib.request.Request(url, data=body and json.dumps(body).encode(),
                                 headers={"User-Agent": "wallminder/1.0 (personal home dashboard)", **headers})
    return net.within(40, urlsplit(url).netloc, ask, req)


def ask(req):
    net.check_line(req.full_url)
    with urllib.request.build_opener(Redirects, *net.local_handlers(req.type)).open(req, timeout=20) as r:
        return json.loads(net.receive(r, 5_000_000))


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if (old.scheme, old.netloc) != (new.scheme, new.netloc):
            if req.has_header("X-goog-api-key"):
                raise OSError("refused redirect with key")
            if new.scheme != "https":
                raise OSError("sent on to an open line")  # it carries an address
            net.check_line(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@lru_cache(maxsize=8)  # mostly so home is looked up once
def find(address, finder=""):
    """('longitude,latitude', the address as the service writes it), or None when it is unknown.
    The US Census covers US street addresses only."""
    if finder:
        found = get(f"{finder}/search?" + urlencode({"q": address, "format": "jsonv2", "limit": 1}))
        return (f'{float(found[0]["lon"]):.5f},{float(found[0]["lat"]):.5f}', str(found[0].get("display_name", ""))[:300]) if found else None
    query = urlencode({"address": address, "benchmark": "Public_AR_Current", "format": "json"})
    found = get(f"{CENSUS}?{query}")["result"]["addressMatches"]
    return (f'{found[0]["coordinates"]["x"]:.5f},{found[0]["coordinates"]["y"]:.5f}', str(found[0].get("matchedAddress", ""))[:300]) if found else None


def settle():
    """Find out where home is, once, for the sun. Google finds it too, but doesn't let anyone keep the answer."""
    global PLACE
    asked = home, finder = HOME, FINDER
    if home and finder not in ("google", "off") and PLACE[0] != asked:
        try:
            lon, lat = (locate(home, finder) or ",").split(",")
        except Exception as e:  # tried again in the next round
            return print("Looking up home failed:", type(e).__name__, file=sys.stderr, flush=True)
        PLACE = asked, (float(lat), float(lon)) if lat else None


def home_place():
    """Latitude and longitude, or None while they are unknown."""
    return PLACE[1] if PLACE[0] == (HOME, FINDER) else None


def locate(address, finder=""):
    """'longitude,latitude', or None."""
    place = find(address, finder)
    return place and place[0]


def drive(origin, address):
    """Minutes from one address to another without traffic, rounded up to the next 5, or None when there is no answer."""
    here, there = locate(origin, FINDER), locate(address, FINDER)
    if not here or not there:
        return None
    return round_up(route(here, there, ROUTER))


def round_up(seconds, step=5):
    """Minutes, or None when it is no sensible drive."""
    return math.ceil(seconds / 60 / step) * step if 0 <= seconds <= 86400 else None


def route(here, there, router=""):
    """Seconds between two places."""
    return get(f"{router + '/route/v1/driving' if router else OSRM}/{here};{there}?overview=false")["routes"][0]["duration"]


def google_drive(origin, address):
    """The same from Google, which finds addresses all over the world."""
    try:
        return round_up(google(origin, address, GOOGLE_KEY, "TRAFFIC_UNAWARE"))
    except (KeyError, IndexError):  # no such place, or no road to it
        return None
    except urllib.error.HTTPError as e:
        if e.code in (400, 404) and "API key" not in refusal(e):
            return None
        raise


def drives(db):
    """Minutes from home for each address that was looked up."""
    if FINDER == "google":
        return {address: minutes for (home, address), (minutes, _) in guesses.copy().items() if home == HOME}
    return dict(db.execute("SELECT address, minutes FROM drives WHERE home = ?", (HOME,)).fetchall())


def is_street(address, abroad=False):
    """Whether it looks like a street address. Meeting links, passcodes and room names must not leave the server.
    Many countries write the number after the street. There a postcode has to follow, since "Room 3" looks the same."""
    private = re.search(r"://|www\.|\w\.[a-z]{2,}/|@|pass(code|word|wort)|pwd|kennwort|meeting[ -]?id|(\bpin|code)\b(\W| is )*\d|\+\d|\b\d{3}(\) ?|[.-])\d{3}[ .-]\d{4}\b|dial-?in|\b(zoom|teams|webex)\b", address, re.I)
    if private:
        return False
    if abroad and len(address) <= 300 and re.search(r"[^\W\d]{2,}\.?,?\s+\d{1,4}\s?[a-z]?\b[^,]*,(.*[\s,])?(\d{4,6}|\d{3} \d{2,3}|\d{2}-\d{3})\b", address, re.I):
        return True
    return bool(re.search(r"\d[a-z]?\s+\w*[^\W\d]", address, re.I))  # a number, then a name


def fill(db, addresses):
    """Look up each new address once and remember the answer, including 'not found'."""
    home, services = HOME, (FINDER, ROUTER)  # read once: they can change while a lookup is running
    if not home or "off" in services:
        return
    wanted = [a for a in dict.fromkeys(addresses) if is_street(a, abroad=bool(FINDER))]  # the soonest first
    if FINDER == "google":
        return ask_google(home, wanted)
    known = {address for (address,) in db.execute("SELECT address FROM drives WHERE home = ?", (home,)).fetchall()}
    for address in turns(home, [a for a in wanted if a not in known]):
        try:
            minutes = drive(home, address)
        except Exception as e:  # not saved, so it is tried again later
            failed[home, address] = time.time()
            print("Travel time lookup failed:", type(e).__name__, file=sys.stderr, flush=True)
            continue
        if (FINDER, ROUTER) != services:
            return
        with db:
            db.execute("INSERT OR REPLACE INTO drives VALUES (?, ?, ?)", (home, address, minutes))
            db.execute("DELETE FROM drives WHERE rowid NOT IN (SELECT rowid FROM drives ORDER BY rowid DESC LIMIT 2000)")


def turns(home, addresses):
    """This round's share: the ones that didn't fail yet, the soonest first, then the ones that failed longest ago."""
    for old in [k for k, at in failed.copy().items() if time.time() - at > 3600]:
        failed.pop(old, None)
    return sorted(addresses, key=lambda a: failed.get((home, a), 0))[:NEW]


def ask_google(home, addresses):
    """Once a day for each address. Google restricts storing its answers, so they stay in memory."""
    for old in [k for k, (_, at) in guesses.copy().items() if k[0] != home or time.time() - at > 86400]:
        guesses.pop(old, None)
    for address in turns(home, [a for a in addresses if (home, a) not in guesses]):
        if len(guesses) < DAILY:
            try:
                guesses[home, address] = google_drive(home, address), time.time()
            except Exception as e:
                failed[home, address] = time.time()
                print("Travel time lookup failed:", type(e).__name__, file=sys.stderr, flush=True)


def traffic(origin, destination, key):
    """Minutes between two places if you left now."""
    minutes = round_up(google(origin, destination, key, "TRAFFIC_AWARE_OPTIMAL"), 1)
    if minutes is None:
        raise ValueError("no sensible drive")
    return minutes


def google(origin, destination, key, preference):
    """Seconds between two places, each an address or 'longitude,latitude'."""
    def point(place):
        if not re.fullmatch(r"-?[\d.]+,-?[\d.]+", place):
            return {"address": place}
        lon, lat = place.split(",")
        return {"location": {"latLng": {"latitude": float(lat), "longitude": float(lon)}}}
    answer = get(GOOGLE, {"origin": point(origin), "destination": point(destination), "travelMode": "DRIVE",
                          "routingPreference": preference},
                 {"Content-Type": "application/json", "X-Goog-Api-Key": key, "X-Goog-FieldMask": "routes.duration"})
    return float(answer["routes"][0]["duration"].rstrip("s"))


def refusal(e):
    """The reason in Google's error answer, or just the number."""
    try:
        with e:
            return json.load(e)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return f"error {e.code}"


def key_problem(key):
    """Why Google refuses this key, or None. Tries one route between two public landmarks in New York."""
    try:
        traffic("-73.98566,40.74844", "-73.96536,40.78286", key)
    except urllib.error.HTTPError as e:
        return refusal(e)


def check_traffic(events, now=None):
    """Ask about each event from 30 minutes (plus half the drive) before leaving until it is time to go."""
    now = now or time.time() * 1000
    due = {(e["address"], e["start"]): e["auto"] for e in events}
    for kept in (live, asked_at):
        for gone in set(kept) - due.keys():
            kept.pop(gone, None)  # saving settings may have cleared it already
    asked = 0
    for key, auto in sorted(due.items(), key=lambda d: (asked_at.get(d[0], 0), d[0][1])):  # everyone gets a turn
        address, start = key
        opens = start - (auto + CUSHION + 30 + auto / 2) * 60_000
        leave = start - (live.get(key, auto) + CUSHION) * 60_000
        if GOOGLE_KEY and opens <= now <= leave and asked < 3:  # each may cost money
            asked += 1
            asked_at[key] = time.time()
            try:
                place = (lambda a: a) if FINDER == "google" else lambda a: locate(a, FINDER)
                live[key] = traffic(place(HOME), place(address), GOOGLE_KEY)
            except Exception as e:  # the last answer, or the free estimate, still stands
                why = f"{e.code} {refusal(e)}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
                print("Traffic check failed:", why, file=sys.stderr, flush=True)
