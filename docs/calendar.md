# Connect a calendar

The board only reads your calendars. It never changes them. It looks for changes every 5 minutes and shows the subsequent 7 days.

Find your calendar in this table:

| Calendar | How to connect it |
| --- | --- |
| [Google Calendar](#google-calendar) | A link |
| [Outlook](#outlook) | A link |
| [iCloud](#icloud) | An account |
| [Fastmail](#fastmail) | An account |
| [Nextcloud or a different CalDAV server](#nextcloud-or-a-different-caldav-server) | An account |
| [A different calendar](#a-different-calendar) | A link |

> **Caution:** A calendar link and an app password let other people read your calendar. Do not share them.

## Google Calendar

1. On a computer, open [Google Calendar's settings](https://calendar.google.com/calendar/r/settings).
2. Below "Settings for my calendars", click your calendar.
3. Click "Integrate calendar".
4. Copy the "Secret address in iCal format".
5. [Add the link to the board](#add-a-link-to-the-board).

If a work or school account does not show this address, the administrator turned it off.

## Outlook

1. On a computer, open Outlook on the web.
2. Open Settings, then Calendar, then "Shared calendars".
3. Below "Publish a calendar", select your calendar and "Can view all details". Then click "Publish".
4. Copy the ICS link. Do not copy the HTML link.
5. [Add the link to the board](#add-a-link-to-the-board).

If a work or school account does not show this, the administrator turned it off.

## A different calendar

1. In the settings of your calendar, find a link with the name iCal, ICS or webcal.
2. Copy the link.
3. [Add the link to the board](#add-a-link-to-the-board).

## Add a link to the board

1. On the board, open Settings, then Calendars.
2. Click "Add a Google, Outlook or other calendar by its link".
3. Paste the link in "Calendar link".
4. Below "Whose calendar is it?", select "Mine" or "Someone else's".
5. If you do not want travel times for this calendar, remove the mark from "Check travel times for this calendar".
6. Click "Add calendar".

**Result:** The board shows "Added. Its events show up in a few seconds."

Google and Outlook can put a new event in the link some hours later. The board cannot make this faster.

## iCloud

1. Open [account.apple.com](https://account.apple.com) and sign in.
2. Open "Sign-In and Security", then "App-Specific Passwords". Apple shows this only if your account has two-factor authentication.
3. Make a password with the name Wallminder, and copy it. Apple shows it one time.
4. [Add the account to the board](#add-an-account-to-the-board). The user name is the email address of your Apple Account.

## Fastmail

1. In Fastmail, open Settings, then "Privacy & Security".
2. Make a new app password that can read only calendars. Copy it. Fastmail shows it one time.
3. [Add the account to the board](#add-an-account-to-the-board). The user name is your Fastmail email address.

## Nextcloud or a different CalDAV server

CalDAV is a standard that lets programs read a calendar.

1. In Nextcloud, open the settings, then Security. Make an app password. Other services have their own page for this.
2. [Add the account to the board](#add-an-account-to-the-board). Use the address with which you open Nextcloud. For other services, use their CalDAV address.

## Add an account to the board

1. On the board, open Settings, then Calendars.
2. Click "Add Fastmail, iCloud, Nextcloud or another account".
3. Select your service.
4. Enter the user name and the app password. Do not use your usual password.
5. Click "Add account".
6. For each calendar in the list, select "Mine" or "Someone else's".

**Result:** The events show on the board.

## "Mine" and "Someone else's"

- **"Mine":** The events show in "Next on the calendar". They change the time to leave.
- **"Someone else's":** The events show on a different card with the name of the calendar. They do not change the time to leave.

## Hide all-day events

In Settings, open Calendars and select "Hide all-day events on all your devices".

## Remove a calendar

In Settings, open Calendars. Click "Remove" adjacent to the calendar or account. The calendar itself does not change.
