"""Limits on answers from other servers, so a slow or huge one can't hold up the board."""
import http.client
import ipaddress
import socket
import threading
import time
import urllib.request
from urllib.parse import urlsplit

waiting = []  # (what is asked, the thread waiting for it, since when)
counting = threading.Lock()


def within(seconds, what, ask, *args):
    """ask(*args), or a TimeoutError. The usual timeout starts over with every byte, so a slow drip needs this one.
    Python can't stop a thread, so one that hangs is left behind, but never more than three in an hour for the same thing."""
    result = []

    def run():
        try:
            result.append((ask(*args), None))
        except BaseException as e:
            result.append((None, e))

    t = threading.Thread(target=run, daemon=True)
    with counting:
        now = time.monotonic()
        waiting[:] = [w for w in waiting if w[1].is_alive()]
        if sum(w[0] == what and now - w[2] < 3600 for w in waiting) >= 3:
            raise TimeoutError("still waiting for earlier answers")
        t.start()
        waiting.append((what, t, now))
    t.join(seconds)
    if not result:
        raise TimeoutError("no answer in time")
    answer, error = result[0]
    if error:
        raise error
    return answer


def receive(r, limit):
    parts, size, until = [], 0, time.monotonic() + 60
    while part := r.read1(65536):
        parts.append(part)
        size += len(part)
        if size > limit:
            raise ValueError("That answer is too big")
        if time.monotonic() > until:
            raise TimeoutError("too slow")
    return b"".join(parts)


def check_line(url):
    """The password goes along with every question, so it needs HTTPS or a server on the home network."""
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return
    if parts.scheme != "http" or not parts.hostname:
        raise ValueError("Use an address that starts with https://")
    if any(ipaddress.ip_address(found[4][0]).is_global for found in socket.getaddrinfo(parts.hostname, None)):
        raise ValueError("That address needs to start with https://, because it isn't on your home network")


class LocalHTTP(http.client.HTTPConnection):
    """Checks where an unencrypted connection actually went, so a changing DNS answer can't send it over the internet."""

    def connect(self):
        super().connect()
        if ipaddress.ip_address(self.sock.getpeername()[0]).is_global:
            self.close()
            raise OSError("not on the home network")


class LocalHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(LocalHTTP, req)


def local_handlers(scheme):
    """For unencrypted home-network requests: no proxy in between, and verify the peer is private."""
    return (urllib.request.ProxyHandler({}), LocalHTTPHandler) if scheme == "http" else ()
