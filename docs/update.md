# Update Wallminder

Wallminder does not look for updates. To find a new version, read [What changed](../CHANGELOG.md).

If your board is on the internet, install an update immediately. It can correct a security problem.

## Update

1. Open a terminal on the board's computer.
2. Go to the `wallminder` folder:

       cd wallminder

3. Download the new version:

       docker compose pull

4. Start the new version:

       docker compose up -d

5. Open the board. Look at the version in Settings, below About.

**Result:** The board shows the new version. Your chores and settings do not change.

## What occurs to your data

Some updates change how the board keeps its data. Before such an update, the board makes a copy of the data. If the update fails, the board puts the data back.

After such an update, an older version cannot read the data. The board then does not start with the older version.

## If the board asks for a name

A board from before version 1.0 did not have account names. The first name with which a person signs in becomes the name of the account. You can
[change it](account.md#change-your-name-or-password).
