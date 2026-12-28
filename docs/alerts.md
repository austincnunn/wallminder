# Get alerts

Alerts tell you when to leave and which chores you must do. They also come when the board is closed. Alerts are off until you turn them on.

You can use one or more of these methods:

| Method | Operates on | You must have | Who can read the alerts |
| --- | --- | --- | --- |
| [On this device](#on-a-phone-or-computer) | Phones and computers | An address that starts with `https://` | Only your device |
| [ntfy](#with-ntfy) | iPhone and Android | The free [ntfy](https://ntfy.sh) app | The ntfy server, and all people who know the name of your channel |
| [Pushover](#with-pushover) | Phones and computers | The [Pushover](https://pushover.net) app, which you buy one time for each type of device | Pushover |
| [Home Assistant](#with-home-assistant) | All that your Home Assistant can control | Your own Home Assistant | Home Assistant, and the services to which it sends them |

The board's computer must be on. It must also have an internet connection, but Home Assistant at home can operate without it.

## The types of alert

- **"When it's time to leave":** One alert comes 15 minutes before, and one comes at the time to leave. They are only for your own appointments that have a travel time.
- **"When a chore's part of the day starts":** This is for chores with a part of the day, for example "Evening".
- **"What's left today":** One alert comes at the time that you select, if there are chores that are not done.

Vacation mode stops the alerts for chores. The board sends a maximum of 20 alerts about appointments each hour.

## On a phone or computer

1. Open the board at an address that starts with `https://`. To get one, see [Get an https address](away.md#get-an-https-address). On the
   board's computer, you can use `http://localhost:8020`.
2. On an iPhone or iPad, open the Share menu and select "Add to Home Screen". Then open the board from its new icon.
3. Open Settings, then Alerts. Click "On this device".
4. Select the types of alert that you want.
5. Click "Turn on alerts". When the device asks, let the board send alerts.
6. Click "Send a test".

**Result:** An alert shows "Alerts work" in some seconds.

Do this on each device. Each device has its own settings.

## With ntfy

1. Install the ntfy app on your phone.
2. On the board, open Settings, then Alerts. Click "ntfy".
3. Select the types of alert that you want. Click "Turn on ntfy alerts".
4. Copy the long name that starts with `wallminder-`.
5. In the ntfy app, click the plus sign and enter that name.
6. On the board, click "Send a test".

**Result:** An alert shows "Alerts work" in some seconds.

The name of the channel operates as a password. Give it only to people who can read your alerts.

To stop the access of a person, click "Turn off", then "Turn on ntfy alerts". The board makes a new name. Give the new name to the other people.

**Your own ntfy server:** Enter its address in "ntfy server".

- The address must start with `https://`, unless the server is on your home network.
- The board cannot sign in to the server. Thus, all people must have permission to write to the channel.
- For an iPhone, the server must have [one more setting](https://docs.ntfy.sh/config/#ios-instant-notifications).

## With Pushover

1. Install [Pushover](https://pushover.net/clients) and sign in.
2. On a computer, sign in at [pushover.net](https://pushover.net/dashboard). Copy your user key.
3. [Register an app](https://pushover.net/apps/build) there, with a name such as Wallminder. Copy its token.
4. On the board, open Settings, then Alerts. Click "Pushover".
5. Paste the user key and the token.
6. Select the types of alert that you want. Click "Turn on Pushover alerts".
7. Click "Send a test".

**Result:** An alert shows "Alerts work" in some seconds.

The board does not show the key and the token again, and a backup does not contain them. To send alerts to more people, make a group in Pushover. Use the key of the group as the user key.

## With Home Assistant

The board starts an automation in Home Assistant. The automation controls what occurs. The board cannot control your Home Assistant.

1. On the board, open Settings, then Alerts. Click "Home Assistant".
2. Enter the address of Home Assistant, for example `http://192.168.1.30:8123`. Use the number address. A name that ends in `.local` frequently does not operate from Docker.
3. Select the types of alert that you want. Click "Turn on Home Assistant alerts".
4. Copy all the text of the automation that shows.
5. In Home Assistant, open Settings, then "Automations & scenes". Make a new, empty automation.
6. Click an empty area in it and paste the text with Ctrl+V, or Cmd+V on a Mac.
7. Open the action and select your phone. The phone must have the Home Assistant app. Save the automation.
8. On the board, click "Send a test".

**Result:** An alert shows "Alerts work". Home Assistant does not tell the board if an automation started. If no alert comes, look at the traces of the automation.

The automation can do other things, for example turn on a light. It gets `trigger.json.title`, `trigger.json.message` and `trigger.json.kind`. The kind is `soon`, `leave`, `chores`, `left` or `test`.

> **Caution:** Do not let this automation open a lock or a door. All people on your home network who know the name of the webhook can start it.

**Your own webhook:** Paste its full address in the box for the address of Home Assistant. You can use a public webhook from Home Assistant Link also.

If an alert does not come, see [Solve problems](problems.md#an-alert-does-not-come).
