"""Reads the day and the time out of a typed chore, so that "Call Steve tomorrow at noon" becomes "Call Steve", tomorrow, in the afternoon.

It only takes what it is sure of. The rest stays in the name, so nothing that someone typed gets lost."""
import calendar
import re
from datetime import date, timedelta

DAYS = [n.lower() for n in calendar.day_name]
MONTHS = [n.lower() for n in calendar.month_name[1:]]
NUMBERS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten".split(), 1)} | {"a": 1, "an": 1}

FULL = "(?:" + "|".join(DAYS) + ")"
DAY = "(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
MONTH = "(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
PART = "(?:morning|afternoon|evening|night)"
COUNT = r"(?:\d{1,3}|" + "|".join(NUMBERS) + ")"
AND = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*)"
TAKEN = "\0"  # stands where a phrase was
END = rf"(?=\s*(?:$|[{TAKEN},.;:!?]))"
SOON = rf"(?:{END}|(?=(?:\s+{PART})?\s+at\s+\d)|(?=\s+{PART}{END}))"  # or a time comes right after it
NOT_A_RANGE = rf"(?!['’]|-\w|\s*(?:and|or|to|through|thru|until|till|&|-|–|,)\s*(?:on\s+)?{DAY}\b)"
# "Prepare for Friday", "Stay until Friday" and "Pay by Friday" say something else than "on Friday".
BEFORE = re.compile(r"(?:\b(?:the|by|for|about|of|from|since|until|till|before|after|to|than|and|or|not|except|every|each|last|other|first|second|third|black|good|cyber|easter)\s+|[-–])$", re.I)
# What a chore on this board can't do, so half of it isn't taken either.
CANT = re.compile(rf"\b(?:every|each)\s+(?:other|second|third|fourth|first|last|few|couple|{COUNT}|hour|year|{MONTH})\b|\bexcept\b|\b(?:yearly|annually|biweekly|fortnightly)\b"
                  rf"|\b(?:twice|{COUNT}\s+times)\s+(?:a|per)\b|\b(?:first|second|third|fourth|last)\s+{DAY}\b", re.I)


def number(word):
    return NUMBERS.get(word.lower()) or int(word)


def weekday(name):
    return next(n for n, d in enumerate(DAYS) if d.startswith(name.lower()[:3]))


def weekdays(text):
    return sorted({weekday(d) for d in re.findall(DAY, text, re.I)})


def on_date(month, day, year, today):
    """The next time that this date comes, or None if there is no such day."""
    for y in [year] if year else range(today.year, today.year + 9):  # February 29 can be 8 years away
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if d >= today:
            return d


def next_day_of_month(day, today):
    for n in range(today.month - 1, today.month + 12):
        try:
            d = date(today.year + n // 12, n % 12 + 1, day)
        except ValueError:
            continue
        if d >= today:
            return d


def month_date(m, today):
    return on_date(1 + next(n for n, x in enumerate(MONTHS) if x.startswith(m["month"].lower()[:3])), int(m["day"]), m["year"] and int(m["year"]), today), None


def later_week(name, today):
    return today + timedelta(7 - today.weekday() + weekday(name))


def this_week(name, today):
    return today + timedelta((weekday(name) - today.weekday()) % 7)


def coming(name, today):
    """Someone who types "Friday" on a Friday means the next one, or they would say today."""
    return today + timedelta((weekday(name) - today.weekday() - 1) % 7 + 1)


# How often: what it matches, and the frequency, the weekdays and the part of the day that it means.
REPEATS = [
    (rf"\b(?:every|each)\s+(?P<days>{DAY}s?(?:{AND}{DAY}s?)*)\b{NOT_A_RANGE}", lambda m: ("week", weekdays(m["days"]), None)),
    (rf"\bon\s+(?P<days>{FULL}s(?:{AND}{FULL}s)*)\b{NOT_A_RANGE}", lambda m: ("week", weekdays(m["days"]), None)),
    (rf"\b(?P<days>{FULL}s(?:{AND}{FULL}s)*)\b{SOON}", lambda m: ("week", weekdays(m["days"]), None)),
    (rf"\b(?:(?:every|each)\s+weekday|on\s+weekdays|weekdays{SOON})\b", lambda m: ("week", [0, 1, 2, 3, 4], None)),
    (r"\b(?:every|each)\s+weekend\b", lambda m: ("week", [5], None)),  # once, and it stays on Sunday until it's done
    (r"\bon\s+(?:the\s+)?weekends\b", lambda m: ("week", [5, 6], None)),
    (r"\b(?:every|each|once\s+(?:a|per))\s+(?P<often>day|week|month)\b(?!['’-])", lambda m: (m["often"].lower(), None, None)),
    (rf"\b(?:every|each)\s+(?P<part>{PART})\b", lambda m: ("day", None, m["part"].lower())),
    (rf"\b(?:everyday|daily){SOON}", lambda m: ("day", None, None)),
    (rf"\bweekly{SOON}", lambda m: ("week", None, None)),
    (rf"\bmonthly{SOON}", lambda m: ("month", None, None)),
]
# Which day: what it matches, and the day and the part of it that it means.
ONCE = [
    (r"\b(?:the\s+)?day\s+after\s+tomorrow\b", lambda m, t: (t + timedelta(2), None)),
    (r"\b(?:tom+or+ow|tmrw?)\b(?!['’-])", lambda m, t: (t + timedelta(1), None)),
    (r"\btoday\b(?!['’-])", lambda m, t: (t, None)),
    (r"\btonight\b(?!['’-])", lambda m, t: (t, "night")),
    (r"\bthis\s+(?P<part>morning|afternoon|evening)\b(?!['’-])", lambda m, t: (t, m["part"].lower())),
    (rf"\b(?:on\s+)?(?:{DAY},?\s+)?(?P<month>{MONTH})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<year>20\d\d))?\b{SOON}", month_date),
    (rf"\b(?:on\s+)?(?:{DAY},?\s+)?(?:the\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\.?\s+(?:of\s+)?(?P<month>{MONTH})\.?(?:,?\s+(?P<year>20\d\d))?\b{SOON}", month_date),
    (r"\b(?:on\s+)?(?P<year>20\d\d)-(?P<month>\d\d)-(?P<day>\d\d)\b", lambda m, t: (on_date(int(m["month"]), int(m["day"]), int(m["year"]), t), None)),
    (rf"\bon\s+the\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)\b{SOON}", lambda m, t: (next_day_of_month(int(m["day"]), t), None)),
    (rf"\b(?:on\s+)?this\s+(?P<name>{DAY})\b{NOT_A_RANGE}", lambda m, t: (this_week(m["name"], t), None)),
    (rf"\b(?:on\s+)?next\s+(?P<name>{DAY})\b{NOT_A_RANGE}", lambda m, t: (later_week(m["name"], t), None)),
    (rf"\bon\s+(?P<name>{DAY})\b{NOT_A_RANGE}", lambda m, t: (coming(m["name"], t), None)),
    (rf"\b(?P<name>{FULL})\b{SOON}{NOT_A_RANGE}", lambda m, t: (coming(m["name"], t), None)),
    (rf"\b(?P<name>{DAY})\b(?=\s*{TAKEN})", lambda m, t: (coming(m["name"], t), None)),  # sat 10am
    (rf"(?<={TAKEN})\s+(?P<name>{DAY})\b{END}", lambda m, t: (coming(m["name"], t), None)),  # 10am sat
    (r"\bthis\s+weekend\b(?!['’-])", lambda m, t: (max(t, this_week("sat", t)) if t.weekday() != 6 else t, None)),
    (r"\bnext\s+weekend\b(?!['’-])", lambda m, t: (later_week("sat", t), None)),
    (r"\bnext\s+week\b(?!['’-])", lambda m, t: (later_week("mon", t), None)),
    (rf"\bin\s+(?P<n>{COUNT})\s+(?P<unit>day|week)s?\b(?!['’-])", lambda m, t: (t + timedelta(number(m["n"]) * (7 if m["unit"].lower() == "week" else 1)), None)),
]
CLOCK = r"(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d))?"
SURE_TIMES = [(p,) for p in (
    rf"\b(?:(?:at|around)\s+(?P<noon>noon|midday)\b(?!['’-])|(?P<bare>noon|midday)\b{END})",
    rf"(?:\b(?:at|around)\s+|@\s*|(?<![\w:.,$€£/-])){CLOCK}\s*(?P<half>[ap])\.?m\b\.?(?!\s*(?:-|–|&|,|(?:to|and|or)\b)\s*(?:\d|noon|midday))",
)]
TIMES = [(rf"(?:\b(?:at|around)\s+|@\s*){CLOCK}(?:\s*o['’]?clock)?\b{END}",)]
PARTS_OF_IT = [(rf"\bin\s+the\s+(?P<part>morning|afternoon|evening)\b{END}",), (rf"\bat\s+(?P<part>night)\b{END}",), (rf"(?<={TAKEN})\s+(?P<part>{PART})\b{END}",)]


def oclock(m, part):
    """The time as 17:00, or None if it could be the morning or the evening."""
    g = m.groupdict()
    if g.get("noon") or g.get("bare"):
        return "12:00"
    hour, minute, half = int(m["hour"]), m["minute"] or "00", (g.get("half") or "").lower()
    if half:
        return f"{hour % 12 + 12 * (half == 'p'):02}:{minute}" if 1 <= hour <= 12 else None
    if hour > 23 or hour == 0 and len(m["hour"]) < 2:
        return None
    if not 1 <= hour <= 12 or len(m["hour"]) == 2 and m["hour"][0] == "0":
        return f"{hour:02}:{minute}"
    if part == "morning":
        return f"{hour % 12:02}:{minute}"
    if part and (part != "night" or 6 <= hour < 12):
        return f"{hour % 12 + 12}:{minute}"
    # Without more to go by, 1 to 6 is in the afternoon and 9 to 12 is during the day. 7 and 8 could be either.
    return None if part or hour in (7, 8) else f"{hour + 12 * (hour < 7):02}:{minute}"


def read(text, now, today, parts, often=None):
    """What the words say, or None when they don't say when. `parts` are when the parts of the day start, with their names, and `now` is the time, as 13:00.
    Without a day, a time that is already over means tomorrow, but only for a chore that is just once (`often`)."""
    whole = left = " ".join(text.replace(TAKEN, "").split())
    if CANT.search(whole):
        return None
    gone = []

    def take(patterns):
        """Marks each phrase that fits as taken, so nothing else reads it."""
        nonlocal left
        found = []
        for pattern, *means in patterns:
            at = 0
            while m := re.compile(pattern, re.I).search(left, at):
                at = m.end()
                if not BEFORE.search(left[:m.start()]):
                    left = left[:m.start()] + TAKEN * (m.end() - m.start()) + left[m.end():]
                    found.append((m, *means))
        return found

    # The clear times go first, so that "Friday 3pm" is a Friday at the end.
    clocks = take(SURE_TIMES)
    repeats, once = [(m, *means(m)) for m, means in take(REPEATS)], [(m, *means(m, today)) for m, means in take(ONCE)]
    clocks += take(TIMES)
    said = take(PARTS_OF_IT)
    if len(repeats) > 1 or len(once) > 1 or len(said) > 1 or once and not once[0][1]:
        return None
    freq = days = day = word = None
    if repeats:
        m, freq, days, word = repeats[0]
        gone.append(m)
    if once:
        m, day, word_too = once[0]
        gone.append(m)
        word = word or word_too
        if repeats:
            if (freq, days) != ("week", None):
                return None
            days = [day.weekday()]  # every week on Monday
    if said:
        gone.append(said[0][0])
        word = said[0][0]["part"].lower()

    starts = [start for start, _ in parts]
    time = oclock(clocks[0][0], word) if len(clocks) == 1 else None
    if time:
        at = max((s for s in starts if s <= time), default=None)
        if time == at:  # any other time stays in the name, since a chore only knows the part of the day
            gone.append(clocks[0][0])
        over = time <= now
    else:
        at = next((start for start, name in parts if name.lower() == word), None)
        over = bool(at) and any(at < s <= now for s in starts)
    if not repeats and not once and over and often == "once":
        day = today + timedelta(1)
    if not (freq or day or at):
        return None

    name = whole
    for m in sorted(gone, key=lambda m: -m.start()):
        name = name[:m.start()] + TAKEN + name[m.end():]
    name = re.sub(rf"\s*{TAKEN}(?=\s*(?:$|[,.;:!?]))|{TAKEN}", "", name)
    name = " ".join(re.sub(r"\s*,(?:\s*,)+", ",", name).split()).removesuffix(".").strip(" ,;:-–")
    if not re.search(r"\w", name):
        return None
    if whole[0].isupper():
        name = name[0].upper() + name[1:]
    return {"name": name, "freq": freq or day and "once", "weekdays": days, "due": day.isoformat() if day and day != today and not repeats else None, "at": at}
