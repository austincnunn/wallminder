# Back up and restore

The board makes a backup each day at 3 in the morning. It keeps the last 7. A backup contains the chores and settings of all people on the board, and their names. It does not contain their passwords, their devices or their alerts.

Only the owner of the board can make, download and restore backups.

You can change this in Settings, below Backups: "Every day", "Every Sunday" or "Off".

> **Caution:** A backup can contain the calendar passwords of all people and your Google Maps key. Keep it in a safe location.

## Download a backup

The usual backups are on the board's computer. If that computer breaks, you lose them also. Thus, keep a copy in a different location.

1. Open Settings, then Backups.
2. Type your password and click "Download a backup".
3. Put the file in a safe location that is not on the board's computer.

**Result:** You have a file that ends in `.db`.

## Keep the backups on a different disk

1. Make an empty folder on the other disk. Each board must have its own folder. These are examples:
   - **Windows:** `E:/wallminder`
   - **Mac:** `/Volumes/MyDrive/wallminder`
   - **Linux or Raspberry Pi:** `/mnt/usb-drive/wallminder`
2. On Linux or a Raspberry Pi, let the board write in the folder. Use your own folder in this command:

       sudo chown 1000 /mnt/usb-drive/wallminder

3. [Open compose.yaml](options.md#change-composeyaml). Find the line that ends with `:/app/backups`.
4. Remove the `#` and the space after it.
5. Put your folder before `:/app/backups`, with quotation marks around all of it. For example:

       - "E:/wallminder:/app/backups"

   Make sure that this line starts exactly below `- board-data:/app/data`.
6. Save the file and type `docker compose up -d` in the terminal.
7. In Settings, below Backups, click "Back up now".

**Result:** The folder contains a file that ends in `.db`. If a backup fails later, the board shows a message.

## Restore a backup

> **Caution:** This procedure replaces the chores and settings of all people in the backup, and the settings of the board.

1. Open Settings, then Backups.
2. Click "Back up now". You can then go back if you make an error.
3. Type your password.
4. Click "Restore a backup".
5. Click "Restore" adjacent to a copy. For a file that you saved, select the file and click "Restore this file".
6. When the board asks if you are sure, continue.

**Result:** The board shows "Restored. Calendars show up in a few seconds."

Accounts, devices and alerts do not change. The chores of a person who is not in the backup also do not change.

The board finds each person by their name. If a person in the backup is not on the board, the board adds them and shows their name. To let them sign in, [make a new code](people.md#help-a-person-who-cannot-sign-in).

A board can have a maximum of 20 people. If the backup adds too many, the board refuses it and changes nothing. Remove a person first, then try again.

## Move to a different computer

1. On the old computer, [download a backup](#download-a-backup).
2. On the new computer, [install Wallminder](install.md). Click "Next" or "Skip" for each question. The backup has your answers.
3. On the new board, [restore the backup](#restore-a-backup).
4. Add your phones and TVs to the new board. It has its own accounts.
5. If there are other people on the board, [make a new code](people.md#help-a-person-who-cannot-sign-in) for each of them.
6. On the old computer, go to the `wallminder` folder in a terminal. Type `docker compose down`.

**Result:** The old board stops, but its data stays on that computer.
