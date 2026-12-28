# Know when to leave

The board can tell you when to leave for your next appointment.

## Set it up

1. [Connect a calendar](calendar.md).
2. Open Settings, then "Home and maps".
3. Enter your home address and click "Save".
4. Read the address that the board found. If it is not correct, change your address and save it again.
5. In your calendar, put a street address in the location of the event.

**Result:** In some minutes, the board shows the travel time. "Leave in" and a time show in the last 24 hours before you must leave.

If Google finds the addresses, the board cannot show the address that it found.

Without more settings, this operates only for addresses in the US. For other countries, see [Select a map service](#select-a-map-service).

## How the board calculates the time

- The board finds the drive time from your home to the event.
- It adds 15 minutes, which gives you time to park and go in.
- It uses only your own events. Events of other people do not change the time to leave.
- It does not look for a drive time for an all-day event.

At the time to leave, the board shows "Leave now". If an event has no travel time, the board shows "Starts in".

## Set the travel time yourself

Below the appointment, select a value in "Travel time". The board uses that time exactly and does not add 15 minutes. It uses the same time for all events with the same name.

Select "Auto" to use the calculated time again.

## See the traffic

With a Google Maps key, the board looks at the traffic before you leave. Google can ask for money if you use the key frequently.

1. Get a key. Google tells you [how to get a key](https://developers.google.com/maps/documentation/routes/get-api-key).
2. Open Settings, then "Home and maps".
3. Put the key in "Google Maps key" and click "Save".

The board does not show the key again. To remove it, click "Remove key".

## Select a map service

Open Settings, then "Home and maps", then "Map services". There are two services. One finds the addresses. The other calculates the drive.

| To find addresses | Use it if |
| --- | --- |
| "US Census, free, only for the US" | You live in the US. |
| "Google, with your key" | You have a Google Maps key. Google calculates the drives also. |
| "My own Nominatim server" | You operate such a server. |
| "Off" | You want to set all travel times yourself. |

| To calculate the drive | Use it if |
| --- | --- |
| "OpenStreetMap's server, free" | You do not have your own server. |
| "My own OSRM server" | You operate such a server. |
| "Off" | You want to set all travel times yourself. |

These services get some of your addresses or their positions. See [Privacy](privacy.md).
