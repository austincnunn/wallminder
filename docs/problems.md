# Solve problems

Find your problem in this list. To see the messages of the board, type `docker compose logs` in the `wallminder` folder.

## Installation

| Problem | Solution |
| --- | --- |
| Docker shows that it cannot connect. | Open Docker Desktop and wait until its engine is running. Then do the command again. |
| Linux shows "permission denied". | Put `sudo` and a space before the command. |
| The port is already in use. | A different program uses port 8020. [Use a different port](options.md#use-a-different-port). |
| An error shows `yaml` and a line number. | Correct the number of spaces at the start of that line. |
| The board does not accept the setup code. | Each start makes a new code. Type `docker compose logs` and use the last code. |

## The page does not open

1. Make sure that the board's computer is on and does not sleep.
2. On that computer, open <http://localhost:8020>. If the page does not open, type `docker compose up -d` in the `wallminder` folder.
3. On the other device, use the number address, not the name of the computer.
4. Make sure that the two devices are on the same network.
5. Make sure that the firewall of the board's computer lets Docker receive connections.
6. Find out if the computer has [a new number address](devices.md#find-the-number-address).

If the board shows that it does not know the name, add the name to [HOSTS](options.md#options).

## Sign-in

| Problem | Solution |
| --- | --- |
| You do not know the password or the name. | [Sign in without the password](account.md#sign-in-without-the-password). |
| You do not have your phone with the authenticator app. | [Sign in without your phone](account.md#sign-in-without-your-phone). |
| The code from the authenticator app is not correct. | Make sure that the clocks of the phone and the board's computer are correct. Then use the newest code. |
| The board shows "Too many tries". | Wait for the time that the board shows. If this occurs again and again on the internet, make sure that [PROXY](internet.md#tell-the-board-its-new-name) is correct. |
| The code for a phone or a TV does not operate. | A code operates one time, for 10 minutes. Make a new code. |
| The board refuses a person who signs in with your own service. | [Tell the board](people.md#let-a-person-sign-in-with-your-own-service) the name of that person at the service. |

## Calendar and travel time

| Problem | Solution |
| --- | --- |
| A new event does not show. | In Settings, open Calendars and click "Check calendar now". A Google or Outlook link can be some hours late. |
| The server refuses the password. | Use an app password, not your usual password. See [Connect a calendar](calendar.md). |
| The board does not show a travel time. | Make sure that Settings has your home address, that the event has a street address, and that the calendar is "Mine". |
| The board does not find your home address. | The free service finds only full US addresses. [Select a different map service](leave.md#select-a-map-service). |
| All the times are incorrect. | In Settings, open "Clock and time zone" and select your time zone. |
| The board shows "Calendar may be out of date". | The board cannot read a calendar. It does this again each 5 minutes. If the message stays, look at Calendars in Settings. |

## An alert does not come

1. In Settings, open Alerts and click "Send a test".
2. Make sure that the device lets the browser or the app show alerts.
3. Make sure that the device is not in a silent mode.
4. On a computer, make sure that the browser is open.
5. If "Turn on alerts" is gray, read the text below it. Usually, [an https address](away.md#get-an-https-address) is necessary.

Vacation mode stops the alerts for chores.

## Backups

If the board shows "The last backup didn't work", open Settings, then Backups. The board shows the cause there. Usually, the disk is full or not connected. If `compose.yaml` has the line `read_only: true`, make sure that it also has [the line `tmpfs`](update.md#protect-the-container).

## If you cannot solve the problem

Tell us about it. [Help out](../CONTRIBUTING.md) shows how. Do not put real addresses, calendar links or passwords in your message.

If you find a security problem, do not write about it in public. Read [Security](../SECURITY.md).
