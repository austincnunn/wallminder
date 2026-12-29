"""Reads public web calendars (.ics links). Never writes anywhere."""
import http.client
import ipaddress
import re
import socket
import sys
import urllib.request
from urllib.parse import urlsplit

import ics
import net

LIMIT = 10_000_000  # bytes
PATIENCE = 60  # seconds for one calendar

feeds = []  # [{"person", "id", "url", "name", "travel", "mine"}], from the saved settings
got = {}    # (person, id) -> {"events", "skipped", "ok"}


def check_public(url):
    """Refuse anything but a public web address, so a link can't be used to look around the home network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Use a link that starts with https:// or webcal://")
    for found in socket.getaddrinfo(parts.hostname, None):
        if not is_public(found[4][0]):
            raise ValueError("That link isn't on the public web")


def is_public(address):
    ip = ipaddress.ip_address(address)
    if ip in ipaddress.ip_network("64:ff9b::/96"):  # another way to write an older address, which some networks use for all of them
        ip = ipaddress.ip_address(int(ip) & 0xffffffff)
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


class Checked:
    """Looks at where the connection really went, since a name can change its address after check_public."""

    def connect(self):
        super().connect()
        if not is_public(self.sock.getpeername()[0]):
            self.close()
            raise OSError("not on the public web")


class Plain(Checked, http.client.HTTPConnection):
    pass


class Secure(Checked, http.client.HTTPSConnection):
    pass


class PlainHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(Plain, req)


class SecureHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(Secure, req, context=self._context)


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, limit):
    """The bytes of any link on the public web."""
    check_public(url)
    req = urllib.request.Request(url, headers={"User-Agent": "wallminder/1.0 (personal home dashboard)"})
    with urllib.request.build_opener(Redirects, PlainHandler, SecureHandler).open(req, timeout=20) as r:
        return net.receive(r, limit)


def download(url):
    text = get(url, LIMIT).decode("utf-8-sig", "replace")
    if "BEGIN:VCALENDAR" not in text[:1000]:
        raise ValueError("That link isn't a calendar. Look for one that ends in .ics or is called iCal.")
    return text


def refresh():
    """Read every link again. One that fails keeps its last events."""
    for feed in list(feeds):
        key = feed["person"], feed["id"]
        try:
            events, skipped = ics.read(net.within(PATIENCE, feed["url"], download, feed["url"]), *ics.window())
            got[key] = {"events": events, "skipped": skipped, "ok": True}
        except Exception as e:  # the link may be private, so it stays out of the log
            got[key] = got.get(key, {"events": [], "skipped": 0}) | {"ok": False}
            print("Web calendar failed:", type(e).__name__, file=sys.stderr, flush=True)
    for gone in set(got) - {(f["person"], f["id"]) for f in feeds}:
        got.pop(gone, None)


def listing(person):
    """What Settings shows. Links stay on the server, since some work like a password."""
    return [{"id": f["id"], "name": f["name"], "travel": f.get("travel", True), "mine": f.get("mine", True), "ok": got.get((person, f["id"]), {}).get("ok", True),
             "skipped": got.get((person, f["id"]), {}).get("skipped", 0)} for f in feeds if f["person"] == person]


def new_feed(url, person):
    """Try a link and describe it, without its id."""
    url = re.sub(r"^webcals?://", "https://", url.strip(), flags=re.I)
    if len(url) > 2000 or re.search(r"\s", url):
        raise ValueError("That doesn't look like a link")
    if any(f["url"] == url for f in feeds if f["person"] == person):
        raise ValueError("That calendar is already here")
    if sum(f["person"] == person for f in feeds) >= 20:
        raise ValueError("That's the most calendars the board can hold")
    try:
        found = net.within(PATIENCE, url, download, url)
    except (OSError, UnicodeError, http.client.HTTPException):  # includes every kind of web error
        raise ValueError("Couldn't open that link. Check that it's public.")
    name = re.search(r"^X-WR-CALNAME[^:\r\n]*:(.+)$", found, re.M)
    return {"url": url, "name": " ".join(ics.text(name[1]).split() if name else "")[:100] or urlsplit(url).hostname}
