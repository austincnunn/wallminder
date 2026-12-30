<p align="center"><img src="icons/icon-192.png" width="96" alt=""></p>
<h1 align="center">Wallminder</h1>
<p align="center"><b>Your chores, your calendar and when to leave, on any screen at home.</b><br>It runs on a computer you own, with no cloud account.</p>

![A Wallminder board with made-up chores and events: the time, the next appointment with "Leave in 2 h 12 min", one chore to do now, and lists for today, this week and this month](docs/board.png)

## What it does

- **Shows one thing to do now.** The full list is there too, but you don't have to face it. Chores repeat daily, weekly, monthly or on the days you choose. Type "Call Steve tomorrow at noon" and the board fills in the rest.
- **Tells you when to leave.** It reads your calendar, works out the drive and counts down, with time to park.
- **Reads the calendar you have.** Google, Outlook, iCloud, Fastmail, Nextcloud and others. It never changes them.
- **Alerts you** on phones and computers, or through ntfy, Pushover or Home Assistant.
- **Works on every screen.** Phones, tablets, computers and a wall TV show the same board, in six themes and five fonts, light or dark.
- **Looks good on the wall.** A TV can go dark from sundown to sunup, or show paintings and pictures from space until you need the board.
- **Has room for everyone.** Each person gets their own chores and calendars. A family can share chores and a wall TV, if you turn that on.
- **Has Pookie Mode.** Skip the same chore too often and a sad bear has something to say. It's off until you ask for it.
- **Stays yours.** No tracking and no subscription, and [one page](docs/privacy.md) lists everything that leaves your computer. It backs itself up every day.

| On a wall TV | In Pookie Mode |
| --- | --- |
| ![The board on a wall TV, dark and without buttons](docs/tv.png) | ![A red screen with a sad bear and the text "Pookie will be disappointed in you if you skip this again"](docs/pookie.png) |

## Install

You need a computer that stays on. Windows, Mac, Linux and a 64-bit Raspberry Pi all work.

1. Install [Docker](https://docs.docker.com/get-started/get-docker/), the free program that runs Wallminder.
2. Make a folder named `wallminder`, and save
   [compose.yaml](https://raw.githubusercontent.com/austincnunn/wallminder/main/install/compose.yaml) in it.
3. Open a terminal in that folder and start the board. The first time, this also downloads it.

   ```
   docker compose up -d
   ```
4. Copy the newest setup code from the log.

   ```
   docker compose logs
   ```
5. On the same computer, open <http://localhost:8020>, enter the code and choose a name and password. The board asks for the rest.

Never used a terminal or Docker? Follow [the install guide](docs/install.md) instead. It has every step.

## Guides

[**The full guide**](docs/README.md) is in simple English.

| Set up | Every day | Safety | Going further |
| --- | --- | --- | --- |
| [Install](docs/install.md) | [Use the board](docs/use.md) | [Your account](docs/account.md) | [Away from home](docs/away.md) |
| [Add devices](docs/devices.md) | [When to leave](docs/leave.md) | [Back up and restore](docs/backup.md) | [Open to the internet](docs/internet.md) |
| [Connect a calendar](docs/calendar.md) | [Alerts](docs/alerts.md) | [Update](docs/update.md) | [More options](docs/options.md) |
| [Solve problems](docs/problems.md) | [Settings](docs/settings.md) | [Privacy](docs/privacy.md) | [Change the code](AGENTS.md) |
| | [People and families](docs/people.md) | | |

## Was this made with AI?

Yep. I have ADHD and wanted a board that remembers things for me. Building one by hand would have become another unfinished project, so Claude
typed and I bossed it around. It never got tired, never asked for equity, and only occasionally let a scrollbar escape the window.

If you're reading this, it worked. Found a bug? Vibes feel off? Open an issue, and one of us will feel bad about it.

*The security reviews were done by AI too, not by a professional. Please [report anything that looks off](SECURITY.md). Please don't hack me.*

## Good to know

- Wallminder is brand new. [Some parts](CHANGELOG.md) pass the automatic tests, but haven't been tried on real devices yet.
- This is a hobby project, with no promised support. Problems and ideas are welcome, but an answer can take a while.
- It is made for home. You can open it to the internet too, but [put a reverse proxy in front](docs/internet.md) and turn on the authenticator app.
- It is free software, © 2026 Austin Nunn, under the [GNU AGPL, version 3 only](LICENSE). You may use, change and share it. If you share
  a changed version, or let others use one over a network, you have to offer them its source code under the same license. It uses
  [fonts and maps made by others](CREDITS.md).
- [What changed](CHANGELOG.md) · [Report a security problem](SECURITY.md) · [Help out](CONTRIBUTING.md)
