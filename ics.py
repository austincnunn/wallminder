"""Reads iCalendar text: plain events, and repeating ones that the calendar's server didn't work out itself.

This covers the rules calendars really use. An event with a rarer one is left out and counted, so Settings can say so instead of
showing a wrong time.
"""
import calendar
import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from zones import WINDOWS

SHOWN = 8  # days, counting today
PATIENCE = 20  # seconds of work for one calendar
MOST = 2000  # events in one calendar. The board shows 8 days, so more is a mistake or an attack
DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def moment(params, value):
    """An iCalendar date or time as (datetime, is_all_day)."""
    if len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").astimezone(), True
    t = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return t.replace(tzinfo=timezone.utc), False
    tz = re.search(r'TZID="?([^";]+)', params)
    return (t.replace(tzinfo=ZoneInfo(WINDOWS.get(tz[1], tz[1]))) if tz else t.astimezone()), False


def length(value):
    m = re.fullmatch(r"\+?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value)
    w, d, h, mi, s = (int(x or 0) for x in m.groups())
    return timedelta(weeks=w, days=d, hours=h, minutes=mi, seconds=s)


def text(value):
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], value).strip()


def components(ics):
    """Each event in an iCalendar file, as its lines."""
    stack, ev = [], {}
    for line in re.sub(r"\n[ \t]", "", ics.replace("\r\n", "\n")).split("\n"):  # splitlines() would also break on odd characters inside a title
        m = re.match(r'([\w-]+)((?:;[^=:;]+=(?:"[^"]*"|[^":;]*))*):(.*)', line)
        if not m:
            continue
        name, params, value = m[1].upper(), m[2], m[3]
        if name == "BEGIN":
            stack.append(value)
            if value == "VEVENT":
                ev = {}
        elif name == "END":
            if stack:
                stack.pop()
            if value == "VEVENT":
                yield ev
        elif stack and stack[-1] == "VEVENT":  # skips alarms nested inside the event
            if name == "EXDATE":  # may come on several lines
                ev.setdefault(name, []).append((params, value))
            else:
                ev[name] = (params, value)


def event(ev):
    if "RRULE" in ev:
        raise ValueError("server did not expand a repeating event")
    start, all_day = moment(*ev["DTSTART"])
    if "DTEND" in ev:
        end = moment(*ev["DTEND"])[0]
    elif "DURATION" in ev:
        end = start + length(ev["DURATION"][1])
    else:
        end = start + timedelta(days=all_day)
    place = text(ev.get("LOCATION", ("", ""))[1])[:1000]
    return {"title": text(ev.get("SUMMARY", ("", ""))[1])[:1000] or "Untitled", "all_day": all_day,
            "start": int(start.timestamp() * 1000), "end": int(end.timestamp() * 1000),
            "location": place.split("\n")[0], "address": ", ".join(place.split("\n"))}


def month_days(year, month, rule):
    """The days a rule picks in a month, in order."""
    last = calendar.monthrange(year, month)[1]
    days = [date(year, month, n + 1) for n in range(last)]
    if "BYMONTHDAY" in rule:
        wanted = {n if n > 0 else last + 1 + n for n in map(int, rule["BYMONTHDAY"].split(","))}
        days = [d for d in days if d.day in wanted]
    if "BYDAY" in rule:
        def fits(d):
            for n, name in re.findall(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", rule["BYDAY"]):
                if d.weekday() == DAYS[name] and (not n or int(n) in ((d.day - 1) // 7 + 1, -((last - d.day) // 7 + 1))):
                    return True
        days = [d for d in days if fits(d)]
    return days


def repeats(rule, start, end):
    """The days a repeating event falls on, from its first day up to `end`."""
    if start.year < 1900 and rule["FREQ"] in ("DAILY", "WEEKLY") or sum(map(len, rule.values())) > 500:
        raise ValueError("unusual repeat")
    rule = {k: ",".join(dict.fromkeys(v.split(","))) for k, v in rule.items()}  # the same day named twice costs time for nothing
    freq, step = rule["FREQ"], int(rule.get("INTERVAL", 1))
    known = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "WKST", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS"}
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or step < 1 or rule.keys() - known:
        raise ValueError("unusual repeat")
    if freq == "YEARLY" and "BYDAY" in rule and "BYMONTH" not in rule or freq in ("DAILY", "WEEKLY") and "BYSETPOS" in rule:
        raise ValueError("unusual repeat")
    months = [int(m) for m in rule["BYMONTH"].split(",")] if "BYMONTH" in rule else None
    count, n = int(rule.get("COUNT", 0)), 0
    week = start - timedelta((start.weekday() - DAYS[rule.get("WKST", "MO")]) % 7)
    period, until = 0, time.monotonic() + 1
    while True:
        if time.monotonic() > until:
            raise ValueError("too much work")
        if freq in ("DAILY", "WEEKLY"):
            first = start + timedelta(period * step) if freq == "DAILY" else week + timedelta(period * step * 7)
            days = [first + timedelta(i) for i in range(1 if freq == "DAILY" else 7)]
            names = re.findall("MO|TU|WE|TH|FR|SA|SU", rule["BYDAY"]) if "BYDAY" in rule else None
            if names or freq == "WEEKLY":
                wanted = {DAYS[d] for d in names} if names else {start.weekday()}
                days = [d for d in days if d.weekday() in wanted]
            days = [d for d in days if (not months or d.month in months)
                    and ("BYMONTHDAY" not in rule or d in month_days(d.year, d.month, {"BYMONTHDAY": rule["BYMONTHDAY"]}))]
        else:
            by = rule if "BYDAY" in rule or "BYMONTHDAY" in rule else rule | {"BYMONTHDAY": str(start.day)}
            if freq == "MONTHLY":
                year, month = divmod(start.year * 12 + start.month - 1 + period * step, 12)
                first = date(year, month + 1, 1)
                days = month_days(year, month + 1, by) if not months or month + 1 in months else []
            else:
                first = date(start.year + period * step, 1, 1)
                days = [d for m in sorted(months or [start.month]) for d in month_days(first.year, m, by)]
            if "BYSETPOS" in rule:
                picks = [int(p) for p in rule["BYSETPOS"].split(",")]
                days = [d for i, d in enumerate(days) if i + 1 in picks or i - len(days) in picks]
        if first > end:
            return
        for d in days:
            if d >= start:
                n += 1
                if d > end or count and n > count:
                    return
                yield d
        period += 1


def occurrences(ev, first, last):
    """This event as the board shows it, once for each time it happens between two moments (milliseconds)."""
    params, value = ev["DTSTART"]
    begin = datetime.strptime(value[:8], "%Y%m%d").date()
    base = event({k: v for k, v in ev.items() if k != "RRULE"})
    if "DTEND" in ev:
        nights = (datetime.strptime(ev["DTEND"][1][:8], "%Y%m%d").date() - begin).days
    else:
        nights = round((base["end"] - base["start"]) / 86_400_000)
    ms = lambda params, value: int(moment(params, value)[0].timestamp() * 1000)
    skip = {ms(p, v) for p, values in ev.get("EXDATE", []) for v in values.split(",")}
    days = {begin}
    soonest = datetime.fromtimestamp(first / 1000).date() - timedelta(nights + 2)  # days before it are over in any time zone
    if "RRULE" in ev:
        rule = dict(part.split("=", 1) for part in ev["RRULE"][1].upper().rstrip(";").split(";"))
        until = rule.get("UNTIL")
        if until:  # a day, or a moment that is usually in UTC
            until = ms("", until) + (86_399_999 if len(until) == 8 else 0)
        stop = datetime.fromtimestamp(min(last, until or last) / 1000).date() + timedelta(1)
        days = set()
        for d in repeats(rule, begin, stop):
            if d >= soonest:
                days.add(d)
            if len(days) > 100:  # each one lasting for months, so all of them are still going on
                raise ValueError("unusual repeat")
        days = {d for d in days if not until or ms(params, f"{d:%Y%m%d}{value[8:]}") <= until}
    for d in days:
        start = ms(params, f"{d:%Y%m%d}{value[8:]}")
        # Counting whole days keeps an all-day event right when the clocks change.
        end = ms(params, f"{d + timedelta(nights):%Y%m%d}") if base["all_day"] else start + base["end"] - base["start"]
        if start not in skip and (end > first or start >= first) and start < last:
            yield base | {"start": start, "end": end}


def read(ics, first, last, until=None, room=MOST):
    """(events between two moments, how many events couldn't be read). `until` and `room` are what is left for this calendar."""
    found, moved, skipped = [], set(), 0
    until = until or time.monotonic() + PATIENCE
    for ev in components(ics):
        try:
            if "RRULE" in ev and time.monotonic() > until:  # plain events cost nothing, so they are still read
                raise ValueError("too much work")
            if "RDATE" in ev:
                raise ValueError("extra dates")
            uid, gone = ev.get("UID", ("", ""))[1], ev.get("STATUS", ("", ""))[1] == "CANCELLED"
            if "RECURRENCE-ID" in ev:  # one time of a repeating event that was changed or called off
                moved.add((uid, moment(*ev["RECURRENCE-ID"])[0].timestamp() * 1000))
            if not gone and len(found) >= room:
                raise ValueError("too many events")
            if not gone:
                found += [(uid, "RECURRENCE-ID" in ev, e) for e in occurrences(ev, first, last)]
        except Exception:  # one odd event must not lose the rest
            skipped += 1
    return [e | {"shared": ""} for uid, one, e in found if one or (uid, e["start"]) not in moved], skipped


def window():
    first = datetime.combine(date.today(), datetime.min.time())
    return int(first.timestamp() * 1000), int((first + timedelta(SHOWN)).timestamp() * 1000)
