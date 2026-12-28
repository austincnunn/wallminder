"""What a wall TV shows besides the board: nothing at night, or art. The TVs only follow the times in here.

Pictures left on a screen for too long can burn into it, so the TVs also move the board a little every minute.
"""
import http.client
import json
import math
import re
import shutil
import urllib.error
import zlib
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import TZPATH

import alerts
import artfeeds
import net
import webcal

ART = Path(__file__).parent / "art"
FIRST = {"night": "off", "from": "22:00", "to": "07:00", "art": False, "paintings": True, "space": True, "more": False, "every": 5}
NIGHTS = ("off", "sun", "set", "art")  # "sun": sundown to sunup. "set": from and to. "art": dimmed art from sundown to `from`, then dark to sunup
WAKE = 60  # minutes before leaving for something, when the board comes back by itself
AHEAD = 7  # days, so that a TV can go on without the board
failed = {}  # pictures that couldn't be downloaded, and when
showing = {}  # what the TVs show now
EVERY = (5, 10, 15, 30, 60)  # minutes for each picture
ROOM = 2_000_000_000  # bytes that downloaded pictures leave free on the disk, for the board itself


def good(s):
    clock = lambda t: isinstance(t, str) and re.fullmatch("([01][0-9]|2[0-3]):[0-5][0-9]", t)
    return (isinstance(s, dict) and s.keys() | {"more", "every"} == FIRST.keys() and s["night"] in NIGHTS and all(clock(s[k]) for k in ("from", "to"))
            and (s["night"] != "set" or s["from"] != s["to"]) and all(isinstance(s.get(k, False), bool) for k in ("art", "paintings", "space", "more"))
            and type(s.get("every", 5)) is int and s.get("every", 5) in EVERY)


@lru_cache(1)
def pictures():
    return json.loads((ART / "art.json").read_text())


@lru_cache(1)
def more():
    """Pictures that the board may download. Each one was looked at and its license checked, so nothing else can turn up on a wall."""
    return json.loads((ART / "more.json").read_text())


def wanted(s):
    return artfeeds.pictures() + [p for p in more() if s["more"] and s[p["set"]]]


def rotation(s):
    """All pictures in the order that TVs show them, so every TV shows the same one."""
    extra, chosen = wanted(s), [p for p in pictures() if s[p["set"]]]
    return sorted(chosen + extra, key=lambda p: zlib.crc32(p["id"].encode())) if extra else chosen


def on_show(s, folder, now):
    """A TV takes the picture at hours since 1970 % 24, and asks for this list all the time. So the place for this hour holds the picture for right now,
    and the next ones hold what comes at the start of their hour. That way the time between pictures can change without a new app."""
    every = rotation(s)
    ready = {p["id"] for p in every if "url" not in p or artfeeds.size(folder / p["id"])}
    stand_in = [p for p in every if "url" not in p] or [p for p in every if p["id"] in ready]
    if not stand_in:
        return []
    hour, list_ = int(now.timestamp() // 3600), [None] * 24
    for n in range(hour, hour + 24):
        step = int(max(now.timestamp(), n * 3600) // 60 // s["every"])
        p = every[step % len(every)]
        list_[n % 24] = p if p["id"] in ready else stand_in[step % len(stand_in)]
    step = int(now.timestamp() // 60 // s["every"])
    if showing.get("step") == step and showing["s"] == s and showing["p"]["id"] in ready:
        list_[hour % 24] = showing["p"]  # a new picture in a feed moves all others, but not the one on the screen
    showing.update(step=step, s=s, p=list_[hour % 24])
    return list_


def fetch(s, folder, now):
    """Downloads the next picture that is missing, and deletes those that were turned off. Seconds until the next one, or 0 if all are here."""
    names = {p["id"] for p in wanted(s)}
    known = {p["id"] for p in more()}
    for file in folder.iterdir() if folder.is_dir() else ():
        if file.name not in names and (file.name in known or artfeeds.NAME.fullmatch(file.name)):
            file.unlink()
    if not (s["art"] or s["night"] == "art"):
        return 0
    every, step = rotation(s), int(now.timestamp() // 60 // s["every"])
    order = [every[(step + 1 + n) % len(every)] for n in range(len(every))]  # the one for right now comes last, so that it doesn't change halfway
    order.sort(key=lambda p: p["id"] in known)  # feeds are few, and someone may be waiting to see them
    p = next((p for p in order if "url" in p and artfeeds.size(folder / p["id"]) is None
              and now - failed.get(p["id"], datetime.min) > timedelta(hours=6)), None)
    if not p:
        return 0
    folder.mkdir(exist_ok=True)
    if shutil.disk_usage(folder).free < ROOM:
        raise OSError("too little room on the disk")
    failed[p["id"]] = now
    try:
        picture = net.within(90, urlsplit(p["url"]).hostname, webcal.get, p["url"], 10_000_000)
        if not artfeeds.fits(picture):
            raise ValueError("not a picture for a TV")
    except (OSError, ValueError, http.client.HTTPException) as e:
        if p["id"] in known:
            raise
        gone = isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404, 410)
        if not gone and not isinstance(e, ValueError):
            return 60
        picture = b""  # an empty file, so that the board doesn't try this one again
    (folder / "part").write_bytes(picture)
    (folder / "part").replace(folder / p["id"])
    del failed[p["id"]]
    return 60 if p["id"] in known else 5


def shown(s, place, events, cushion, now, folder=ART):
    """For the TVs. Times are pairs of milliseconds, from and to."""
    night, dim = nights(s, place, now)
    ms = lambda pairs: [[round(a.timestamp() * 1000), round(b.timestamp() * 1000)] for a, b in pairs if a < b and b > now]
    wake = [[e["start"] - (alerts.travel(e, cushion) + WAKE) * 60_000, e["start"]] for e in events
            if not e["shared"] and not e["all_day"] and e["start"] > now.timestamp() * 1000]
    chosen = [{k: p[k] for k in ("id", "title", "by")} for p in on_show(s, folder, now)]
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
