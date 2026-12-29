# Add devices

You can use the board on many phones, tablets, computers and TVs at the same time.

These steps are for devices on your home network. For other locations, see [Use the board away from home](away.md).

## Find the number address

You must have the number address of the board's computer. It is four numbers with dots, for example `192.168.1.20`.

- **Windows:** Type `ipconfig` in PowerShell. Find "IPv4 Address".
- **Mac:** Open System Settings, then Network. Click the connection that has a green dot. Click Details and find "IP address".
- **Linux or Raspberry Pi:** Type `hostname -I`. Use the first address.

A router can give the computer a different address later. To prevent this, find "address reservation" or "static lease" in the settings of the router.

## Add a phone or computer

1. On the new device, open `http://`, the number address and `:8020`. For example, open `http://192.168.1.20:8020`.
2. Enter your name and password.
3. Click "Sign in".

**Result:** The device shows your board. It stays signed in. If you do not use a device for 400 days, you must sign in again.

If the page does not open, see [Solve problems](problems.md#the-page-does-not-open).

## Add a phone with a QR code

1. On a device that is signed in, open Settings, then "Devices and sign-in".
2. Type your password and click "Add a phone or computer".
3. If the board asks for the number address of this computer, type it.
4. Scan the code with the camera of the phone.
5. Open the link and click "Use it in this browser".

The code operates one time, for 10 minutes. Do not share a picture of the code. It lets a person sign in.

## Install the board as an app

- **iPhone or iPad:** In the browser, open the Share menu. Select "Add to Home Screen".
- **Android:** Open the menu of the browser. Select "Add to Home screen".
- **Chrome or Edge on a computer:** Open the menu of the browser and install the page.
- **Safari on a Mac:** Open the File menu. Select "Add to Dock".

Some browsers do this only at [an https address](away.md#get-an-https-address). The new app can ask for your password again.

## Put the board on a wall TV

The TV must have a browser that can fill the screen. A TV can show the board, but it cannot change the board.

![The board on a wall TV, dark and without buttons](tv.png)

1. On a device that is signed in, open Settings, then "Devices and sign-in".
2. On a family board, [select what the TV shows](people.md#select-what-a-wall-tv-shows) first. If the TV shows the data of everyone, type your password.
3. Click "Add a TV, only to look at".
4. On the TV, open the address of the board with `/#tv` at the end. For example, open `http://192.168.1.20:8020/#tv`.
5. Enter the code.

**Result:** The TV shows a dark board without buttons.

If the TV shows the board before you enter the code, the TV is signed in with the password. Then a person can change the board from the TV. To correct this:

1. On the TV, open the address without `#tv`.
2. Open Settings, then "Devices and sign-in". Click "Sign out here".
3. Do the procedure again.

A picture that stays on a screen for a long time can damage the screen. Thus the board on a TV moves a small distance each minute.

To use a different theme or font on the TV, see [More options](options.md#change-the-theme-or-the-font-on-a-wall-tv).

## Make the TV dark at night

1. On a phone or computer, open Settings, then "Wall TV".
2. Below "At night", select one of these:
   - "Dark from sundown to sunup"
   - "Dark between two times"
   - "Dimmed art, then dark at bedtime". The art starts at sundown, and the TV is dark from bedtime to sunup.
3. If you see a field for a time, enter the time.
4. Click "Save".

**Result:** The board shows the times for tonight. At night, the TV is black and shows only a dim clock. The clock moves each minute.

The board comes back in these conditions:

- You must leave for one of your own events in 60 minutes or less. The board then stays until the event starts.
- You push a button on the remote. The board then stays for 5 minutes.

The board calculates sundown and sunup from your home address. It uses the largest city in your time zone if one of these is true:

- There is no home address.
- "Map services" is "Off", or Google finds the addresses.

If it does not know a city, night is from 8 pm to 7 am.

## Show art on the TV

1. On a phone or computer, open Settings, then "Wall TV".
2. Select "Show art instead of the board".
3. Select "Paintings", "Space" or both.
4. Click "Save".

**Result:** The TV shows a picture, and a different one every 5 minutes. To use another time, change "Change the picture". There are 16 pictures, and they are part of Wallminder.

- To see the board, push a button on the remote. The board stays.
- To see the art again, push the OK button. On a computer, push Enter or click.

The board also comes back 60 minutes before you must leave for one of your own events. When the event starts, the art comes back.

To get more pictures, select "Download new pictures" and click "Save". The board then downloads 233 pictures from the Cleveland Museum of Art and NASA:

- It gets one picture each minute, thus all of them take approximately 4 hours.
- It downloads each picture only one time. If you clear "Download new pictures", the board deletes them.
- The pictures use a maximum of 550 MB. A backup does not contain them.
- The board stops the downloads when the disk has less than 2 GB free.
- Until a picture is there, the TV shows one of the 16 pictures.

These pictures come from a list that is part of Wallminder. [Credits](../CREDITS.md#pictures-for-a-wall-tv) tells you where they are from.

### Add pictures from RSS feeds

An RSS feed is a list of the newest posts of a website. Many websites with photos or art have one.

1. Find the link to the feed. It frequently has the name "RSS" or "Atom". For example, NASA has `https://www.nasa.gov/feeds/iotd-feed/`.
2. In "Wall TV", put the link in "Link to a feed".
3. Click "Add feed".

**Result:** The list shows the feed, and how many of its pictures are on the TV.

- The board adds the newest 20 pictures of each feed. It looks for new ones every 2 hours, and deletes those that are not in the feed.
- A picture must be a minimum of 1,280 pixels wide, and wider than it is tall. The board ignores other pictures, and files of more than 10 MB.
- The board accepts JPEG, PNG and WebP pictures.
- To see only the pictures of your feeds, clear "Paintings" and "Space".

**Caution:** No person examines the pictures of a feed before they show on your TV. Add only feeds that you trust. The pictures can have a copyright, thus read the rules of the website.

## Remove a device

1. Open Settings, then "Devices and sign-in".
2. Type your password.
3. Click "Remove" adjacent to the device.

**Result:** The device is signed out immediately.

On a family board, the owner also sees and can remove TVs of other people that show the data of everyone.

A person who knows the password can sign in again. If you do not trust that person, [change the password](account.md#change-your-name-or-password) also.
