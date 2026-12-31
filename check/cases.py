"""Prints the chore rules as test cases in JSON, so that a copy of the rules in another language can be checked against this board.

Run: .venv/bin/python check/cases.py > cases.json

"chores": each case starts with no chores. Do its steps in order. A step has "now" (local time) and at most one of
"add": body, "change": body with "id", "delete": id, "vacation": body, or "family": true or false. No action means that time passed.
Before each action, a vacation whose end has come is turned off. After it, "rows" is what must be stored and "list" is what the
board shows at "now". "error" is the message for an action that must be refused, or "missing" for a chore that isn't there.

"typed": what /api/typed answers to "body" at "now".
"""
import json
import os
import random
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app
import auth

MON = datetime(2027, 1, 4, 9)  # a Monday


def at(days=0, hour=9, minute=0):
    return (MON + timedelta(days)).replace(hour=hour, minute=minute).isoformat(timespec="minutes")


def add(name, freq="once", **more):
    return {"add": {"name": name, "freq": freq} | more}


def change(item, **body):
    return {"change": body, "id": item}


def step(when, action=None):
    return {"now": when} | (action or {})


# name, then its steps
CASES = {
    "how often a tick lasts": [
        step(at(), add("Dishes", "day")), step(at(), add("Laundry", "week")), step(at(), add("Filter", "month")), step(at(), add("Call the bank")),
        step(at(), change(1, done=True)), step(at(), change(2, done=True)), step(at(), change(3, done=True)), step(at(), change(4, done=True)),
        step(at(1, 3, 59)), step(at(1, 4)), step(at(7)), step(at(28)), step(at(75)),
    ],
    "a second tick and an undo": [
        step(at(), add("Dishes", "day")), step(at(), change(1, done=True)), step(at(1), change(1, done=True)), step(at(1, 10), change(1, done=True)),
        step(at(1, 11), change(1, done=False)), step(at(1, 12), change(1, done=False)), step(at(20)),
    ],
    "a tick after midnight counts for the evening before": [step(at(), add("Dishes", "day")), step(at(1, 1), change(1, done=True)), step(at(1, 4))],
    "when a tick was done": [
        step(at(), add("Laundry", "week")), step(at(), add("Filter", "month")), step(at(0, 14, 5), change(1, done=True)), step(at(1, 0, 30), change(2, done=True)),
        step(at(2)), step(at(9)), step(at(27)),
    ],
    "later": [
        step(at(), add("Dishes", "day")), step(at(), change(1, later=True)), step(at(), change(1, later=True)), step(at(1)), step(at(1), change(1, later=True)),
        step(at(1), change(1, later=False)), step(at(1), change(1, later=True)), step(at(2), change(1, later=True)), step(at(3), change(1, done=True)),
        step(at(3), change(1, later=True)), step(at(4)),
    ],
    "weekdays": [
        step(at(), add("Bins", "week", weekdays=[3, 0, 3])), step(at(), add("Yoga", "week", weekdays=[1, 2, 4])), step(at(), add("Gym", "week", weekdays=[5])),
        step(at(), change(1, done=True)), step(at(), change(2, done=True)), step(at(1)), step(at(2)), step(at(2), change(2, done=True)), step(at(3)),
        step(at(4), change(1, done=True)), step(at(4), change(1, done=False)), step(at(5)), step(at(6)), step(at(7)), step(at(12), change(3, done=True)),
        step(at(12), change(3, done=False)), step(at(12), change(3, done=True)), step(at(13)), step(at(14)),
    ],
    "a missed weekday that goes away": [
        step(at(), add("Bins", "week", weekdays=[0], dismiss=True)), step(at(), add("Mop", "week", weekdays=[0])), step(at(1)), step(at(1), change(1, later=True)),
        step(at(2)), step(at(7), change(1, later=True)), step(at(8)), step(at(8), change(1, dismiss=False)), step(at(15)),
    ],
    "parts of the day": [
        step(at(0, 7), add("Pills", "day", at="08:00")), step(at(0, 7), add("Walk", "day", at="17:00")), step(at(0, 7), add("Read", "day", at="20:00")),
        step(at(0, 7), add("Call", at="12:00")), step(at(0, 7), add("Anything", "day")), step(at(0, 8)), step(at(0, 17)), step(at(1, 1)), step(at(1, 5)),
        step(at(1, 5), change(2, at=None)), step(at(1, 5), change(4, later=True)), step(at(2, 5)),
    ],
    "a one-off for a day": [
        step(at(), add("Today", due=at()[:10])), step(at(), add("Tomorrow", due=at(1)[:10])), step(at(), add("Friday", due=at(4)[:10], at="12:00")),
        step(at(), add("In spring", due="2027-04-15")), step(at(), add("Next year", due="2028-04-15")), step(at(), add("No day")),
        step(at(), add("Gone", due=at(-1)[:10])), step(at(1)), step(at(1), change(1, later=True)), step(at(2)), step(at(2), change(2, done=True)),
        step(at(2), change(3, due=at(1)[:10])), step(at(2), change(3, due=at(5)[:10])), step(at(2), change(4, due=None)), step(at(4)),
        step(at(4), change(1, done=True)), step(at(10)), step(at(10), change(1, due=at(20)[:10])), step(at(10), change(5, later=True)),
    ],
    "changing how often": [
        step(at(), add("A", "day")), step(at(), change(1, done=True)), step(at(1), change(1, freq="once")), step(at(1), change(1, done=True)),
        step(at(1), change(1, freq="week", weekdays=[1])), step(at(1), change(1, done=False)), step(at(1), change(1, weekdays=[1, 3])),
        step(at(1), change(1, weekdays=[3])), step(at(1), change(1, done=True)), step(at(1), change(1, weekdays=[2, 3])), step(at(2)),
        step(at(2), change(1, weekdays=None)), step(at(2), change(1, freq="month")), step(at(2), change(1, freq="once", due=at(3)[:10])),
        step(at(2), change(1, freq="day")), step(at(2), change(1, name="  B  ")),
    ],
    "new days for one ticked today": [step(at(), add("A", "week")), step(at(), change(1, done=True)), step(at(), change(1, weekdays=[0, 2])), step(at(2))],
    "vacation": [
        step(at(), add("Bins", "week", weekdays=[1])), step(at(), add("Dishes", "day")), step(at(), add("Call")), step(at(), {"vacation": {"on": True, "until": at(10)[:10]}}),
        step(at(3)), step(at(3), {"vacation": {"on": True, "until": at(9)[:10]}}), step(at(9)), step(at(10), {"vacation": {"on": True, "until": None}}),
        step(at(17)), step(at(17), {"vacation": {"on": False}}), step(at(17), {"vacation": {"on": False}}),
        step(at(17), {"vacation": {"on": True, "until": at(17)[:10]}}), step(at(17), {"vacation": {"on": "yes"}}), step(at(17), {"vacation": {"on": True, "until": "soon"}}),
    ],
    "late before a vacation stays late": [
        step(at(), add("Bins", "week", weekdays=[0])), step(at(1), {"vacation": {"on": True}}), step(at(9)), step(at(9), {"vacation": {"on": False}}),
    ],
    "for everyone": [
        step(at(), add("Not yet", shared=True)), step(at(), {"family": True}), step(at(), add("Bins", "week", weekdays=[1], shared=True)), step(at(), add("Mine", "day")),
        step(at(), {"vacation": {"on": True}}), step(at(9)), step(at(9), {"vacation": {"on": False}}), step(at(9), change(2, shared=True)),
        step(at(9), change(1, shared=False)), step(at(9), {"family": False}), step(at(9)),
    ],
    "refused": [
        step(at(), add("")), step(at(), add("x" * 201)), step(at(), {"add": {"name": "No frequency"}}), step(at(), add("A", "year")), step(at(), add("A", "week", weekdays=[])),
        step(at(), add("A", "week", weekdays=[7])), step(at(), add("A", due="tomorrow")), step(at(), add("A", at="09:00")), step(at(), add("A", "day", dismiss="yes")), step(at(), {"add": []}),
        step(at(), change(9, done=True)), step(at(), {"delete": 9}), step(at(), add("A")), step(at(), {"delete": 1}), step(at(), change(1, done=True)),
    ],
}

PHRASES = (
    "Call Steve", "Call Steve tomorrow at noon", "tomorrow at noon call Steve", "Tomorrow: call Steve", "Call Steve, tommorow evening.", "Call Steve tonight",
    "Call Steve today", "Movie friday night", "Call mom wednesday", "Call mom this wednesday", "Call mom next monday", "Renew passport in two weeks",
    "Pay rent on the 1st", "Dentist on Friday, January 8th", "Party Feb 29", "Party Feb 30", "Pay taxes 2027-04-15", "Take pills every morning",
    "Trash every mon, wed, and fri at 5pm", "Trash on Tuesdays", "Every week on Monday mop the floor", "Yoga every weekday", "Vacuum weekly", "Pay rent every month",
    "Call Steve at 3:30 pm tomorrow", "Call Steve at 15:00", "Write essay sat 10am", "Lunch 12:30pm fri", "Dinner friday evening at 7", "Dinner friday at 7",
    "Bins every day at 6am", "Feed the cat every day at 8am and 8pm", "Call Steve at noon", "Call Steve in the morning", "Stretch at 8am", "Call Steve at 3pm",
    "Trash every mon and thu", "Tomorrow", "tomorrow at noon", "Buy Sunday paper", "Watch Monday Night Football", "Buy a night light", "Prepare for Friday",
    "Submit report by Friday", "Pay by 5pm", "Stay until Friday", "Trash every other Monday", "Water cactus every 2 weeks", "Move Friday meeting to Monday",
    "Compare Monday and Tuesday", "Meet on the 5th floor", "Look at 3 houses", "Work 9am-5pm", "Get out in the sun", "Plan next week's meals",
    "Call Steve tomorrow and Bob on Friday", "Clean gutters every year on March 5", "Read about today's news", "Write weekly report", "Call Steve the day after tomorrow",
    "Call Steve on the 3rd of March", "Shop this weekend", "Shop next weekend", "Report next week", "Water every weekend", "Hike on weekends", "Gym weekdays",
    "Stretch everyday", "Walk daily", "Bills monthly", "Pay rent on the 40th", "Dinner friday morning at 7", "Take pills every day tomorrow", "Call Steve this evening", "Call Steve at night", "Sleep at 9", "Call at 0:30", "Call at 08:00",
)


def random_case(seed):
    """Random taps and waits, to catch what the cases above don't think of."""
    r, when, steps = random.Random(seed), MON, []
    day = lambda: (when + timedelta(r.randint(-1, 9))).date().isoformat()
    weekdays = lambda: r.sample(range(7), r.randint(1, 3))
    part = lambda: r.choice([None, *dict(app.PARTS)])
    if seed % 3 == 0:
        steps.append({"now": when.isoformat(timespec="minutes"), "family": True})
    for _ in range(30):
        when += timedelta(minutes=r.choice([0, 1, 90, 600, 1440, 1440, 4320, 30000]))
        item = r.randint(1, 4)
        action = r.choice([
            add(f"Chore {r.randint(1, 9)}", r.choice(["once", "day", "week", "month"]), at=part(), due=r.choice([None, day()]), weekdays=r.choice([None, weekdays()]),
                dismiss=r.random() < 0.5, shared=seed % 3 == 0 and r.random() < 0.5),
            change(item, done=r.random() < 0.8), change(item, done=r.random() < 0.8), change(item, later=r.random() < 0.8),
            change(item, freq=r.choice(["once", "day", "week", "month"]), weekdays=r.choice([None, weekdays()]), due=r.choice([None, day()])),
            change(item, weekdays=weekdays()), change(item, at=part(), dismiss=r.random() < 0.5),
            {"vacation": {"on": r.random() < 0.5, "until": r.choice([None, day()])}}, {},
        ])
        steps.append(step(when.isoformat(timespec="minutes"), action))
    return steps


def stored(db):
    words = lambda t: t and datetime.fromtimestamp(t).isoformat(timespec="minutes")
    return [{"id": r["id"], "name": r["name"], "freq": r["freq"], "weekdays": r["days"] and [int(n) for n in r["days"]], "due": r["due"], "later": r["later"],
             "at": r["at"], "dismiss": bool(r["dismiss"]), "shared": bool(r["shared"]), "skips": r["skips"], "done_at": words(r["done_at"]),
             "prev_done_at": words(r["prev_done_at"])} for r in db.execute("SELECT * FROM items ORDER BY id")]


def run(db, one):
    """One step, the way the board's API does it. Returns what it gave."""
    when = datetime.fromisoformat(one["now"])
    today = app.chore_day(when)
    app.finish_vacation(db, today)
    db.commit()
    error = None
    try:
        if "add" in one:
            app.add(db, one["add"], today)
        elif "change" in one:
            app.change(db, one["id"], one["change"], when.timestamp())
        elif "delete" in one:
            some, whom = app.seen(db)
            if not db.execute(f"DELETE FROM items WHERE id = ? AND {some}", (one["delete"], *whom)).rowcount:
                error = "missing"  # the board answers with the list all the same
        elif "vacation" in one:
            app.set_vacation(db, one["vacation"], today)
        elif "family" in one:
            auth.put(db, "family", "yes") if one["family"] else auth.drop(db, "family")
        db.commit()
    except (ValueError, KeyError) as e:
        db.rollback()
        error = "missing" if isinstance(e, KeyError) else str(e)
    now = f"{when:%H:%M}" if when.hour >= app.DAY_STARTS else "24:00"
    return one | ({"error": error} if error else {}) | {"rows": stored(db), "list": app.listing(db, today, now)}


def build():
    before = app.CLOCK
    cases = [(name, "12", steps) for name, steps in CASES.items()]
    cases.append(("a 24-hour clock", "24", CASES["when a tick was done"]))
    cases += [(f"random {n}", "12", random_case(n)) for n in range(40)]
    try:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "cases.db")
            app.prepare(path)
            with closing(app.connect(path)) as db:
                db.person = auth.owner(db)["id"]
                chores = []
                for name, clock, steps in cases:
                    app.CLOCK = clock
                    db.execute("DELETE FROM items")
                    db.execute("DELETE FROM sqlite_sequence WHERE name = 'items'")
                    auth.drop(db, "vacation", "family")
                    db.commit()
                    chores.append({"name": name, "clock": clock, "steps": [run(db, one) for one in steps]})
        words = []
        for now in (datetime(2026, 12, 30, 9), datetime(2026, 12, 30, 13), datetime(2026, 12, 31, 1)):
            for text in PHRASES:
                for freq in ("once", "day"):
                    body = {"name": text, "freq": freq}
                    words.append({"now": now.isoformat(timespec="minutes"), "body": body} | app.read_typed(body, now))
    finally:
        app.CLOCK = before
    return {"day_starts": app.DAY_STARTS, "parts": app.PARTS, "chores": chores, "typed": words}


if __name__ == "__main__":
    json.dump(build(), sys.stdout, separators=(",", ":"))
