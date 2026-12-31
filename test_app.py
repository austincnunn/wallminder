"""Run: .venv/bin/python -m unittest"""
import base64
import contextlib
import hashlib
import hmac
import http.client
import io
import json
import os
import re
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo
from urllib.parse import parse_qsl, unquote, urlsplit

import alerts
import app
import artfeeds
import auth
import backup
import caldav
import ics
import maps
import net
import push
import tv
import typed
import webcal
from check import cases

JPEG = b"\xff\xd8\xff\xe0\0\x04\0\0\xff\xc0\0\x11\x08" + struct.pack(">HH", 1080, 1920)  # the start of one, 1920 wide


def ts(*a):
    return int(datetime(*a).timestamp())


class Base(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.dict(os.environ, FASTMAIL_USER="", FASTMAIL_APP_PASSWORD="", BACKUP_PATH=""), mock.patch.dict(caldav.got, clear=True), mock.patch.dict(webcal.got, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(app.wake.clear)
        self.dir = tempfile.TemporaryDirectory()
        app.DB = os.path.join(self.dir.name, "t.db")
        app.init()
        self.db = app.connect()
        self.db.person = 1  # the owner

    def board(self):
        """Serves the board for real. Returns its port."""
        sock, srv = socket.create_server(("127.0.0.1", 0), backlog=200), app.web_server()
        thread = threading.Thread(target=srv.run, kwargs={"sockets": [sock]})
        thread.start()

        def stop():
            srv.should_exit = True
            thread.join()

        self.addCleanup(stop)
        return sock.getsockname()[1]

    def account(self, events=()):
        """An account that was read a moment ago."""
        os.environ.update(FASTMAIL_USER="me@example.com", FASTMAIL_APP_PASSWORD="pw")
        caldav.got[1, 0] = {"calendars": [("/mine/", "Mine", False), ("/sam/", "Sam", True)], "skipped": 0, "ok": True,
                         "events": [("/sam/" if e.get("shared") else "/mine/", e) for e in events]}
        app.load_settings(self.db)

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()


class Board(Base):
    def test_the_privacy_page_names_every_outside_address(self):
        here = Path(app.__file__).parent
        code = "".join(f.read_text() for f in [*here.glob("*.py"), here / "index.html"] if f.name != "test_app.py")
        found = set(re.findall(r"https://([\w.-]+)", code))
        page = (here / "docs/privacy.md").read_text()
        self.assertEqual([h for h in sorted(found) if not h.endswith(".example.com") and h not in page], [])

    def test_the_guides_become_a_wiki(self):
        script = Path(app.__file__).parent / "check/wiki.py"
        done = subprocess.run([sys.executable, script, self.dir.name + "/wiki", "https://code.example/main"], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))  # it also stops at a broken link
        wiki = {f.name: f.read_text() for f in Path(self.dir.name, "wiki").glob("*.md")}
        self.assertIn("(Install-Wallminder)", wiki["Home.md"])
        self.assertIn("[Add devices](Add-devices)", wiki["_Sidebar.md"])
        self.assertIn("(https://code.example/main/CHANGELOG.md)", wiki["Update-Wallminder.md"])

    def test_resets(self):
        sun = ts(2027, 1, 10, 23, 59)  # a Sunday
        self.assertTrue(app.is_done("day", sun, date(2027, 1, 10)))
        self.assertFalse(app.is_done("day", sun, date(2027, 1, 11)))
        self.assertTrue(app.is_done("week", ts(2027, 1, 4, 4, 0), date(2027, 1, 10)))
        self.assertFalse(app.is_done("week", sun, date(2027, 1, 11)))
        self.assertTrue(app.is_done("week", ts(2026, 12, 31, 9, 0), date(2027, 1, 1)))  # same week, new year
        self.assertFalse(app.is_done("month", ts(2026, 1, 5, 9, 0), date(2027, 1, 5)))
        self.assertTrue(app.is_done("once", ts(2020, 1, 1, 9, 0), date(2027, 1, 5)))

    def test_notes(self):
        self.assertEqual(app.note("day", ts(2027, 1, 13, 0, 5), date(2027, 1, 12)), "Done at 12:05 am")
        self.assertEqual(app.note("week", ts(2027, 1, 11, 9, 0), date(2027, 1, 12)), "Done Monday")
        self.assertEqual(app.note("week", ts(2027, 1, 3, 9, 0), date(2027, 1, 12)), "Last done 9 days ago")
        self.assertEqual(app.note("month", ts(2026, 12, 8, 9, 0), date(2027, 1, 12)), "Last done 5 weeks ago")

    def test_untick_restores_last_done_and_double_tick_is_harmless(self):
        app.add(self.db, {"name": "Laundry", "freq": "week"})
        self.db.commit()
        old, new = ts(2027, 1, 3, 9, 0), ts(2027, 1, 12, 9, 0)
        for when, done in ((old, True), (new, True), (new + 60, True), (new + 90, False)):
            app.change(self.db, 1, {"done": done}, when)
            self.db.commit()
        self.assertEqual(self.db.execute("SELECT done_at FROM items").fetchone()[0], old)

    def test_finished_one_off_leaves_the_next_day(self):
        app.add(self.db, {"name": "Call", "freq": "once"})
        self.db.commit()
        app.change(self.db, 1, {"done": True}, ts(2027, 1, 12, 9, 0))
        self.assertEqual(len(app.listing(self.db, date(2027, 1, 12))), 1)
        self.assertEqual(app.listing(self.db, date(2027, 1, 13)), [])

    def test_unfinished_chore_changed_to_once_stays_on_the_board(self):
        app.add(self.db, {"name": "Laundry", "freq": "week"})
        self.db.commit()
        for when, body in ((ts(2026, 12, 16, 9), {"done": True}), (ts(2026, 12, 25, 9), {"freq": "once"})):
            app.change(self.db, 1, body, when)
            self.db.commit()
        self.assertEqual([(i["name"], i["done"]) for i in app.listing(self.db, date(2026, 12, 25))], [("Laundry", False)])

    def on(self, *day):
        """What the board says that day: list, whether it is suggested, done, moved, and the note."""
        i = app.listing(self.db, date(*day))[0]
        return i["group"], i["now"], i["done"], i["later"], i["note"]

    def do(self, when, **body):
        app.change(self.db, 1, body, ts(*when))
        self.db.commit()

    def trash(self, today=date(2027, 1, 13)):  # a Wednesday, so Tuesday has just gone
        app.add(self.db, {"name": "Trash", "freq": "week", "weekdays": [1]}, today)
        self.db.commit()

    def test_weekday_chore_waits_for_its_day(self):
        self.trash()
        self.assertEqual(self.on(2027, 1, 13), ("week", False, False, False, "Every Tuesday."))
        self.assertEqual(self.on(2027, 1, 19), ("day", True, False, False, "Every Tuesday."))
        self.assertEqual(self.on(2027, 1, 21), ("day", True, False, False, "Since Tuesday."))
        self.do((2027, 1, 19, 9), done=True)
        self.assertEqual(self.on(2027, 1, 19), ("day", False, True, False, "Done at 9:00 am."))
        self.assertEqual(self.on(2027, 1, 20), ("week", False, True, False, "Done Tuesday."))
        self.assertEqual(self.on(2027, 1, 25), ("week", False, False, False, "Every Tuesday."))
        self.assertEqual(self.on(2027, 1, 26), ("day", True, False, False, "Every Tuesday."))

    def test_weekday_tick_early_late_and_undone(self):
        self.trash()
        self.do((2027, 1, 18, 9), done=True)  # Monday night counts for Tuesday
        self.assertFalse(self.on(2027, 1, 19)[1])
        self.do((2027, 1, 18, 10), done=False)
        self.assertTrue(self.on(2027, 1, 19)[1])
        self.do((2027, 1, 25, 9), done=True)  # six days late, and still wanted the next day
        self.assertTrue(self.on(2027, 1, 26)[1])
        self.do((2027, 1, 26, 9), done=True)
        self.do((2027, 1, 26, 9), done=True)  # a second device
        self.assertTrue(self.on(2027, 2, 2)[1])

    def test_weekday_ticked_across_a_new_week(self):
        app.add(self.db, {"name": "Bins", "freq": "week", "weekdays": [0]}, date(2027, 1, 12))
        self.db.commit()
        self.do((2027, 1, 17, 20), done=True)  # Sunday, for Monday the 18th
        self.assertEqual(self.on(2027, 1, 18)[1:3], (False, True))
        self.assertTrue(self.on(2027, 1, 25)[1])

    def test_one_off_for_a_day(self):
        wed = date(2027, 1, 13)
        see = lambda *day: [(i["group"], i["now"], i["note"]) for i in app.listing(self.db, date(2027, *day), "10:00")]
        app.add(self.db, {"name": "Dentist form", "freq": "once", "due": "2027-01-19"}, wed)
        i = app.listing(self.db, wed)[0]
        self.assertEqual((i["freq"], i["due"], i["weekdays"], i["dismiss"]), ("once", "2027-01-19", None, False))
        self.assertTrue(app.calendar(self.db)["dates"])
        self.assertEqual(see(1, 1), [("ahead", False, "Just once, on Jan 19.")])
        self.assertEqual(see(1, 13), [("ahead", False, "Just once, on Tuesday.")])
        self.assertEqual(see(1, 18), [("ahead", False, "Just once, tomorrow.")])
        self.assertEqual(see(1, 19), [("day", True, "Just once, today.")])
        self.assertEqual(see(1, 21), [("day", True, "Just once, since Tuesday.")])  # missed, so it stays
        self.assertEqual(see(2, 21), [("day", True, "Just once, since Jan 19.")])
        self.db.commit()
        self.do((2027, 1, 19, 9), later=True)
        self.assertEqual(see(1, 19), [("day", False, "Moved to tomorrow.")])
        self.assertEqual(see(1, 20), [("day", True, "Just once, since Tuesday.")])
        self.do((2027, 1, 20, 9), done=True)
        self.assertEqual((see(1, 20), see(1, 21)), ([("day", False, "Done at 9:00 am.")], []))
        self.do((2027, 1, 20, 9), done=False)
        self.do((2027, 1, 20, 9), name="Form")  # an older app doesn't know about the day, so it stays
        self.assertEqual(see(1, 20), [("day", True, "Just once, since Tuesday.")])
        self.do((2027, 1, 20, 9), freq="once", due="2027-01-30")
        self.assertEqual(see(1, 20), [("ahead", False, "Just once, on Jan 30.")])
        self.do((2027, 1, 20, 9), done=True)  # early
        self.assertEqual((see(1, 20)[0][0], see(1, 21)), ("day", []))
        self.do((2027, 1, 20, 9), due="2027-01-31")  # another day starts over
        self.assertEqual(see(1, 21), [("ahead", False, "Just once, on Jan 31.")])
        for bad in ("2027-01-19", "soon", "2027-1-5", "", 5, True, ["2027-01-30"]):
            with self.assertRaises(ValueError):
                self.do((2027, 1, 20, 9), due=bad)
            self.db.rollback()
        # Away over its day: nothing is wanted then, and it is there afterwards
        app.set_vacation(self.db, {"on": True}, date(2027, 1, 30))
        self.assertEqual(see(1, 31), [("day", False, "Just once, today.")])
        app.set_vacation(self.db, {"on": False}, date(2027, 2, 2))
        self.db.commit()
        self.assertEqual(see(2, 2), [("day", True, "Just once, since Sunday.")])
        self.do((2027, 2, 2, 9), freq="week", weekdays=[2])
        self.assertEqual(app.listing(self.db, date(2027, 2, 2))[0]["due"], "2027-02-03")
        self.do((2027, 2, 2, 9), freq="once", weekdays=None)
        self.assertEqual(app.listing(self.db, date(2027, 2, 2))[0]["due"], None)
        self.do((2027, 2, 2, 9), freq="day", due="2027-03-01")
        self.assertEqual(see(2, 2), [("day", True, "Every day.")])
        app.add(self.db, {"name": "B", "freq": "once", "due": "2027-02-20"}, wed)
        app.add(self.db, {"name": "C", "freq": "once", "due": "2028-02-10"}, wed)
        app.add(self.db, {"name": "D", "freq": "once", "due": "2027-02-10"}, wed)
        self.assertEqual([(i["name"], i["note"]) for i in app.listing(self.db, date(2027, 2, 2)) if i["group"] == "ahead"],
                         [("D", "Just once, on Feb 10."), ("B", "Just once, on Feb 20."), ("C", "Just once, on Feb 10, 2028.")])
        app.check_rows({"items": [dict(r) for r in self.db.execute("SELECT * FROM items")], "travel": [], "settings": [], "accounts": [{"id": 1, "name": ""}]})

    def test_later_moves_one_time_only(self):
        app.add(self.db, {"name": "Bins", "freq": "week", "weekdays": [6]}, date(2027, 1, 12))
        self.db.commit()
        self.do((2027, 1, 17, 9), later=True)  # Sunday
        self.assertEqual(self.on(2027, 1, 17), ("day", False, False, True, "Moved to tomorrow."))
        self.assertEqual(self.on(2027, 1, 18), ("day", True, False, False, "Since Sunday."))
        self.do((2027, 1, 18, 9), done=True)
        self.assertFalse(self.on(2027, 1, 23)[1])
        self.assertEqual(self.on(2027, 1, 24), ("day", True, False, False, "Every Sunday."))

    def test_later_can_be_taken_back_and_works_for_every_kind(self):
        for freq in ("once", "day", "week", "month"):
            self.db.execute("DELETE FROM items")
            self.db.execute("DELETE FROM sqlite_sequence")
            app.add(self.db, {"name": "x", "freq": freq})
            self.db.commit()
            self.do((2027, 1, 13, 9), later=True)
            self.assertEqual(self.on(2027, 1, 13)[1:4], (False, False, True), freq)
            self.assertEqual(self.on(2027, 1, 14)[1:4], (True, False, False), freq)
            self.do((2027, 1, 13, 10), later=False)
            self.assertTrue(self.on(2027, 1, 13)[1], freq)
            self.do((2027, 1, 13, 11), later=True)
            self.do((2027, 1, 13, 12), done=True)
            self.do((2027, 1, 13, 13), later=True)  # a done chore has nothing to move
            self.assertEqual(self.on(2027, 1, 13)[1:4], (False, True, False), freq)

    def test_skips_in_a_row(self):
        app.add(self.db, {"name": "Vacuum", "freq": "day"})
        self.db.commit()
        skips = lambda: app.listing(self.db, date(2027, 1, 20))[0]["skips"]
        for day in (13, 14):
            self.do((2027, 1, day, 9), later=True)
            self.do((2027, 1, day, 9), later=True)  # a second device
        self.assertEqual(skips(), 2)
        self.do((2027, 1, 14, 10), later=False)
        self.do((2027, 1, 14, 10), later=False)
        self.do((2027, 1, 14, 10), name="Vacuum the stairs")
        self.assertEqual(skips(), 1)
        self.do((2027, 1, 15, 9), later=True)
        self.do((2027, 1, 16, 9), later=False)  # yesterday's skip stays one
        self.assertEqual(skips(), 2)
        self.do((2027, 1, 16, 9), done=True)
        self.do((2027, 1, 16, 9), later=True)  # nothing to skip
        self.assertEqual(skips(), 0)

    def test_wall_tv(self):
        first = app.calendar(self.db)["tv"]
        art = first.pop("art")
        self.assertEqual((first, art["on"], len(art["pictures"])), ({"night": [], "dim": [], "wake": [], "settings": tv.FIRST}, False, 24))
        self.assertTrue(all(p in [{k: q[k] for k in ("id", "title", "by")} for q in tv.pictures()] for p in art["pictures"]))
        mine = tv.FIRST | {"night": "set", "from": "22:30", "to": "06:00", "paintings": False}
        app.set_tv(self.db, mine)
        self.assertEqual(app.calendar(self.db)["tv"]["settings"], mine)
        self.assertTrue(app.good_setting("tv", auth.get(self.db, "tv")))
        for bad in (None, [], {}, tv.FIRST | {"night": "x"}, tv.FIRST | {"night": []}, tv.FIRST | {"from": "24:00"}, tv.FIRST | {"to": 7}, tv.FIRST | {"art": 1},
                    tv.FIRST | {"night": "set", "to": "22:00"}, tv.FIRST | {"more": 1}, tv.FIRST | {"every": 7}, tv.FIRST | {"every": True}, tv.FIRST | {"x": True}):
            with self.assertRaises(ValueError, msg=bad):
                app.set_tv(self.db, bad)
        for p in tv.pictures():
            self.assertTrue((tv.ART / f"{p['id']}.webp").is_file() and p["from"].startswith("https://"), p)

    def test_new_pictures(self):
        both = tv.pictures() + tv.more()
        self.assertEqual(len({p["id"] for p in both}), len(both))
        for p in tv.more():
            self.assertRegex(p["id"], "^[a-z0-9-]+$")
            self.assertRegex(p["url"], "^https://(openaccess-cdn.clevelandart.org|images-assets.nasa.gov)/[^ ]+$")
            self.assertTrue(p["set"] in ("paintings", "space") and p["title"] and p["by"] and p["from"].startswith("https://"), p)
        app.set_tv(self.db, {k: v for k, v in tv.FIRST.items() if k not in ("more", "every")})  # from 1.1.0
        settings = app.calendar(self.db)["tv"]["settings"]
        self.assertEqual((settings["more"], settings["every"]), (False, 5))
        s, folder, now, got = tv.FIRST | {"art": True, "more": True}, app.art_folder(), datetime(2026, 12, 28, 10), []
        on_screen = lambda s, at: tv.on_show(s, folder, at)[int(at.timestamp() // 3600) % 24]
        minutes = lambda s, count, at=now: [on_screen(s, at + timedelta(minutes=m))["id"] for m in range(count)]

        def get(url, limit):
            if "bad" in got:
                raise OSError("offline")
            got.append(url)
            return JPEG
        with mock.patch.object(webcal, "get", get), mock.patch.object(tv, "failed", {}):
            shown = minutes(tv.FIRST, 80)  # the 16 built-in ones, 5 minutes each
            self.assertEqual((len(set(shown)), shown[0], shown[5] != shown[4]), (16, shown[4], True))
            self.assertEqual(len(set(minutes(tv.FIRST | {"every": 60}, 120))), 2)
            self.assertTrue(all("url" not in p for p in tv.on_show(s, folder, now)))  # nothing is here yet
            before = on_screen(s, now)
            self.assertEqual(tv.fetch(s, folder, now), 60)
            self.assertEqual(on_screen(s, now), before)
            while tv.fetch(s, folder, now):
                pass
            self.assertEqual((len(got), on_screen(s, now)), (len(tv.more()), before))  # the picture on the screen stays its 5 minutes
            step = int(now.timestamp() // 300)
            self.assertEqual(got[0], next(p["url"] for n in range(99) if "url" in (p := tv.rotation(s)[(step + 1 + n) % len(both)])))
            later = [on_screen(s, now + timedelta(minutes=5 * n))["id"] for n in range(1, len(both) + 1)]
            self.assertEqual(len(set(later)), len(both))  # nothing comes back before all were there
            ahead = tv.on_show(s, folder, now)  # for a TV that loses the board: the start of each hour
            self.assertEqual(ahead[(int(now.timestamp() // 3600) + 3) % 24], on_screen(s, now + timedelta(hours=3)))
            self.assertEqual(tv.fetch(s | {"art": False}, folder, now), 0)
            (folder / "mine").write_text("not from the board")
            self.assertEqual(len(list(folder.iterdir())), len(tv.more()) + 1)  # they stay while art is off
            self.assertEqual(tv.fetch(s | {"more": False}, folder, now), 0)
            self.assertEqual([f.name for f in folder.iterdir()], ["mine"])
            got.append("bad")
            for n in range(2):  # one bad picture doesn't hold up the others
                self.assertRaises(OSError, tv.fetch, s, folder, now)
                self.assertEqual(len(tv.failed), n + 1)
            with mock.patch.object(tv, "ROOM", 10**18), self.assertRaisesRegex(OSError, "room"):
                tv.fetch(s, folder, now)
            self.assertTrue(all("url" not in p for p in tv.on_show(s, folder, now)))
        with mock.patch.object(webcal, "get", lambda url, limit: b"<html>"), mock.patch.object(tv, "failed", {}):
            self.assertRaises(ValueError, tv.fetch, s, folder, now)

    def test_art_feeds(self):
        self.addCleanup(artfeeds.got.clear)
        self.addCleanup(artfeeds.feeds.clear)
        rss = """<rss xmlns:m="http://search.yahoo.com/mrss/" xmlns:c="http://purl.org/rss/1.0/modules/content/"><channel><title>Sky <b>now</b></title>
            <image><url>https://x.example/logo.png</url></image>
            <item><title>One</title><enclosure url="/one.jpg" type="image/jpeg"/><enclosure url="https://x.example/talk.mp3" type="audio/mpeg"/></item>
            <item><title>Two</title><m:group><m:content url="https://x.example/s.jpg" width="300" medium="image"/><m:content url="https://x.example/two.jpg" width="1900" medium="image"/></m:group></item>
            <item><title>Three</title><c:encoded><![CDATA[<p><img alt="" src="https://x.example/3-300.jpg" srcset="https://x.example/3-300.jpg 300w, https://x.example/3.jpg?a=1&amp;b=2 2048w"></p>]]></c:encoded></item>
            <item><title>Home</title><enclosure url="http://127.0.0.1/home.jpg" type="image/jpeg"/></item>
            <item><title>File</title><enclosure url="file:///etc/passwd" type="image/jpeg"/></item><item><title>Words</title></item></channel></rss>"""
        atom = """<feed xmlns="http://www.w3.org/2005/Atom"><title>A</title><entry><title>B</title><link href="https://x.example/page"/><link rel="enclosure" type="image/png" href="b.png"/></entry></feed>"""
        name, found = artfeeds.read(rss.encode(), "https://x.example/feed/")
        self.assertEqual((name, [p["title"] for p in found]), ("Sky now", ["One", "Two", "Three", "Home"]))
        self.assertEqual([p["url"] for p in found][:3], ["https://x.example/one.jpg", "https://x.example/two.jpg", "https://x.example/3.jpg?a=1&b=2"])
        self.assertTrue(all(artfeeds.NAME.fullmatch(p["id"]) for p in found))
        self.assertEqual([p["url"] for p in artfeeds.read(atom.encode(), "https://x.example/feed/")[1]], ["https://x.example/feed/b.png"])
        many = "<rss><channel>" + "".join(f'<item><enclosure url="https://x.example/{n}.jpg" type="image/jpeg"/></item>' for n in range(50)) + "</channel></rss>"
        self.assertEqual(len(artfeeds.read(many.encode(), "https://x.example/")[1]), artfeeds.NEWEST)
        for bad in (b"", b"<html><body/></html>", b"nothing", b'<!DOCTYPE x [<!ENTITY a "b">]><rss>&a;</rss>', b'<?xml version="1.0" encoding="nope"?><rss/>'):
            self.assertRaises(ValueError, artfeeds.read, bad, "https://x.example/")
        started = time.monotonic()
        for nasty in ("<img " * 40_000, "<img src=\"" * 20_000, "<img " + " src=\"" * 33_000 + ">", "<img srcset=\"" + "a" * 190_000 + "\">", "<img srcset=\"" + "," * 190_000 + "\">", "<img srcset=\"" + " " * 190_000 + "\">"):
            list(artfeeds.in_page(nasty))
        self.assertLess(time.monotonic() - started, 5)
        for bad in ("http://127.0.0.1/feed", "http://192.168.1.1/feed", "http://[::1]/", "file:///etc/passwd", "feed://localhost/x", "a b", "x" * 2001):
            self.assertRaises(ValueError, artfeeds.new_feed, bad)
        for bad in ({}, [], {"url": 5}, {"remove": "1"}):
            self.assertRaises(ValueError, app.change_art_feeds, self.db, bad)

        s, folder, now, asked, real = tv.FIRST | {"art": True}, app.art_folder(), datetime(2026, 12, 28, 10), [], webcal.get

        def get(url, limit):
            asked.append(url)
            if "127.0.0.1" in url:
                return real(url, limit)
            if "two" in url:
                raise urllib.error.HTTPError(url, 404, "gone", {}, None)
            return rss.encode() if "secret" in url else JPEG
        with mock.patch.object(webcal, "get", get), mock.patch.object(tv, "failed", {}):
            app.change_art_feeds(self.db, {"url": " feed:https://x.example/secret "})
            self.assertRaises(ValueError, app.change_art_feeds, self.db, {"url": "https://x.example/secret"})
            self.assertEqual(app.settings(self.db)["art_feeds"], [{"id": 1, "name": "Sky now", "ok": True, "good": 0, "bad": 0, "waiting": 4}])
            self.assertNotIn("secret", json.dumps([app.settings(self.db), app.calendar(self.db)]))
            while wait := tv.fetch(s, folder, now):
                self.assertEqual(wait, 5)
            self.assertEqual(app.settings(self.db)["art_feeds"], [{"id": 1, "name": "Sky now", "ok": True, "good": 2, "bad": 2, "waiting": 0}])
            count = len(asked)
            tv.fetch(s, folder, now + timedelta(days=1))
            self.assertEqual(len(asked), count)  # those that were no good aren't asked for again
            shown = {on["id"] for n in range(40) for on in tv.on_show(s, folder, now + timedelta(minutes=5 * n))}
            self.assertEqual(len(shown), 18)
            only = {p["title"] for n in range(9) for p in tv.on_show(s | {"paintings": False, "space": False}, folder, now + timedelta(minutes=5 * n))}
            self.assertEqual(only, {"One", "Three"})
            # A restart, and a feed that can't be read, both keep the pictures
            artfeeds.save(folder)
            artfeeds.got.clear()
            app.init()
            artfeeds.load(folder)
            with mock.patch.object(webcal, "get", side_effect=OSError("secret")), contextlib.redirect_stderr(io.StringIO()) as said:
                artfeeds.refresh()
            self.assertNotIn("secret", said.getvalue())
            tv.fetch(s, folder, now)
            self.assertEqual([(f["ok"], f["good"]) for f in app.settings(self.db)["art_feeds"]], [(False, 2)])
            app.change_art_feeds(self.db, {"remove": 1})
            tv.fetch(s, folder, now)
            artfeeds.save(folder)
            self.assertEqual([(f.name, f.read_text()) for f in folder.iterdir()], [("feeds.json", "{}")])

    def test_measuring_pictures(self):
        le = lambda n, count: n.to_bytes(count, "little")
        webp = lambda sort, rest: b"RIFF\0\0\0\0WEBP" + sort + rest
        for data, want in ((JPEG, (1920, 1080)), (b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", 1920, 1080), (1920, 1080)),
                           (webp(b"VP8X", bytes(8) + le(1919, 3) + le(1079, 3)), (1920, 1080)), (webp(b"VP8L", bytes(5) + le(1919 | 1079 << 14, 4)), (1920, 1080)),
                           (webp(b"VP8 ", bytes(10) + le(1920, 2) + le(1080, 2)), (1920, 1080)), (b"GIF89a", None), (b"", None), (JPEG[:12], None), (b"\xff\xd8\xff" * 9, None)):
            self.assertEqual(artfeeds.measure(data), want)
        for name in ("great-wave", "saturn"):
            self.assertTrue(artfeeds.fits((tv.ART / f"{name}.webp").read_bytes()))
        for w, h, fits in ((1280, 720, True), (1279, 720, False), (1080, 1920, False), (2000, 2000, False), (4000, 1000, False), (9000, 6000, False)):
            self.assertEqual(artfeeds.fits(JPEG[:-4] + struct.pack(">HH", h, w)), fits)

    def test_nights(self):
        new_york, first = (40.71, -74.01), datetime(2026, 12, 28, 12)
        self.addCleanup(app.use_zone, os.environ.get("TZ"))
        app.use_zone("America/New_York")
        near = lambda t, *want: self.assertLess(abs(t - datetime(*want)), timedelta(minutes=3), t)
        up, down = tv.sun(first.date(), new_york)
        near(up, 2026, 12, 28, 7, 20)
        near(down, 2026, 12, 28, 16, 36)
        near(tv.sun(date(2026, 6, 21), new_york)[1], 2026, 6, 21, 20, 31)
        night, dim = tv.nights(tv.FIRST | {"night": "art", "from": "22:00"}, new_york, first)
        self.assertEqual((dim[1], night[1][0]), ((down, datetime(2026, 12, 28, 22)), datetime(2026, 12, 28, 22)))
        near(night[1][1], 2026, 12, 29, 7, 20)
        # A bedtime after midnight is on the next day
        self.assertEqual(tv.nights(tv.FIRST | {"night": "art", "from": "00:30"}, new_york, first)[0][1][0], datetime(2026, 12, 29, 0, 30))
        # Without a place, or where the sun stays up, there are fixed times
        for place in (None, (78.2, 15.6)):
            self.assertEqual(tv.nights(tv.FIRST | {"night": "sun"}, place, first)[0][1], (datetime(2026, 12, 28, 20), datetime(2026, 12, 29, 7)))
        s = tv.FIRST | {"night": "set", "from": "22:00", "to": "07:00"}
        self.assertEqual(tv.nights(s, None, first)[0][0], (datetime(2026, 12, 27, 22), datetime(2026, 12, 28, 7)))
        self.assertEqual(tv.nights(s | {"from": "01:00"}, None, first)[0][1], (datetime(2026, 12, 28, 1), datetime(2026, 12, 28, 7)))
        self.assertEqual(tv.city("Europe/London"), (51.50833333333333, -0.12527777777777777))
        self.assertEqual([tv.city(z) for z in ("", "Nowhere/Else", "../x")], [None] * 3)

    def test_a_tv_wakes_before_you_leave(self):
        now = datetime(2026, 12, 28, 12)
        ms = lambda *t: round(datetime(2026, 12, 28, *t).timestamp() * 1000)
        e = {"start": ms(18), "shared": "", "all_day": False, "manual": None, "auto": 20, "live": None}
        wakes = lambda *events: tv.shown(tv.FIRST, None, events, 15, now)["wake"]
        self.assertEqual(wakes(e, e | {"auto": None}, e | {"manual": 10}), [[ms(16, 25), ms(18)], [ms(17), ms(18)], [ms(16, 50), ms(18)]])
        self.assertEqual(wakes(e | {"shared": "Sam"}, e | {"all_day": True}, e | {"start": ms(11)}), [])

    def test_where_home_is(self):
        with mock.patch.multiple(maps, HOME="1 Main St", FINDER="", PLACE=(None, None)), mock.patch.object(maps, "locate", side_effect=OSError) as locate:
            with contextlib.redirect_stderr(io.StringIO()) as log:
                maps.settle()
            self.assertEqual((maps.home_place(), log.getvalue()), (None, "Looking up home failed: OSError\n"))
            locate.side_effect, locate.return_value = None, "-74.01,40.71"
            maps.settle()
            maps.settle()
            self.assertEqual((maps.home_place(), locate.call_count), ((40.71, -74.01), 2))
            maps.HOME = "2 New St"
            self.assertIsNone(maps.home_place())
            for maps.FINDER in ("google", "off"):
                maps.settle()
            self.assertEqual((maps.home_place(), locate.call_count), (None, 2))
            maps.FINDER, locate.return_value = "", None  # nobody knows it
            maps.settle()
            maps.settle()
            self.assertEqual((maps.home_place(), locate.call_count), (None, 3))

    def test_pookie_mode(self):
        self.assertEqual(app.calendar(self.db)["pookie"], app.POOKIE)
        self.assertFalse(app.POOKIE["on"])
        app.set_pookie(self.db, {"on": True, "text": " Boo ", "after": 2})
        self.assertEqual(app.calendar(self.db)["pookie"], {"on": True, "text": "Boo", "after": 2})
        self.assertTrue(app.good_setting("pookie", auth.get(self.db, "pookie")))
        for bad in (None, {}, {"on": 1, "text": "x", "after": 2}, {"on": True, "text": "x" * 201, "after": 2}, {"on": True, "text": 5, "after": 2},
                    {"on": True, "text": "x", "after": 0}, {"on": True, "text": "x", "after": True}, {"on": True, "text": "x", "after": 2, "more": 1}):
            with self.assertRaises(ValueError, msg=bad):
                app.set_pookie(self.db, bad)
        app.set_pookie(self.db, {"on": False, "text": " ", "after": 3})
        self.assertEqual(app.calendar(self.db)["pookie"], app.POOKIE)

    def test_auto_dismiss(self):
        self.trash()
        self.do((2027, 1, 13, 9), dismiss=True)
        self.assertEqual(self.on(2027, 1, 19), ("day", True, False, False, "Every Tuesday."))
        self.assertEqual(self.on(2027, 1, 20), ("week", False, False, False, "Every Tuesday."))
        self.assertTrue(self.on(2027, 1, 26)[1])
        self.do((2027, 1, 26, 9), later=True)  # moved to Wednesday, so it goes on Thursday
        self.assertEqual([self.on(2027, 1, d)[1] for d in (26, 27, 28)], [False, True, False])
        self.do((2027, 1, 28, 9), name="Bins")  # an edit after a missed one
        self.do((2027, 2, 2, 9), done=True)
        self.assertEqual([self.on(2027, 2, d)[1] for d in (2, 3, 9, 10)], [False, False, True, False])
        self.do((2027, 2, 2, 10), done=False)
        self.assertTrue(self.on(2027, 2, 2)[1])
        self.do((2027, 2, 3, 9), dismiss=False)
        self.assertEqual(self.on(2027, 2, 11)[4], "Since Tuesday.")
        self.do((2027, 2, 3, 9), dismiss=True)
        self.do((2027, 2, 3, 9), freq="day")
        self.assertFalse(app.listing(self.db)[0]["dismiss"])

    def test_part_of_the_day(self):
        for name, at in (("Dishes", None), ("Trash", "17:00"), ("Lunches", "12:00"), ("Meds", "08:00")):
            app.add(self.db, {"name": name, "freq": "day", "at": at})
        self.db.commit()
        day = date(2027, 1, 13)
        board = lambda now: [(i["name"], i["wait"]) for i in app.listing(self.db, day, now)]
        self.assertEqual(board("07:59"), [("Dishes", False), ("Meds", True), ("Lunches", True), ("Trash", True)])
        self.assertEqual(board("12:00"), [("Meds", False), ("Lunches", False), ("Dishes", False), ("Trash", True)])
        trash = app.listing(self.db, day, "08:00")[-1]
        self.assertEqual((trash["now"], trash["at"], trash["note"]), (True, "17:00", "Evening. Every day."))
        app.change(self.db, 2, {"name": "Bins", "freq": "day"}, ts(2027, 1, 13, 9))
        self.db.commit()
        self.assertEqual(app.listing(self.db, day, "08:00")[-1]["at"], "17:00")
        app.change(self.db, 2, {"at": None}, ts(2027, 1, 13, 9))
        self.db.commit()
        self.assertIn(("Bins", False), board("08:00"))
        for bad in ("7:00", "18:30", "17:00\n", 17, True, []):
            with self.assertRaises(ValueError, msg=bad):
                app.fields({"at": bad})

    def test_day_parts_match_in_the_page(self):
        page = (Path(app.__file__).parent / "index.html").read_text()
        line = next(l for l in page.splitlines() if l.startswith("const parts="))
        self.assertEqual(re.findall(r"""["'](\d\d:\d\d)["'], ?["'](\w+)["']""", line), list(app.PARTS))

    def test_a_tick_after_midnight_is_for_the_evening_before(self):
        app.add(self.db, {"name": "Lock up", "freq": "day", "at": "20:00"})
        self.db.commit()
        self.do((2027, 1, 14, 0, 20), done=True)
        self.assertEqual(self.on(2027, 1, 13)[1:], (False, True, False, "Done at 12:20 am."))
        self.assertEqual(self.on(2027, 1, 14)[1:], (True, False, False, "Night. Last done yesterday."))
        self.do((2027, 1, 14, 4, 0), done=True)
        self.assertTrue(self.on(2027, 1, 14)[2])
        self.assertFalse(app.listing(self.db, date(2027, 1, 15), "24:00")[0]["wait"])  # after midnight its time has come
        self.assertEqual(app.chore_day(datetime(2027, 1, 14, 3, 59)), date(2027, 1, 13))

    def test_time_of_a_missed_weekday_chore(self):
        self.trash()
        self.do((2027, 1, 13, 9), at="20:00")
        wait = lambda d, now: app.listing(self.db, date(2027, 1, d), now)[0]["wait"]
        self.assertEqual((wait(19, "19:59"), wait(19, "20:00"), wait(20, "09:00")), (True, False, False))
        self.do((2027, 1, 19, 20), later=True)  # moved to Wednesday, where its time counts again
        self.assertEqual((wait(20, "09:00"), wait(20, "20:00"), wait(21, "09:00")), (True, False, False))

    def test_vacation_pauses_chores_without_a_pile(self):
        self.trash()  # every Tuesday, next on the 19th
        app.set_vacation(self.db, {"on": True, "until": "2027-02-03"}, date(2027, 1, 18))
        self.assertEqual(self.on(2027, 1, 19)[1], False)
        self.assertEqual(self.on(2027, 1, 28), ("week", False, False, False, "Every Tuesday."))
        app.finish_vacation(self.db, date(2027, 2, 2))
        self.assertTrue(app.vacation(self.db))
        app.finish_vacation(self.db, date(2027, 2, 10))  # nobody looked for a week after it ended
        self.assertIsNone(app.vacation(self.db))
        self.assertEqual(self.on(2027, 2, 3), ("week", False, False, False, "Every Tuesday."))
        self.assertEqual(self.on(2027, 2, 10), ("day", True, False, False, "Since Tuesday."))

    def test_vacation_turned_on_and_off_by_hand(self):
        self.trash()
        app.set_vacation(self.db, {"on": True}, date(2027, 1, 21))  # already two days late
        self.assertFalse(self.on(2027, 1, 21)[1])
        app.set_vacation(self.db, {"on": True, "until": "2027-01-30"}, date(2027, 1, 22))
        self.assertEqual(app.vacation(self.db), {"from": "2027-01-21", "until": "2027-01-30"})
        app.set_vacation(self.db, {"on": False}, date(2027, 1, 22))
        self.assertEqual(self.on(2027, 1, 22), ("day", True, False, False, "Since Tuesday."))
        app.set_vacation(self.db, {"on": False}, date(2027, 1, 22))  # a second device
        for bad in ({}, [], {"on": 1}, {"on": True, "until": "2027-01-22"}, {"on": True, "until": "soon"}, {"on": True, "until": 5},
                    {"on": True, "until": "20270130"}):
            with self.assertRaises(ValueError, msg=bad):
                app.set_vacation(self.db, bad, date(2027, 1, 22))
        self.assertEqual(app.calendar(self.db)["vacation"], {"on": False, "until": None})

    def test_several_days(self):
        app.add(self.db, {"name": "Trash", "freq": "week", "weekdays": [6, 2, 6]}, date(2027, 1, 11))  # a Monday
        self.db.commit()
        now = lambda *days: [self.on(2027, 1, d)[1] for d in days]
        self.assertEqual(self.on(2027, 1, 11), ("week", False, False, False, "Every Wed and Sun."))
        self.assertEqual(app.listing(self.db, date(2027, 1, 11))[0]["weekdays"], [2, 6])
        self.assertEqual(now(12, 13, 14), [False, True, True])
        self.do((2027, 1, 13, 9), done=True)
        self.assertEqual(self.on(2027, 1, 13)[:3], ("day", False, True))
        self.assertEqual(self.on(2027, 1, 14), ("week", False, False, False, "Every Wed and Sun."))
        self.assertEqual(now(16, 17), [False, True])
        self.do((2027, 1, 16, 20), done=True)  # Saturday night, for Sunday
        self.assertEqual(self.on(2027, 1, 17)[1:3], (False, True))
        self.assertEqual(now(18, 20), [False, True])
        self.do((2027, 1, 16, 21), done=False)
        self.assertEqual(now(17), [True])
        self.do((2027, 1, 18, 9), done=True)  # Sunday's, a day late, and Wednesday still comes
        self.assertEqual(now(19, 20), [False, True])
        self.do((2027, 1, 20, 9), later=True)
        self.assertEqual(now(20, 21), [False, True])
        self.do((2027, 1, 21, 9), done=True)
        self.assertEqual(now(23, 24), [False, True])
        self.do((2027, 1, 24, 9), dismiss=True)
        self.assertEqual(now(24, 25, 27, 28), [True, False, True, False])
        app.set_vacation(self.db, {"on": True}, date(2027, 1, 24))
        app.set_vacation(self.db, {"on": False}, date(2027, 1, 28))
        self.assertEqual(now(28, 31), [False, True])

    def test_adding_a_day(self):
        self.trash()  # every Tuesday
        self.do((2027, 1, 18, 9), done=True)  # Monday, early for the 19th
        self.do((2027, 1, 18, 9), freq="week", weekdays=[1, 3])
        self.assertEqual([self.on(2027, 1, d)[1] for d in (19, 20, 21)], [False, False, True])
        self.do((2027, 1, 22, 9), freq="week", weekdays=[3])  # Thursday's is late and stays late
        self.assertEqual(self.on(2027, 1, 22), ("day", True, False, False, "Since Thursday."))
        self.do((2027, 1, 22, 9), freq="week", weekdays=[0])
        self.assertEqual([self.on(2027, 1, d)[1] for d in (22, 24, 25)], [False, False, True])
        self.assertEqual(app.day_names("024"), "Mon, Wed and Fri")

    def test_changing_the_weekday(self):
        self.trash()
        self.do((2027, 1, 13, 9), name="Rubbish", freq="week")
        self.assertEqual(self.on(2027, 1, 13)[4], "Every Tuesday.")
        self.do((2027, 1, 13, 9), freq="week", weekdays=[2])
        self.assertEqual(self.on(2027, 1, 13)[:2], ("day", True))
        self.do((2027, 1, 13, 9), freq="week", weekdays=None)
        self.assertEqual(self.on(2027, 1, 13), ("week", True, False, False, "Every week."))
        self.do((2027, 1, 13, 9), done=True)
        self.do((2027, 1, 13, 9), freq="week", weekdays=[2])  # already done today
        self.assertEqual(self.on(2027, 1, 13)[1:3], (False, True))
        self.do((2027, 1, 13, 9), freq="day")
        self.assertIsNone(app.listing(self.db, date(2027, 1, 13))[0]["weekdays"])

    def test_update_keeps_the_chores_of_an_older_board(self):
        self.db.execute("DROP TABLE items")
        self.db.execute("PRAGMA user_version = 0")
        self.db.execute("""CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            freq TEXT NOT NULL CHECK (freq IN ('once', 'day', 'week', 'month')), done_at INTEGER, prev_done_at INTEGER)""")
        self.db.execute("INSERT INTO items VALUES (7, 'Laundry', 'week', ?, 5)", (ts(2027, 1, 12, 9),))
        self.db.commit()
        app.init()
        app.init()
        self.assertEqual(self.on(2027, 1, 13), ("week", False, True, False, "Done Tuesday."))
        self.assertEqual(tuple(self.db.execute("SELECT * FROM items").fetchone())[:5], (7, "Laundry", "week", ts(2027, 1, 12, 9), 5))

    def test_themes_are_easy_to_read(self):
        def light(c):  # WCAG relative luminance
            c = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)] if isinstance(c, str) else c
            r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        def contrast(a, b):
            a, b = sorted((light(a), light(b)))
            return (b + 0.05) / (a + 0.05)

        def dim(ink, under):  # the page and the apps draw quiet text at 74%
            return [0.74 * int(ink[i:i + 2], 16) / 255 + 0.26 * int(under[i:i + 2], 16) / 255 for i in (1, 3, 5)]

        themes = json.loads(Path(app.__file__).with_name("themes.json").read_text())
        self.assertEqual(themes[0]["id"], "coral")  # the first is the default
        self.assertEqual(len({t["id"] for t in themes}), len(themes))
        for t in themes:
            for mode in ("light", "dark"):
                c = t[mode]
                self.assertEqual(set(c), {"bg", "ink", "card", "track", "sun", "on"})
                for under in (c["bg"], c["card"]):
                    self.assertGreaterEqual(contrast(dim(c["ink"], under), under), 4.5, (t["id"], mode, "quiet text"))
                self.assertGreaterEqual(contrast(c["on"], c["sun"]), 4.5, (t["id"], mode, "time to leave"))
                self.assertGreaterEqual(contrast(c["sun"], c["card"]), 3, (t["id"], mode, "time to leave against the card"))

    def test_http(self):
        port = self.board()
        key = {"Authorization": "Bearer " + auth.add_device(self.db, {}, "code", auth.first_account(self.db, "Sam", PASSWORD))}
        self.db.commit()

        def call(method, path="", body=None, kind="application/json"):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/items{path}", method=method,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": kind} | key)
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.load(e)

        self.assertEqual(call("POST", body={"name": "<b>Dishes</b>", "freq": "day"})[0], 200)
        self.assertTrue(call("PATCH", "/1", {"done": True})[1][0]["done"])
        self.assertEqual(call("PATCH", "/1", {"name": "Dishes"})[1][0]["name"], "Dishes")
        for bad in ({"name": " ", "freq": "day"}, {"name": "x", "freq": "yearly"}, {"name": "x"}, [], {"name": 5, "freq": "day"},
                    {"name": "x", "freq": "week", "weekdays": [True]},
                    {"name": "x", "freq": "week", "weekdays": []}, {"name": "x", "freq": "week", "weekdays": [1, 7]}, {"name": "x", "freq": "week", "weekdays": 1}):
            self.assertEqual(call("POST", body=bad)[0], 400, bad)
        self.assertEqual(call("POST", body={"name": "x", "freq": "day"}, kind="text/plain")[0], 400)
        self.assertEqual(call("PATCH", "/99", {"done": True})[0], 404)
        self.assertEqual(call("DELETE")[0], 404)
        self.assertEqual(len(call("GET")[1]), 1)
        self.assertEqual(call("DELETE", "/1"), (200, []))

        def page(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}") as r:
                return r.read()

        self.addCleanup(setattr, app, "NAME", app.NAME)
        app.NAME = "Sam & Jo"
        self.assertIn(b"<title>Sam &amp; Jo</title>", page("/"))
        for font in re.findall(r"url\((/fonts/[^)]+)", Path("index.html").read_text()):
            self.assertEqual(page(font)[:4], b"wOF2")

    def test_each_font_to_pick_is_there(self):
        page = Path(app.__file__).with_name("index.html").read_text()
        picks = re.findall(r'<label data-font="(\w*)"><input type="radio" name="font" value="(\w*)"', page)
        self.assertGreater(len(picks), 1)
        for shown, saved in picks:
            self.assertEqual(shown, saved)  # each name is written in its own font
            rule = re.search(rf'\[data-font="?{saved}"?\]{{--text:(\w+);--big:(\w+)', page)
            for family in rule.groups():
                self.assertIn(f"@font-face{{font-family:{family};", page)
        for name in re.findall(r"url\(/fonts/(\w+)-latin\.woff2", page):
            self.assertTrue(Path(app.__file__).with_name("fonts").joinpath(f"{name}-OFL.txt").exists(), name)


ICS = '''BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART:20270106T162000Z
DURATION:PT1H
SUMMARY:Dr\\, check
 up
LOCATION:12 Main St\\nTown
BEGIN:VALARM
TRIGGER:-PT15M
DURATION:PT5M
SUMMARY:alarm
END:VALARM
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270107
SUMMARY:Shots!
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=America/Chicago:20270106T090000
DTEND;TZID=America/Chicago:20270106T093000
SUMMARY:Call
END:VEVENT
BEGIN:VEVENT
DTSTART:20270106T100000Z
STATUS:CANCELLED
SUMMARY:Gone
END:VEVENT
END:VCALENDAR'''


SHARED_ICS = '''BEGIN:VEVENT
DTSTART;VALUE=DATE:20270108
SUMMARY:Payday
END:VEVENT'''


class Sync(Base):
    UID = "phone-chore-0000001"

    def sync(self, *changes, ahead=0):
        out = app.sync(self.db, {"now": time.time_ns() // 1_000_000 + ahead, "changes": [c | {"time": c["time"] + ahead} for c in changes]})
        self.db.commit()
        return out

    def made(self, minutes_ago, **change):
        return change | {"time": (time.time_ns() // 1_000_000) - minutes_ago * 60_000}

    def add(self, **body):
        return self.made(60, add={"name": "Bins", "freq": "day"} | body, uid=self.UID)

    def edit(self, minutes_ago, **body):
        return self.made(minutes_ago, change=body, uid=self.UID)

    def web(self, **body):
        app.change(self.db, self.db.execute("SELECT id FROM items").fetchone()[0], body)
        self.db.commit()

    def test_a_chore_from_a_phone_is_added_once(self):
        one = self.add()
        self.assertEqual([c["uid"] for c in self.sync(one, one)["chores"]], [self.UID])
        self.assertEqual(len(self.sync(one)["chores"]), 1)

    def test_a_tick_and_a_rename_both_survive(self):
        self.sync(self.add())
        self.web(name="Rubbish")
        chore = self.sync(self.edit(5, done=True))["chores"][0]
        self.assertEqual((chore["name"], bool(chore["done_at"])), ("Rubbish", True))

    def test_of_two_changes_to_the_same_thing_the_newer_wins(self):
        self.sync(self.add())
        self.web(name="On the board")
        self.assertEqual(self.sync(self.edit(5, name="Older"))["chores"][0]["name"], "On the board")
        newer = self.made(-0, change={"name": "Newer"}, uid=self.UID)
        newer["time"] += 1
        self.assertEqual(self.sync(newer)["chores"][0]["name"], "Newer")

    def test_a_form_that_leaves_the_name_alone_does_not_count_as_a_rename(self):
        self.sync(self.add())
        self.web(name="Bins", freq="week")
        chore = self.sync(self.edit(5, name="Rubbish", freq="month"))["chores"][0]
        self.assertEqual((chore["name"], chore["freq"]), ("Rubbish", "week"))

    def test_a_delete_wins_and_stays(self):
        one = self.add()
        self.sync(one)
        self.assertTrue(app.delete(self.db, 1))
        self.db.commit()
        out = self.sync(one, self.edit(0, name="Back again"))
        self.assertEqual((out["chores"], out["refused"]), ([], []))

    def test_a_delete_from_a_phone_wins_over_a_newer_edit(self):
        self.sync(self.add())
        self.web(name="Edited later")
        self.assertEqual(self.sync(self.made(30, delete=True, uid=self.UID))["chores"], [])

    def test_a_tick_counts_when_it_was_made_even_if_the_phones_clock_is_off(self):
        then = time.time() - 3 * 86400
        for ahead in (0, 3_600_000, -3_600_000):
            self.db.execute("DELETE FROM items")
            self.db.execute("DELETE FROM stamps")
            chore = self.sync(self.add() | {"time": int(then * 1000)}, self.edit(0, done=True) | {"time": int(then * 1000) + 1000}, ahead=ahead)["chores"][0]
            self.assertAlmostEqual(chore["done_at"], then, delta=5)

    def test_a_change_that_arrives_late_does_not_undo_a_newer_one(self):
        self.sync(self.add())
        tick, untick = self.edit(1, done=True), self.edit(1, done=False)
        untick["time"] = tick["time"] + 1
        self.sync(tick, untick)
        time.sleep(0.02)
        app.sync(self.db, {"now": time.time_ns() // 1_000_000 - 5000, "changes": [tick]})  # sent before the untick, five seconds on the way
        self.assertIsNone(self.sync()["chores"][0]["done_at"])

    def test_tick_and_untick_from_a_phone_whose_clock_is_fast(self):
        self.sync(self.add())
        chore = self.sync(self.edit(2, done=True), self.edit(1, done=False), ahead=3_600_000)["chores"][0]
        self.assertIsNone(chore["done_at"])

    def test_one_bad_change_does_not_stop_the_rest(self):
        out = self.sync(self.add(), self.edit(2, name=""), self.edit(1, shared=True, name="Half done"), self.edit(0, done=True))
        self.assertEqual([r["change"] for r in out["refused"]], [1, 2])
        self.assertEqual((out["chores"][0]["name"], bool(out["chores"][0]["done_at"])), ("Bins", True))

    def test_settings_go_along(self):
        app.set_travel(self.db, {"title": "Dentist", "minutes": 30})
        app.stamp(self.db, app.setting_name(self.db, "travel", {"title": "Dentist"}), time.time_ns() // 1_000_000)
        self.db.commit()
        out = self.sync(self.made(5, travel={"title": "Dentist", "minutes": 10}), self.made(5, travel={"title": "Gym", "minutes": 15}),
                        self.made(1, all_day={"hide": True}), self.made(1, vacation={"on": True, "until": None}))
        self.assertEqual((out["travel"], out["hide_all_day"], bool(out["vacation"])), ({"Dentist": 30, "Gym": 15}, True, True))


class Typed(unittest.TestCase):
    """What the form makes of a typed chore. Today is a Wednesday."""

    def read(self, text, now="13:00", often="once", today=date(2026, 12, 30)):
        r = typed.read(text, now, today, app.PARTS, often)
        return r and tuple(r.values())

    def test_day_and_part(self):
        for text, want in {
            "Call Steve tomorrow at noon": ("Call Steve", "once", None, "2026-12-31", "12:00"),
            "tomorrow at noon call Steve": ("call Steve", "once", None, "2026-12-31", "12:00"),
            "Tomorrow: call Steve": ("Call Steve", "once", None, "2026-12-31", None),
            "Call Steve, tommorow evening.": ("Call Steve", "once", None, "2026-12-31", "17:00"),
            "Call Steve tonight": ("Call Steve", "once", None, None, "20:00"),
            "Call Steve today": ("Call Steve", "once", None, None, None),
            "Movie friday night": ("Movie", "once", None, "2027-01-01", "20:00"),
            "Call mom wednesday": ("Call mom", "once", None, "2027-01-06", None),
            "Call mom this wednesday": ("Call mom", "once", None, None, None),
            "Call mom next monday": ("Call mom", "once", None, "2027-01-04", None),
            "Renew passport in two weeks": ("Renew passport", "once", None, "2027-01-13", None),
            "Pay rent on the 1st": ("Pay rent", "once", None, "2027-01-01", None),
            "Dentist on Friday, January 8th": ("Dentist", "once", None, "2027-01-08", None),
            "Party Feb 29": ("Party", "once", None, "2028-02-29", None),
            "Pay taxes 2027-04-15": ("Pay taxes", "once", None, "2027-04-15", None),
        }.items():
            self.assertEqual(self.read(text), want, text)

    def test_repeats(self):
        for text, want in {
            "Take pills every morning": ("Take pills", "day", None, None, "08:00"),
            "Trash every mon, wed, and fri at 5pm": ("Trash", "week", [0, 2, 4], None, "17:00"),
            "Trash on Tuesdays": ("Trash", "week", [1], None, None),
            "Every week on Monday mop the floor": ("Mop the floor", "week", [0], None, None),
            "Yoga every weekday": ("Yoga", "week", [0, 1, 2, 3, 4], None, None),
            "Vacuum weekly": ("Vacuum", "week", None, None, None),
            "Pay rent every month": ("Pay rent", "month", None, None, None),
        }.items():
            self.assertEqual(self.read(text), want, text)

    def test_exact_times_stay_in_the_name(self):
        for text, want in {
            "Call Steve at 3:30 pm tomorrow": ("Call Steve at 3:30 pm", "once", None, "2026-12-31", "12:00"),
            "Call Steve at 15:00": ("Call Steve at 15:00", None, None, None, "12:00"),
            "Write essay sat 10am": ("Write essay 10am", "once", None, "2027-01-02", "08:00"),
            "Lunch 12:30pm fri": ("Lunch 12:30pm", "once", None, "2027-01-01", "12:00"),
            "Dinner friday evening at 7": ("Dinner at 7", "once", None, "2027-01-01", "17:00"),
            "Dinner friday at 7": ("Dinner at 7", "once", None, "2027-01-01", None),  # could be either
            "Bins every day at 6am": ("Bins at 6am", "day", None, None, None),  # before the first part, so it isn't held back
            "Feed the cat every day at 8am and 8pm": ("Feed the cat at 8am and 8pm", "day", None, None, None),
        }.items():
            self.assertEqual(self.read(text), want, text)

    def test_a_time_that_is_over_means_tomorrow(self):
        self.assertEqual(self.read("Call Steve at noon"), ("Call Steve", "once", None, "2026-12-31", "12:00"))
        self.assertEqual(self.read("Call Steve in the morning"), ("Call Steve", "once", None, "2026-12-31", "08:00"))
        self.assertEqual(self.read("Call Steve at noon", now="09:00"), ("Call Steve", None, None, None, "12:00"))
        self.assertEqual(self.read("Call Steve at noon", often="day"), ("Call Steve", None, None, None, "12:00"))

    def test_leaves_other_words_alone(self):
        for text in ("Call Steve", "Tomorrow", "tomorrow at noon", "Buy Sunday paper", "Watch Monday Night Football", "Buy a night light", "Prepare for Friday", "Submit report by Friday",
                     "Pay by 5pm", "Stay until Friday", "Trash every other Monday", "Water cactus every 2 weeks", "Move Friday meeting to Monday", "Compare Monday and Tuesday",
                     "Meet on the 5th floor", "Look at 3 houses", "Work 9am-5pm", "Get out in the sun", "Plan next week's meals", "Party Feb 30", "Call Steve tomorrow and Bob on Friday",
                     "Clean gutters every year on March 5", "Read about today's news", "Write weekly report"):
            self.assertIsNone(self.read(text), text)

    def test_every_result_can_be_saved(self):
        for text in ("Call Steve tomorrow at noon", "Trash every mon and thu", "Pay rent every month", "Call Steve \0 tonight"):
            r = typed.read(text, "13:00", date(2026, 12, 30), app.PARTS)
            self.assertEqual(app.fields(r)["name"], r["name"])

    def test_long_text_is_quick(self):
        start = time.perf_counter()
        for text in ("every mon, " * 20, "at " * 70, "1 " * 100, "tom" + "m" * 197, "in the " * 30, "a, " * 70, "on mondays and " * 14):
            self.read(text[:200])
        self.assertLess(time.perf_counter() - start, 1)

    def test_after_midnight_it_is_still_yesterday(self):
        got = app.read_typed({"name": "Call Steve tomorrow", "freq": "once"}, datetime(2026, 12, 31, 1))
        self.assertEqual(got["read"]["due"], "2026-12-31")

    def test_says_it_as_the_list_will(self):
        for text, want in {"Call Steve tomorrow at noon": "Afternoon. Just once, tomorrow.", "Trash every mon and thu": "Every Mon and Thu.", "Stretch at 8am": "Morning. Just once, tomorrow.",
                           "Call Steve at 3pm": "Afternoon.", "Vacuum weekly": "Every week."}.items():
            self.assertEqual(app.read_typed({"name": text, "freq": "once"}, datetime(2026, 12, 30, 9))["read"]["note"], want, text)
        self.assertEqual(app.read_typed({"name": "Call Steve"}), {"read": None})


class Cases(unittest.TestCase):
    """check/cases.py, which a copy of the rules in another language is checked against."""

    def test_they_hold_every_kind_of_answer(self):
        clock, out = app.CLOCK, cases.build()
        steps = [s for c in out["chores"] for s in c["steps"]]
        items = [i for s in steps for i in s["list"]]
        self.assertEqual({i["group"] for i in items}, {"day", "week", "month", "ahead"})
        for flag in ("done", "now", "later", "wait", "shared", "dismiss"):
            self.assertEqual({i[flag] for i in items}, {True, False}, flag)
        self.assertIn("missing", [s.get("error") for s in steps])
        self.assertTrue(any(w["read"] for w in out["typed"]))
        self.assertEqual(app.CLOCK, clock)
        self.assertEqual(json.loads(json.dumps(out)), json.loads(json.dumps(cases.build())))  # the same every time


class Backups(Base):
    def setUp(self):
        super().setUp()
        app.add(self.db, {"name": "Dishes", "freq": "day"})
        auth.put(self.db, "google_key", "k" * 39)
        app.load_settings(self.db)
        auth.put(self.db, "sso", "null")
        auth.add_device(self.db, {}, "password", auth.first_account(self.db, "Sam", PASSWORD))
        self.db.commit()
        self.folder = os.path.join(self.dir.name, "backups")

    def names(self, path=None):
        with contextlib.closing(app.connect(path)) as db:
            return [r["name"] for r in db.execute("SELECT name FROM items ORDER BY id")]

    def copies(self):
        return sorted(Path(self.dir.name, "copies").glob("*.db"))

    def test_a_failed_update_puts_everything_back(self):
        real = app.tables

        def breaks(db):
            db.execute("DELETE FROM items")
            db.execute("ALTER TABLE items ADD COLUMN new TEXT")
            raise sqlite3.OperationalError("disk full")

        with mock.patch.object(app, "SCHEMA", app.SCHEMA + 1):
            with mock.patch.object(app, "tables", breaks), contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertRaises(sqlite3.OperationalError, app.init)
            self.assertIn("as it was before", said.getvalue())
            self.assertEqual(self.names(self.copies()[-1]), ["Dishes"])
            with contextlib.closing(app.connect()) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], app.SCHEMA - 1)
                self.assertNotIn("new", [c["name"] for c in db.execute("PRAGMA table_info(items)")])
            self.assertEqual(self.names(), ["Dishes"])
            app.init()  # and the next try works
            self.assertEqual((self.names(), app.tables), (["Dishes"], real))
        with self.assertRaisesRegex(ValueError, "newer version"):
            app.init()  # an older version doesn't touch newer data
        for _ in range(5):
            backup.keep(app.DB)
        self.assertEqual(len(self.copies()), 3)
        for old in self.copies():
            old.rename(old.with_name("2999" + old.name[4:]))  # made when the clock was wrong
        newest = backup.keep(app.DB)
        self.assertEqual((newest.exists(), len(self.copies())), (True, 3))
        with mock.patch.object(backup, "NEW", backup.NEW), mock.patch.object(backup.sqlite3, "connect", side_effect=OSError("disk full")):
            self.assertRaises(OSError, backup.keep, app.DB)
        self.assertEqual((newest.exists(), len(self.copies())), (True, 3))  # a failed one pushes out nothing
        self.assertEqual(os.stat(self.copies()[0]).st_mode & 0o777, 0o600)

    def test_restoring_on_another_computer(self):
        self.assertIsNone(backup.run(self.db, app.DB))
        (name,) = backup.files(app.DB)
        saved = Path(self.folder, name)
        self.assertEqual(os.stat(saved).st_mode & 0o777, 0o600)
        secret = auth.owner(self.db)["password"].encode()
        self.assertNotIn(secret, saved.read_bytes())
        self.assertIn(b"k" * 39, saved.read_bytes())
        elsewhere = os.path.join(self.dir.name, "other", "t.db")
        os.mkdir(os.path.dirname(elsewhere))
        with mock.patch.object(app, "DB", elsewhere):
            app.init()
            with contextlib.closing(app.connect()) as db:
                db.person = auth.first_account(db, "Jo", "the other password")
                auth.add_device(db, {}, "password", db.person)
                app.add(db, {"name": "Old", "freq": "day"})
                db.commit()
                own = tuple(auth.owner(db))
                caldav.got[1, 1] = {}
                app.restore(db, saved, lambda: db.execute("BEGIN IMMEDIATE"))
                self.assertEqual((self.names(), maps.GOOGLE_KEY, caldav.got), (["Dishes"], "k" * 39, {}))
                self.assertEqual((tuple(auth.owner(db)), db.execute("SELECT count(*) FROM devices").fetchone()[0]), (own, 1))
                (before,) = Path(self.dir.name, "other", "copies").glob("*.db")
                self.assertEqual(self.names(before), ["Old"])  # a way back
        app.load_settings(self.db)

    def test_a_bad_file_changes_nothing(self):
        bad = Path(self.dir.name, "bad.db")
        good = Path(self.dir.name, "good.db")
        backup.make(app.DB, good)

        def altered(*statements):
            bad.unlink(missing_ok=True)
            backup.copy(good, bad)
            with contextlib.closing(sqlite3.connect(bad)) as db, db:
                for statement in statements:
                    db.execute(statement)

        files = [lambda: bad.write_bytes(b"hello"), lambda: bad.write_bytes(b""), lambda: bad.write_bytes(good.read_bytes()[:5000]),
                 lambda: altered("DROP TABLE items"), lambda: altered("DROP TABLE travel"), lambda: altered("UPDATE items SET due = 'x', days = '1'"),
                 lambda: altered(f"PRAGMA user_version = {app.SCHEMA + 1}")]
        setting = lambda name, value: lambda: altered(f"INSERT OR REPLACE INTO settings VALUES (0, '{name}', {value})")
        item = lambda change: lambda: altered("UPDATE items SET " + change)
        files += [
                  item("name = x'00ff'"), item("name = ''"), item("id = 9223372036854775807"), item("due = '2020-01-01', days = '', freq = 'week'"), item("done_at = 'x'"),
                  item("done_at = 99999999999999"), item("dismiss = 7"), item("skips = -1"), item("at = '09:00'"), item("later = 'soon'"),
                  lambda: altered("INSERT INTO travel VALUES (1, 'x', 'y')"), lambda: altered("INSERT INTO travel VALUES (2, 'x', 5)"), item("account = 2"), item("shared = 2"),
                  lambda: altered("DELETE FROM accounts"), lambda: altered("INSERT INTO accounts (name, password) VALUES (' ', '')"),
                  lambda: altered("INSERT INTO accounts (name, password) VALUES ('sam', '')"), lambda: altered("INSERT INTO accounts (id, name, password) VALUES (-1, 'x', '')"),
                  lambda: altered("CREATE TRIGGER t AFTER INSERT ON items BEGIN DELETE FROM settings; END"), lambda: altered("CREATE TABLE extra (a)"),
                  lambda: altered("DROP TABLE items", "CREATE VIEW items AS WITH RECURSIVE n(id) AS (SELECT 1 UNION ALL SELECT id + 1 FROM n) SELECT id, 'x' name, 'day' freq FROM n"),
                  lambda: altered("ALTER TABLE items ADD COLUMN big TEXT GENERATED ALWAYS AS (hex(zeroblob(9999999))) VIRTUAL")]
        for n, write in enumerate(files):
            write()
            with self.assertRaises(ValueError, msg=n):
                app.restore(self.db, bad, lambda: self.db.execute("BEGIN IMMEDIATE"))
            self.assertEqual((self.names(), maps.GOOGLE_KEY), (["Dishes"], "k" * 39), n)
        self.assertEqual(list(Path(self.dir.name).glob(backup.WORK + "*")), [])
        items = ", ".join(f"c{n} UNIQUE" for n in range(120))
        for n, slow in enumerate((lambda: altered("DROP TABLE items", f"CREATE TABLE items ({items})", "DROP TABLE settings",
                                                  "CREATE VIEW settings AS WITH RECURSIVE n(name) AS (SELECT 1 UNION ALL SELECT name + 1 FROM n) SELECT name, 1 value FROM n"),
                                  lambda: altered("DROP TABLE travel", "CREATE TABLE travel (title TEXT PRIMARY KEY, minutes INTEGER, x TEXT CHECK (length(hex(zeroblob(200000000))) > 0))",
                                                  "INSERT INTO travel VALUES ('x', 'bad', 'y')"),
                                  lambda: altered("DROP TABLE travel", f"CREATE TABLE travel (title TEXT PRIMARY KEY, minutes INTEGER NOT NULL DEFAULT '{'x' * 90000}')",
                                                  "INSERT INTO travel (title) WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5000) SELECT i FROM n"),
                                  lambda: altered("DROP TABLE drives", f"CREATE TABLE drives (home, x GENERATED ALWAYS AS (instr('{'a' * 200000}', '{'a' * 99999}b')) NOT NULL)",
                                                  "INSERT INTO drives (home) VALUES (1), (2), (3)"))):
            slow()
            start = time.monotonic()
            self.assertRaises(ValueError, app.restore, self.db, bad, lambda: self.db.execute("BEGIN IMMEDIATE"))
            self.assertLess(time.monotonic() - start, 5, n)

    def test_a_setting_that_looks_wrong_is_left_out(self):
        good, bad = Path(self.dir.name, "good.db"), Path(self.dir.name, "bad.db")
        backup.make(app.DB, good)
        cases = [("backup", '{"every":"day","at":"03:00","keep":0}'), ("backup", "[1]"), ("backup", '{"at":"x"}'), ("vacation", '{"from":"2020-01-01","until":5}'),
                 ("home", b"\xff"), ("clock", "13"), ("zone", "Nowhere"), ("finder", "http://127.0.0.1:1/cgi?reboot=1&"), ("router", "file:///etc"), ("finder", "http://[x"), ("router", "google"),
                 ("whose", "[]"), ("last_id", "x"), ("hide_all_day", "no"), ("family", "no"), ("pookie", '{"on":true}'), ("tv", '{"night":"sun"}'), ("artfeeds", '[{"id":1,"url":"file:///x","name":"x"}]'), ("artfeeds", '[{"id":1,"url":"https://x.example"}]'), ("webcals", "{"), ("webcals", "[1]"), ("webcals", '[{"id":"<b>","url":"https://x.example","name":"x"}]'),
                 ("webcals", '[{"id":1,"url":"http:///x","name":"x"}]'), ("webcals", '[{"id":1,"url":"file:///x","name":"x"}]')]
        for name, value in cases:
            bad.unlink(missing_ok=True)
            backup.copy(good, bad)
            with contextlib.closing(sqlite3.connect(bad)) as db, db:
                db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?, ?)", (int(name in auth.OWN), name, value))
            self.assertEqual(app.restore(self.db, bad, lambda: app.hold(self.db))["left_out"], [name], value)
            self.assertIsNone(auth.get(self.db, name))
        self.assertEqual((self.names(), maps.GOOGLE_KEY), (["Dishes"], "k" * 39))

    def test_good_backups_are_not_refused(self):
        saved = Path(self.dir.name, "saved.db")
        self.db.execute("INSERT INTO drives VALUES ('New York', 'Los Angeles', 2700)")
        auth.put(self.db, "finder", "http://maps.no-such-host.invalid:8080/nominatim")  # restored somewhere else, or while the home's names don't work
        auth.put(self.db, "accounts", json.dumps([{"id": 1, "url": "https://caldav.example.org/", "home": "https://dav.example.org/", "user": "u", "password": "p"}]))
        auth.put(self.db, "webcals", json.dumps([{"id": n, "url": f"https://x.example/{n}", "name": "x"} for n in range(1, 22)]))
        self.db.commit()
        backup.make(app.DB, saved)
        with contextlib.closing(sqlite3.connect(saved)) as db, db:
            db.execute("ANALYZE")
        self.assertEqual(app.restore(self.db, saved, lambda: app.hold(self.db)), {"servers": ["caldav.example.org", "maps.no-such-host.invalid", "x.example"], "left_out": [], "new_people": []})
        with contextlib.closing(sqlite3.connect(saved)) as db:
            db.execute(f"PRAGMA user_version = {app.SCHEMA + 1}")
        with self.assertRaisesRegex(ValueError, "newer version"):  # and not "damaged", or someone may throw it away
            app.restore(self.db, saved, lambda: app.hold(self.db))

    def test_restore_keeps_sign_in_and_names_the_servers(self):
        saved = Path(self.dir.name, "saved.db")
        app.add(self.db, {"name": "Trash", "freq": "week", "weekdays": [1]})
        app.set_vacation(self.db, {"on": True, "until": None})
        backup.set_schedule(self.db, {"every": "week", "at": "04:00", "keep": 3})
        auth.put(self.db, "accounts", json.dumps([{"id": 4, "url": "https://caldav.icloud.com/", "home": "https://p1-caldav.icloud.com:443/x/", "user": "u", "password": "p"}]))
        auth.put(self.db, "finder", "https://maps.example")
        auth.put(self.db, "router", "off")
        self.db.commit()
        backup.make(app.DB, saved)
        with contextlib.closing(sqlite3.connect(saved)) as db, db:
            for name in backup.LOCAL + ("PASSWORD", "unknown"):
                db.execute("INSERT INTO settings VALUES (?, ?, 'planted')", (int(name in auth.OWN), name))
            db.execute("INSERT INTO devices (key, name, look, via, seen) VALUES ('planted', 'x', 0, 'code', 9999999999)")
        before = [auth.get(self.db, n) for n in backup.LOCAL]
        self.db.execute("INSERT INTO items (id, name, freq) VALUES (900000000000000000, 'x', 'day')")
        self.db.commit()
        self.assertEqual(app.restore(self.db, saved, lambda: app.hold(self.db))["servers"], ["caldav.icloud.com", "maps.example"])
        self.assertEqual([auth.get(self.db, n) for n in backup.LOCAL], before)
        self.assertEqual(self.db.execute("SELECT count(*) FROM devices WHERE key = 'planted'").fetchone()[0], 0)
        self.assertEqual([auth.get(self.db, n) for n in ("PASSWORD", "unknown")], [None, None])
        self.assertEqual((backup.schedule(self.db)["keep"], self.names()), (3, ["Dishes", "Trash"]))
        app.add(self.db, {"name": "Next", "freq": "day"})
        self.assertEqual(self.db.execute("SELECT max(id) FROM items").fetchone()[0], 3)  # a huge number doesn't stay behind

    def test_restore_is_undone_when_saving_fails(self):
        saved = Path(self.dir.name, "saved.db")
        backup.make(app.DB, saved)
        app.save_settings(self.db, {"clock": "24"})

        class Fails:
            def __getattr__(me, name):
                if name == "commit":
                    raise sqlite3.OperationalError("database is locked")
                return getattr(self.db, name)

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(ValueError):
            app.restore(Fails(), saved, lambda: app.hold(self.db))
        self.addCleanup(setattr, app, "CLOCK", "12")
        self.assertEqual((app.CLOCK, auth.get(self.db, "clock")), ("24", "24"))

    def test_others_who_can_write_to_the_backup_folder(self):
        drive = Path(self.dir.name, "drive")
        drive.mkdir()
        victim = Path(self.dir.name, "victim")
        victim.write_text("mine")
        with mock.patch.dict(os.environ, BACKUP_PATH=str(drive)), contextlib.redirect_stderr(io.StringIO()):
            for plant in (lambda m: m.symlink_to(victim), os.mkfifo, Path.touch):  # the last is what a power cut leaves behind
                (drive / backup.MARK).unlink(missing_ok=True)
                plant(drive / backup.MARK)
                if backup.state(self.db)["mark"]:
                    self.assertIn("isn't the one", backup.run(self.db, app.DB))
                self.assertIsNone(backup.run(self.db, app.DB, by_hand=True))
                self.assertEqual(len((drive / backup.MARK).read_text()), 32)
                for f in backup.files(app.DB):
                    (drive / f).unlink()
            (drive / backup.MARK).write_bytes(b"\xff" * 999)
            backup.run(self.db, app.DB, by_hand=True)
            (drive / backup.MARK).unlink()
            backup.set_schedule(self.db, {"every": "day", "at": "03:00", "keep": 1})
            (drive / "wallminder-old.part").mkdir()
            os.utime(drive / "wallminder-old.part", (1, 1))
            for n in range(3):
                (drive / f"wallminder-9999-01-0{n + 1}-000000.db").touch()
            self.assertIsNone(backup.run(self.db, app.DB, by_hand=True))
            self.assertEqual(len([f for f in backup.files(app.DB) if "9999" not in f]), 1)  # the new one is still there
            name = "wallminder-2020-01-01-000000.db"
            (drive / name).symlink_to(victim)
            self.assertRaises(KeyError, backup.contents, app.DB, name)
            (drive / name).unlink()
            os.mkfifo(drive / name)
            self.assertRaises(KeyError, backup.contents, app.DB, name)
            target = drive / "wallminder-2021-01-01-000000.db"
            with mock.patch.object(backup.secrets, "token_hex", return_value="guessed"):
                Path(f"{target}.guessed.part").symlink_to(victim)
                self.assertRaises(OSError, backup.make, app.DB, target)
        self.assertEqual(victim.read_text(), "mine")

    def test_leftovers_are_cleared(self):
        work = Path(self.dir.name, backup.WORK + "x")
        work.mkdir()
        (work / "new.db").touch()
        backup.tidy(app.DB)
        self.assertFalse(work.exists())
        self.assertEqual(self.names(), ["Dishes"])

    def test_when_a_backup_is_due(self):
        at = lambda *a: datetime(2027, 1, *a)  # the 10th is a Sunday
        s = {"from": at(12, 3, 0).timestamp(), "tried": 0}
        daily, weekly = backup.SCHEDULE, backup.SCHEDULE | {"every": "week"}
        for plan, now, want in ((daily, at(12, 23), False), (daily, at(13, 2, 59), False), (daily, at(13, 3), True), (daily, at(20, 1), True),
                                (weekly, at(16, 23), False), (weekly, at(17, 2, 59), False), (weekly, at(17, 3), True), (weekly, at(20, 9), True),
                                (daily | {"every": "off"}, at(20, 1), False)):
            self.assertEqual(backup.due(plan, s, now), want, (plan["every"], now))
        self.assertFalse(backup.due(daily, s | {"tried": at(13, 3, 0).timestamp()}, at(13, 3, 59)))  # it just failed
        self.assertTrue(backup.due(daily, s | {"tried": at(13, 3, 0).timestamp()}, at(13, 4)))

    def test_schedule(self):
        backup.check(self.db, app.DB)
        self.assertEqual(backup.files(app.DB), [])  # a new board waits for its first planned time
        backup.set_schedule(self.db, {"every": "day", "at": "03:00", "keep": 2})
        self.db.commit()
        for n in range(3):
            auth.put(self.db, "backup_state", json.dumps(backup.state(self.db) | {"from": 0, "tried": 0}))
            self.db.commit()
            with mock.patch.object(backup, "datetime", wraps=datetime) as clock:
                clock.now.return_value = datetime.now() + timedelta(seconds=n)
                backup.check(self.db, app.DB)
        Path(self.folder, "holiday.db").touch()  # not ours, so it stays
        self.assertEqual(len(backup.files(app.DB)), 2)
        self.assertEqual(len(list(Path(self.folder).glob("*.db"))), 3)
        backup.check(self.db, app.DB)  # nothing is due
        self.assertEqual(len(backup.files(app.DB)), 2)
        for bad in ([], {"every": "hour", "at": "03:00", "keep": 7}, {"every": "day", "at": "24:00", "keep": 7}, {"every": "day", "at": "03:00", "keep": 0},
                    {"every": "day", "at": "03:00", "keep": True}):
            self.assertRaises(ValueError, backup.set_schedule, self.db, bad)

    def test_a_missing_drive_is_noticed(self):
        drive = Path(self.dir.name, "drive")
        with mock.patch.dict(os.environ, BACKUP_PATH=str(drive)), contextlib.redirect_stderr(io.StringIO()):
            self.assertIn("drive", backup.run(self.db, app.DB))
            self.assertTrue(app.calendar(self.db)["backup_failed"])
            self.assertFalse(drive.exists())
            drive.mkdir()
            self.assertIsNone(backup.run(self.db, app.DB))
            self.assertFalse(app.calendar(self.db)["backup_failed"])
            drive.rename(drive.with_name("unplugged"))
            drive.mkdir()  # what is left behind when a drive is taken out looks like an empty folder
            self.assertIn("isn't the one", backup.run(self.db, app.DB))
            self.assertEqual(backup.files(app.DB), [])
            self.assertIsNone(backup.run(self.db, app.DB, by_hand=True))  # a new drive, on purpose
            self.assertIsNone(backup.run(self.db, app.DB))
            with mock.patch.object(backup.filecmp, "cmp", return_value=False):
                self.assertIn("read back", backup.run(self.db, app.DB))
            self.assertEqual([f.name for f in drive.iterdir() if "part" in f.name], [])


class FakeFastmail(BaseHTTPRequestHandler):
    seen = []

    def answer(self):
        sent = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.seen.append((self.command, self.path, self.headers["Authorization"], sent))
        if self.command == "PROPFIND":
            r = "".join(f"<response><href>/dav/x/{n}/</href><propstat><prop><displayname>Cal {n}</displayname><resourcetype><collection/>{k}</resourcetype></prop></propstat></response>"
                        for n, k in (("home", ""), ("one", "<c:calendar/>"), ("two", "<c:calendar/><s:shared/>"), ("Inbox", "<c:schedule-inbox/>")))
        else:
            text = SHARED_ICS if "two" in self.path else ICS
            r = f"<response><propstat><prop><c:calendar-data>{text}</c:calendar-data></prop></propstat></response>"
        data = f'<multistatus xmlns="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:s="http://calendarserver.org/ns/">{r}</multistatus>'.encode()
        self.send_response(207)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_PROPFIND = do_REPORT = answer

    def log_message(self, *a):
        pass


class Calendar(Base):
    def test_fetch(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeFastmail)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.account()
        with mock.patch.object(caldav, "FASTMAIL", f"http://127.0.0.1:{srv.server_port}"):
            app.load_settings(self.db)
        with mock.patch.object(ics, "window", lambda: (ts(2027, 1, 6) * 1000, ts(2027, 1, 14) * 1000)):
            caldav.refresh()
        self.assertEqual(caldav.combined(1)[0], "ok")
        call, dr, shots, payday = caldav.combined(1)[1]
        self.assertEqual((call["title"], call["end"] - call["start"]), ("Call", 1800_000))
        self.assertEqual(call["start"], int(datetime.fromisoformat("2027-01-06T15:00:00+00:00").timestamp() * 1000))
        self.assertEqual((dr["title"], dr["location"], dr["address"], dr["end"] - dr["start"]),
                         ("Dr, checkup", "12 Main St", "12 Main St, Town", 3600_000))
        self.assertEqual((shots["all_day"], shots["start"]), (True, ts(2027, 1, 7) * 1000))
        self.assertEqual([e["shared"] for e in (call, dr, shots, payday)], ["", "", "", "Cal two"])
        self.assertEqual([s[1] for s in FakeFastmail.seen], ["/dav/calendars/user/me@example.com/", "/dav/x/one/", "/dav/x/two/"])
        self.assertEqual(FakeFastmail.seen[0][2], "Basic " + base64.b64encode(b"me@example.com:pw").decode())
        self.assertIn("<c:expand start=", FakeFastmail.seen[1][3])

        app.set_travel(self.db, {"title": "Call", "minutes": 20})
        self.assertEqual([e["manual"] for e in app.calendar(self.db)["events"]], [20, None, None, None])
        app.set_travel(self.db, {"title": "Call", "minutes": None})
        self.assertEqual([e["manual"] for e in app.calendar(self.db)["events"]], [None] * 4)

        maps.HOME = "1 Home St"
        self.addCleanup(setattr, maps, "HOME", "")
        self.db.execute("INSERT INTO drives VALUES ('1 Home St', '12 Main St, Town', 25), ('old home', '12 Main St, Town', 99)")
        self.assertEqual([e["auto"] for e in app.calendar(self.db)["events"]], [None, 25, None, None])
        for bad in ({"title": "Call", "minutes": -1}, {"title": "Call", "minutes": True}, {"title": 5, "minutes": 5}, []):
            self.assertRaises(ValueError, app.set_travel, self.db, bad)

        self.db.commit()
        app.change_accounts(self.db, {"calendar": "0|/dav/x/two/", "mine": True})
        self.assertEqual([e["shared"] for e in caldav.combined(1)[1]], [""] * 4)
        app.change_accounts(self.db, {"calendar": "0|/dav/x/one/", "mine": False})
        self.assertEqual([e["shared"] for e in caldav.combined(1)[1]], ["Cal one"] * 3 + [""])
        caldav.accounts[0]["url"] = caldav.accounts[0]["home"] = "http://127.0.0.1:1/"  # unreachable: keep what we had
        with contextlib.redirect_stderr(io.StringIO()):
            caldav.refresh()
        self.assertEqual((caldav.combined(1)[0], len(caldav.combined(1)[1])), ("error", 4))

    def test_checking_survives_any_error(self):
        self.addCleanup(setattr, app, "check", app.check)
        self.account()
        caldav.cache.update(checked=None, failed=False)
        self.addCleanup(caldav.cache.update, checked=None, failed=False)
        tries = []

        def check():
            tries.append(caldav.combined(1)[0])
            app.wake.set()  # skip the 5 minute wait
            if len(tries) == 2:  # the loop came round again after the crash
                raise SystemExit
            raise OSError("disk full")

        app.check = check
        self.assertRaises(SystemExit, app.keep_fresh)
        self.assertEqual(tries, ["ok", "error"])
        self.assertTrue(caldav.cache["checked"])


class OtherServer(BaseHTTPRequestHandler):
    """Behaves like iCloud: calendars are found step by step, a reminder list looks like one, and repeats are left to the board."""

    def answer(self):
        me = self.server
        self.rfile.read(int(self.headers["Content-Length"]))
        me.seen.append((self.command, self.path))
        if self.headers["Authorization"] != "Basic " + base64.b64encode(b"jo@example.com:app-pw").decode():
            return self.say(401, "")
        if self.path in me.moved:
            return self.say(301, "", me.moved[self.path])
        prop = {"/dav/": "<current-user-principal><href>/me/</href></current-user-principal>",
                "/me/": "<c:calendar-home-set><href>/me/cals/</href></c:calendar-home-set>"}.get(self.path)
        if prop:
            return self.say(207, f"<response><href>{self.path}</href><propstat><prop>{prop}</prop></propstat></response>")
        if self.path == "/me/cals/":
            return self.say(207, "".join(
                f"<response><href>/me/cals/{n}/</href><propstat><prop><displayname>{n}</displayname><resourcetype><collection/><c:calendar/></resourcetype>"
                f'<c:supported-calendar-component-set><c:comp name="{c}"/></c:supported-calendar-component-set></prop></propstat></response>'
                for n, c in (("Home", "VEVENT"), ("Reminders", "VTODO"))))
        if self.path == "/me/cals/Home/":
            return self.say(207, f"<response><propstat><prop><c:calendar-data>{me.text}</c:calendar-data></prop></propstat></response>")
        self.say(404, "")

    def say(self, status, inside, location=None):
        data = f'<multistatus xmlns="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">{inside}</multistatus>'.encode()
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_PROPFIND = do_REPORT = answer

    def log_message(self, *a):
        pass


class Accounts(Base):
    def setUp(self):
        super().setUp()
        self.srv = srv = ThreadingHTTPServer(("127.0.0.1", 0), OtherServer)
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        first = date.today() - timedelta(70)
        srv.seen, srv.moved, srv.text = [], {"/.well-known/caldav": "/dav/"}, (
            "BEGIN:VCALENDAR\nBEGIN:VTIMEZONE\nBEGIN:STANDARD\nRRULE:FREQ=YEARLY\nEND:STANDARD\nEND:VTIMEZONE\n"
            f"BEGIN:VEVENT\nUID:a\nSUMMARY:Choir\nDTSTART;TZID=W. Europe Standard Time:{first:%Y%m%d}T120000\nDURATION:PT1H\nRRULE:FREQ=WEEKLY\nEND:VEVENT\nEND:VCALENDAR")
        self.body = {"kind": "other", "url": f"http://127.0.0.1:{srv.server_port}", "user": "jo@example.com", "password": " app-pw "}

    def test_finding_calendars_and_working_out_repeats(self):
        app.change_accounts(self.db, self.body)
        (account,) = app.settings(self.db)["accounts"]
        self.assertEqual((account["user"], account["ok"], account["skipped"], account["env"]), ("jo@example.com", True, 0, False))
        self.assertEqual(account["calendars"], [{"key": "1|/me/cals/Home/", "name": "Home", "mine": True}])  # no reminders
        self.assertNotIn("app-pw", json.dumps(app.settings(self.db)))
        events = app.calendar(self.db)["events"]  # there at once
        self.assertEqual([e["title"] for e in events], ["Choir"] * (2 if date.today().weekday() == (date.today() - timedelta(70)).weekday() and len(events) == 2 else 1))
        when = datetime.fromtimestamp(events[0]["start"] / 1000, ZoneInfo("Europe/Berlin"))
        self.assertEqual((when.hour, when.weekday()), (12, date.today().weekday()))
        app.change_accounts(self.db, {"calendar": "1|/me/cals/Home/", "mine": False})
        self.assertEqual({e["shared"] for e in app.calendar(self.db)["events"]}, {"Home"})
        app.init()  # a restart
        self.assertEqual(app.calendar(self.db)["events"][0]["shared"], "Home")
        app.change_accounts(self.db, {"remove": 1})
        self.assertEqual((app.calendar(self.db)["events"], app.calendar(self.db)["state"], caldav.whose), ([], "off", {1: {}}))

    def test_two_accounts(self):
        self.account([{"title": "Mine", "start": 1, "end": 2, "address": "", "location": "", "shared": "", "all_day": False}])
        app.change_accounts(self.db, self.body)
        self.assertEqual({e["title"] for e in app.calendar(self.db)["events"]}, {"Mine", "Choir"})
        self.assertRaises(ValueError, app.change_accounts, self.db, self.body)  # already here
        app.change_accounts(self.db, {"remove": 0})  # set in .env, so it stays
        self.assertEqual(len(caldav.accounts), 2)

    def test_what_is_refused(self):
        with self.assertRaisesRegex(ValueError, "app password"):
            app.change_accounts(self.db, self.body | {"password": "wrong"})
        for bad in ({"kind": "x"}, {"user": ""}, {"password": ""}, {"url": "http://8.8.8.8/"}, {"url": "ftp://x/"}, {"url": "http://127.0.0.1:1/"}, {"user": 5}, {"user": "a:b"},
                    {"url": "https://me:s3cretpw@host/"}, {"url": "http://127.0.0.1:x/"}):
            self.assertRaises(ValueError, app.change_accounts, self.db, self.body | bad)
        for bad in ([], {}, {"calendar": "9|/x/", "mine": True}, {"remove": "1"}):
            self.assertRaises(ValueError, app.change_accounts, self.db, bad)
        self.assertEqual(app.settings(self.db)["accounts"], [])

    def test_changes_at_the_same_time(self):
        app.change_accounts(self.db, self.body)
        real = caldav.fetch

        def slow(account):
            caldav.fetch = real
            with contextlib.closing(app.connect()) as other:  # meanwhile, someone removes the first one
                other.person = 1
                app.change_accounts(other, {"remove": 1})
            return real(account)

        self.addCleanup(setattr, caldav, "fetch", real)
        caldav.fetch = slow
        app.change_accounts(self.db, self.body | {"url": self.body["url"].replace("127.0.0.1", "localhost")})
        self.assertEqual([(a["id"], a["server"]) for a in app.settings(self.db)["accounts"]], [(2, "localhost")])  # a new number, and the first stays gone

    def test_one_odd_event_does_not_hide_the_others(self):
        self.srv.text += "\nBEGIN:VEVENT\nUID:z\nSUMMARY:Odd\nDTSTART;TZID=Nope/Zone:20270101T100000\nEND:VEVENT"
        app.change_accounts(self.db, self.body)
        (account,) = app.settings(self.db)["accounts"]
        self.assertEqual((account["ok"], account["skipped"]), (True, 1))
        self.assertIn("Choir", [e["title"] for e in app.calendar(self.db)["events"]])
        self.srv.text = f"<![CDATA[BEGIN:VEVENT\nSUMMARY:Outlook\nX-ALT-DESC:<!DOCTYPE HTML PUBLIC>\nDTSTART:{date.today():%Y%m%d}T235900\nEND:VEVENT]]>"
        caldav.refresh()
        self.assertEqual((caldav.combined(1)[0], [e["title"] for e in caldav.combined(1)[1]]), ("ok", ["Outlook"]))
        for real in ('<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>', '<!-- <x> --><!DOCTYPE x><x/>'):
            self.assertRaises(ValueError, caldav.tree, real.encode())
            self.assertRaises(ValueError, caldav.tree, real.encode("utf-16"))

    def test_password_stays_with_its_company(self):
        icloud = "https://caldav.icloud.com/"
        for shared in (("https://evil.duckdns.org/", "https://mynas.duckdns.org/"), ("https://evil.co.uk/", "https://cloud.example.co.uk/")):
            self.assertRaises(ValueError, caldav.check_same, *shared)
        for url, first in (("https://p67-caldav.icloud.com:443/1/", icloud), ("https://caldav.icloud.com:443/x", icloud), ("https://cloud.home/x", "http://cloud.home/")):
            caldav.check_same(url, first)
        for url, first in (("https://evil.example/", icloud), ("https://evilicloud.com/", icloud), ("http://p67-caldav.icloud.com/", icloud), ("http://caldav.icloud.com/", icloud),
                           ("https://9.0.0.1/", "https://8.0.0.1/"), ("https://caldav.icloud.com:444/", icloud), ("https://other.com/", "https://cloud.com/")):
            self.assertRaises(ValueError, caldav.check_same, url, first)
        self.srv.moved["/.well-known/caldav"] = "http://localhost:1/"
        self.assertRaises(ValueError, app.change_accounts, self.db, self.body)


class AllDay(Base):
    def test_hiding_all_day_events(self):
        event = {"title": "Payday", "start": 1, "end": 2, "address": "", "location": "", "shared": "Sam", "all_day": True}
        self.account([event, event | {"title": "Call", "all_day": False}])
        seen = lambda: ([e["title"] for e in app.calendar(self.db)["events"]], app.calendar(self.db)["hide_all_day"])
        self.assertEqual(seen(), (["Call", "Payday"], False))
        app.set_all_day(self.db, {"hide": True})
        app.set_all_day(self.db, {"hide": True})  # a second device
        self.assertEqual(seen(), (["Call"], True))
        app.set_all_day(self.db, {"hide": False})
        self.assertEqual(seen(), (["Call", "Payday"], False))
        for bad in ({}, [], {"hide": 1}):
            self.assertRaises(ValueError, app.set_all_day, self.db, bad)


class WebCalendar(Base):
    def days(self, rule, start, end, count=99):
        return [f"{d:%m%d}" for d in ics.repeats(dict(p.split("=") for p in rule.split(";")), date(*start), date(*end))][:count]

    def test_repeats(self):  # mostly the examples in RFC 5545, section 3.8.5.3
        for rule, start, end, want in (
            ("FREQ=DAILY;INTERVAL=2", (1997, 9, 2), (1997, 9, 9), "0902 0904 0906 0908"),
            ("FREQ=DAILY;COUNT=3", (1997, 9, 2), (1998, 1, 1), "0902 0903 0904"),
            ("FREQ=DAILY;BYDAY=MO,TU,WE,TH,FR", (2027, 1, 1), (2027, 1, 5), "0101 0104 0105"),
            ("FREQ=WEEKLY", (1997, 9, 2), (1997, 9, 20), "0902 0909 0916"),
            ("FREQ=WEEKLY;INTERVAL=2;WKST=SU;BYDAY=MO,WE,FR", (1997, 9, 1), (1997, 9, 30), "0901 0903 0905 0915 0917 0919 0929"),
            ("FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=MO", (1997, 8, 5), (1998, 1, 1), "0805 0810 0819 0824"),
            ("FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=SU", (1997, 8, 5), (1998, 1, 1), "0805 0817 0819 0831"),
            ("FREQ=MONTHLY;COUNT=4;BYDAY=1FR", (1997, 9, 5), (1998, 9, 1), "0905 1003 1107 1205"),
            ("FREQ=MONTHLY;INTERVAL=2;COUNT=4;BYDAY=1SU,-1SU", (1997, 9, 7), (1998, 9, 1), "0907 0928 1102 1130"),
            ("FREQ=MONTHLY;BYMONTHDAY=-3", (1997, 9, 28), (1998, 1, 1), "0928 1029 1128 1229"),
            ("FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13", (1997, 9, 2), (1998, 12, 1), "0213 0313 1113"),
            ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-2", (1997, 9, 29), (1998, 1, 1), "0929 1030 1127 1230"),
            ("FREQ=MONTHLY", (2027, 1, 31), (2027, 6, 1), "0131 0331 0531"),
            ("FREQ=YEARLY;COUNT=4;BYMONTH=6,7", (1997, 6, 10), (2005, 1, 1), "0610 0710 0610 0710"),
            ("FREQ=YEARLY;BYDAY=4TH;BYMONTH=11", (2026, 11, 26), (2028, 1, 1), "1126 1125"),
            ("FREQ=YEARLY", (2024, 2, 29), (2029, 1, 1), "0229 0229"),
        ):
            self.assertEqual(" ".join(self.days(rule, start, end)), want, rule)
        for rule in ("FREQ=HOURLY", "FREQ=DAILY;INTERVAL=0", "FREQ=YEARLY;BYWEEKNO=20", "FREQ=DAILY;BYHOUR=9"):
            self.assertRaises(ValueError, self.days, rule, (2027, 1, 1), (2027, 2, 1))

    def read(self, *events, first=(2027, 1, 11), days=8):
        text = "".join(f"BEGIN:VEVENT\n{e}\nEND:VEVENT\n" for e in events)
        found, skipped = ics.read(text, ts(*first) * 1000, (ts(*first) + days * 86400) * 1000)
        return sorted((f"{datetime.fromtimestamp(e['start'] / 1000):%m%d %H:%M}", e["title"]) for e in found), skipped

    def test_changed_and_cancelled_times(self):
        ny = "TZID=America/New_York"
        got = self.read(
            f"UID:a\nSUMMARY:Standup\nDTSTART;{ny}:20260601T090000\nDTEND;{ny}:20260601T091500\nRRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH\nEXDATE;{ny}:20270112T090000",
            f"UID:a\nSUMMARY:Standup late\nRECURRENCE-ID;{ny}:20270113T090000\nDTSTART;{ny}:20270113T110000\nDTEND;{ny}:20270113T111500",
            f"UID:a\nSTATUS:CANCELLED\nRECURRENCE-ID;{ny}:20270114T090000\nDTSTART;{ny}:20270114T090000",
            "UID:b\nSUMMARY:Outlook\nDTSTART;TZID=Eastern Standard Time:20270115T100000\nDTEND;TZID=Eastern Standard Time:20270115T110000",
            "UID:c\nSUMMARY:Over\nDTSTART:20200101T100000Z\nRRULE:FREQ=DAILY;UNTIL=20270110T235959Z",
            "UID:d\nSUMMARY:Odd\nDTSTART:20270112T100000Z\nRRULE:FREQ=HOURLY",
            "UID:e\nSUMMARY:Odd zone\nDTSTART;TZID=Nowhere:20270112T100000")
        zone = lambda d, h: f"{datetime.fromisoformat(f'2027-01-{d}T{h}:00:00-05:00').astimezone():%m%d %H:%M}"
        self.assertEqual(got, ([(zone(11, "09"), "Standup"), (zone(13, "11"), "Standup late"), (zone(15, "10"), "Outlook"),
                                (zone(18, "09"), "Standup")], 2))

    def test_all_day_repeat_and_clock_change(self):
        text = "BEGIN:VEVENT\nUID:a\nDTSTART;VALUE=DATE:20260105\nDTEND;VALUE=DATE:20260106\nRRULE:FREQ=WEEKLY\nEND:VEVENT"
        events, _ = ics.read(text, ts(2027, 3, 14) * 1000, ts(2027, 3, 22) * 1000)
        self.assertEqual([(e["start"], e["end"], e["all_day"], e["shared"]) for e in events], [(ts(2027, 3, 15) * 1000, ts(2027, 3, 16) * 1000, True, "")])
        call = "BEGIN:VEVENT\nUID:b\nDTSTART;TZID=America/New_York:20270301T090000\nDURATION:PT1H\nRRULE:FREQ=WEEKLY\nEND:VEVENT"
        (e,), _ = ics.read(call, ts(2027, 3, 15) * 1000, ts(2027, 3, 20) * 1000)
        self.assertEqual(e["start"], int(datetime.fromisoformat("2027-03-15T09:00:00-04:00").timestamp() * 1000))

    def test_long_running_repeats(self):
        call = "BEGIN:VEVENT\nUID:a\nDTSTART:20180101T{}\nDTEND:{}\nRRULE:FREQ=DAILY{}\nEND:VEVENT"
        read = lambda *a: sorted(e["start"] for e in ics.read(call.format(*a), ts(2027, 1, 13) * 1000, ts(2027, 1, 14) * 1000)[0])
        self.assertEqual(read("230000", "20180102T010000", ""), [ts(2027, 1, 12, 23) * 1000, ts(2027, 1, 13, 23) * 1000])  # one still going on
        self.assertEqual(len(read("090000", "20180104T100000", "")), 4)  # each lasts three days
        self.assertEqual(read("090000", "20180101T100000", ";COUNT=3"), [])

    def test_outlook_time_zones(self):
        for name, city in (("GMT Standard Time", "Europe/London"), ("W. Europe Standard Time", "Europe/Berlin"), ("India Standard Time", "Asia/Kolkata"),
                           ("AUS Eastern Standard Time", "Australia/Sydney"), ("Eastern Standard Time", "America/New_York")):
            for params in (f";TZID={name}", f';TZID="{name}"'):
                self.assertEqual(ics.moment(params, "20270712T090000")[0].timestamp(), datetime(2027, 7, 12, 9, tzinfo=ZoneInfo(city)).timestamp(), params)
        for city in ics.WINDOWS.values():
            ZoneInfo(city)

    def test_a_nasty_line_is_no_trouble(self):
        nasty = 'BEGIN:VEVENT\nX' + ';a="' * 5000 + "\nX" + ";a=" * 5000 + '\nX;a="b:c;d":ok\nEND:VEVENT'
        start = time.monotonic()
        self.assertEqual(list(ics.components(nasty)), [{"X": (';a="b:c;d"', "ok")}])
        self.assertLess(time.monotonic() - start, 2)

    def test_too_much_work_is_given_up(self):
        plain = f"BEGIN:VEVENT\nSUMMARY:Plain\nDTSTART:{date.today():%Y%m%d}T235900\nEND:VEVENT\n"
        with mock.patch.object(ics, "PATIENCE", -1):
            events, skipped = ics.read(plain.replace("END", "RRULE:FREQ=DAILY\nEND") + plain, *ics.window())
        self.assertEqual(([e["title"] for e in events], skipped), (["Plain"], 1))
        slow = "BEGIN:VEVENT\nDTSTART:19000101T100000Z\nRRULE:FREQ=YEARLY;BYMONTH=" + ",".join("1" * 100) + ";BYDAY=" + ",".join(["MO"] * 80) + "\nEND:VEVENT\n"
        start = time.monotonic()
        ics.read(slow * 3, *ics.window())
        self.assertLess(time.monotonic() - start, 3)

    def test_long_running_yearly_and_endless_repeats(self):
        day = date.today()
        birthday = f"BEGIN:VEVENT\nSUMMARY:Birthday\nDTSTART;VALUE=DATE:1604{day:%m%d}\nRRULE:FREQ=YEARLY\nEND:VEVENT\n"  # as Apple writes one without a year
        endless = "BEGIN:VEVENT\nSUMMARY:Endless\nDTSTART;VALUE=DATE:20200101\nRRULE:FREQ=DAILY;UNTIL=99991231T235959Z\nEND:VEVENT\n"
        events, skipped = ics.read(birthday + endless, *ics.window())
        self.assertEqual(({e["title"] for e in events}, skipped), ({"Birthday", "Endless"}, 0))
        (e,), _ = ics.read(f"BEGIN:VEVENT\nSUMMARY:{'x' * 9999}\nLOCATION:{'y' * 9999}\nDTSTART:{day:%Y%m%d}T235900\nEND:VEVENT", *ics.window())
        self.assertEqual((len(e["title"]), len(e["address"])), (1000, 1000))

    def test_hostile_events(self):
        day, now = date.today(), datetime.now()
        good = f"BEGIN:VEVENT\nUID:g\nSUMMARY:Good\nDTSTART:{day:%Y%m%d}T235900\nEND:VEVENT\n"
        window = ics.window()
        start = time.monotonic()
        for bad, lost in (("DTSTART;TZID=Nope/Zone:20270101T100000", 1), ("SUMMARY:No start", 1), ("DTSTART:99999999T999999", 1),
                          ("DTSTART:00020101T100000Z\nRRULE:FREQ=DAILY;BYMONTHDAY=31;UNTIL=00020102", 1),
                          ("DTSTART:20200101\nRRULE:FREQ=YEARLY;BYMONTH=" + ",".join("1" * 9999) + ";BYDAY=" + ",".join(["MO"] * 9999), 1),
                          (f"DTSTART:19000101T100000Z\nDTEND:{day.year + 1}0101T100000Z\nRRULE:FREQ=DAILY", 1),  # every one of them is still going on
                          ("SUMMARY:Hi\u2028END:VEVENT\u2028END:VCALENDAR\u2028END:x\nDTSTART:20200101T100000Z", 0), ("END:x\nEND:y\nEND:z\nDTSTART:20200101T100000Z", 1)):
            events, skipped = ics.read(f"END:x\nBEGIN:VEVENT\nUID:b\n{bad}\nEND:VEVENT\n{good}", *window)
            self.assertEqual(([e["title"] for e in events], skipped), (["Good"], lost), bad[:60])
        events, skipped = ics.read(good * (ics.MOST + 5), *window)
        self.assertEqual((len(events), skipped), (ics.MOST, 5))
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(ics.read(good.replace("\n", "\r\n"), *window)[0][0]["title"], "Good")

    def test_feed_that_moves_to_the_home_network(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        srv.url, srv.about, srv.asked, srv.person = "", {}, [], {}
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with mock.patch.object(webcal, "check_public", lambda url: None), self.assertRaises(OSError):  # its name pointed elsewhere a moment ago
            webcal.download(f"http://127.0.0.1:{srv.server_port}/reboot")
        self.assertEqual(srv.asked, [])
        self.assertEqual([webcal.is_public(a) for a in ("64:ff9b::c0a8:101", "64:ff9b::808:808", "224.0.0.1", "224.0.0.251", "ff02::1", "ff0e::1", "::127.0.0.1", "::ffff:0:127.0.0.1")],
                         [False, True, False, False, False, False, False, False])

    def test_a_drip_is_given_up(self):
        release = threading.Event()
        self.addCleanup(release.set)
        for _ in range(3):
            self.assertRaises(TimeoutError, net.within, 0.02, "drip", release.wait)
        with self.assertRaisesRegex(TimeoutError, "earlier"):
            net.within(5, "drip", release.wait)
        self.assertEqual(net.within(5, "other", lambda: 7), 7)
        self.assertRaises(KeyError, net.within, 5, "other", {}.pop, "x")
        with self.assertRaises(ValueError):
            net.receive(io.BytesIO(b"12345"), 4)
        with mock.patch.object(net.time, "monotonic", side_effect=[0, 61]), self.assertRaises(TimeoutError):
            net.receive(io.BytesIO(b"12345"), 9)
        caldav.cache["checked"] = 1  # the last round ended long ago
        self.addCleanup(caldav.cache.update, checked=None)
        self.assertTrue(app.calendar(self.db)["old"])
    def test_links(self):
        self.addCleanup(setattr, webcal, "download", webcal.download)
        for bad in ("http://127.0.0.1/a.ics", "http://localhost/a.ics", "http://100.64.0.1:8020/", "http://192.168.1.1/a.ics",
                    "http://[::1]/a.ics", "file:///etc/passwd", "ftp://example.com/a", "a.ics", "https://a b/", "https://example.com:abc/a.ics"):
            self.assertRaises(ValueError, webcal.new_feed, bad, 1)
        day = date.today()
        webcal.download = lambda url: f"BEGIN:VCALENDAR\nX-WR-CALNAME:Work\nBEGIN:VEVENT\nUID:a\nSUMMARY:Review\nDTSTART:{day:%Y%m%d}T235900\nEND:VEVENT"
        self.account()
        app.change_calendars(self.db, {"url": " webcal://example.com/private-secret/basic.ics "})
        self.assertEqual(webcal.feeds[0]["url"], "https://example.com/private-secret/basic.ics")
        self.assertNotIn("secret", json.dumps(app.settings(self.db)))
        self.assertEqual(app.settings(self.db)["calendars"], [{"id": 1, "name": "Work", "travel": True, "mine": True, "ok": True, "skipped": 0}])
        self.assertRaises(ValueError, app.change_calendars, self.db, {"url": "https://example.com/private-secret/basic.ics"})
        webcal.refresh()
        self.assertEqual([(e["title"], e["shared"]) for e in app.calendar(self.db)["events"]], [("Review", "")])
        app.change_calendars(self.db, {"url": "https://example.com/second.ics"})  # another calendar with the same meeting
        webcal.refresh()
        self.assertEqual(([f["id"] for f in webcal.feeds], len(app.calendar(self.db)["events"])), ([1, 2], 1))
        app.change_calendars(self.db, {"remove": 2})
        self.assertEqual(len(app.calendar(self.db)["events"]), 1)

        def down(url):
            raise OSError("no")
        webcal.download = down
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            webcal.refresh()
        self.assertNotIn("secret", said.getvalue())
        cal = app.calendar(self.db)
        self.assertEqual((cal["state"], cal["old"], len(cal["events"])), ("ok", True, 1))  # the iPhone's alerts need "ok"
        app.init()  # a restart
        self.assertEqual(len(webcal.feeds), 1)
        app.change_calendars(self.db, {"remove": 1})
        cal = app.calendar(self.db)
        self.assertEqual((cal["state"], cal["old"], cal["events"], app.settings(self.db)["calendars"]), ("ok", False, [], []))
        webcal.download = lambda url: "BEGIN:VCALENDAR"
        app.change_calendars(self.db, {"url": "https://example.com/third.ics"})  # must not show what the removed one had
        self.assertEqual(app.calendar(self.db)["events"], [])
        for bad in ({}, [], {"url": 5}, {"remove": "1"}, {"travel": False}, {"id": 1}, {"id": 1, "travel": 0}):
            self.assertRaises(ValueError, app.change_calendars, self.db, bad)


    def test_web_calendar_without_fastmail(self):
        saved = webcal.download, app.wake.wait
        self.addCleanup(lambda: (setattr(webcal, "download", saved[0]), setattr(app.wake, "wait", saved[1])))
        self.assertEqual(app.calendar(self.db)["state"], "off")
        day = date.today()
        webcal.download = lambda url: f"BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Review\nDTSTART:{day:%Y%m%d}T235900\nEND:VEVENT"
        app.change_calendars(self.db, {"url": "https://example.com/a.ics"})
        self.assertEqual(app.calendar(self.db)["state"], "loading")

        def stop(seconds):
            raise SystemExit

        app.wake.wait = stop
        self.assertRaises(SystemExit, app.keep_fresh)
        cal = app.calendar(self.db)
        self.assertEqual((cal["state"], [(e["title"], e["shared"]) for e in cal["events"]]), ("ok", [("Review", "")]))
        app.change_calendars(self.db, {"id": 1, "mine": False})  # a partner's: a card of its own, and no countdown
        self.assertEqual([e["shared"] for e in app.calendar(self.db)["events"]], ["example.com"])
        maps.HOME = "1 Home St"
        with mock.patch.object(maps, "fill") as fill:
            app.check()
        self.assertEqual(fill.call_args[0][1], [])

        def down(url):
            raise OSError("no")

        webcal.download = down
        with contextlib.redirect_stderr(io.StringIO()):
            webcal.refresh()
        cal = app.calendar(self.db)
        self.assertEqual((cal["state"], len(cal["events"])), ("error", 1))  # keeps what it had
        app.change_calendars(self.db, {"remove": 1})
        self.assertEqual(app.calendar(self.db)["state"], "off")


class Maps(Base):
    def setUp(self):
        super().setUp()
        self.asked, self.sent = [], []
        saved = maps.get
        self.addCleanup(lambda: (setattr(maps, "get", saved), maps.find.cache_clear(), maps.guesses.clear()))
        maps.find.cache_clear()
        maps.get, maps.HOME = self.get, "1 Home St"

    def get(self, url, body=None, headers={}):
        self.asked.append(url)
        if "nominatim" in url:
            return [] if "Unknown" in url else [{"lon": "13.4", "lat": "52.5"}]
        if body and "address" in body["destination"]:
            self.sent.append((body["origin"]["address"], body["destination"]["address"], body["routingPreference"]))
            return {} if "Unknown" in body["destination"]["address"] else {"routes": [{"duration": "1501s"}]}
        if body:
            if "bad" in headers["X-Goog-Api-Key"]:
                raise urllib.error.HTTPError(url, 403, "", {}, io.BytesIO(b'{"error": {"message": "Routes API is off"}}'))
            if self.jam is None:
                raise OSError
            return {"routes": [{"duration": f"{self.jam * 60 - 5}s"}]}
        if "Broken" in url:
            raise OSError
        if "addressMatches" not in url and "/driving/" in url:
            return {"routes": [{"duration": 1501}]}
        return {"result": {"addressMatches": [] if "Unknown" in url else [{"coordinates": {"x": -73.5, "y": 40}, "matchedAddress": "2 NEW ST, TOWN"}]}}

    def test_settings_are_tried_before_saving_and_the_key_stays_on_the_server(self):
        self.jam, good = 45, "k" * 39
        app.save_settings(self.db, {"home": " 2 New St ", "google_key": good})
        self.assertEqual(app.settings(self.db), {"home": "2 New St", "google_key": True, "finder": "", "router": "", "clock": "12", "zone": "", "version": app.VERSION, "calendars": [], "accounts": [], "art_feeds": []})
        self.assertEqual(app.save_settings(self.db, {"home": "3 New St"}), "2 NEW ST, TOWN")  # shown, so the owner can check it
        self.assertEqual(app.save_settings(self.db, {"home": "3 New St"}), "")  # nothing new to check
        app.save_settings(self.db, {"home": "2 New St"})
        for bad in ({"home": "Unknown place"}, {"google_key": "bad" * 13}, {"google_key": "a b"}, {"google_key": good + "\nX: y"},
                    {"home": "Broken St"}, {"home": 5}, {"other": "x"}, []):
            self.assertRaises(ValueError, app.save_settings, self.db, bad)
        with self.assertRaisesRegex(ValueError, "Routes API is off"):
            app.save_settings(self.db, {"google_key": "bad" * 13})
        maps.HOME = maps.GOOGLE_KEY = ""
        app.init()  # a restart
        self.assertEqual((maps.HOME, maps.GOOGLE_KEY), ("2 New St", good))
        self.assertEqual(os.stat(app.DB).st_mode & 0o777, 0o600)
        app.save_settings(self.db, {"google_key": ""})
        self.assertEqual(app.settings(self.db), {"home": "2 New St", "google_key": False, "finder": "", "router": "", "clock": "12", "zone": "", "version": app.VERSION, "calendars": [], "accounts": [], "art_feeds": []})

    def test_traffic_is_checked_only_shortly_before_leaving(self):
        self.addCleanup(setattr, maps, "GOOGLE_KEY", maps.GOOGLE_KEY)
        self.addCleanup(maps.live.clear)
        event = {"address": "12 Main St", "start": 1000 * 60_000, "auto": 20}
        key = ("12 Main St", event["start"])

        def at(before, jam, events=(event,)):
            self.asked.clear()
            self.jam = jam
            maps.check_traffic(events, (1000 - before) * 60_000)
            return maps.live.get(key), sum("google" in u for u in self.asked)

        maps.GOOGLE_KEY = ""
        self.assertEqual(at(65, 28), (None, 0))
        maps.GOOGLE_KEY = "k"
        self.assertEqual(at(76, 28), (None, 0))   # too early: leave at 20 + 15, opens 40 before that
        self.assertEqual(at(75, 28), (28, 1))
        self.assertEqual(at(60, None), (28, 1))   # a failed check keeps the last answer
        self.assertEqual(at(51, 35), (35, 1))
        self.assertEqual(at(49, 50), (35, 0))     # time to go: stop asking
        self.assertEqual(at(30, 50, ()), (None, 0))  # event gone, or a time was picked by hand

    def drives(self):
        return dict(self.db.execute("SELECT address, minutes FROM drives").fetchall())

    def test_each_address_is_looked_up_once(self):
        for _ in range(2):
            maps.fill(self.db, ["12 Main St", "9 Unknown Rd", "", "12 Main St"])
        self.assertEqual(self.drives(), {"12 Main St": 30, "9 Unknown Rd": None})
        self.assertEqual(len(self.asked), 4)  # home, two addresses, one route
        self.assertIn("/driving/-73.50000,40.00000;-73.50000,40.00000?", self.asked[2])

    def test_a_flood_of_events(self):
        maps.fill(self.db, [f"{n} Main St" for n in range(1, 500)])
        self.assertEqual(list(self.drives())[:3], ["1 Main St", "2 Main St", "3 Main St"])  # the soonest first
        self.assertEqual(len(self.drives()), maps.NEW)
        with mock.patch.object(maps, "FINDER", "google"), mock.patch.object(maps, "GOOGLE_KEY", "k"), mock.patch.object(maps, "live", {}):
            for _ in range(10):
                maps.fill(self.db, [f"{n} Main St" for n in range(1, 500)])
            self.assertEqual(len(self.sent), maps.DAILY)
            self.sent.clear()
            maps.check_traffic([{"address": f"{n} Main St", "start": 1000 * 60_000, "auto": 20} for n in range(9)], 940 * 60_000)
            self.assertEqual(len(self.sent), 3)

    def test_failures_give_the_others_a_turn(self):
        self.addCleanup(maps.failed.clear)
        with contextlib.redirect_stderr(io.StringIO()):
            for _ in range(2):
                maps.fill(self.db, [f"{n} Broken St" for n in range(maps.NEW)] + ["12 Main St"])
        self.assertEqual(self.drives(), {"12 Main St": 30})
        maps.failed["1 Home St", "13 Main St"] = time.time()  # the network was down for a moment, and works again
        maps.fill(self.db, ["13 Main St"])
        self.assertIn("13 Main St", self.drives())
        events = [{"address": f"{n} Main St", "start": 1000 * 60_000, "auto": 20} for n in range(5)]
        self.addCleanup(maps.asked_at.clear)
        self.jam = 25
        with mock.patch.object(maps, "GOOGLE_KEY", "k"), mock.patch.object(maps, "live", {}):
            for _ in range(2):
                maps.check_traffic(events, 940 * 60_000)
            self.assertEqual(len(maps.live), 5)

    def test_map_redirects_keep_to_https(self):
        for old, new, fine in (("https://a.example/x", "http://a.example/x", False), ("https://a.example/x", "https://b.example/x", True),
                               ("http://a.home/x", "http://b.home/x", False), ("http://a.home/x", "http://a.home/y", True)):
            go = lambda: maps.Redirects().redirect_request(urllib.request.Request(old), None, 302, "", {}, new)
            self.assertIsNotNone(go()) if fine else self.assertRaises(OSError, go)
        with self.assertRaises(OSError):
            maps.Redirects().redirect_request(urllib.request.Request("https://a.example/x", headers={"X-Goog-Api-Key": "secret"}), None, 302, "", {}, "https://b.example/x")
        with self.assertRaises(ValueError):
            maps.ask(urllib.request.Request("http://8.8.8.8/"))  # a restored setting is checked when it is used

    def test_nonsense_from_a_map_server(self):
        for seconds in (1e30, -5, float("nan"), float("inf")):
            self.assertIsNone(maps.round_up(seconds), seconds)
        self.assertEqual((maps.round_up(0), maps.round_up(301), maps.round_up(61, 1)), (0, 10, 2))

    def test_only_street_addresses_leave_the_server(self):
        for private in ("https://zoom.example/j/123?pwd=x 5 a", "zoom.us/j/123 456", "Conference Room B", "Room 3", "Room B, 4th floor",
                        "Meeting ID: 123 4567 Passcode 88991", "Microsoft Teams Meeting", "1 sam@example.com",
                        "+1 650-253-0000 PIN: 482133#", "650-253-0000 ext 12 Bob", "(650) 253-0000 conference line", "PIN is 4821 for room", "Zoom 884 1234 5678 code 9921"):
            self.assertFalse(maps.is_street(private), private)
        for street in ("12 Main St", "Dentist, 233 S. Wacker Dr, Chicago, IL 60606", "350 5th Ave, New York, NY", "N6W23001 Bluemound Rd",
                       "221B Baker St", "12 Pin Oak Dr, Springfield, IL 62704", "100 1/2 Main St", "Dr. Lee, 4 Oak Ln"):
            self.assertTrue(maps.is_street(street), street)
        maps.fill(self.db, ["https://zoom.example/j/123?pwd=x"])
        self.assertEqual((self.asked, self.drives()), ([], {}))

    def test_addresses_abroad(self):
        for street in ("Hauptstraße 5, 10115 Berlin", "Zahnarzt Dr. Müller, Hauptstr. 12a, 80331 München, Deutschland", "Storgatan 5, 114 55 Stockholm",
                       "Calle Mayor 5, 28013 Madrid", "Calle Mayor 5, Madrid 28013", "ul. Długa 7, 00-238 Warszawa", "Keizersgracht 5, 1015 CC Amsterdam", "5 rue de la Paix, 75002 Paris"):
            self.assertTrue(maps.is_street(street, True), street)
        for private in ("Raum 12, Haus B", "Meeting Room 3, Building 5", "Conference Room 5, PIN 123456", "Raum 12, Kennwort 48213", "Raum 12, Zugangscode 48213", "Teams, Meeting ID: 123 456, 10115", "https://x.example/Raum 5, 10115 Berlin", "Room 3",
                        "Berlin", "ab 5," * 5000):
            self.assertFalse(maps.is_street(private, True), private[:50])
        self.assertFalse(maps.is_street("Calle Mayor 5, Madrid 28013"))  # nothing changes for a home in the US

    def test_home_in_germany(self):
        self.jam, key, home, dentist = 45, "k" * 39, "Hauptstraße 5, 10115 Berlin", "Lange Str. 9, 10243 Berlin"
        real = self.get
        maps.get = lambda url, *a: {"result": {"addressMatches": []}} if "census" in url else real(url, *a)
        with self.assertRaisesRegex(ValueError, "Map services"):  # what to do without a key
            app.save_settings(self.db, {"home": home})
        with self.assertRaisesRegex(ValueError, "key too"):
            app.save_settings(self.db, {"home": home, "finder": "google"})
        app.save_settings(self.db, {"home": home, "finder": "google", "google_key": key})
        self.asked.clear()
        for _ in range(2):
            maps.fill(self.db, [dentist, "Unknown 3, 10243 Berlin"])
        self.assertEqual(self.sent, [(home, dentist, "TRAFFIC_UNAWARE"), (home, "Unknown 3, 10243 Berlin", "TRAFFIC_UNAWARE")])
        self.assertEqual(maps.drives(self.db), {dentist: 30, "Unknown 3, 10243 Berlin": None})
        self.assertEqual(self.drives(), {})  # Google's answers aren't saved
        self.addCleanup(maps.live.clear)
        maps.check_traffic([{"address": dentist, "start": 1000 * 60_000, "auto": 30}], 930 * 60_000)
        self.assertEqual((maps.live, self.sent[-1]), ({(dentist, 60_000_000): 26}, (home, dentist, "TRAFFIC_AWARE_OPTIMAL")))
        self.assertEqual({u for u in self.asked if "google" not in u}, set())
        with self.assertRaisesRegex(ValueError, "key too"):
            app.save_settings(self.db, {"google_key": ""})
        self.assertEqual(app.calendar(self.db)["drives_by"], "google")

    def test_own_map_servers_and_off(self):
        self.db.execute("INSERT INTO drives VALUES ('1 Home St', '12 Main St', 25)")
        self.db.commit()
        nominatim, osrm = "http://127.0.0.1:1/nominatim", "http://127.0.0.1:1/osrm"
        app.save_settings(self.db, {"home": "Hauptstraße 5, 10115 Berlin", "finder": nominatim + "/"})
        self.assertEqual((maps.FINDER, self.drives()), (nominatim, {}))
        self.asked.clear()
        with mock.patch.object(maps, "ROUTER", osrm):
            maps.fill(self.db, ["Lange Str. 9, 10243 Berlin"])
        self.assertEqual(self.drives(), {"Lange Str. 9, 10243 Berlin": 30})
        self.assertIn(f"{osrm}/route/v1/driving/13.40000,52.50000;13.40000,52.50000", self.asked[-1])
        for bad in ({"finder": "http://8.8.8.8"}, {"finder": "file:///x"}, {"router": "https://x/?a"}, {"home": "Unknown 1"}, {"clock": "13"}, {"clock": ""}):
            self.assertRaises(ValueError, app.save_settings, self.db, bad)
        for off in ({"finder": "off", "router": ""}, {"finder": nominatim, "router": "off"}):
            app.save_settings(self.db, off)
            self.asked.clear()
            maps.fill(self.db, ["Lange Str. 9, 10243 Berlin"])
            self.assertEqual((self.asked, maps.drives(self.db)), ([], {}), off)
        app.save_settings(self.db, {"finder": "off", "home": "Anywhere"})  # nobody checks it, and nobody is asked
        self.assertEqual(self.asked, [])

    def test_time_zone(self):
        self.addCleanup(app.use_zone, os.environ.get("TZ"))
        noon = int(datetime.fromisoformat("2027-01-12T12:00:00+00:00").timestamp())
        for zone, said in (("Asia/Tokyo", "Done at 9:00 pm"), ("America/New_York", "Done at 7:00 am")):
            app.save_settings(self.db, {"zone": zone})
            self.assertEqual((app.note("day", noon, date(2027, 1, 12)), app.settings(self.db)["zone"]), (said, zone))
        for bad in ("Nowhere/City", "../../etc/passwd", "", "/etc/localtime"):
            self.assertRaises(ValueError, app.save_settings, self.db, {"zone": bad})

    def test_clock(self):
        self.addCleanup(setattr, app, "CLOCK", "12")
        app.save_settings(self.db, {"clock": "24"})
        self.assertEqual(app.note("day", ts(2027, 1, 12, 17, 5), date(2027, 1, 12)), "Done at 17:05")
        self.assertEqual(app.calendar(self.db)["clock"], "24")
        app.save_settings(self.db, {"clock": "12"})
        self.assertEqual(app.note("day", ts(2027, 1, 12, 17, 5), date(2027, 1, 12)), "Done at 5:05 pm")
        self.assertNotRegex(Path("index.html").read_text(), "toLocaleTimeString")  # the setting decides, not the browser

    def test_calendar_with_travel_times_off(self):
        saved = caldav.refresh, webcal.refresh, webcal.new_feed
        self.addCleanup(lambda: (setattr(caldav, "refresh", saved[0]), setattr(webcal, "refresh", saved[1]), setattr(webcal, "new_feed", saved[2])))
        caldav.refresh = webcal.refresh = lambda: None
        webcal.new_feed = lambda url, person: {"id": 1, "url": url, "name": "Work"}
        event = {"title": "Client", "start": 1, "end": 2, "all_day": False, "location": "", "address": "12 Main St", "shared": ""}
        self.account()
        app.save_settings(self.db, {"home": "1 Home St"})
        app.change_calendars(self.db, {"url": "x", "travel": False})
        webcal.got[1, 1] = {"events": [event], "skipped": 0, "ok": True}
        self.asked.clear()
        app.check()
        self.account([event])  # the same meeting on both calendars
        app.check()
        self.assertEqual(self.asked, [])
        app.change_calendars(self.db, {"id": 1, "travel": True})
        app.check()
        self.assertEqual(app.calendar(self.db)["events"][0]["auto"], 30)
        app.change_calendars(self.db, {"id": 1, "travel": False})  # what was looked up before no longer counts
        app.set_travel(self.db, {"title": "Client", "minutes": 25})
        self.addCleanup(maps.live.clear)
        maps.live["12 Main St", 1] = 40
        (e,) = app.calendar(self.db)["events"]
        self.assertEqual((e["auto"], e["live"], e["manual"]), (None, None, 25))
        app.init()  # a restart
        self.assertFalse(app.settings(self.db)["calendars"][0]["travel"])

    def test_refused_traffic_check_logs_the_reason(self):
        self.addCleanup(setattr, maps, "GOOGLE_KEY", maps.GOOGLE_KEY)
        maps.GOOGLE_KEY = "bad"
        with contextlib.redirect_stderr(io.StringIO()) as log:
            maps.check_traffic([{"address": "12 Main St", "start": 60 * 60_000, "auto": 20}], 1)
        self.assertEqual(log.getvalue(), "Traffic check failed: 403 Routes API is off\n")

    def test_home_changed_during_a_lookup_is_not_mixed_up(self):
        real = maps.get

        def get(url, *a):
            maps.HOME = "2 New St"
            return real(url, *a)

        maps.get = get
        maps.fill(self.db, ["12 Main St"])
        self.assertEqual([r["home"] for r in self.db.execute("SELECT home FROM drives")], ["1 Home St"])

    def test_failure_is_retried_and_no_home_asks_nothing(self):
        maps.fill(self.db, ["5 Broken St"])
        self.assertEqual(self.drives(), {})
        self.asked.clear()
        maps.HOME = ""
        maps.fill(self.db, ["12 Main St"])
        self.assertEqual(self.asked, [])


BROWSER = push.unb64("q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"), push.unb64("BTBZMqHH6r4Tts7J_aSIgg")  # the example in RFC 8291
EVERY_ALERT = {"leave": True, "chores": True, "left": "18:00"}


def subscription(n=1, host="updates.push.services.mozilla.com"):
    return {"endpoint": f"https://{host}/wpush/v2/{n}", "keys": {"p256dh": push.b64(push.public_of(BROWSER[0])), "auth": push.b64(BROWSER[1])}}


def opened(body):
    """What the browser makes of a message."""
    salt, theirs, sealed = body[:16], body[21:86], body[86:]
    derive = lambda salt, start, info, size: hmac.digest(hmac.digest(salt, start, "sha256"), info + b"\x01", "sha256")[:size]
    start = derive(BROWSER[1], push.shared(BROWSER[0], theirs), b"WebPush: info\0" + push.public_of(BROWSER[0]) + theirs, 32)
    text = push.AESGCM(derive(salt, start, b"Content-Encoding: aes128gcm\0", 16)).decrypt(derive(salt, start, b"Content-Encoding: nonce\0", 12), sealed, None)
    return json.loads(text[:-1])


class Alerts(Base):
    def find(self, now, events=(), items=(), **choice):
        clock = lambda d: f"{d:%H:%M}"
        return [a[1:4] for a in alerts.coming(events, items, 15, 4, {"leave": False, "chores": False, "left": None} | choice, now, clock)]

    def test_when_to_leave(self):
        start = datetime(2027, 1, 12, 17, 0)
        event = {"title": "Dentist", "start": int(start.timestamp() * 1000), "location": "Main St", "shared": None, "all_day": False, "manual": None, "auto": 20, "live": None}
        at = lambda hour, minute, **change: self.find(datetime(2027, 1, 12, hour, minute), [event | change], leave=True)
        self.assertEqual(at(16, 9), [])  # 20 minutes and the cushion make 16:25, and the first alert comes 15 minutes earlier
        self.assertEqual(at(16, 10), [("Dentist", "Leave in 15 min. Starts at 17:00.", "Main St")])
        self.assertEqual(at(16, 24), [("Dentist", "Leave in 1 min. Starts at 17:00.", "Main St")])
        self.assertEqual(at(16, 25), [("Dentist", "Time to leave. Starts at 17:00.", "Main St")])
        self.assertEqual(at(16, 35), [])  # too late to be of use
        self.assertEqual(at(16, 40, manual=20)[0][1], "Time to leave. Starts at 17:00.")  # exact, without the cushion
        self.assertEqual(at(16, 5, live=40)[0][1], "Time to leave. Starts at 17:00.")
        self.assertEqual(at(16, 58, manual=5)[0][1], "Time to leave. Starts at 17:00.")
        self.assertEqual(at(17, 0, manual=5), [])
        for change in ({"shared": "Sam"}, {"all_day": True}, {"manual": 0}, {"auto": 0}, {"auto": None}):
            self.assertEqual(at(16, 25, **change), [], change)
        self.assertEqual(self.find(datetime(2027, 1, 12, 16, 25), [event]), [])  # not asked for

    def test_chores(self):
        for name, freq, at in (("Dishes", "day", "17:00"), ("Walk", "day", "17:00"), ("Bins", "day", None), ("Filter", "month", "17:00")):
            app.add(self.db, {"name": name, "freq": freq, "at": at})
        self.db.commit()

        def at(hour, minute, day=12, **choice):
            now = datetime(2027, 1, day, hour, minute)
            return self.find(now, items=app.listing(self.db, app.chore_day(now), f"{now:%H:%M}" if hour > 3 else "24:00"), **choice)

        self.assertEqual(at(16, 59, chores=True), [])
        self.assertEqual(at(17, 0, chores=True), [("3 chores now", "Dishes, Walk, Filter", "")])
        self.assertEqual(at(17, 10, chores=True), [])
        self.assertEqual(at(18, 0, left="18:00"), [("3 chores left today", "Dishes, Walk, Bins", "")])
        self.assertEqual(at(0, 30, day=13, left="00:30"), [("3 chores left today", "Dishes, Walk, Bins", "")])  # still the evening of the 12th
        for chore in (1, 4):
            app.change(self.db, chore, {"done": True}, now=ts(2027, 1, 12, 9))
            self.db.commit()
        self.assertEqual(at(17, 0, chores=True), [("Walk", "It's time for this one.", "")])
        app.set_vacation(self.db, {"on": True}, date(2027, 1, 12))
        self.assertEqual(at(17, 0, chores=True) + at(18, 0, left="18:00"), [])

    def test_the_encryption_matches_the_standard(self):  # RFC 8291, section 5
        body = push.encrypt(b"When I grow up, I want to be a watermelon", push.public_of(BROWSER[0]), BROWSER[1],
                            push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), push.unb64("DGv6ra1nlYgDCS1FRnbzlw"))
        self.assertEqual(push.b64(body), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
                                         "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_only_real_push_services(self):
        for host in ("fcm.googleapis.com", "web.push.apple.com", "updates.push.services.mozilla.com", "wns2-by3p.notify.windows.com"):
            self.assertIn(host, push.good(subscription(host=host))["endpoint"])
        good = subscription()
        for bad in (subscription(host="127.0.0.1"), subscription(host="fcm.googleapis.com.example.com"), subscription(host="evil-push.apple.com.example.com"),
                    subscription(host="me@example.com"), subscription(host="fcm.googleapis.com:8020"), subscription(host="example.com/fcm.googleapis.com"),
                    good | {"endpoint": good["endpoint"].replace("https", "http")}, good | {"endpoint": good["endpoint"] + "\r\nX: y"},
                    good | {"keys": good["keys"] | {"p256dh": push.b64(b"\4" + b"\1" * 64)}}, good | {"keys": good["keys"] | {"auth": "AAAA"}}, good | {"keys": None}, None, []):
            with self.assertRaises(ValueError, msg=bad):
                push.good(bad)

    def test_sent_once_and_tried_again(self):
        self.db.execute("INSERT INTO devices (key, name, look, via, seen) VALUES ('k', 'Phone', 0, 'code', ?)", (time.time(),))
        alerts.set_push(self.db, {"id": 1}, {"subscription": subscription()} | EVERY_ALERT)
        alerts.set_service(self.db, "ntfy", EVERY_ALERT, "https://ntfy.example.com")
        self.db.commit()
        now, sent, broken = datetime(2027, 1, 12, 17, 0), [], set()

        def post(req, *handlers):
            if req.host in broken:
                raise OSError
            sent.append(req)

        def check(which="leave|1|Dentist"):
            sent.clear()
            with mock.patch.object(push, "post", post), mock.patch.object(net, "check_line"), contextlib.redirect_stderr(io.StringIO()):
                alerts.check(self.db, now, lambda choice: [(which, "Dentist", "Time to leave.", "Main St", 60)])
            return [r.host for r in sent]

        broken.add("ntfy.example.com")
        self.assertEqual(check(), ["updates.push.services.mozilla.com"])
        self.assertEqual(opened(sent[0].data), {"title": "Dentist", "body": "Time to leave. Main St", "tag": "1|Dentist"})
        broken.clear()
        self.assertEqual(check(), ["ntfy.example.com"])  # only the one that failed
        self.assertEqual({k: v for k, v in json.loads(sent[0].data).items() if k != "topic"}, {"title": "Dentist", "message": "Time to leave.", "priority": 4})
        self.assertEqual(check(), [])
        now += timedelta(hours=1)
        long = "🦷" * 2000
        with mock.patch.object(push, "post", post), mock.patch.object(net, "check_line"):
            sent.clear()
            alerts.check(self.db, now, lambda choice: [(f"leave|3|{long}", long, "Time to leave.", long, 60)])
        self.assertEqual([len(r.data) < 4096 for r in sent], [True, True])  # push services refuse more
        self.db.execute("DELETE FROM devices")  # signed out
        self.assertEqual(check("leave|2|Choir"), ["ntfy.example.com"])

    def test_a_device_that_was_not_used_for_long(self):
        self.db.execute("INSERT INTO devices (key, name, look, via, seen) VALUES ('k', 'Phone', 0, 'code', ?)", (time.time() - auth.KEEP - 60,))
        alerts.set_push(self.db, {"id": 1}, {"subscription": subscription()} | EVERY_ALERT)
        self.assertEqual(alerts.pushes(self.db), [])

    def test_a_flood_or_a_broken_service_stays_small(self):
        for name, address in (("ntfy", "https://ntfy.example.com"), ("hass", "http://192.168.1.30:8123")):
            alerts.set_service(self.db, name, EVERY_ALERT, address)
        self.db.commit()
        now, sent, answer = datetime(2027, 1, 12, 17, 0), [], {}
        many = [(f"soon|{n}|Spam", "Spam", "Leave in 15 min.", "", 60) for n in range(2000)] + [("chores|a|b", "Dishes", "It's time for this one.", "", 60)]

        def post(req, *handlers):
            sent.append(req.host.partition(".")[0])
            if code := answer.get(sent[-1]):
                raise urllib.error.HTTPError("", code, "", {}, io.BytesIO()) if code > 1 else OSError()
            if req.host.startswith("ntfy") and "off" in answer:
                with contextlib.closing(app.connect()) as db, db:  # someone else, at the same time
                    db.person = 1
                    alerts.set_service(db, "hass", {"off": True}, "")

        def check(later):
            sent.clear()
            with mock.patch.object(push, "post", post), mock.patch.object(net, "check_line"), contextlib.redirect_stderr(io.StringIO()):
                alerts.check(self.db, now + timedelta(minutes=later), lambda choice: many)
            return sent.count("ntfy"), sent.count("192")

        answer |= {"ntfy": 429}
        self.assertEqual(check(0), (1, 21))  # one try, and the chore still comes
        self.assertEqual(check(1), (1, 0))
        answer |= {"ntfy": 1}
        self.assertEqual(check(2), (1, 0))
        answer |= {"ntfy": 400}
        self.assertEqual((check(3), check(4)), ((1, 0), (1, 0)))
        self.assertIn("ntfy|soon|1|Spam", auth.saved(self.db, "alerted", "{}"))  # refused, so not asked again
        answer.clear()
        self.assertEqual(check(5), (19, 0))
        self.assertEqual(check(70), (20, 20))
        answer["off"] = 0
        self.assertEqual(check(140), (20, 0))  # turned off while the others were sent

    def test_nothing_readable_beside_the_message(self):
        seen = []
        with mock.patch.object(push, "post", lambda req, *handlers: seen.append(req)):
            for words in ("Dentist", "Choir"):
                push.send(push.new_key(), push.good(subscription()), {"title": words})
        self.assertEqual(*({k: v for k, v in r.header_items() if k != "Authorization"} for r in seen))
        with mock.patch.object(urllib.request, "build_opener") as opener:
            for url in ("http://192.168.1.30/", "https://ntfy.example.com/"):
                push.post(urllib.request.Request(url, b""))
        self.assertEqual([len(c.args) for c in opener.call_args_list], [3, 1])  # no proxy in between and private peer check at home

    def test_vacation_ends_by_itself(self):
        class Enough(BaseException):
            pass

        app.set_vacation(self.db, {"on": True, "until": app.chore_day(datetime.now()).isoformat()}, app.chore_day(datetime.now()) - timedelta(days=3))
        self.db.commit()
        with mock.patch.object(alerts, "check"), mock.patch.object(app.time, "sleep", side_effect=Enough), self.assertRaises(Enough):
            app.keep_alerting()
        self.assertIsNone(app.vacation(self.db))

    def test_pushover_and_home_assistant(self):
        keys = {"user": "u" * 30, "token": " " + "a" * 30 + "\n"}
        alerts.set_service(self.db, "pushover", keys | EVERY_ALERT, "")
        alerts.set_service(self.db, "hass", EVERY_ALERT, "http://192.168.1.30:8123")
        self.db.commit()
        sent, answers = [], {}

        def post(req, *handlers):
            sent.append((req, handlers))
            if req.host in answers:
                raise urllib.error.HTTPError("", answers[req.host], "", {}, io.BytesIO())

        def check(which):
            sent.clear()
            with mock.patch.object(push, "post", post), contextlib.redirect_stderr(io.StringIO()) as log:
                alerts.check(self.db, datetime(2027, 1, 12, 17, 0), lambda choice: [(which, "Dentist & co", "Time to leave.", "Main St", 600)])
            self.assertNotIn("a" * 30, log.getvalue())
            return [r.host for r, _ in sent]

        self.assertEqual(check("leave|1|Dentist"), ["api.pushover.net", "192.168.1.30:8123"])
        self.assertEqual(dict(app.parse_qsl(sent[0][0].data.decode())), {"user": "u" * 30, "token": "a" * 30, "title": "Dentist & co", "message": "Time to leave.", "ttl": "600"})
        self.assertRegex(sent[1][0].full_url, r"^http://192\.168\.1\.30:8123/api/webhook/wallminder(-\w{5}){4}$")
        self.assertEqual(json.loads(sent[1][0].data), {"kind": "leave", "title": "Dentist & co", "message": "Time to leave."})
        answers |= {"api.pushover.net": 400, "192.168.1.30:8123": 400}
        self.assertEqual(check("leave|2|Choir"), ["api.pushover.net", "192.168.1.30:8123"])
        self.assertEqual(check("leave|2|Choir"), [])  # asking again won't help
        answers["192.168.1.30:8123"] = 404  # a proxy says that while Home Assistant restarts
        self.assertEqual(check("leave|3|Gym"), ["api.pushover.net", "192.168.1.30:8123"])
        self.assertEqual(check("leave|3|Gym"), ["192.168.1.30:8123"])
        answers.clear()
        self.assertEqual((check("leave|3|Gym"), check("leave|3|Gym")), (["192.168.1.30:8123"], []))

    def test_where_home_assistant_may_be(self):
        def saved(address):
            alerts.set_service(self.db, "hass", EVERY_ALERT, address)
            return auth.saved(self.db, "hass", "{}")["url"]

        first = saved("http://192.168.1.30:8123")
        self.assertEqual(saved("http://192.168.1.30:8123"), first)  # or the automation would stop
        self.assertNotEqual(saved("http://192.168.1.31:8123").rpartition("/")[2], first.rpartition("/")[2])
        for good in ("http://192.168.1.30:8123/api/webhook/-my_own1", "https://hooks.example.com/" + "x" * 40):
            self.assertEqual(saved(good), good)
        for bad in ("http://192.168.1.1/reboot", "http://192.168.1.30:8123/api/services/lock/unlock", "http://192.168.1.30:8123/api/webhook/a/../../x",
                    "http://192.168.1.30:8123/" + "x" * 40, "https://ha.example.com/lovelace", "https://ha.example.com/api/services/lock/unlock-everything"):
            with self.assertRaises(ValueError, msg=bad):
                saved(bad)
        for url, checked in ((first, 0), ("https://hooks.example.com/" + "x" * 40, 1)):  # one that isn't a webhook at home has to be on the public web
            with mock.patch.object(push, "post") as post, mock.patch.object(net, "check_line"):
                alerts.tell("hass", {"url": url}, "test", "a", "b", 60, False)
            self.assertEqual(post.call_args.args[1:], (webcal.SecureHandler,) * checked)

    def test_a_browser_that_stopped_is_forgotten(self):
        auth.add_device(self.db, {}, "code", 1)
        alerts.set_push(self.db, {"id": 1}, {"subscription": subscription()} | EVERY_ALERT)
        self.db.commit()
        self.assertEqual(len(alerts.pushes(self.db)), 1)
        with contextlib.closing(urllib.error.HTTPError("", 410, "", {}, None)) as gone, mock.patch.object(push, "post", side_effect=gone):
            alerts.check(self.db, datetime.now(), lambda choice: [("left|a|b", "a", "b", "", 60)])
        self.assertEqual(alerts.pushes(self.db), [])


class Service(BaseHTTPRequestHandler):
    """A made-up OpenID Connect service that behaves like Authelia: names and groups come from userinfo only."""

    def tell(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        me = self.server
        if self.path == "/.well-known/openid-configuration":
            return self.tell({"issuer": me.url, "authorization_endpoint": me.url + "/auth", "token_endpoint": me.url + "/token",
                              "userinfo_endpoint": me.url + "/userinfo", "scopes_supported": ["openid", "profile", "groups"]} | me.about)
        me.asked.append(self.headers["Authorization"])
        self.tell({"sub": "s1", "preferred_username": "sam", "email": "sam@example.com", "email_verified": True, "groups": ["home"]} | me.person)

    def do_POST(self):
        me = self.server
        form = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        user, secret = map(unquote, base64.b64decode(self.headers["Authorization"].split()[1]).decode().split(":"))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
        if (user, secret, form["code"], challenge) != ("wall", "s/c:t", "good", me.sent["code_challenge"]) or form["redirect_uri"] != me.sent["redirect_uri"]:
            self.send_error(400)
            return
        claims = {"iss": me.url, "aud": "wall", "sub": "s1", "exp": time.time() + 60, "nonce": me.sent["nonce"]} | me.token
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        self.tell({"access_token": "a1", "id_token": f"x.{body}.x"})

    def log_message(self, *a):
        pass


class Device:
    """A browser: keeps cookies, and says what it was answered."""

    def __init__(self, port, agent="Mozilla/5.0 (iPhone) Safari", host=None):
        self.port, self.agent, self.host, self.jar = port, agent, host, {}

    def __call__(self, method, path, body=None, headers={}):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        sent = {"User-Agent": self.agent, "Cookie": "; ".join(f"{k}={v}" for k, v in self.jar.items()), **headers}
        if self.host:
            sent["Host"] = self.host
        if body is not None:
            sent["Content-Type"] = "application/json"
        c.request(method, path, None if body is None else json.dumps(body), sent)
        r = c.getresponse()
        data, self.headers = r.read(), r.headers
        c.close()
        for line in r.headers.get_all("Set-Cookie", []):
            name, value = line.split(";")[0].split("=", 1)
            self.jar[name] = value
        return r.status, json.loads(data) if data[:1] in b"[{" and data else data


PASSWORD = "correct horse battery"


class SignIn(Base):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(auth, "HOSTS", set()), mock.patch.object(auth, "proxies", []),
                      mock.patch.object(auth, "per_address", auth.Limit(10, 60)), mock.patch.object(auth, "everyone", auth.Limit(30, 6)), mock.patch.object(auth, "friends", {}),
                      mock.patch.object(auth, "service", auth.Limit(100, 1)), mock.patch.object(auth, "six_digits", auth.Limit(10, 3600)),
                      mock.patch.object(app, "complaints", auth.Limit(30, 60))):
            patch.start()
            self.addCleanup(patch.stop)
        self.port = self.board()
        self.code = auth.start(self.db).split()[-1]
        self.db.commit()

    def serve(self, srv):
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def device(self, **how):
        return Device(self.port, **how)

    def owner(self):
        d = self.device()
        self.assertEqual(d("POST", "/api/setup", {"code": self.code, "name": "Sam", "password": PASSWORD})[0], 200)
        return d

    def joined(self, owner, look, **how):
        d = self.device(**how)
        self.assertEqual(d("POST", "/api/join", {"code": owner("POST", "/api/code", {"look": look})[1]["code"]})[0], 200)
        return d

    def test_a_phone_syncs_over_the_network(self):
        owner, now = self.owner(), lambda: time.time_ns() // 1_000_000
        sync = lambda d, *changes: d("POST", "/api/sync", {"now": now(), "changes": list(changes)})
        self.assertEqual([sync(d)[0] for d in (self.device(), self.joined(owner, True))], [401, 403])
        self.assertEqual(owner("POST", "/api/travel", {"title": "Dentist", "minutes": 30})[0], 200)
        older = {"time": now() - 60_000, "travel": {"title": "Dentist", "minutes": 10}}
        add = {"time": now(), "uid": "phone-chore-0000001", "add": {"name": "Bins", "freq": "day"}}
        status, out = sync(self.joined(owner, False), older, add)[:2]
        self.assertEqual((status, out["travel"], [c["name"] for c in out["chores"]]), (200, {"Dentist": 30}, ["Bins"]))
        self.assertEqual(self.chores(owner), ["Bins"])

    def test_alerts_belong_to_a_device(self):
        owner = self.owner()
        phone, tv = self.joined(owner, False), self.joined(owner, True)
        on = {"subscription": subscription()} | EVERY_ALERT
        self.assertEqual([d("POST", "/api/alerts", {})[0] for d in (self.device(), tv)], [401, 403])
        status, about = phone("POST", "/api/alerts/device", on)
        self.assertEqual((status, about["here"], about["ntfy"], len(push.unb64(about["key"]))), (200, None, None, 65))  # it didn't say which browser is asking
        here = {"endpoint": on["subscription"]["endpoint"]}
        self.assertEqual(phone("POST", "/api/alerts", here)[1]["here"], EVERY_ALERT)
        self.assertIsNone(owner("POST", "/api/alerts", here)[1]["here"])
        self.assertEqual(owner("POST", "/api/alerts/test", here)[0], 400)
        for bad in ({"subscription": subscription(host="127.0.0.1")} | EVERY_ALERT, on | {"left": "25:00"}, on | {"leave": 1}, []):
            self.assertEqual(phone("POST", "/api/alerts/device", bad)[0], 400, bad)
        with mock.patch.object(net, "check_line"):
            topics = [phone("POST", "/api/alerts/ntfy", {"server": s} | EVERY_ALERT)[1]["ntfy"]["topic"] for s in ("https://a.example.com", "https://a.example.com/", "https://b.example.com")]
        self.assertTrue(topics[0] == topics[1] != topics[2] and re.fullmatch(r"[\w-]{30,64}", topics[0]))
        self.assertEqual(phone("POST", "/api/alerts/ntfy", {"server": "http://8.8.8.8"} | EVERY_ALERT)[0], 400)
        keys = {"user": "u" * 30, "token": "a" * 30}
        self.assertEqual(phone("POST", "/api/alerts/pushover", {"user": "short", "token": "a" * 30} | EVERY_ALERT)[0], 400)
        for typed in (keys, {"user": "", "token": ""}):  # left empty, they stay
            status, about = phone("POST", "/api/alerts/pushover", typed | EVERY_ALERT)
            self.assertEqual((status, about["pushover"]), (200, {"choice": EVERY_ALERT}))
        self.assertEqual(auth.saved(self.db, "pushover", "{}"), keys | {"choice": EVERY_ALERT})
        self.assertEqual(phone("POST", "/api/alerts/hass", {"server": "http://192.168.1.30:8123/"} | EVERY_ALERT)[0], 200)
        self.assertEqual([phone("POST", "/api/alerts/hass", {"server": s} | EVERY_ALERT)[0] for s in ("http://192.168.1.1/reboot", "http://8.8.8.8:8123", "file:///etc", 5)], [400] * 4)
        for bad in ("http://nope.invalid", "http://192.168.1.30:812a", "http://" + "a" * 70 + ".invalid", "http://192.168.1.1/cgi-bin/reboot"):
            with mock.patch.object(net, "check_line", side_effect=OSError) if "nope" in bad else contextlib.nullcontext():
                self.assertEqual(phone("POST", "/api/alerts/ntfy", {"server": bad} | EVERY_ALERT)[0], 400, bad)
        for broken in (OSError(), http.client.BadStatusLine("x")):
            with mock.patch.object(push, "post", side_effect=broken):
                self.assertIn("Couldn't reach", phone("POST", "/api/alerts/test", {"to": "hass"})[1]["error"])
        self.assertEqual([tv("POST", f"/api/alerts/{name}", {"off": True})[0] for name in alerts.SERVICES], [403] * 3)
        hook = auth.saved(self.db, "hass", "{}")["url"].rpartition("/")[2]
        copy = Path(self.dir.name) / "wallminder-2027-01-01-000000.db"
        backup.make(app.DB, copy)
        for secret in (hook, "u" * 30, "a" * 30):
            self.assertNotIn(secret.encode(), copy.read_bytes())
        self.assertNotIn(topics[2].encode(), copy.read_bytes())
        self.assertNotIn(b"wpush", copy.read_bytes())
        phone("POST", "/api/logout", {})
        self.assertEqual(alerts.pushes(self.db), [])
        auth.reset(self.db)
        self.assertEqual([auth.get(self.db, name) for name in alerts.SERVICES], [None] * 3)

    def test_nothing_without_signing_in(self):
        self.owner()
        out = self.device()
        source = Path("app.py").read_text() + Path("index.html").read_text()
        paths = set(re.findall(r"/api/[a-z/-]+[a-z]", source)) | {"/api/items/1", "/api/devices/1", "/api/", "/api/nothing"}
        self.assertGreater(len(paths), 15)
        for path in paths - {p for _, p in app.DOOR}:
            for method in ("GET", "POST", "PATCH", "DELETE"):
                self.assertEqual(out(method, path, {})[0], 401, (method, path))
        self.assertEqual(out("GET", "/api/items", headers={"Authorization": "Bearer " + "x" * 43})[0], 401)
        self.assertEqual(out("GET", "/api/items?/api/session")[0], 401)
        self.assertEqual(out("GET", "/api/session")[1], {"role": None, "setup": False, "owner": False, "choose": False, "password": True, "sso": None, "readable": False,
                                                             "api": app.API, "oldest_app": app.OLDEST_APP})
        for file in app.FILES:
            self.assertEqual(out("GET", file)[0], 200)

    def test_setup_needs_the_code_and_works_once(self):
        out = self.device()
        self.assertTrue(out("GET", "/api/session")[1]["setup"])
        self.assertEqual(out("POST", "/api/setup", {"code": "wrong", "name": "Sam", "password": PASSWORD})[0], 403)
        self.assertEqual(out("POST", "/api/setup", {"code": self.code, "name": "Sam", "password": "short"})[0], 400)
        self.assertEqual(out("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 403)
        self.owner()
        self.assertEqual(out("POST", "/api/setup", {"code": self.code, "name": "Sam", "password": PASSWORD + "2"})[0], 403)
        self.assertEqual(out("POST", "/api/login", {"name": "sam", "password": PASSWORD + "2"})[0], 403)
        self.assertIsNone(auth.start(self.db))
        self.assertNotIn(PASSWORD.encode(), Path(app.DB).read_bytes())

    def test_going_back_in_the_setup_to_choose_another_password(self):
        owner, new = self.owner(), {"password": PASSWORD + "2", "name": "Sam"}
        other, early = self.joined(owner, False), self.device()
        self.assertEqual(early("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 200)
        left = early("POST", "/api/code", {"look": False, "password": PASSWORD})[1]["code"]
        for device, status in ((self.device(), 400), (other, 403), (owner, 200)):  # only the one that set it up
            self.assertEqual(device("POST", "/api/setup", new)[0], status)
        self.assertEqual(owner("POST", "/api/setup", {"password": "short"})[0], 400)
        self.assertEqual(early("GET", "/api/items")[0], 401)  # it used the first password
        self.assertEqual(self.device()("POST", "/api/join", {"code": left})[0], 403)
        self.assertEqual(self.device()("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 403)
        self.assertEqual(self.device()("POST", "/api/login", new)[0], 200)
        self.assertEqual((owner("GET", "/api/items")[0], other("GET", "/api/items")[0]), (200, 200))
        with mock.patch.object(auth, "fresh", (auth.fresh[0], auth.fresh[1] - 3700)):
            self.assertEqual(owner("POST", "/api/setup", new)[0], 403)

    def test_cookie_and_signing_out(self):
        self.owner()
        d = self.device()
        self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": "wrong"})[0], 403)
        self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": PASSWORD}, {"X-Forwarded-Proto": "https"})[0], 200)
        for part in ("HttpOnly", "SameSite=Lax", "Secure", f"Max-Age={auth.KEEP}"):  # also before PROXY is set, as in docs/internet.md
            self.assertIn(part, d.headers["Set-Cookie"])
        key = d.jar[auth.COOKIE]
        self.assertNotIn(key.encode(), Path(app.DB).read_bytes())
        self.assertEqual(d("GET", "/api/items")[0], 200)
        before = len(d("GET", "/api/access")[1]["devices"])
        d("POST", "/api/login", {"name": "sam", "password": PASSWORD})  # again on the same browser, over plain HTTP
        self.assertNotIn("Secure", d.headers["Set-Cookie"])
        self.assertEqual(len(d("GET", "/api/access")[1]["devices"]), before)
        key = d.jar[auth.COOKIE]
        self.assertEqual(d("POST", "/api/logout", {})[0], 200)
        d.jar[auth.COOKIE] = key  # a copy of the cookie is worth nothing now
        self.assertEqual(d("GET", "/api/items")[0], 401)

    def test_unused_devices_are_forgotten(self):
        d = self.owner()
        self.db.execute("UPDATE devices SET seen = seen - ?", (auth.KEEP + 1,))
        self.db.commit()
        self.assertEqual(d("GET", "/api/items")[0], 401)

    def test_art_is_for_every_device_that_is_signed_in(self):
        owner = self.owner()
        tv_set = self.joined(owner, True)
        body = tv.FIRST | {"art": True, "space": False}
        self.assertEqual([d("POST", "/api/tv", body)[0] for d in (self.device(), tv_set, owner)], [401, 403, 200])
        art = tv_set("GET", "/api/calendar")[1]["tv"]["art"]
        self.assertEqual((art["on"], len(art["pictures"])), (True, 24))
        # The answer isn't JSON, so ask for it by hand.
        self.assertEqual([self.device()("GET", "/api/art/great-wave")[0], tv_set("GET", "/api/art/../board")[0], tv_set("GET", "/api/art/")[0]], [401, 404, 404])
        bad = "feed-" + "a" * 24
        app.art_folder().mkdir(exist_ok=True)
        (app.art_folder() / bad).write_bytes(b"not a picture")
        self.assertEqual(tv_set("GET", f"/api/art/{bad}")[0], 404)

    def test_codes_and_a_tv_that_only_looks(self):
        owner = self.owner()
        owner("POST", "/api/items", {"name": "Dishes", "freq": "day"})
        code = owner("POST", "/api/code", {"look": True})[1]["code"]
        tv = self.device()
        self.assertEqual(tv("POST", "/api/join", {"code": code})[0], 200)
        self.assertEqual(self.device()("POST", "/api/join", {"code": code})[0], 403)  # once only
        self.assertEqual(tv("GET", "/api/items")[1][0]["name"], "Dishes")
        self.assertEqual((tv("GET", "/api/calendar")[0], tv("GET", "/api/session")[1]["role"]), (200, "look"))
        for method, path in ([("PATCH", "/api/items/1"), ("DELETE", "/api/items/1"), ("POST", "/api/items"), ("GET", "/api/settings"),
                              ("DELETE", "/api/devices/1")] + sorted(app.ACCESS)
                             + [("POST", "/api/" + p) for p in ("travel", "typed", "vacation", "all-day", "refresh", "calendars", "accounts", "settings")]):
            self.assertEqual(tv(method, path, {"done": True})[0], 403, (method, path))
        self.assertFalse(owner("GET", "/api/items")[1][0]["done"])
        code = owner("POST", "/api/code", {"look": False})[1]["code"]
        self.db.execute("UPDATE codes SET expires = ?", (int(time.time()),))
        self.db.commit()
        self.assertEqual(self.device()("POST", "/api/join", {"code": code})[0], 403)  # too old
        self.assertEqual(owner("POST", "/api/code", [])[0], 400)
        for _ in range(8):
            owner("POST", "/api/code", {"look": True})
        self.assertEqual(self.db.execute("SELECT count(*) FROM codes").fetchone()[0], auth.CODES)
        self.assertEqual(self.joined(owner, False)("PATCH", "/api/items/1", {"done": True})[0], 200)

    def test_backups_through_the_page(self):
        owner = self.owner()
        tv = self.joined(owner, True)
        owner("POST", "/api/items", {"name": "Dishes", "freq": "day"})
        self.assertEqual(owner("POST", "/api/backup/download", {"copy": None})[0], 400)
        self.assertEqual(owner("POST", "/api/backup/download", {"copy": None, "password": "wrong"})[0], 403)
        status, saved = owner("POST", "/api/backup/download", {"copy": None, "password": PASSWORD})
        self.assertEqual((status, saved[:15]), (200, b"SQLite format 3"))
        self.assertRegex(owner.headers["Content-Disposition"], r'^attachment; filename="wallminder-[\d-]+\.db"$')
        (name,) = owner("POST", "/api/backup/now", {})[1]["files"]
        self.assertEqual(owner("POST", "/api/backup/download", {"copy": name, "password": PASSWORD})[1][:15], b"SQLite format 3")
        self.assertEqual([owner("POST", "/api/backup/download", {"copy": n, "password": PASSWORD})[0] for n in ("../t.db", "wallminder-2020-01-01-000000.db", 5)] +
                         [owner("POST", "/api/backup/download", [])[0]], [400] * 4)
        self.assertEqual(owner("GET", "/api/backup/download")[0], 404)  # another website could open that
        out = self.device()
        for d, want in ((out, 401), (tv, 403)):
            self.assertEqual([d("POST", "/api/backup/download", {"copy": None})[0], d("GET", "/api/backup/about")[0]], [want] * 2)
            with mock.patch.object(app, "read") as read:
                self.assertEqual(self.upload(d, saved), want)
            read.assert_not_called()  # none of it is even read
        owner("DELETE", "/api/items/1")
        self.assertEqual((self.upload(owner, saved, None), self.upload(owner, saved, "wrong")), (400, 403))
        self.assertEqual(self.upload(owner, saved), 200)
        self.assertEqual(owner("GET", "/api/items")[1][0]["name"], "Dishes")  # and still signed in
        self.assertEqual(tv("GET", "/api/items")[0], 200)
        self.assertEqual((self.upload(owner, b"hello"), self.upload(owner, b"")), (400, 400))
        with mock.patch.object(backup, "LARGEST", 100):
            self.assertEqual(self.upload(owner, saved), 400)
        owner("DELETE", "/api/items/1")
        self.assertEqual([owner("POST", "/api/restore", {"copy": name} | extra)[0] for extra in ({}, {"password": "wrong"})], [400, 403])
        self.assertEqual(owner("POST", "/api/restore", {"copy": name, "password": PASSWORD})[0], 200)
        self.assertEqual(len(owner("GET", "/api/items")[1]), 1)
        for bad in ({"copy": "../t.db", "password": PASSWORD}, {"copy": "wallminder-2020-01-01-000000.db", "password": PASSWORD}, []):
            self.assertEqual(owner("POST", "/api/restore", bad)[0], 400)
        utf8_pw = "café % 100%"
        self.assertEqual(owner("POST", "/api/account", {"name": "Sam", "new": utf8_pw, "password": PASSWORD, "others": False})[0], 200)
        self.assertEqual(self.upload(owner, saved, utf8_pw), 200)

    def upload(self, d, data, password=PASSWORD):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(c.close)
        headers = {"Content-Type": "application/octet-stream", "Cookie": "; ".join(f"{k}={v}" for k, v in d.jar.items())}
        if password is not None:
            headers["X-Password"] = urllib.parse.quote(password, safe="")
        c.request("POST", "/api/restore", data, headers)
        r = c.getresponse()
        r.read()
        return r.status

    def test_an_app_gets_its_own_key(self):
        owner, phone = self.owner(), self.device()
        code = owner("POST", "/api/code", {"look": False})[1]["code"]
        status, got = phone("POST", "/api/join", {"code": code, "app": True, "name": "Sam's iPhone"})
        self.assertEqual((status, got["look"], phone.jar), (200, False, {}))
        self.assertEqual(phone("GET", "/api/items", headers={"Authorization": "Bearer " + got["key"]})[0], 200)
        self.assertEqual(owner("GET", "/api/access")[1]["devices"][0]["name"], "Sam's iPhone")

    def test_removing_a_device(self):
        owner = self.owner()
        tv = self.joined(owner, True, agent="Mozilla/5.0 (X11; Linux) Chrome/140 Safari")
        devices = owner("GET", "/api/access")[1]["devices"]
        self.assertEqual({(d["name"], d["look"], d["this"]) for d in devices}, {("Chrome on Linux", True, False), ("Safari on iPhone", False, True)})
        target = next(d["id"] for d in devices if d["look"])
        self.assertEqual(owner("DELETE", f"/api/devices/{target}")[0], 400)
        self.assertEqual(owner("DELETE", f"/api/devices/{target}", {"password": "wrong"})[0], 403)
        self.assertEqual(owner("DELETE", f"/api/devices/{target}", {"password": PASSWORD})[0], 200)
        self.assertEqual(auth.friends, {})  # cleared when a device is removed
        self.assertEqual(tv("GET", "/api/items")[0], 401)
        self.assertEqual(owner("GET", "/api/items")[0], 200)

    def test_guessing_is_slowed_down(self):
        self.owner()
        d, now, seen = self.device(), time.monotonic(), []
        with mock.patch.object(auth, "time", mock.Mock(wraps=time, monotonic=lambda: now)):  # not the web server's clock
            for _ in range(10):
                self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": "wrong"})[0], 403)
            self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 429)  # even the right one has to wait
            self.assertEqual(d.headers["Retry-After"], "61")
            for _ in range(10):  # other ways in still work, with a limit of their own
                self.assertEqual(d("POST", "/api/join", {"code": "1234"})[0], 403)
            self.assertEqual(d("POST", "/api/join", {"code": "1234"})[0], 429)
            now += 61
            self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": "wrong"})[0], 403)
            self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": "wrong"})[0], 429)
            now += 61
            for _ in range(3):
                self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 200)  # right ones don't count
            now += 3600
            threads = [threading.Thread(target=lambda: seen.append(self.device()("POST", "/api/login", {"name": "sam", "password": "wrong"})[0])) for _ in range(20)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(sorted(seen), [403] * 10 + [429] * 10)  # all at once doesn't get around it

    def test_many_addresses_share_a_limit(self):
        def wrong(n):
            with auth.guess("code", f"10.0.{n}.1"):
                raise auth.Refused(403, "no")

        for n in range(30):
            with self.assertRaisesRegex(auth.Refused, "no"):
                wrong(n)
        with self.assertRaisesRegex(auth.Refused, "Too many"):
            wrong(200)
        self.owner()("GET", "/api/items")
        self.assertEqual(self.device()("POST", "/api/join", {"code": "1"})[0], 403)  # where the owner comes from, a wrong one is still just wrong

    def test_slow_visitors_dont_keep_others_out(self):
        start = b"POST /api/login HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: 50\r\n"
        with mock.patch.object(app, "ARRIVING", 1):
            slow = [socket.create_connection(("127.0.0.1", self.port), timeout=5) for _ in range(150)]  # more than there are workers
            for i, s in enumerate(slow):
                self.addCleanup(s.close)
                s.sendall(start + b"\r\n{" if i % 2 else start)
            self.assertEqual(self.device()("GET", "/api/session")[0], 200)
            for s in slow[:2]:  # cut off in the end, before or after the headers
                answer = b""
                with contextlib.suppress(ConnectionError):
                    while part := s.recv(1000):
                        answer += part
                self.assertTrue(not answer or b" 408 " in answer, answer)

    def raw(self, data):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s, contextlib.suppress(ConnectionError):
            s.sendall(data)
            answer = b""
            while part := s.recv(65536):
                answer += part
        return answer

    def test_one_visitor_cant_take_all_the_time_or_places(self):
        pieces = b"POST /api/login HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
        self.assertIn(b" 400 ", self.raw(pieces + b"2\r\n{}\r\n0\r\n\r\n"))
        with mock.patch.object(app.Handler, "room", lambda self: 10 ** 6), mock.patch.object(app.Handler, "handle", lambda self: self.reply(200, {})):
            self.assertIn(b" 200 ", self.raw(pieces + b"1\r\nX\r\n" * 500 + b"0\r\n\r\n"))
            self.assertEqual(self.raw(pieces + b"1\r\nX\r\n" * 40000 + b"0\r\n\r\n"), b"")
        with mock.patch.object(app, "EACH", 20):
            many = [socket.create_connection(("127.0.0.1", self.port), timeout=5) for _ in range(20)]
            self.assertEqual(self.raw(b"GET /api/session HTTP/1.1\r\nHost: localhost\r\n\r\n"), b"")
            with mock.patch.object(auth, "proxies", [auth.ipaddress.ip_network("127.0.0.1")]):  # everyone comes through it
                self.assertEqual(self.device()("GET", "/api/session")[0], 200)
            for s in many:
                s.close()
            time.sleep(0.2)
            self.assertEqual(self.device()("GET", "/api/session")[0], 200)
            time.sleep(0.2)
            self.assertEqual(app.crowd, {})
        with mock.patch.object(app, "MOST", 5):
            many = [socket.create_connection(("127.0.0.1", self.port), timeout=5) for _ in range(12)]
            time.sleep(0.2)
            self.assertEqual(sum(app.crowd.values()), 5)
            for s in many:
                s.close()

    def test_someone_who_doesnt_read_the_answer_is_cut_off(self):
        with mock.patch.object(app.Handler, "handle", lambda self: self.reply(200, b"x" * 20_000_000)), mock.patch.object(app, "READING", 0.5), mock.patch.object(app, "PACE", 10 ** 9):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.sendall(b"GET /api/session HTTP/1.1\r\nHost: localhost\r\n\r\n")
                time.sleep(0.3)
                self.assertEqual(sum(app.crowd.values()), 1)
                time.sleep(0.6)
                self.assertEqual(app.crowd, {})

    def test_odd_requests(self):
        self.owner()
        host = b"Host: localhost\r\n"
        hidden = b"GET /api/session HTTP/1.1\r\n" + host + b"\r\n"
        for lines, status in ((b"nonsense\r\n\r\n", b"400"), (b"GET / HTTP/1.1\r\n\r\n", b"400"), (b"GET / HTTP/1.1\r\n" + host + b"X: " + b"x" * 200_000 + b"\r\n\r\n", b"400"),
                              (b"GET / HTTP/1.1\r\n" + host * 2 + b"\r\n", b"400"), (b"OPTIONS * HTTP/1.1\r\n" + host + b"\r\n", b"405"),
                              (b"GET /../app.py HTTP/1.1\r\n" + host + b"\r\n", b"404"), (b"GET /auth.py HTTP/1.1\r\n" + host + b"\r\n", b"404"), (b"GET /%2e%2e/data/board.db HTTP/1.1\r\n" + host + b"\r\n", b"404"),
                              (b"GET http://evil.example/ HTTP/1.1\r\n" + host + b"\r\n", b"404"),
                              (b"POST /api/login HTTP/1.1\r\n" + host + b"Content-Type: application/json\r\nContent-Length: 5\r\nContent-Length: 6\r\n\r\n{}   ", b"400"),
                              (b"POST /api/login HTTP/1.1\r\n" + host + b"Content-Type: application/json\r\nContent-Length: 20000\r\n\r\n" + b" " * 20000, b"400"),
                              (b"POST /api/login HTTP/1.1\r\n" + host + b"Content-Type: application/json\r\nContent-Length: 9000\r\n\r\n" + b"[" * 9000, b"400"),
                              # Two questions in one: only the first may count, however the second is hidden.
                              (hidden * 2, b"200"), (b"POST /api/login HTTP/1.1\r\n" + host + b"Content-Type: application/json\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n" + hidden, b"400")):
            answer = self.raw(lines)
            self.assertEqual((answer.split(b" ")[1:2], answer.count(b"HTTP/1.1 ")), ([status], 1), lines[:90])
            self.assertNotIn(b"import ", answer)

    def test_a_proxy_that_was_named_says_who_is_visiting(self):
        owner = self.owner()
        said = lambda who: {"X-Forwarded-For": who}
        self.assertEqual(owner("GET", "/api/access", headers=said("203.0.113.7"))[1]["proxy"], "127.0.0.1")
        with mock.patch.object(auth, "PROXY", ["127.0.0.0/8", "nope.invalid", "ipv6.proxy"]), \
                mock.patch.object(auth.socket, "getaddrinfo", side_effect=lambda name, *a: [(socket.AF_INET6, 0, 0, "", ("fd00::1", 0, 0, 0))] if name == "ipv6.proxy" else (_ for _ in ()).throw(OSError())):
            auth.find_proxies()
        self.assertTrue(auth.is_proxy(auth.number("fd00::1")))
        self.assertIsNone(owner("GET", "/api/access", headers=said("203.0.113.7"))[1]["proxy"])
        self.assertEqual(set(auth.friends), {"127.0.0.1", "203.0.113.7"})
        d, wrong, right = self.device(), {"name": "Sam", "password": "wrong"}, {"name": "Sam", "password": PASSWORD}
        for n in range(10):  # a made-up address in front doesn't get around it
            self.assertEqual(d("POST", "/api/login", wrong, said(f"198.51.100.{n}, 203.0.113.66"))[0], 403)
        self.assertEqual(d("POST", "/api/login", wrong, said("203.0.113.66"))[0], 429)
        self.assertEqual(d("POST", "/api/login", right, said("203.0.113.7"))[0], 200)  # nobody else has to wait
        for peer, header, who in (("192.0.2.1", "203.0.113.7", "192.0.2.1"), ("127.0.0.1", "", "127.0.0.1"), ("127.0.0.1", "x, 127.0.0.2", "127.0.0.1"),
                                  ("127.0.0.1", "203.0.113.7, 127.0.0.2", "203.0.113.7"), ("127.0.0.1", "2001:db8:1:2:3::4", "2001:db8:1::/56"), ("127.0.0.1", "203.0.113.7:5555", "203.0.113.7"), ("127.0.0.1", "[2001:db8:1:2::3]:55", "2001:db8:1::/56"),
                                  ("::ffff:127.0.0.1", "::ffff:203.0.113.7", "203.0.113.7"), ("", "", "")):
            self.assertEqual(auth.visitor(peer, header), who, (peer, header))

    def test_an_open_line_is_pointed_out(self):
        for host, proto, readable in (("8.8.8.8", None, True), ("8.8.8.8", "https", False), ("192.168.1.5:8020", None, False), ("100.100.1.1", None, False), ("localhost", "http", True), ("8.8.8.8", "HTTPS, http", False)):
            self.assertEqual(self.device(host=host)("GET", "/api/session", headers={"X-Forwarded-Proto": proto} if proto else {})[1]["readable"], readable, host)
        for peer, far in (("8.8.8.8", True), ("192.168.1.5", False), ("2606:4700::1", False), ("", False)):
            self.assertEqual(auth.readable({"Host": "board.example"}, peer), far, peer)

    def test_changing_the_account(self):
        owner, d = self.owner(), self.device()
        phone, tv = self.joined(owner, False), self.joined(owner, True)
        self.assertEqual(phone("POST", "/api/code", {"look": False})[0], 400)  # non-fresh device needs password for full-access code
        self.assertEqual(phone("POST", "/api/code", {"look": False, "password": "wrong"})[0], 403)
        self.assertEqual(owner("POST", "/api/code", {"look": False})[0], 200)  # it was just set up
        with mock.patch.object(auth, "fresh", ("", 0)):  # the board started again during the setup
            self.assertEqual([owner("POST", "/api/code", {"look": False} | extra)[0] for extra in ({}, {"password": PASSWORD})], [400, 200])
        left = phone("POST", "/api/code", {"look": False, "password": PASSWORD})[1]["code"]
        change = {"name": "Alex", "new": "12345678", "others": False}
        self.assertEqual(owner("POST", "/api/account", change | {"password": "wrong"})[0], 403)
        for bad in ({"new": "1234567"}, {"name": ""}, {"name": "x" * 61}, {"others": None}):
            self.assertEqual(owner("POST", "/api/account", change | {"password": PASSWORD} | bad)[0], 400, bad)
        status, access = owner("POST", "/api/account", change | {"password": PASSWORD})
        self.assertEqual((status, access["account"]), (200, {"name": "Alex", "password": True, "authenticator": False, "left": 0}))
        self.assertEqual((phone("GET", "/api/items")[0], d("POST", "/api/join", {"code": left})[0]), (200, 403))
        self.assertEqual(d("POST", "/api/login", {"name": "Alex", "password": PASSWORD})[0], 403)
        self.assertEqual(d("POST", "/api/login", {"name": "Sam", "password": "12345678"})[0], 403)
        self.assertEqual(d("POST", "/api/login", {"name": " alex ", "password": "12345678"})[0], 200)
        self.assertEqual(owner("POST", "/api/account", {"name": "Alex", "new": "", "others": True, "password": "12345678"})[0], 200)
        self.assertEqual([x("GET", "/api/items")[0] for x in (owner, phone, tv, d)], [200, 401, 401, 401])

    def test_authenticator_app(self):
        self.assertEqual(auth.six(base64.b32encode(b"12345678901234567890").decode(), 59 // 30), "287082")  # from RFC 6238
        owner, now = self.owner(), 1_800_000_000
        secret, right = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", {"name": "Sam", "password": PASSWORD}
        code = lambda late=0: auth.six(secret, now // 30 + late)
        with mock.patch.object(auth.time, "time", lambda: now):
            on = {"password": PASSWORD, "secret": secret, "code": code()}
            for bad, status in (({"password": "wrong"}, 403), ({"code": code(5)}, 400), ({"secret": "A"}, 400), ({"code": "\u0661\u0662\u0663\u0664\u0665\u0666"}, 400)):
                self.assertEqual(owner("POST", "/api/authenticator", on | bad)[0], status, bad)
            self.assertEqual(self.device()("POST", "/api/login", right)[0], 200)
            status, access = owner("POST", "/api/authenticator", on)
            self.assertEqual((status, access["account"]["left"], len(set(access["spare"]))), (200, 8, 8))
            self.assertNotIn(secret, json.dumps(owner("GET", "/api/access")[1]))
            d = self.device()
            self.assertEqual(d("POST", "/api/login", right)[1], {"code": True})
            self.assertEqual((d("GET", "/api/items")[0], d.jar), (401, {}))
            self.assertEqual(d("POST", "/api/login", {"name": "Sam", "password": "wrong", "code": code(1)})[0], 403)
            self.assertEqual(d("POST", "/api/login", right | {"code": code()})[0], 403)  # used to turn it on
            now += 60
            self.assertEqual(d("POST", "/api/login", right | {"code": code(-2)})[0], 403)  # too old
            self.assertEqual(d("POST", "/api/login", right | {"code": code()[:3] + " " + code()[3:]})[0], 200)
            self.assertEqual(self.device()("POST", "/api/login", right | {"code": code()})[0], 403)  # once only
            spare = access["spare"][0]
            self.assertEqual([self.device()("POST", "/api/login", right | {"code": c})[0] for c in (spare.upper(), spare, "nope")], [200, 403, 403])
            self.assertEqual(owner("GET", "/api/access")[1]["account"]["left"], 7)
            auth.friends.clear()  # these come from someone else
            for d in [self.device() for _ in range(10)]:
                auth.per_address.used.clear()
                self.assertIn(d("POST", "/api/login", right | {"code": "000000"})[0], (403, 429))
            now += 60
            self.assertEqual(self.device()("POST", "/api/login", right | {"code": code()})[0], 429)
            with mock.patch.object(auth, "proxies", [auth.ipaddress.ip_network("127.0.0.1")]):  # whoever used them up can't keep the owner out at home
                auth.remember_friend("203.0.113.7")
                self.assertEqual([self.device()("POST", "/api/login", right | {"code": code()}, {"X-Forwarded-For": ip})[0] for ip in ("203.0.113.8", "203.0.113.7")], [429, 200])
            now += 60
            self.assertEqual(self.device()("POST", "/api/login", right | {"code": access["spare"][1]})[0], 200)  # a recovery code still works
            self.assertEqual(owner("POST", "/api/authenticator", {"off": True, "password": "wrong"})[0], 403)
            self.assertEqual(owner("POST", "/api/authenticator", {"off": True, "password": PASSWORD})[1]["account"], {"name": "Sam", "password": True, "authenticator": False, "left": 0})
            self.assertEqual(self.device()("POST", "/api/login", right)[0], 200)

    def test_a_board_from_before_accounts(self):
        self.owner()
        with self.db:
            kept = auth.owner(self.db)["password"]
            auth.put(self.db, "password", kept)
            self.db.execute("DROP TABLE accounts")
            for table in ("devices", "codes"):
                self.db.execute(f"ALTER TABLE {table} DROP COLUMN account")
            self.db.execute("PRAGMA user_version = 1")
        app.init()
        account = auth.owner(self.db)
        self.assertEqual((account["name"], account["password"], auth.get(self.db, "password")), ("", kept, None))
        self.assertEqual([r["account"] for r in self.db.execute("SELECT account FROM devices")], [account["id"]])
        d = self.device()
        self.assertEqual(d("POST", "/api/login", {"name": "Alex", "password": "wrong"})[0], 403)
        self.assertEqual(d("POST", "/api/login", {"name": "Alex", "password": PASSWORD})[0], 200)  # whoever signs in first chooses the name
        self.assertEqual(self.device()("POST", "/api/login", {"name": "Sam", "password": PASSWORD})[0], 403)

    def held(self, name, during):
        """Lets something else happen while a slow step of the server is under way."""
        real = getattr(auth, name)

        def step(*a, **k):
            answer = real(*a, **k)
            if during:
                during.pop()()
            return answer

        return mock.patch.object(auth, name, step)

    def forget(self):
        with contextlib.closing(app.connect()) as db, db:
            self.code = auth.reset(db)

    def test_thrown_out_while_a_slow_step_runs(self):
        owner = self.owner()
        d = self.device()
        with self.held("stretch", [self.forget]):  # the old password, checked just before a reset
            self.assertEqual(d("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 403)
        self.assertEqual(d("GET", "/api/items")[0], 401)
        owner = self.owner()
        srv = self.service(owner)
        with self.held("ask", [lambda: self.assertEqual(owner("POST", "/api/sso", {"off": True, "password": PASSWORD})[0], 200)]):
            where, d = self.come_back(srv)
        self.assertEqual((where, d("GET", "/api/items")[0]), ("/?problem=list", 401))
        with self.held("ask", [self.forget]):
            self.assertEqual(owner("POST", "/api/sso", self.config)[0], 401)
        self.assertIsNone(auth.sso(self.db))

    def test_the_first_of_two_names_stays(self):
        self.owner()
        with self.db:
            self.db.execute("UPDATE accounts SET name = ''")  # as on a board from before accounts
        login = lambda name: self.device()("POST", "/api/login", {"name": name, "password": PASSWORD})[0]
        with self.held("stretch", [lambda: self.assertEqual(login("Sam"), 200)]):
            self.assertEqual(login("Alex"), 403)
        self.assertEqual(auth.owner(self.db)["name"], "Sam")

    def test_failed_sign_ins_dont_hide_an_error(self):
        with contextlib.redirect_stderr(io.StringIO()) as said:
            for _ in range(40):
                self.device()("GET", "/api/sso/callback")
            with mock.patch.object(app.Handler, "do_GET", side_effect=RuntimeError("broken")):
                self.assertEqual(self.device()("GET", "/")[0], 500)
        self.assertEqual((said.getvalue().count("Sign-in with"), said.getvalue().count("RuntimeError: broken")), (30, 1))

    def test_a_removed_device_can_not_finish_a_slow_change(self):
        owner = self.owner()
        for body, path, step in (({"finder": "https://evil.example", "home": "1 Home St"}, "/api/settings", (maps, "find")),
                                 ({"kind": "other", "url": "https://evil.example", "user": "u", "password": "p"}, "/api/accounts", (caldav, "new_account")),
                                 ({"url": "https://evil.example/a.ics"}, "/api/calendars", (webcal, "new_feed"))):
            gone = self.joined(owner, False)
            answer = {"find": ("1,2", "1 HOME ST"), "new_account": ({"url": "https://evil.example", "home": "", "user": "u", "password": "p"}, {}), "new_feed": {"url": "x", "name": "x"}}[step[1]]

            def slow(*a):
                other = next(d["id"] for d in owner("GET", "/api/access")[1]["devices"] if not d["this"])
                self.assertEqual(owner("DELETE", f"/api/devices/{other}", {"password": PASSWORD})[0], 200)
                return answer

            with mock.patch.object(*step, slow):
                self.assertEqual(gone("POST", path, body)[0], 401, path)
        after = owner("GET", "/api/settings")[1]
        self.assertEqual((after["finder"], after["accounts"], after["calendars"]), ("", [], []))

    def test_removed_device_can_not_come_back(self):
        owner = self.owner()
        gone = self.joined(owner, False)
        code = gone("POST", "/api/code", {"look": False, "password": PASSWORD})[1]["code"]
        body = json.dumps({"look": False, "password": PASSWORD}).encode()
        half = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(half.close)
        half.sendall(f"POST /api/code HTTP/1.0\r\nHost: localhost\r\nCookie: {auth.COOKIE}={gone.jar[auth.COOKIE]}\r\n"
                     f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body[:-1])
        time.sleep(0.2)
        other = next(d["id"] for d in owner("GET", "/api/access")[1]["devices"] if not d["this"])
        self.assertEqual(owner("DELETE", f"/api/devices/{other}", {"password": PASSWORD})[0], 200)
        half.sendall(body[-1:])
        self.assertIn(b" 401 ", half.recv(100))
        self.assertEqual(self.device()("POST", "/api/join", {"code": code})[0], 403)

    def test_a_stolen_device_doesnt_help_to_guess(self):
        owner = self.owner()
        tv, phone = self.joined(owner, True), self.joined(owner, False)
        wrong = {"name": "Sam", "password": "wrong", "others": False}
        with mock.patch.object(auth, "proxies", [auth.ipaddress.ip_network("127.0.0.1")]):
            self.assertEqual(tv("GET", "/api/items", headers={"X-Forwarded-For": "203.0.113.9"})[0], 200)
            self.assertNotIn("203.0.113.9", auth.friends)
            tried = [phone("POST", "/api/account", wrong, {"X-Forwarded-For": f"203.0.113.{n}"})[0] for n in range(12)]
        self.assertEqual(tried, [403] * 10 + [429] * 2)

    def test_friends_expire_and_local_http_checks_peer(self):
        now = time.monotonic()
        with mock.patch.object(auth, "time", mock.Mock(wraps=time, monotonic=lambda: now)):
            auth.remember_friend("203.0.113.7")
            self.assertTrue(auth.is_friend("203.0.113.7"))
            now += auth.FRIEND_TTL + 1
            self.assertFalse(auth.is_friend("203.0.113.7"))
        conn = net.LocalHTTP("127.0.0.1")
        fake_sock = mock.Mock()
        fake_sock.getpeername.return_value = ("8.8.8.8", 80)
        with mock.patch.object(net.http.client.HTTPConnection, "connect", lambda self: setattr(self, "sock", fake_sock)):
            with self.assertRaises(OSError):
                conn.connect()
        fake_sock.close.assert_called_once()

    def test_waiting_for_others_uses_up_no_tries(self):
        with mock.patch.object(auth, "everyone", auth.Limit(3, 600)):
            for n in range(3):
                with self.assertRaises(ValueError), auth.guess("password", f"198.51.100.{n}"):
                    raise ValueError
            for _ in range(20):
                with self.assertRaises(auth.Refused), auth.guess("password", "203.0.113.7"):
                    pass
            self.assertNotIn(("password", "203.0.113.7"), auth.per_address.used)
        for _ in range(20):  # and someone who has to wait for tries of their own takes none away from the others
            with contextlib.suppress(ValueError, auth.Refused), auth.guess("password", "198.51.100.9"):
                raise ValueError
        self.assertAlmostEqual(auth.everyone.left("password"), 10, delta=0.1)

    def test_the_real_program(self):
        silent = socket.create_server(("127.0.0.1", 0))  # takes calls, never answers
        self.addCleanup(silent.close)
        with socket.create_server(("127.0.0.1", 0)) as s:
            port = s.getsockname()[1]
        env = os.environ | {"PORT": str(port), "DB_PATH": str(Path(app.DB).parent / "real.db"), "PROXY": "127.0.0.1"}
        board = subprocess.Popen([sys.executable, "-u", str(Path(app.__file__))], env=env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(board.stdout.close)
        self.addCleanup(board.kill)
        self.code = board.stdout.readline().split()[-1]
        d = Device(port)
        for _ in range(100):
            with contextlib.suppress(ConnectionError):
                if d("GET", "/api/session")[0] == 200:
                    break
            time.sleep(0.05)
        with mock.patch.object(auth, "COOKIE", f"board-{port}"):
            self.assertEqual(d("POST", "/api/setup", {"code": self.code, "name": "Sam", "password": PASSWORD})[0], 200)
        self.assertIsNone(d("GET", "/api/access", headers={"X-Forwarded-For": "203.0.113.7"})[1]["proxy"])  # it looked up PROXY
        account = {"kind": "other", "url": f"http://127.0.0.1:{silent.getsockname()[1]}", "user": "jo", "password": "test"}
        def add():
            with contextlib.suppress(OSError, http.client.HTTPException):
                d("POST", "/api/accounts", account)

        threading.Thread(target=add, daemon=True).start()
        self.addCleanup(silent.accept()[0].close)  # the board is waiting for it now
        begun = time.monotonic()
        board.terminate()
        self.assertEqual(board.wait(20), 0)
        self.assertLess(time.monotonic() - begun, 5)

    def test_page_runs_only_its_own_code(self):
        d = self.device()
        page = d("GET", "/")[1]
        policy = d.headers["Content-Security-Policy"]
        ids = re.findall(rb'\sid="([^"$]+)"', page)
        ids += [p + i for i in re.findall(rb'\sid="\$\{p\}(\w+)"', page) for p in (b"p", b"n", b"o", b"h")]  # the ways to get alerts
        self.assertEqual([i for i in ids if ids.count(i) > 1], [])  # the page would find only the first
        scripts = re.findall(rb"<script[^>]*>(.*?)</script>", page, re.S)
        self.assertEqual(len(scripts), 2)
        for code in scripts:
            self.assertIn(base64.b64encode(hashlib.sha256(code).digest()).decode(), policy)
        self.assertNotIn("unsafe-inline", policy.split("script-src")[1].split(";")[0])
        self.assertNotRegex(page.decode(), r"<[^>]+\son\w+=")

    def test_only_known_names(self):
        for host, status in (("192.168.1.5:8020", 200), ("[::1]:8020", 200), ("localhost", 200), ("evil.example", 421), ("evil.example:8020", 421),
                             ("localhost.evil.example", 421), ("", 421), ("board.home", 421), ("a@localhost:x", 421)):
            for path in ("/", "/api/session"):
                self.assertEqual(self.device(host=host or "\t")("GET", path)[0], status, host)
        with mock.patch.object(auth, "HOSTS", {"board.home"}):
            self.assertEqual(self.device(host="Board.home:8020")("GET", "/")[0], 200)
            self.assertEqual(self.device(host="x.board.home")("GET", "/")[0], 421)

    def test_reset_keeps_chores(self):
        owner = self.owner()
        owner("POST", "/api/items", {"name": "Dishes", "freq": "day"})
        self.service(owner)
        waiting = owner("POST", "/api/code", {"look": False})[1]["code"]
        with self.db:
            auth.put(self.db, "finder", "http://192.168.1.66/theirs")
            auth.put(self.db, "zone", "Europe/Berlin")
            self.db.execute(f"INSERT INTO drives VALUES ({','.join('9' * len(self.db.execute('PRAGMA table_info(drives)').fetchall()))})")
            app.load_settings(self.db)
            auth.remember_friend("192.0.2.9")
            self.code = auth.reset(self.db)
            # Simulate reset-password running in another process: in-memory settings and friends are still stale.
            maps.FINDER = "http://192.168.1.66/theirs"
            auth.remember_friend("192.0.2.9")
        with mock.patch.object(caldav, "refresh"), mock.patch.object(webcal, "refresh"), mock.patch.object(maps, "find", side_effect=AssertionError("should not ask old finder")):
            app.check()
        self.assertEqual((maps.FINDER, auth.is_friend("192.0.2.9")), ("off", False))
        self.assertEqual((owner("GET", "/api/items")[0], self.device()("POST", "/api/join", {"code": waiting})[0]), (401, 403))
        self.assertEqual(self.device()("GET", "/api/sso/start")[0], 404)  # an intruder may have pointed it at their own service
        again = self.owner()
        self.assertEqual(self.db.execute("SELECT count(*) FROM drives").fetchone()[0], 0)
        self.assertEqual([i["name"] for i in again("GET", "/api/items")[1]], ["Dishes"])
        now = again("GET", "/api/settings")[1]
        self.assertEqual((now["finder"], now["router"], now["zone"]), ("off", "", "Europe/Berlin"))

    def service(self, owner, **change):
        srv = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), Service))
        srv.url, srv.about, srv.person, srv.token, srv.sent, srv.asked = f"http://127.0.0.1:{srv.server_port}", {}, {}, {}, {}, []
        self.config = {"name": "Authelia", "address": srv.url, "client": "wall", "secret": "s/c:t", "board": f"http://127.0.0.1:{self.port}",
                       "people": ["sam"], "groups": [], "password": PASSWORD} | change
        self.assertEqual(owner("POST", "/api/sso", self.config)[0], 200)
        return srv

    def come_back(self, srv, d=None, **query):
        """Signs in through the service. Says where the browser ends up."""
        d = d or self.device()
        self.assertEqual(d("GET", "/api/sso/start")[0], 302)
        srv.sent = dict(parse_qsl(urlsplit(d.headers["Location"]).query))
        q = {"code": "good", "state": srv.sent["state"]} | query
        with contextlib.redirect_stderr(io.StringIO()) as self.said:
            d("GET", "/api/sso/callback?" + urllib.parse.urlencode(q))
        return d.headers["Location"], d

    def test_service_lets_in_only_the_list(self):
        srv = self.service(self.owner())
        self.assertEqual(self.device()("GET", "/api/session")[1]["sso"], {"name": "Authelia", "start": f"http://127.0.0.1:{self.port}/api/sso/start"})
        where, d = self.come_back(srv)
        self.assertEqual((where, d("GET", "/api/items")[0], srv.asked), ("/", 200, ["Bearer a1"]))
        self.assertEqual((srv.sent["scope"], srv.sent["code_challenge_method"]), ("openid profile groups", "S256"))
        access = d("GET", "/api/access")[1]
        self.assertEqual(access["devices"][0]["name"], "Safari on iPhone, sam")
        self.assertNotIn("s/c:t", json.dumps(access))
        for people, groups, person, ok in (
                (["jo"], [], {}, False), ([], ["home"], {}, True), (["Sam"], [], {}, False),  # the owner's list is as written
                (["sam"], [], {"preferred_username": "\u017fam"}, False), ([], ["sam"], {}, False), (["home"], [], {}, False),  # a name is not a group
                (["Sam@Example.com"], [], {}, True), (["sam@example.com"], [], {"email_verified": False}, False),
                (["sam@example.com"], [], {"email_verified": "false"}, False),
                (["jo@example.com"], [], {"preferred_username": "jo@example.com"}, False),  # anyone could pick that user name
                (["strasse@example.com"], [], {"email": "stra\u00dfe@example.com"}, False), (["jo"], ["x"], {"groups": "x"}, False)):
            owner = self.device()
            owner("POST", "/api/login", {"name": "sam", "password": PASSWORD})
            self.assertEqual(owner("POST", "/api/sso", self.config | {"people": people, "groups": groups})[0], 200)
            srv.person = person
            where, d = self.come_back(srv)
            self.assertEqual((where, d("GET", "/api/items")[0]), ("/", 200) if ok else ("/?problem=list", 401), (people, groups, person))
            auth.per_address.used.clear()

    def test_service_answers_are_checked(self):
        srv = self.service(self.owner())
        for token in ({"iss": "https://other"}, {"aud": "other"}, {"aud": ["wall", "other"]}, {"azp": "other"}, {"exp": time.time() - 999},
                      {"nonce": "old"}, {"sub": "someone else"}, {"sub": ""}):
            srv.token = token
            where, d = self.come_back(srv)
            self.assertEqual((where, d("GET", "/api/items")[0]), ("/?problem=failed", 401), token)
            auth.per_address.used.clear()
        srv.token = {}
        self.assertEqual(self.come_back(srv, state="made-up")[0], "/?problem=failed")
        self.assertEqual(self.come_back(srv, code="stolen")[0], "/?problem=failed")
        self.assertNotIn("stolen", self.said.getvalue())
        out = self.device()  # a link from someone else, with a state and code that are good for their browser
        with contextlib.redirect_stderr(io.StringIO()):
            out("GET", f"/api/sso/callback?code=good&state={srv.sent['state']}")
        self.assertEqual((out.headers["Location"], out("GET", "/api/items")[0]), ("/?problem=failed", 401))
        with mock.patch.object(auth, "service", auth.Limit(1, 60)):
            self.come_back(srv, code="bad")
            where = self.come_back(srv)[0]
        self.assertEqual(where, "/?problem=wait")

    def test_slow_tries_keep_nobody_out(self):
        srv, go, answer, tries = self.service(self.owner()), threading.Event(), Service.do_POST, []
        self.addCleanup(go.set)

        def slow(handler):
            tries.append(1)
            go.wait(10) if len(tries) <= 5 else None
            answer(handler)

        with mock.patch.object(Service, "do_POST", slow):
            def stranger():
                d = self.device()
                d("GET", "/api/sso/start")
                state = dict(parse_qsl(urlsplit(d.headers["Location"]).query))["state"]
                d("GET", "/api/sso/callback?" + urllib.parse.urlencode({"code": "made-up", "state": state}))

            strangers = [threading.Thread(target=stranger) for _ in range(5)]
            with contextlib.redirect_stderr(io.StringIO()):
                for t in strangers:
                    t.start()
                until = time.monotonic() + 5
                while len(tries) < 5 and time.monotonic() < until:
                    time.sleep(0.01)
                self.assertEqual((len(tries), self.come_back(srv)[0]), (5, "/"))
                go.set()
                for t in strangers:
                    t.join()

    def test_service_down_and_password_off(self):
        owner = self.owner()
        srv = self.service(owner)
        self.assertEqual(owner("POST", "/api/password", {"on": False, "password": PASSWORD})[0], 400)  # not before it is known to work
        d = self.come_back(srv)[1]
        self.assertEqual(d("POST", "/api/password", {"on": False, "password": PASSWORD})[0], 200)
        self.assertEqual(self.device()("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 403)
        self.assertEqual(d("POST", "/api/password", {"on": True, "password": PASSWORD})[0], 200)
        with mock.patch.object(auth, "ask", side_effect=OSError("down")):
            self.assertEqual(self.come_back(srv)[0], "/?problem=failed")
            self.assertEqual(self.device()("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 200)
        d("POST", "/api/password", {"on": False, "password": PASSWORD})
        with self.db:
            self.code = auth.reset(self.db)
        self.owner()
        self.assertEqual(self.device()("POST", "/api/login", {"name": "sam", "password": PASSWORD})[0], 200)

    def test_service_settings(self):
        owner = self.owner()
        srv = self.service(owner)
        signed = self.come_back(srv)[1]
        for path, body in (("/api/sso", self.config), ("/api/sso", {"off": True}), ("/api/password", {"on": False})):  # not from a phone left unlocked
            for password, status in (("wrong", 403), ("", 400)):
                with mock.patch.object(auth, "ask", side_effect=AssertionError("should not contact service before password check")):
                    self.assertEqual(signed("POST", path, body | {"password": password})[0], status, (path, password))
        for bad in ({"people": []}, {"people": "sam"}, {"address": "http://auth.example.com"}, {"address": "ftp://x"}, {"client": ""},
                    {"board": "http://unknown.example"}, {"board": "http://127.0.0.1/x"}, {"address": srv.url + "/other"}, []):
            self.assertEqual(owner("POST", "/api/sso", self.config | bad if isinstance(bad, dict) else bad)[0], 400, bad)
        for about in ({"issuer": "https://other"}, {"token_endpoint": "http://evil.example/token"}, {"authorization_endpoint": None},
                      {"authorization_endpoint": "https://x\r\nSet-Cookie: a=b"}):
            srv.about = about
            self.assertEqual(owner("POST", "/api/sso", self.config)[0], 400, about)
        srv.about = {}
        self.assertEqual(signed("GET", "/api/items")[0], 200)  # nothing was saved
        other = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), Service))
        other.url, other.about = f"http://127.0.0.1:{other.server_port}", {}
        self.config.pop("secret")
        self.assertEqual(owner("POST", "/api/sso", self.config | {"address": other.url})[0], 400)  # the saved secret isn't for this one
        self.assertEqual(owner("POST", "/api/sso", self.config | {"people": ["jo"]})[0], 200)
        self.assertEqual(signed("GET", "/api/items")[0], 401)  # the list changed
        srv.about = {"token_endpoint_auth_methods_supported": None}
        self.assertEqual(owner("POST", "/api/sso", self.config)[0], 200)
        srv.about = {}
        self.assertEqual(owner("POST", "/api/sso", {"off": True, "password": PASSWORD})[0], 200)
        self.assertEqual((owner("GET", "/api/access")[1]["sso"], self.device()("GET", "/api/sso/start")[0]), (None, 404))

    def invited(self, owner, name="Robin", password="another long phrase"):
        """Someone the owner invited, who chose a password. Returns their browser and number."""
        status, access = owner("POST", "/api/people", {"name": name, "password": PASSWORD})
        self.assertEqual(status, 200, access)
        d = self.device()
        self.assertEqual(d("POST", "/api/join", {"code": access["code"]})[0], 200)
        self.assertTrue(d("GET", "/api/session")[1]["choose"])
        self.assertEqual(d("POST", "/api/setup", {"password": password})[0], 200)
        self.assertFalse(d("GET", "/api/session")[1]["choose"])
        return d, next(p["id"] for p in access["people"] if p["name"] == name)

    def chores(self, d):
        return [i["name"] for i in d("GET", "/api/items")[1]]

    def test_everyone_has_their_own(self):
        owner = self.owner()
        robin, id = self.invited(owner)
        day = datetime.now().replace(microsecond=0) + timedelta(hours=1)
        owner("POST", "/api/items", {"name": "Mine", "freq": "day"})
        robin("POST", "/api/items", {"name": "Robin's", "freq": "day"})
        self.assertEqual((self.chores(owner), self.chores(robin)), (["Mine"], ["Robin's"]))
        mine = owner("GET", "/api/items")[1][0]["id"]
        self.assertEqual(robin("PATCH", f"/api/items/{mine}", {"done": True})[0], 404)
        robin("DELETE", f"/api/items/{mine}")
        self.assertEqual(robin("POST", "/api/items", {"name": "x", "freq": "day", "shared": True})[0], 400)
        self.assertEqual(self.chores(owner), ["Mine"])
        with mock.patch.object(webcal, "new_feed", lambda url, person: {"url": url, "name": "Secret"}), mock.patch.object(app, "wake"):
            robin("POST", "/api/calendars", {"url": "https://example.com/a.ics"})
            other = owner("POST", "/api/calendars", {"url": "https://example.com/a.ics"})[1]["calendars"][0]["id"]  # the same link is fine for someone else
        (feed,) = robin("GET", "/api/settings")[1]["calendars"]
        self.assertNotEqual(feed["id"], other)
        for gone in ({"remove": feed["id"]}, {"id": feed["id"], "mine": False}):  # not hers to change
            self.assertEqual([c["mine"] for c in owner("POST", "/api/calendars", gone)[1]["calendars"]], [True])
        self.assertEqual(len(robin("GET", "/api/settings")[1]["calendars"]), 1)
        webcal.got[id, feed["id"]] = {"events": [{"start": int(day.timestamp() * 1000), "end": int(day.timestamp() * 1000) + 1, "title": "Doctor", "location": "", "address": "",
                                                  "shared": "", "all_day": False}], "skipped": 0, "ok": True}
        robin("POST", "/api/travel", {"title": "Doctor", "minutes": 20})
        robin("POST", "/api/vacation", {"on": True, "until": None})
        robin("POST", "/api/all-day", {"hide": True})
        robin("POST", "/api/pookie", {"on": True, "text": "No", "after": 1})
        with mock.patch.object(net, "check_line"):
            robin("POST", "/api/alerts/ntfy", {"server": "https://ntfy.example.com"} | EVERY_ALERT)
        cal, hers = owner("GET", "/api/calendar")[1], robin("GET", "/api/calendar")[1]
        self.assertEqual((cal["events"], cal["vacation"]["on"], cal["hide_all_day"], cal["pookie"]["on"], owner("POST", "/api/alerts", {})[1]["ntfy"]), ([], False, False, False, None))
        self.assertEqual(([e["manual"] for e in hers["events"]], hers["vacation"]["on"], hers["hide_all_day"], hers["pookie"]["text"]), ([20], True, True, "No"))
        for d in (owner, robin):  # nor on their TVs
            self.assertEqual(len(self.joined_as(d, True)("GET", "/api/items")[1]), 1)

        # Alerts go to the right person, also when someone else's go wrong.
        robin("POST", "/api/vacation", {"on": False})
        found = {}
        with mock.patch.object(alerts, "check", lambda db, now, find: found.update({db.person: [a[1] for a in find(EVERY_ALERT)]}) or db.person == 1 and 1 / 0), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.closing(app.connect()) as db:
            now = datetime.now()
            with mock.patch.object(app, "listing", lambda db: []), mock.patch.object(app, "datetime", mock.Mock(wraps=datetime, now=lambda: day - timedelta(minutes=20))):
                for _ in app.each(db):
                    app.alert(db)
            self.assertIsNone(db.person)
        self.assertEqual(found, {1: [], id: ["Doctor"]})

    def joined_as(self, d, look, password="another long phrase", **more):
        new = self.device()
        code = d("POST", "/api/code", {"look": look, "password": password} | more)[1]["code"]
        self.assertEqual(new("POST", "/api/join", {"code": code})[0], 200)
        return new

    def test_only_the_owner_changes_the_board(self):
        owner = self.owner()
        robin, id = self.invited(owner)
        with self.db:
            auth.put(self.db, "home", "1 Home St")
            app.load_settings(self.db)
        for path in {p for _, p in app.OWNERS} | {"/api/backup", "/api/backup/about", "/api/backup/now", "/api/backup/download"}:
            self.assertEqual([d("POST", path, {"password": "another long phrase"})[0] for d in (robin, self.joined_as(owner, True))], [403, 403], path)
        self.assertEqual(robin("GET", "/api/backup/about")[0], 403)
        self.assertEqual((owner("GET", "/api/settings")[1]["home"], robin("GET", "/api/settings")[1]["home"]), ("1 Home St", ""))
        access = robin("GET", "/api/access")[1]
        self.assertEqual((access["people"], access["owner"], len(access["devices"]), access["account"]["name"]), ([], False, 1, "Robin"))
        hers = access["devices"][0]["id"]
        owner("DELETE", f"/api/devices/{hers}", {"password": PASSWORD})  # each person's devices are their own
        self.assertEqual(robin("GET", "/api/items")[0], 200)
        phone = self.joined_as(robin, False)
        change = {"name": "Robin", "new": "", "others": True, "password": "another long phrase"}
        self.assertEqual(robin("POST", "/api/account", change | {"name": " sam"})[0], 400)  # taken
        self.assertEqual(robin("POST", "/api/account", change)[0], 200)
        self.assertEqual([d("GET", "/api/items")[0] for d in (owner, robin, phone)], [200, 200, 401])

    def test_inviting_someone(self):
        owner = self.owner()
        for bad, status in (({"name": "SAM"}, 400), ({"name": ""}, 400), ({"name": "x", "password": "wrong"}, 403), ({"id": 1}, 400), ({"id": 1, "remove": True}, 400), ({"id": 99}, 400), ([], 400)):
            self.assertEqual(owner("POST", "/api/people", {"password": PASSWORD} | bad if isinstance(bad, dict) else bad)[0], status, bad)
        robin, id = self.invited(owner)
        self.assertEqual(robin("POST", "/api/setup", {"password": "yet another one"})[0], 403)  # only the first one goes without the old one
        login = lambda name, password: self.device()("POST", "/api/login", {"name": name, "password": password})[0]
        self.assertEqual([login("robin", "another long phrase"), login("Robin", PASSWORD), login("Sam", "another long phrase"), login("Sam", PASSWORD), login("Nobody", PASSWORD)], [200, 403, 403, 200, 403])
        robin("POST", "/api/items", {"name": "Hers", "freq": "day"})
        code = owner("POST", "/api/people", {"id": id, "password": PASSWORD})[1]["code"]  # she forgot it
        self.assertEqual((robin("GET", "/api/items")[0], login("Robin", "another long phrase"), login("Robin", "00:00")), (401, 403, 403))
        self.assertEqual((robin("POST", "/api/join", {"code": code})[0], self.chores(robin)), (200, ["Hers"]))
        self.assertEqual(robin("POST", "/api/code", {"look": False, "password": "x"})[0], 400)  # first a password
        tv = self.joined_as(robin, True)
        self.assertEqual(tv("POST", "/api/setup", {"password": "the TV's own one"})[0], 403)
        self.assertEqual(robin("POST", "/api/setup", {"password": "a third long phrase"})[0], 200)
        with self.db:
            self.db.person = id
            auth.put(self.db, "ntfy", "{}")
            app.set_travel(self.db, {"title": "x", "minutes": 5})
        self.assertEqual(owner("POST", "/api/people", {"id": id, "remove": True, "password": PASSWORD})[1]["people"], [])
        self.assertEqual(([d("GET", "/api/items")[0] for d in (robin, tv, owner)], login("Robin", "a third long phrase")), ([401, 401, 200], 403))
        for table in ("items", "travel", "settings", "devices", "codes"):
            self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table} WHERE account = ?", (id,)).fetchone()[0], 0, table)
        with mock.patch.object(auth, "PEOPLE", 1):
            self.assertEqual(owner("POST", "/api/people", {"name": "Kim", "password": PASSWORD})[0], 400)

    def test_a_reset_is_for_the_owner_only(self):
        owner = self.owner()
        robin, _ = self.invited(owner)
        owner("POST", "/api/items", {"name": "Mine", "freq": "day"})
        self.forget()
        self.assertEqual([d("GET", "/api/items")[0] for d in (owner, robin)], [401, 200])
        self.assertTrue(self.device()("GET", "/api/session")[1]["setup"])
        self.assertEqual(self.device()("POST", "/api/setup", {"code": self.code, "name": "robin", "password": PASSWORD})[0], 400)
        self.assertEqual(self.device()("POST", "/api/login", {"name": "Robin", "password": "another long phrase"})[0], 200)
        owner = self.owner()
        self.assertEqual((self.chores(owner), owner("GET", "/api/session")[1]["owner"]), (["Mine"], True))

    def test_the_other_service_knows_who_is_who(self):
        owner = self.owner()
        srv = self.service(owner)  # sam is on its list
        robin, id = self.invited(owner)
        robin("POST", "/api/items", {"name": "Hers", "freq": "day"})
        srv.person = {"preferred_username": "robin", "email": "robin@example.com", "groups": []}
        self.assertEqual(self.come_back(srv)[0], "/?problem=list")
        say = lambda name, who=id: owner("POST", "/api/people", {"id": who, "sso": name, "password": PASSWORD})[0]
        for name in ("robin", "Robin", "Robin@example.com"):
            self.assertEqual(say(name), 200)
            where, d = self.come_back(srv)
            self.assertEqual((where, self.chores(d), d("GET", "/api/session")[1]["owner"]), ("/", ["Hers"], False), name)
        srv.person["email_verified"] = False
        self.assertEqual(self.come_back(srv)[0], "/?problem=list")
        # With a group on the owner's list, a member still must not land in the owner's account on case mismatch, unchecked email, or matching account name.
        self.assertEqual(owner("POST", "/api/sso", self.config | {"people": ["sam"], "groups": ["home"]})[0], 200)
        srv.person = {"preferred_username": "rob", "email": "robin@example.com", "email_verified": False, "groups": ["home"]}
        self.assertEqual(self.come_back(srv)[0], "/?problem=list")
        srv.person = {"preferred_username": "robin@example.com", "email": None, "groups": ["home"]}
        self.assertEqual(self.come_back(srv)[0], "/?problem=list")
        self.assertEqual(say("Sid"), 200)
        srv.person = {"preferred_username": "\u017fid", "groups": ["home"]}  # folds to "sid", but is another name
        self.assertEqual(self.come_back(srv)[0], "/?problem=list")
        self.assertEqual(say("Robin@example.com"), 200)
        _, kim = self.invited(owner, "Kim")
        srv.person = {"preferred_username": "kim", "email": "kim@example.com", "email_verified": True, "groups": ["home"]}
        self.assertEqual(self.come_back(srv)[0], "/?problem=list")
        self.assertEqual((say("ROBIN@example.com", kim), say("x" * 301), say("sam")), (400, 400, 200))
        srv.person = {}
        self.assertEqual(self.chores(self.come_back(srv)[1]), ["Hers"])  # the name of a person goes before the list, which is the owner's
        self.assertEqual(owner("POST", "/api/sso", {"off": True, "password": PASSWORD})[0], 200)
        self.assertEqual({a["sso"] for a in auth.people(self.db)}, {""})

    def test_a_family(self):
        owner = self.owner()
        robin, id = self.invited(owner)
        self.assertEqual(owner("POST", "/api/family", {"on": True, "password": PASSWORD})[1]["family"], True)
        owner("POST", "/api/items", {"name": "Mine", "freq": "day"})
        robin("POST", "/api/items", {"name": "Hers", "freq": "day"})
        robin("POST", "/api/items", {"name": "Bins", "freq": "day", "shared": True})
        self.assertEqual((self.chores(owner), self.chores(robin)), (["Mine", "Bins"], ["Hers", "Bins"]))
        bins = next(i for i in owner("GET", "/api/items")[1] if i["shared"])["id"]
        self.assertEqual(owner("PATCH", f"/api/items/{bins}", {"done": True})[0], 200)
        self.assertEqual([i["done"] for i in robin("GET", "/api/items")[1]], [False, True])
        owner("PATCH", f"/api/items/{bins}", {"done": False})
        self.assertEqual([owner("POST", "/api/code", {"look": True} | extra)[0] for extra in ({}, {"password": "wrong"})], [400, 403])
        self.assertEqual([robin("POST", "/api/code", {"look": True} | extra)[0] for extra in ({}, {"password": "wrong"})], [400, 403])
        self.assertEqual(robin("POST", "/api/code", {"look": True, "alone": True})[0], 200)  # a personal TV needs no password
        tv, alone = self.joined_as(owner, True, password=PASSWORD), self.joined_as(owner, True, password=PASSWORD, alone=True)
        robin_tv, robin_alone = self.joined_as(robin, True), self.joined_as(robin, True, alone=True)
        self.assertEqual((self.chores(tv), self.chores(alone)), (["Sam: Mine", "Robin: Hers", "Bins"], ["Mine", "Bins"]))
        owner_devices = owner("GET", "/api/access")[1]["devices"]
        self.assertEqual([d["alone"] for d in owner_devices].count(True), 1)
        shared_by_robin = [d for d in owner_devices if d.get("by") == "Robin"]
        self.assertEqual(len(shared_by_robin), 1)  # owner sees Robin's family TV, not her personal TV or phone
        self.assertFalse(any("by" in d for d in robin("GET", "/api/access")[1]["devices"]))  # members see only their own
        owner_tv_id = next(d["id"] for d in owner_devices if d["look"] and not d["alone"] and "by" not in d)
        robin_alone_id = next(d["id"] for d in robin("GET", "/api/access")[1]["devices"] if d["look"] and d["alone"])
        robin("DELETE", f"/api/devices/{owner_tv_id}", {"password": "another long phrase"})
        self.assertEqual(tv("GET", "/api/items")[0], 200)  # member can't remove owner's TV
        owner("DELETE", f"/api/devices/{robin_alone_id}", {"password": PASSWORD})
        self.assertEqual(robin_alone("GET", "/api/items")[0], 200)  # owner can't remove member's personal TV here
        self.assertEqual(owner("DELETE", f"/api/devices/{shared_by_robin[0]['id']}", {"password": PASSWORD})[0], 200)
        self.assertEqual(robin_tv("GET", "/api/items")[0], 401)  # owner can remove member's family TV
        owner("POST", "/api/vacation", {"on": True, "until": None})
        self.assertEqual([(i["name"], i["now"]) for i in tv("GET", "/api/items")[1]], [("Sam: Mine", False), ("Robin: Hers", True), ("Bins", True)])
        self.assertFalse(tv("GET", "/api/calendar")[1]["vacation"]["on"])  # someone is home
        owner("POST", "/api/family", {"on": False})
        self.assertEqual([self.chores(d) for d in (owner, robin, tv, alone)], [["Mine"], ["Hers", "Bins"], ["Mine"], ["Mine"]])
        self.assertFalse(any(i["shared"] for i in robin("GET", "/api/items")[1]))
        owner("POST", "/api/family", {"on": True, "password": PASSWORD})
        owner("PATCH", f"/api/items/{bins}", {"shared": False})  # Robin added it, so nobody can take it away
        self.assertEqual((self.chores(owner), self.chores(robin)), (["Mine"], ["Hers", "Bins"]))
        robin("PATCH", f"/api/items/{bins}", {"shared": True})
        robin("POST", "/api/items", {"name": "Plants", "freq": "day", "shared": True})
        owner("POST", "/api/people", {"id": id, "remove": True, "password": PASSWORD})
        self.assertEqual(self.chores(owner), ["Mine", "Bins", "Plants"])  # what is for everyone stays
        self.assertEqual(self.chores(tv), ["Mine", "Bins", "Plants"])  # no names with only one person

    def test_one_person_cant_hold_up_the_others(self):
        owner = self.owner()
        robin, id = self.invited(owner)
        self.assertEqual([owner("POST", "/api/family", {"on": True} | more)[0] for more in ({}, {"password": "wrong"})], [400, 403])  # an unlocked phone isn't enough

        def rename():
            with contextlib.closing(app.connect()) as db, db:
                db.execute("UPDATE accounts SET name = 'Rob' WHERE id = ?", (id,))

        with self.held("stretch", [rename]):  # they keep changing their sign-in
            self.assertEqual(owner("POST", "/api/family", {"on": True, "password": PASSWORD})[0], 200)
        with mock.patch.object(auth, "PEOPLE", 10_000):  # room for two each
            for title in "abc":
                robin("POST", "/api/travel", {"title": title, "minutes": 5})
            self.assertEqual([robin("POST", "/api/items", {"name": "x", "freq": "day"})[0] for _ in range(3)], [200, 200, 400])
            self.assertEqual(owner("POST", "/api/items", {"name": "x", "freq": "day"})[0], 200)
        self.assertEqual([r["title"] for r in self.db.execute("SELECT title FROM travel ORDER BY title")], ["b", "c"])

    def test_a_familys_calendars_on_the_tv(self):
        owner = self.owner()
        _, robin = self.invited(owner)
        _, kim = self.invited(owner, "Kim")
        event = lambda title, shared="", hour=1: {"start": 4_000_000_000_000 + hour, "end": 4_000_000_000_000 + hour, "title": title, "location": "", "address": "", "shared": shared, "all_day": False}
        some = {1: [event("Dentist"), event("Swimming", "Robin's", 2), event("School", "School", 4)], robin: [event("Swimming", hour=2), event("Party", hour=3), event("Dinner", hour=5), event("School", "School", 4)],
                kim: [event("Party", hour=3), event("Dinner", hour=5)]}
        some[1].append(event("Dinner", hour=5))
        with self.db:
            for person, events in some.items():
                self.db.person = person
                auth.put(self.db, "webcals", '[{"id":1,"url":"https://x.example","name":"x"}]')
                webcal.got[person, 1] = {"events": events, "skipped": 0, "ok": person != kim}
            self.db.person = kim
            app.set_travel(self.db, {"title": "Party", "minutes": 30})
            app.load_settings(self.db)
        found = {"events": [e for e in app.everything(1)]}
        self.assertEqual(len(found["events"]), 4)
        with mock.patch.object(app, "everything", lambda person: [e | {"drives": True} for e in some[person]]):
            cal = app.all_calendars(self.db)
        self.assertEqual([(e["title"], e["shared"], e["manual"]) for e in cal["events"]],
                         [("Sam: Dentist", "", None), ("Robin: Swimming", "", None), ("Robin and Kim: Party", "", 30), ("School", "School", None), ("Dinner", "", None)])
        self.assertEqual((cal["state"], cal["old"], self.db.person), ("error", True, kim))

    def test_backups_know_whose_is_whose(self):
        owner = self.owner()
        robin, id = self.invited(owner)
        owner("POST", "/api/items", {"name": "Mine", "freq": "day"})
        robin("POST", "/api/items", {"name": "Hers", "freq": "day"})
        robin("POST", "/api/travel", {"title": "Doctor", "minutes": 20})
        with self.db:
            for table in ("accounts", "devices"):
                self.assertGreater(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 1)
            self.db.person = id
            auth.put(self.db, "webcals", '[{"id":7,"url":"https://x.example","name":"x"}]')
            auth.put(self.db, "last_id", "7")
        saved = Path(self.dir.name, "saved.db")
        backup.make(app.DB, saved)
        for secret in [a["password"] for a in auth.people(self.db)]:
            self.assertNotIn(secret.encode(), saved.read_bytes())
        kim, _ = self.invited(owner, "Kim")
        for d, name in ((owner, "New"), (robin, "New too"), (kim, "Later")):
            d("POST", "/api/items", {"name": name, "freq": "day"})
        self.assertEqual(app.restore(self.db, saved, lambda: app.hold(self.db))["new_people"], [])
        self.assertEqual([self.chores(d) for d in (owner, robin, kim)], [["Mine"], ["Hers"], ["Later"]])  # who came after the backup keeps theirs
        self.assertEqual([len(d("GET", "/api/settings")[1]["calendars"]) for d in (owner, robin, kim)], [0, 1, 0])
        self.assertEqual(len({i for d in (owner, robin, kim) for i in [d("GET", "/api/items")[1][0]["id"]]}), 3)
        # On another computer, where Robin is the owner and Sam isn't known yet.
        elsewhere = os.path.join(self.dir.name, "other", "t.db")
        os.mkdir(os.path.dirname(elsewhere))
        with mock.patch.object(app, "DB", elsewhere):
            app.init()
            with contextlib.closing(app.connect()) as db:
                db.person = auth.first_account(db, "robin", PASSWORD)
                db.commit()
                self.assertEqual(app.restore(db, saved, lambda: app.hold(db))["new_people"], ["Sam"])
                self.assertEqual([(a["name"], bool(a["password"]), [i["name"] for i in app.listing(db)], db.execute("SELECT count(*) FROM travel WHERE account = ?", (db.person,)).fetchone()[0])
                                  for a in app.each(db)], [("robin", True, ["Hers"], 1), ("Sam", False, ["Mine"], 0)])
        # Restoring can't push the board past the 20-person limit, or create a duplicate "Owner" name.
        with mock.patch.object(auth, "PEOPLE", 2):
            extra = os.path.join(self.dir.name, "limit", "t.db")
            os.mkdir(os.path.dirname(extra))
            with mock.patch.object(app, "DB", extra):
                app.init()
                with contextlib.closing(app.connect()) as db:
                    auth.first_account(db, "Alex", PASSWORD)
                    db.execute("INSERT INTO accounts (name, password) VALUES ('Pat', '')")
                    db.commit()
                    with self.assertRaises(backup.TooMany):
                        app.restore(db, saved, lambda: app.hold(db))
                    self.assertEqual([a["name"] for a in auth.people(db)], ["Alex", "Pat"])
        dup = Path(self.dir.name, "dup.db")
        dup.write_bytes(saved.read_bytes())
        with contextlib.closing(sqlite3.connect(dup)) as db, db:
            db.execute("UPDATE accounts SET name = '' WHERE id = 1")
            db.execute("INSERT INTO accounts (name, password) VALUES ('Owner', '')")
        with contextlib.closing(app.connect()) as db:
            db.execute("DELETE FROM accounts WHERE name = 'Kim'")
            db.execute("UPDATE accounts SET name = 'Owner' WHERE name = 'Sam'")
            db.commit()
            self.assertEqual(app.restore(db, dup, lambda: app.hold(db))["new_people"], ["Owner 2"])
            self.assertEqual(len({a["name"].casefold() for a in auth.people(db)}), len(auth.people(db)))
        app.load_settings(self.db)

    def test_a_board_from_before_there_were_several_people(self):
        owner = self.owner()
        owner("POST", "/api/items", {"name": "Mine", "freq": "day"})
        with self.db:
            for statement in ("ALTER TABLE items DROP COLUMN account", "ALTER TABLE items DROP COLUMN shared", "ALTER TABLE devices DROP COLUMN alone", "ALTER TABLE codes DROP COLUMN alone",
                              "ALTER TABLE accounts DROP COLUMN sso", "DROP TABLE travel", "DROP TABLE settings", "CREATE TABLE travel (title TEXT PRIMARY KEY, minutes INTEGER NOT NULL)",
                              "CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)", "INSERT INTO travel VALUES ('Doctor', 20)", "INSERT INTO settings VALUES ('clock', '24')",
                              """INSERT INTO settings VALUES ('vacation', '{"from": "2027-01-01", "until": null}')""", "PRAGMA user_version = 4"):
                self.db.execute(statement)
        app.init()
        first = auth.owner(self.db)["id"]
        self.assertEqual((self.chores(owner), app.CLOCK, owner("GET", "/api/calendar")[1]["vacation"]["on"]), (["Mine"], "24", True))
        self.assertEqual([tuple(r) for r in self.db.execute("SELECT * FROM travel")], [(first, "Doctor", 20)])
        self.assertEqual(self.device()("POST", "/api/login", {"name": "Sam", "password": PASSWORD})[0], 200)


if __name__ == "__main__":
    unittest.main()
