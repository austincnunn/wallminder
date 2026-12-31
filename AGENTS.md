# For AI helpers

Wallminder is a board for chores, calendars and when to leave, that people run at home. Python, a few packages, SQLite and
one HTML page. This page is enough to make a small change. People can use it too.

## Rules

- Start a new branch from the newest `main`, named after the change, such as `longer-codes`. If you work for Austin, who runs this project, a small
  fix can go into `main` without asking once every test passes. Anything bigger needs Austin's yes first. Everyone else: never push to `main`. Commit your
  work with a short line that says what changed for the person using the board, and why below it if that isn't clear.
- If someone using the board would notice the change, add a line to the newest version in `CHANGELOG.md`.
- Never touch a board that someone really uses, or its data. It holds their real list. Use a test copy with made-up chores and events.
- Wallminder is under the GNU AGPL, version 3 only. Don't copy in code or text from elsewhere unless its license allows that, and then add it to
  `CREDITS.md`. Keep the source code link in Settings.
- First use what comes with Python and the browser. A package is fine when it does the job clearly better, above all where a mistake would be a security
  problem. It must be well reviewed, still maintained, and under a license that fits the AGPL, and it needs ready-made files for Intel, AMD and ARM. Pin it
  with its hashes in `requirements.txt`, together with every package it needs, and add them to `CREDITS.md`. Don't rewrite a part that works only because a package exists.
- Never ask for passwords, keys or tokens in chat, and never write them in a file that git keeps.
- There are also apps for iPhone, Apple TV and Android, whose code isn't public. They have their own copies of `themes.json`, the rules in `leave.mjs` and `tv.mjs`, and `PARTS`
  and `DAY_STARTS` in `app.py`, and the times of alerts in `alerts.py`. If you change one of those, say so in your pull request, so that the apps can follow.
- If the board contacts a new address, or sends something new, add it to `docs/privacy.md`.
- If words on the screen change, look for them in `docs/` and `README.md`, and change them there too. The guides quote buttons and messages.
- The pages in `docs/` are also the wiki. Change them here and [never in the wiki itself](#the-wiki-and-releases). They follow the ideas of ASD-STE100,
  Simplified Technical English: one instruction in a sentence, at most 20 words in a step and 25 elsewhere, active voice, no contractions, and the same word for the same thing.
- Write the smallest change that does the job, in the style of the code around it. New logic gets a test.
- Run every test before you say that something is done, and say so if one fails.

## Run a test copy

You need Python 3.15 or later. From this folder, once:

    python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.txt

Then:

    .venv/bin/python check/try.py 8050 8060 127.0.0.1 /tmp/wallminder-try.db

It keeps running until you stop it, so start it in the background if you need the terminal. It has made-up chores and prints a setup code. Open
<http://127.0.0.1:8050> and enter the code with any name and a password of at least 8 characters. Delete the `.db` file to start over.

- The first number is the board's port. The second one, and the one after it (8060 and 8061), are for pretend services.
- The pretend sign-in service is the button "Sign in with Pretend service". Sam is on the board's list, robin and the stranger aren't.
- The pretend calendar account: in Settings, add "Another CalDAV server" with the address `http://127.0.0.1:8061`, user name `jo` and password
  `test`.
- Put `READY=1` in front of the command to skip the setup. The first time, it makes an account, and prints its name, its password and a key for checking the API with `curl`. They keep working until you delete the `.db` file. Everyone always has to sign in.
- If a port is already in use, someone else's program is there. Leave it alone and pick other numbers.
- `index.html`, `leave.mjs`, `tv.mjs`, `qr.mjs`, `sw.js` and `themes.json` are read again on each visit, so refresh the page to see a change. For the Python files, stop the copy and
  start it again.

A home address in a test copy sends real questions to the map services. Leave it empty, or use a public building.

## Run the tests

    check/all.sh

It takes about a minute. You should see one line that ends with `OK` for each of the 11 groups in `test_app.py`, and one with `fail 0`. A
missing line is a failure too. If the app's code is next to this folder, there is also a line `apps: ok`. You need Python 3.15 and Node 22 or later. On Debian and Ubuntu, also install `tzdata-legacy`. It runs these at the same time:

- `.venv/bin/python -m unittest`: the server. One class or test: `.venv/bin/python -m unittest test_app.Board`
- `node --test`: the countdown rules, the wall TV and the QR code

There are no automatic tests for the page itself, so open it in a test copy, at phone width too.

`check/docker.py` installs, updates and restores a board in Docker. Build the image first with
`docker build -t ghcr.io/austincnunn/wallminder:1 .`, copy `install/compose.yaml` to an empty folder, and pass that folder, the port in it and any name:
`python3 check/docker.py /tmp/wm-check 8020 test`. It needs the `docker-compose` command, and it removes the board it made.

## The wiki and releases

GitHub does both by itself, with the files in `.github/workflows/`:

- When a change in `docs/` reaches `main`, `check/wiki.py` makes the wiki again. Never edit the wiki by hand.
- When a tag such as `v1.0.1` is pushed, it runs the tests, builds the image for Intel, AMD and ARM, and publishes both with the notes from `CHANGELOG.md`.
  First raise `VERSION` in `app.py` and give that version its own heading in `CHANGELOG.md`. A release needs Austin's yes.

## What is where

| File | What it does |
| --- | --- |
| `alerts.py` | What to alert people about and when, and sending it through ntfy, Pushover or Home Assistant |
| `push.py` | Sends an alert to one browser, encrypted |
| `sw.js` | Shows an alert in the browser while the board is closed |
| `icons/` | The app icon |
| `app.py` | API, what connects it to the web server, chores, settings, and the loop that checks everything every 5 minutes |
| `auth.py` | Who may use the board: the people, whose setting is whose (`OWN`), authenticator codes, codes for phones and TVs, devices, limits on guessing, who a visitor behind a proxy is, and signing in with another service |
| `requirements.txt` | The exact versions of the packages |
| `backup.py` | Copies before updates, backups on a schedule, and restoring them |
| `caldav.py` | Reads calendar accounts over CalDAV. Never writes to them |
| `webcal.py` | Reads calendar links (.ics). Its `get` is the only way to open a link that someone typed in, or that came from a feed |
| `artfeeds.py` | Reads RSS and Atom feeds with pictures for the wall TVs |
| `ics.py` | Reads calendar text and works out repeating events |
| `zones.py` | Outlook's names for time zones |
| `maps.py` | Drive times, and Google traffic shortly before leaving |
| `net.py` | Limits on slow and huge answers from other servers |
| `index.html` | The whole page: styles, markup and script |
| `leave.mjs` | Which appointment is next, and what the countdown says |
| `tv.mjs` | What a wall TV shows when, and what a press on its remote does |
| `tv.py` | When a wall TV goes dark, wakes or shows art, with sundown and sunup |
| `art/` | The pictures for a wall TV. `art.json` says where each one is from. `more.json` lists those that the board may download. Only add what anyone may use, look at each one first, and credit it in `CREDITS.md` |
| `qr.mjs` | Makes the QR code for adding a phone |
| `typed.py` | Reads the day and time out of a typed chore. The page and the apps ask it through `/api/typed` |
| `check/cases.py` | Prints the chore rules and typed dates as test cases, so that a copy of them in another language can be checked. Its first lines say how to read them |
| `themes.json` | The themes. The tests check that each one is readable |
| `test_app.py`, `leave.test.mjs`, `tv.test.mjs`, `qr.test.mjs` | The tests |
| `install/compose.yaml` | The one file that people download |
| `docker-compose.yml` | Builds a board from this folder instead. Its service is `day-board`, its data is in `data/`, and options go in `.env` |
| `docs/`, `README.md` | The guides, for people who have never used Docker. `docs/README.md` is the start page and also gives the wiki its sidebar |
| `check/wiki.py` | Turns `docs/` into the wiki, and finds broken links |
| `.github/workflows/` | What GitHub runs: the tests, the wiki and releases |

## How it behaves

Keep these as they are unless the change is about them.

- The chore day starts at 4 am (`DAY_STARTS`), so a chore ticked after midnight counts for the evening before.
- A chore can repeat on its own weekdays (`days`). `due` holds the day it is next wanted. It stays on Today until ticked, or goes away the next day with
  auto-dismiss (`dismiss`).
- A chore can wait for a part of the day (`PARTS`, stored as its start in `at`). Until then it is on the list, but never the one thing to do now.
- Words like "tomorrow at noon" in a new chore fill in the menus, and leave the name (`typed.py`). It only takes what it is sure of, the form shows the
  result before it is saved, and an exact time stays in the name, since a chore only knows the part of the day.
- Later hides a chore until tomorrow (`later`) and never changes the days it repeats on.
- Pressing Later on the same chore day after day counts as skips in a row (`skips`). Undo takes one back, and Done starts over. Pookie Mode shows its red
  screen before the skip that reaches the number in Settings, and always lets people skip anyway. It is off until someone turns it on.
- Vacation mode pauses one person's chores on all their devices, but not those for everyone. Weekday chores missed while it was on start again from the day it ends.
- Only a person's own events drive the countdown. Someone else's calendar gets its own card.
- Automatic drive times get a 15-minute cushion (`CUSHION`). Times set by hand stay exact.
- Only text that looks like a street address may go to a map service (`is_street`).
- Nobody can turn signing in off. The first account is the owner's.
- Everyone has their own data. `db.person` says whose the connection is for. Without it, a personal setting can't be read or saved. Nothing of someone else may
  show up, unless the owner said that the board is for a family (`family`). Then chores can be `shared`, and a device that only looks shows everyone,
  unless it is there for one person (`alone`). The server puts the names in front, so the TV apps need no change for that.
- Only the owner gets to what is for the whole board (`OWNERS`), and to backups, since they hold everyone's data.
- Only a proxy named in `PROXY` is believed about who a visitor is.
- Of signing in, a backup only holds people's names. It never holds passwords, devices, the sign-in service or alerts.
- A wall TV moves everything a little each minute. The server works out all times for 7 days, so the TV apps need no sun and no address. The Apple TV and
  Android apps follow the same rules as `tv.mjs`, and boards without `tv` in `/api/calendar` only get the moving.
- Alerts follow the same rules as the countdown, and the iPhone app has a copy of them. They are off until someone turns them on.
- `/api/sync` is for an app that keeps its own copy of the chores. It sends what changed, each with a `uid` and a time, and `now` by its
  own clock. It gets back every chore and setting. Chores keep their `uid` for good, and `stamps` keeps when each kind of thing last
  changed, so the newer of two changes wins. A new way to change a chore, the vacation, all-day events or a travel time has to stamp it too.
- Before a change to the database's layout, raise `SCHEMA` in `app.py`. The board then saves a copy first, and an older version refuses newer data.
- When the apps need something new from the API, raise `API` in `app.py`. When a change stops older apps from working, raise
  `OLDEST_APP`.
