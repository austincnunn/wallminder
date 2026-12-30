# Privacy

Your chores, calendars and settings stay on your computer. The people who make Wallminder get no data. Wallminder does not count visitors, does not send crash reports and does not look for updates.

The board speaks to other services to show your calendar, calculate drives and send alerts. This page lists all of them. On a board with more than one person, it applies to the appointments and alerts of each person.

## What the board sends

| Goes to | When | What it gets | How to stop it |
| --- | --- | --- | --- |
| **US Census Bureau**, `geocoding.geo.census.gov` | After you enter a home address | Your home address, and the street addresses of your own events | In Settings, below "Map services", select a different service or "Off" |
| **OpenStreetMap's route server**, `routing.openstreetmap.de`, which FOSSGIS operates in Germany | After the board finds an address | Two points on the map: your home and the event. It gets no written address, name or time. It [keeps requests in a log](https://routing.openstreetmap.de/about.html) | The same location in Settings |
| **Google Maps**, `routes.googleapis.com` | Only if you add a Google key | Your key, and the same two points before you leave. When you save the key, the board asks for one test drive between two points in New York | Click "Remove key" in Settings |
| **Google Maps** to find addresses | Only if you select it | Your home address and the street addresses of your own events. The two services above then get no data | Select a different service or "Off" |
| **Your own map server** | Only if you enter its address | The addresses or points that the services above get | Select a different service or "Off" |
| **Your calendar account**: `caldav.fastmail.com`, `caldav.icloud.com` and other iCloud servers, or the server that you enter | Every 5 minutes, if you add one | Your user name and app password. The board only reads | Remove the account in Settings |
| **Your calendar links**, for example from Google or Outlook | Every 5 minutes, if you add one | The link | Remove the calendar in Settings |
| **The alert service of your browser**: `*.push.apple.com`, `fcm.googleapis.com`, `*.push.services.mozilla.com` or `*.notify.windows.com` | At each alert, only for devices with alerts | A message that only your device can read. The service sees the time of the alert, its approximate length and the browser | Click "Turn off" below Alerts, on that device |
| **ntfy**, at `ntfy.sh` or the server that you enter | At each alert, if you use ntfy | The text of the alert, for example "Dentist" and "Time to leave. Starts at 5:30 pm", and the name of your channel. It does not get the location | Click "Turn off" below Alerts |
| **Pushover**, at `api.pushover.net` | At each alert, if you use Pushover | Your user key and app token, and the same text as ntfy | Click "Turn off" below Alerts |
| **Home Assistant**, at the address that you enter | At each alert, if you use Home Assistant | The same text and the type of alert. Your automation controls where it goes | Click "Turn off" below Alerts |
| **Cleveland Museum of Art**, `openaccess-cdn.clevelandart.org`, and **NASA**, `images-assets.nasa.gov` | One time for each picture, only if you select "Download new pictures" | The name of the picture that the board wants | Clear "Download new pictures" in Settings |
| **The RSS feeds that you add**, and the websites that have their pictures | Every 2 hours, and one time for each picture | The link of the feed or the picture | Remove the feed in Settings |
| **Your sign-in service**, for example Authelia | Only if you set one up | The data that is necessary to sign in | Remove it below "Devices and sign-in" |

Each service also sees the internet address of your home, as all websites do. The board gives its name as "wallminder". The free map services do not get a name, an account, the name of an event or a time.

## Which addresses the board sends

The board sends a location only if all of these are true:

- It looks like a street address.
- The calendar is "Mine".
- The event is not an all-day event.
- "Check travel times" is on for the calendar, if you added it with a link.

The board does not send text that looks like a meeting link, a telephone number or a PIN. But it cannot find each one.

## Notes about some services

- **ntfy:** Its server can read each alert. All people who know the name of your channel can also read them. The name is long and random. See [the privacy page of ntfy](https://docs.ntfy.sh/privacy/).
- **Pushover:** It can read each alert. It deletes a message when it arrives, or after 21 days. See [the privacy page of Pushover](https://pushover.net/privacy).
- **Home Assistant:** Alerts to its phone app also go through Google, which [can read them](https://companion.home-assistant.io/docs/notifications/notification-details).
- **Cloudflare Tunnel:** All that you see and type on the board goes through Cloudflare, which can read it.
- **Tailscale Funnel:** The data goes through Tailscale, which cannot read it. Cloudflare and Tailscale both see when you use the board, and from which address.

## Your browser and Docker

The page loads only from your own board. It has links to `www.openstreetmap.org`, `calendar.google.com`, `developers.google.com`, `github.com`, `nominatim.org`, `project-osrm.org`, `pushover.net` and the two free map services above.
Those sites get no data until you click a link.

Docker downloads Wallminder from GitHub, at `ghcr.io`, when you install or update it.

## Data on your computer

The board keeps all its data in the storage of Docker on your computer:

- Your chores and settings, and your home address
- The passwords and links of your calendars, and the Google key
- The drive times that the board found
- The links of your RSS feeds, and the pictures for your TVs
- The addresses, keys and names that alerts use
- The accounts of all people on the board

This data is not encrypted. Thus, protect the computer. The board keeps the password of each account only in a scrambled form. It keeps the secret of the authenticator app without a change, because it must calculate the codes.

The board makes a full copy of the data before a restore, and before some updates. It keeps the last three copies. You cannot download them from the page.

A [backup](backup.md) contains the names, chores and settings of all people. It does not contain their passwords, their devices or their alerts.

The pages of the board show a person only their own data. But the owner can read the data of all people in a backup. A person who can use the board's computer can also read it.

## Delete all data

> **Caution:** You cannot undo this. Backups on a different disk stay until you delete them.

In the `wallminder` folder, type `docker compose down -v`.
