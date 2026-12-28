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
2. Click "Add a TV, only to look at".
3. On the TV, open the address of the board with `/#tv` at the end. For example, open `http://192.168.1.20:8020/#tv`.
4. Enter the code.

**Result:** The TV shows a dark board without buttons.

If the TV shows the board before you enter the code, the TV is signed in with the password. Then a person can change the board from the TV. To correct this:

1. On the TV, open the address without `#tv`.
2. Open Settings, then "Devices and sign-in". Click "Sign out here".
3. Do the procedure again.

To use a different theme or font on the TV, see [More options](options.md#change-the-theme-or-the-font-on-a-wall-tv).

## Remove a device

1. Open Settings, then "Devices and sign-in".
2. Type your password.
3. Click "Remove" adjacent to the device.

**Result:** The device is signed out immediately.

A person who knows the password can sign in again. If you do not trust that person, [change the password](account.md#change-your-name-or-password) also.
