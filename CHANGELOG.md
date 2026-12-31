# What changed

Newest first. The number is the one in Settings, under About.

## 1.5.0, December 2026

- An iPhone or iPad app can keep its own copy of your chores, so that they work while the board is out of reach. It sends your changes when the board
  is back. A tick from one device and a new name from another both stay
- The update saves a copy of your data first. Version 1.4.0 can't read the data after the update

## 1.4.0, December 2026

- You can type when a chore is for. "Call Steve tomorrow at noon" fills in the day and the part of the day, and saves as "Call Steve". You see it before you
  add it, and can change it or keep what you typed

## 1.3.1, December 2026

- Restoring a backup asks for the owner's password, for uploaded files and saved copies
- On a family board, adding a TV that shows everyone asks for your password, and the owner can see and remove every such TV under Devices and sign-in
- Signing in with another service matches members' names without regard to capital letters, and refuses a member whose email isn't verified instead of signing them in as the owner
- Restoring a backup keeps the limit of 20 people, and `reset-password` updates map servers in the running board right away
- The new `compose.yaml` runs the Docker container with a read-only file system

## 1.3.0, December 2026

- Several people can use one board. Each one signs in with their own name, and has their own chores, calendars, travel times, alerts and devices. You invite
  them in Settings, under People. What is on your board now stays yours
- You can say that a board is for a family. Then a chore can be for everyone, and a wall TV can show what everyone has to do, with their names. It's off
  until you turn it on
- Only the owner, whoever set up the board, can change its settings and open its backups. A backup holds what everyone has
- `reset-password` signs out only the owner

## 1.2.1, December 2026

- A chore can happen just once on a day you pick. Until that day, it waits under "Coming up". If you miss it, it stays until you do it
- The art on a wall TV changes every 5 minutes instead of each hour. You can choose another time, in Settings under Wall TV
- The board can download 233 more pictures for the TVs: 103 paintings and 130 pictures from space. It's off until you turn it on, and takes up to 550 MB
- You can add RSS feeds with pictures to the art

## 1.1.0, December 2026

- On a wall TV, the board moves a little each minute, so that it can't burn into the screen
- A wall TV can go dark at night, from sundown to sunup or between two times you pick. It then only shows a dim clock that keeps moving, and the
  board comes back an hour before you have to leave for something. It's off until you turn it on, in Settings under Wall TV
- A wall TV can show art instead of the board: eight famous paintings and eight pictures from space, a new one each hour. Any button on the
  remote brings the board back

## 1.0.2, December 2026

- Pick a font for each device, next to the theme in Settings: Standard, Atkinson Hyperlegible, Lexend, Bitter or Shantell Sans. The board serves them
  itself. A wall TV takes one in its address, such as `/#tv=ocean,lexend`

## 1.0.1, December 2026

- The board now runs on Python 3.15. Nothing looks or works differently.
- The wiki's menu lists each page once

## 1.0.0, December 2026

The first public version.

- Chores that repeat daily, weekly, monthly or on chosen weekdays, with one thing to do now
- Calendars from Google, Outlook, iCloud, Fastmail, Nextcloud and others, read only
- When to leave for the next appointment, with live traffic if you add a Google key
- Alerts when it's time to leave and when chores are due, in your browser or through ntfy, Pushover or Home Assistant
- An account with a password, an optional authenticator app with recovery codes, QR codes and short codes for phones and TVs, and signing in with Authelia or a similar service
- Ready for the internet behind a reverse proxy, with guides for Tailscale Funnel and Cloudflare Tunnel
- A full sentence under each chore, such as "Evening. Every day."
- Pookie Mode, which turns the screen red when you skip the same chore too many times. It's off until you turn it on, and you can change what it says
- A view for a wall TV, vacation mode, and six themes in light or dark
- Backups by itself, restoring them, and a safety copy before an update changes how they are stored

**Not tried for real yet.** These pass the automatic tests, but nobody has used them on real devices or accounts so far. If you do, please
[say how it went](CONTRIBUTING.md):

- Adding a phone with a QR code, and an authenticator app
- Alerts through ntfy, Pushover and Home Assistant, and in most browsers
- A board on the internet, through Tailscale Funnel, Cloudflare Tunnel or your own reverse proxy
- Signing in with Authelia or a similar service
- Installing on Windows
