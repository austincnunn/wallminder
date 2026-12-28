"""Pictures for the wall TVs from RSS and Atom feeds. Nobody checked these feeds, so a picture has to prove that it is one."""
import hashlib
import http.client
import json
import re
import sys
import xml.etree.ElementTree as ET
from html import unescape
from urllib.parse import urljoin, urlsplit

import caldav
import net
import webcal

MOST = 10  # feeds
NEWEST = 20  # pictures of each
NAME = re.compile("feed-[0-9a-f]{24}")
UNKNOWN = 3000  # the width of an attachment that doesn't say, since it's mostly the full picture

feeds = []  # [{"id", "url", "name"}], from the saved settings
got = {}  # link -> {"ok", "pictures"}


def read(data, url):
    """The feed's name and its newest pictures."""
    try:
        root = caldav.tree(data)
    except (ET.ParseError, ValueError, LookupError):
        raise ValueError("That link isn't a feed. Look for one that's called RSS or Atom.")
    tag = lambda e: e.tag.rpartition("}")[2]
    if tag(root) not in ("rss", "feed", "RDF"):
        raise ValueError("That link isn't a feed. Look for one that's called RSS or Atom.")
    text = lambda e, name: next((" ".join("".join(c.itertext()).split()) for c in e if tag(c) == name), "")
    top = next((c for c in root if tag(c) == "channel"), root)
    name = text(top, "title")[:100] or urlsplit(url).hostname
    found = {}
    for item in [e for e in root.iter() if tag(e) in ("item", "entry")]:
        links = []
        for e in item.iter():
            link, kind = e.get("url") or e.get("href"), e.get("type") or ""
            if link and (tag(e) == "enclosure" or tag(e) == "link" and e.get("rel") == "enclosure") and kind.startswith("image/"):
                links.append((UNKNOWN, link))
            elif link and tag(e) in ("content", "thumbnail") and (kind.startswith("image/") or e.get("medium") == "image" or tag(e) == "thumbnail"):
                links.append((number(e.get("width")) or (UNKNOWN if tag(e) == "content" else 0), link))
            elif tag(e) in ("description", "encoded", "summary", "content"):
                links += in_page("".join(e.itertext())[:200_000])
        if links:
            link = urljoin(url, max(links, key=lambda w: w[0])[1].strip())
            if re.match("https?://", link) and len(link) <= 2000 and not re.search(r"\s", link):
                key = "feed-" + hashlib.sha256(link.encode()).hexdigest()[:24]
                found.setdefault(key, {"id": key, "title": unescape(text(item, "title"))[:200] or name, "by": name, "url": link})
        if len(found) == NEWEST:
            break
    return name, list(found.values())


def number(text):
    return int(text) if text and re.fullmatch("[0-9]{1,5}", text) else 0


def in_page(page):
    """The pictures in a piece of a web page, with their widths. One picture often comes in several sizes."""
    for img in re.findall("<img [^<>]*>", page):
        parts = {k: unescape(v) for k, _, v in re.findall(r"""\s(src|srcset|width)=(["'])([^"']*)\2""", img)}
        for size in re.split("(?<=[0-9]w),|,\\s", parts.get("srcset", "")):
            if len(words := size.split()) == 2:
                yield number(words[1].removesuffix("w")), words[0]
        if "src" in parts:
            yield number(parts.get("width")), parts["src"]


def download(url):
    return webcal.get(url, 5_000_000)


def refresh():
    """Read every feed again. One that fails keeps its pictures."""
    for feed in list(feeds):
        try:
            got[feed["url"]] = {"ok": True, "pictures": read(net.within(60, feed["url"], download, feed["url"]), feed["url"])[1]}
        except Exception as e:  # the link may be private, so it stays out of the log
            got[feed["url"]] = got.get(feed["url"], {"pictures": []}) | {"ok": False}
            print("Art feed failed:", type(e).__name__, file=sys.stderr, flush=True)


def load(folder):
    """What the feeds had before a restart, so that the board doesn't download it all again."""
    try:
        got.update(json.loads((folder / "feeds.json").read_text()))
    except (OSError, ValueError):
        pass


def save(folder):
    for gone in set(got) - {f["url"] for f in feeds}:
        got.pop(gone, None)
    text, file = json.dumps(got), folder / "feeds.json"
    if (file.read_text() if file.is_file() else "{}") != text:
        folder.mkdir(exist_ok=True)
        (folder / "part").write_text(text)
        (folder / "part").replace(file)


def pictures():
    return list({p["id"]: p for f in feeds for p in got.get(f["url"], {"pictures": []})["pictures"]}.values())


def listing(folder):
    """What Settings shows. `bad` are those that don't fit a TV, `waiting` those still to come. Links stay on the server, as with calendars."""
    rows = []
    for f in feeds:
        mine = got.get(f["url"], {"ok": True, "pictures": []})
        sizes = [size(folder / p["id"]) for p in mine["pictures"]]
        rows.append({"id": f["id"], "name": f["name"], "ok": mine["ok"], "good": sum(bool(s) for s in sizes), "bad": sizes.count(0), "waiting": sizes.count(None)})
    return rows


def size(file):
    """None if it isn't here, and 0 if it was no good."""
    try:
        return file.stat().st_size
    except FileNotFoundError:
        return None


def new_feed(url):
    """Try a link and describe it, without its id."""
    url = re.sub("^feed:(//)?(?=https?:)|^feed://", lambda m: "" if m[0] != "feed://" else "https://", url.strip(), flags=re.I)
    if len(url) > 2000 or re.search(r"\s", url):
        raise ValueError("That doesn't look like a link")
    if any(f["url"] == url for f in feeds):
        raise ValueError("That feed is already here")
    if len(feeds) >= MOST:
        raise ValueError("That's the most feeds the board can hold")
    try:
        name, found = read(net.within(60, url, download, url), url)
    except (OSError, UnicodeError, http.client.HTTPException):  # includes every kind of web error
        raise ValueError("Couldn't open that link. Check that it's public.")
    if not found:
        raise ValueError("That feed has no pictures")
    got[url] = {"ok": True, "pictures": found}
    return {"url": url, "name": name}


def kind(data):
    """What sort of picture this is, going by its first bytes."""
    return ("image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n"
            else "image/webp" if data[:4] + data[8:12] == b"RIFFWEBP" else None)


def measure(data):
    """Width and height of a JPEG, PNG or WebP picture, or None."""
    n, sort = lambda at, count=2, order="big": int.from_bytes(data[at:at + count], order), kind(data)
    if sort == "image/png" and data[12:16] == b"IHDR":
        return n(16, 4), n(20, 4)
    if sort == "image/webp":
        if data[12:16] == b"VP8X":
            return n(24, 3, "little") + 1, n(27, 3, "little") + 1
        if data[12:16] == b"VP8L":
            return (n(21, 4, "little") & 0x3fff) + 1, (n(21, 4, "little") >> 14 & 0x3fff) + 1
        if data[12:16] == b"VP8 ":
            return n(26, 2, "little") & 0x3fff, n(28, 2, "little") & 0x3fff
    at = 2
    while sort == "image/jpeg" and at + 9 <= len(data) and data[at] == 0xff:
        mark = data[at + 1]
        if 0xc0 <= mark <= 0xcf and mark not in (0xc4, 0xc8, 0xcc):
            return n(at + 7), n(at + 5)
        at += 1 if mark == 0xff else 2 + max(2, n(at + 2))


def fits(data):
    """Large enough for a TV, and wide enough that filling the screen doesn't cut most of it off. Not so large that it fills a TV's memory."""
    w, h = measure(data) or (0, 0)
    return w >= 1280 and h >= 600 and 1.2 <= w / h <= 2.8 and w * h <= 40_000_000
