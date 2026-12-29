"""Alerts: what to say and when, to the browsers, ntfy, Pushover and Home Assistant. Each is off until someone turns it on.

The iPhone app makes its own alerts, with the same rules for when to leave.
"""
import hashlib
import http.client
import json
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit

import auth
import net
import push
import webcal

EARLY = 15 * 60  # seconds: the first alert before it is time to leave
LATE = 10 * 60  # an alert that couldn't be sent for this long isn't worth much any more
MOST = 50  # browsers
HOURLY = 20  # alerts about appointments, for each browser or service, since a calendar of someone else's can hold thousands
SERVICES = ("ntfy", "pushover", "hass")
WEBHOOK = re.compile(r"(https?://[^/]+)/api/webhook/([\w-]{1,200})", re.ASCII)  # on Home Assistant itself
PUBLIC_WEBHOOK = re.compile(r"https://[^/]+/[^/]{20,}")  # what Home Assistant Link gives out


def travel(e, cushion):
    """Minutes to allow before an event, as in leave.mjs."""
    if e["manual"] is not None:
        return e["manual"]
    drive = e["auto"] if e["live"] is None else e["live"]
    return drive + cushion if drive else 0


def coming(events, items, cushion, starts, choice, now, clock):
    """The alerts to have out by now, as (which one, title, body, place, seconds it stays useful).
    `starts` is when the chore day starts. Vacation mode is already in `items`: nothing on them is wanted then."""
    out, stamp, today = [], now.timestamp(), (now - timedelta(hours=starts)).date()
    if choice["leave"]:
        for e in events:
            minutes = travel(e, cushion)
            start = e["start"] / 1000
            leave = start - minutes * 60
            if e["shared"] or e["all_day"] or not minutes or not leave - EARLY <= stamp < min(leave + LATE, start):
                continue
            left = -int((stamp - leave) // 60)
            say = f"Leave in {left} min" if stamp < leave else "Time to leave"
            out.append((f"{'soon' if stamp < leave else 'leave'}|{e['start']}|{e['title']}", e["title"], f"{say}. Starts at {clock(datetime.fromtimestamp(start))}.",
                        e["location"], int(start - stamp)))

    def then(hhmm):
        """That time in today's chore day, which goes on after midnight."""
        at = datetime.combine(today, datetime.strptime(hhmm, "%H:%M").time())
        return at + timedelta(days=at.hour < starts)

    def is_time(hhmm):
        return 0 <= stamp - then(hhmm).timestamp() < LATE

    def some(names):
        return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")

    wanted = [i for i in items if i["now"]]
    if choice["chores"]:
        for at in sorted({i["at"] for i in wanted if i["at"]}):
            if is_time(at):
                names = [i["name"] for i in wanted if i["at"] == at]
                out.append((f"chores|{today}|{at}", names[0] if len(names) == 1 else f"{len(names)} chores now", "It's time for this one." if len(names) == 1 else some(names), "", 4 * 3600))
    left = [i["name"] for i in wanted if i["group"] == "day"]
    if choice["left"] and left and is_time(choice["left"]):
        out.append((f"left|{today}|{choice['left']}", "1 chore left today" if len(left) == 1 else f"{len(left)} chores left today", some(left), "", 4 * 3600))
    return out


# What is saved, in settings that never go into a backup: `push_key`, `pushes`, `alerted` and one for each of SERVICES.

def pushes(db):
    """The browsers to tell. One that signed out or was removed gets nothing from then on."""
    here = {r[0] for r in db.execute("SELECT id FROM devices WHERE seen > ?", (time.time() - auth.KEEP,))}
    return [p for p in auth.saved(db, "pushes", "[]") if p["device"] in here]


def targets(db):
    return [(hashlib.sha256(p["endpoint"].encode()).hexdigest()[:16], p) for p in pushes(db)] + [(name, to) for name in SERVICES if (to := auth.saved(db, name, "null"))]


def key(db):
    if not auth.get(db, "push_key"):
        db.execute("INSERT OR IGNORE INTO settings (account, name, value) VALUES (0, 'push_key', ?)", (push.new_key().hex(),))
    return bytes.fromhex(auth.get(db, "push_key"))


def choices(body):
    out = {name: body.get(name) for name in ("leave", "chores", "left")}
    if not isinstance(out["leave"], bool) or not isinstance(out["chores"], bool):
        raise ValueError("leave and chores must be true or false")
    if out["left"] is not None and not (isinstance(out["left"], str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", out["left"], re.ASCII)):
        raise ValueError("left must be a time or null")
    return out


def about(db, me, endpoint):
    mine = next((p for p in pushes(db) if p["endpoint"] == endpoint and p["device"] == me["id"]), None)
    return {"key": push.b64(push.public_of(key(db))), "here": mine and mine["choice"], "ntfy": auth.saved(db, "ntfy", "null"),
            "pushover": shown(auth.saved(db, "pushover", "null")), "hass": auth.saved(db, "hass", "null")}


def shown(pushover):
    """The key and token never leave the server."""
    return pushover and {"choice": pushover["choice"]}


def set_push(db, me, body):
    others = [p for p in pushes(db) if p["endpoint"] != body.get("endpoint")]
    if body.get("off") is not True:
        new = push.good(body.get("subscription"))
        others = [p for p in others if p["endpoint"] != new["endpoint"] and p["device"] != me["id"]]
        if len(others) >= MOST:
            raise ValueError("That's the most devices the board can alert")
        others.append(new | {"device": me["id"], "choice": choices(body)})
    auth.put(db, "pushes", json.dumps(others))


def random_name():
    """Long enough that nobody can guess it, since the name is all that keeps others out."""
    return "wallminder-" + "-".join("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(5)) for _ in range(4))


def set_service(db, name, body, address):
    """Turns on ntfy, Pushover or Home Assistant, or changes it. `address` was already looked at."""
    if body.get("off") is True:
        return auth.drop(db, name)
    old, new = auth.saved(db, name, "{}"), {"choice": choices(body)}
    if name == "ntfy":
        if urlsplit(address).path:  # ntfy has none, and at home nothing else may be called
            raise ValueError("Use only the ntfy server's address, such as https://ntfy.sh")
        new |= {"server": address, "topic": old["topic"] if old.get("server") == address else random_name()}
    elif name == "hass":
        if not urlsplit(address).path:  # only where Home Assistant is, so the board makes up the webhook
            now = WEBHOOK.fullmatch(old.get("url", ""))
            address = old["url"] if now and now[1] == address else f"{address}/api/webhook/{random_name()}"
        if not WEBHOOK.fullmatch(address) and not PUBLIC_WEBHOOK.fullmatch(address):
            raise ValueError("Use Home Assistant's address, such as http://192.168.1.30:8123, or the whole address of a webhook")
        new["url"] = address
    else:
        for part, what in (("user", "user key"), ("token", "app token")):
            typed = body.get(part) or old.get(part)  # left empty, it stays the same
            if not isinstance(typed, str) or not re.fullmatch(r"[A-Za-z0-9]{30}", typed.strip(), re.ASCII):
                raise ValueError(f"A Pushover {what} has 30 letters and numbers. Copy it again")
            new[part] = typed.strip()
    auth.put(db, name, json.dumps(new))


def tell(name, to, kind, title, body, seconds, urgent):
    """Through one of SERVICES. Without the place, since others can read this."""
    handlers, body = [], body[:300]
    if name == "pushover":
        url = "https://api.pushover.net/1/messages.json"
        data = urlencode({"token": to["token"], "user": to["user"], "title": title, "message": body, "ttl": max(seconds, 60)})
    elif name == "ntfy":
        url = to["server"] + "/"
        data = json.dumps({"topic": to["topic"], "title": title, "message": body, "priority": 4 if urgent else 3})
    else:
        url, data = to["url"], json.dumps({"kind": kind, "title": title, "message": body})
        if not WEBHOOK.fullmatch(url):
            handlers = [webcal.SecureHandler]  # at home, only a webhook may be called and nothing else
    req = urllib.request.Request(url, data.encode(), {"Content-Type": "application/x-www-form-urlencoded" if name == "pushover" else "application/json", "User-Agent": "wallminder/1.0"})

    def send():
        net.check_line(url)
        push.post(req, *handlers)

    net.within(15, urlsplit(url).netloc, send)


def test(db, me, body):
    title, text, own = "Alerts work", "This is a test from your board.", key(db)
    db.commit()  # before anything slow
    try:
        if (name := body.get("to")) in SERVICES:
            if not (to := auth.saved(db, name, "null")):
                raise ValueError("Turn on alerts first")
            return tell(name, to, "test", title, text, 300, False)
        mine = next((p for p in pushes(db) if p["endpoint"] == body.get("endpoint") and p["device"] == me["id"]), None)
        if not mine:
            raise ValueError("Turn on alerts first")
        push.send(own, mine, {"title": title, "body": text, "tag": "test"})
    except push.Gone:
        raise ValueError("This browser stopped its alerts. Turn them off here, then on again.")
    except urllib.error.HTTPError as e:
        if body.get("to") == "pushover" and e.code < 500:
            raise ValueError("Pushover refused it. " + ("You have no messages left this month." if e.code == 429 else "Check your user key and your app token."))
        raise ValueError(f"The server that passes alerts on refused it, with error {e.code}." + (" It may want a sign-in, which the board can't do." if e.code in (401, 403) else ""))
    except (OSError, http.client.HTTPException, UnicodeError):
        raise ValueError("Couldn't reach the server that passes alerts on. Try again in a minute.")


def check(db, now, find):
    """Sends what is due and wasn't sent yet. `find(choice)` gives the alerts. One that fails is tried again in the next round, until it is too late."""
    if not (all_of_them := targets(db)):
        return
    own, stamp = key(db), now.timestamp()
    db.commit()
    sent = {k: at for k, at in auth.saved(db, "alerted", "{}").items() if stamp - at < 2 * 86400}
    for name, target in all_of_them:
        lately = sum(at > stamp - 3600 and k.startswith((f"{name}|soon|", f"{name}|leave|")) for k, at in sent.items())
        for which, title, body, place, useful in find(target["choice"]):
            mark, urgent, title = f"{name}|{which}", which.startswith(("soon", "leave")), title[:100]  # an invitation can have a very long one, and there is room for 4000 bytes
            if mark in sent or urgent and lately >= HOURLY:
                continue
            if (name, target) not in targets(db):  # turned off or changed while the ones before it were sent
                break
            failed = None
            try:
                if name in SERVICES:
                    tell(name, target, which.partition("|")[0], title, body, useful, urgent)
                else:
                    tag = which.partition("|")[2][:100]  # so that the second alert for an appointment replaces the first
                    push.send(own, target, {"title": title, "body": f"{body} {place}".strip()[:300], "tag": tag})
            except push.Gone:
                db.execute("BEGIN IMMEDIATE")
                auth.put(db, "pushes", json.dumps([p for p in pushes(db) if p["endpoint"] != target["endpoint"]]))
                db.commit()
                break
            except Exception as e:  # the address and the channel's name are private, so they stay out of the log
                print("Alert failed:", type(e).__name__, getattr(e, "code", ""), file=sys.stderr, flush=True)
                failed = getattr(e, "code", 500)
            if failed and failed not in (400, 413) and not (name == "pushover" and failed < 500):  # Pushover asks not to repeat what it refused
                break  # tried again in the next round. The rest would most likely fail too, and make the others wait
            sent[mark] = int(stamp)  # also when it was refused for good
            lately += urgent
            auth.put(db, "alerted", json.dumps(sent))
            db.commit()
            if failed:
                break
