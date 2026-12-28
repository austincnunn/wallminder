"""What a wall TV shows besides the board: nothing at night, or art. The TVs only follow the times in here.

Pictures left on a screen for too long can burn into it, so the TVs also move the board a little every minute.
"""
import json
import math
import re
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import TZPATH

import alerts

ART = Path(__file__).parent / "art"
FIRST = {"night": "off", "from": "22:00", "to": "07:00", "art": False, "paintings": True, "space": True}
NIGHTS = ("off", "sun", "set", "art")  # "sun": sundown to sunup. "set": from and to. "art": dimmed art from sundown to `from`, then dark to sunup
WAKE = 60  # minutes before leaving for something, when the board comes back by itself
AHEAD = 7  # days, so that a TV can go on without the board


def good(s):
    clock = lambda t: isinstance(t, str) and re.fullmatch("([01][0-9]|2[0-3]):[0-5][0-9]", t)
    return (isinstance(s, dict) and s.keys() == FIRST.keys() and s["night"] in NIGHTS and all(clock(s[k]) for k in ("from", "to"))
            and (s["night"] != "set" or s["from"] != s["to"]) and all(isinstance(s[k], bool) for k in ("art", "paintings", "space")))


@lru_cache(1)
def pictures():
    return json.loads((ART / "art.json").read_text())


def shown(s, place, events, cushion, now):
    """For the TVs. Times are pairs of milliseconds, from and to."""
    night, dim = nights(s, place, now)
    ms = lambda pairs: [[round(a.timestamp() * 1000), round(b.timestamp() * 1000)] for a, b in pairs if a < b and b > now]
    wake = [[e["start"] - (alerts.travel(e, cushion) + WAKE) * 60_000, e["start"]] for e in events
            if not e["shared"] and not e["all_day"] and e["start"] > now.timestamp() * 1000]
    chosen = [{k: p[k] for k in ("id", "title", "by")} for p in pictures() if s[p["set"]]]
    return {"night": ms(night), "dim": ms(dim), "wake": wake, "art": {"on": s["art"], "pictures": chosen}, "settings": s}


def nights(s, place, now):
    night, dim = [], []
    for n in range(-1, AHEAD + 1) if s["night"] != "off" else ():
        day = now.date() + timedelta(n)
        at = lambda hhmm, next_day: datetime.combine(day + timedelta(next_day), datetime.strptime(hhmm, "%H:%M").time())
        if s["night"] == "set":
            night.append((at(s["from"], False), at(s["to"], s["to"] < s["from"])))
            continue
        down = (sun(day, place) or (0, at("20:00", False)))[1]
        up = (sun(day + timedelta(1), place) or (at("07:00", True), 0))[0]
        dark = at(s["from"], s["from"] < "12:00") if s["night"] == "art" else down
        dim.append((down, dark))
        night.append((dark, up))
    return night, dim


def sun(day, place):
    """When it goes up and down there on that day, to a minute or two. None if it doesn't, or if the place is unknown.
    This is the "sunrise equation" on Wikipedia."""
    if not place:
        return None
    lat, lon = place
    sin, cos = (lambda d: math.sin(math.radians(d))), (lambda d: math.cos(math.radians(d)))
    noon = day.toordinal() - date(2000, 1, 1).toordinal() + 0.0008 - lon / 360
    m = 357.5291 + 0.98560028 * noon
    long = m + 1.9148 * sin(m) + 0.02 * sin(2 * m) + 0.0003 * sin(3 * m) + 282.9372
    noon += 0.0053 * sin(m) - 0.0069 * sin(2 * long)
    tilt = math.asin(sin(long) * sin(23.4397))
    half = (sin(-0.833) - sin(lat) * math.sin(tilt)) / (cos(lat) * math.cos(tilt))
    if abs(half) > 1:
        return None
    half = math.degrees(math.acos(half)) / 360
    return tuple(datetime.fromtimestamp((noon + side + 10957.5) * 86400) for side in (-half, half))


@lru_cache(4)
def city(zone):
    """Where the main city of a time zone is, as latitude and longitude, or None."""
    for folder in map(Path, TZPATH):
        try:
            names, file = {zone, str((folder / zone).resolve().relative_to(folder.resolve()))}, (folder / "zone.tab").read_text()
        except (OSError, ValueError):
            continue
        for line in file.splitlines():
            row = line.split("\t")
            if not line.startswith("#") and row[2] in names:
                return tuple(degrees(p) for p in re.findall(r"[+-]\d+", row[1]))


def degrees(text):
    """+DDMM, +DDDMM, +DDMMSS or +DDDMMSS"""
    whole = 3 if len(text) in (5, 7) else 4
    minutes = int(text[whole:whole + 2]) + int(text[whole + 2:] or 0) / 60
    return (int(text[1:whole]) + minutes / 60) * (-1 if text[0] == "-" else 1)
