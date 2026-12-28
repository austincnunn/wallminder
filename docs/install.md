# Install Wallminder

This procedure takes approximately 15 minutes. Do the steps in the given sequence.

You must have a computer that stays on. The board stops when that computer sleeps. You can use Windows, a Mac, Linux, or a Raspberry Pi with a
64-bit system.

## 1. Install Docker

Docker is the free program that runs Wallminder.

- **Windows or Mac:** Install [Docker Desktop](https://docs.docker.com/get-started/get-docker/) and open it. In its settings, open General. Set
  Docker Desktop to start when you sign in.
- **Linux or Raspberry Pi:** Install [Docker Engine](https://docs.docker.com/engine/install/). If a command shows "permission denied", put `sudo` and
  a space before the command.

**Result:** On Windows or a Mac, Docker Desktop shows that its engine is running.

## 2. Open a terminal

- **Windows:** Open the Start menu, type `PowerShell` and push Enter.
- **Mac:** Push Command and Space, type `Terminal` and push Enter.
- **Linux:** Open the program with the name Terminal.

Copy each command in this guide exactly. Then push Enter.

## 3. Make a folder

    mkdir wallminder

**Result:** The new folder is in your home folder.

## 4. Go into the folder

    cd wallminder

**Result:** The line on which you type shows `wallminder`.

## 5. Download the setup file

On Windows:

    curl.exe -fLO https://raw.githubusercontent.com/austincnunn/wallminder/main/install/compose.yaml

On a Mac, Linux or Raspberry Pi:

    curl -fLO https://raw.githubusercontent.com/austincnunn/wallminder/main/install/compose.yaml

**Result:** The folder contains the file `compose.yaml`.

## 6. Start the board

    docker compose up -d

The first start can take some minutes.

**Result:** The last line ends with `Started`.

If an error shows, see [Solve problems](problems.md#installation).

## 7. Get the setup code

    docker compose logs

**Result:** A line ends with `enter this setup code:` and a code, for example `ab2c-d3ef-gh4j`.

If you do not see the code, wait some seconds and do the command again. Each start makes a new code. Use the last one.

## 8. Open the board

On the same computer, open <http://localhost:8020> in a browser.

**Result:** The page shows "Welcome. Set up this board with its setup code."

## 9. Make your account

1. Enter the setup code.
2. Enter a name. You will use it to sign in.
3. Enter a new password with 8 characters or more.
4. Click "Set up".

A passphrase is best. A passphrase is some random words that have no relation to each other. Do not use a password that you use for other services.

The board has one account. All the people who can change the board use the same name and password.

**Result:** The page shows "Step 2 of 6: Clock and time zone".

## 10. Answer the questions

1. Select your clock and your time zone. Then click "Next".
2. Answer the other questions, or click "Skip". You can find them again in Settings.
3. If you enter a home address, make sure that the board found the correct address. Then click "Next" again.
4. Scan the code on the last page with your phone, or do this step later.
5. Click "Finish".

"Back" shows the page before.

**Result:** The page shows your board.

## Next

- [Add devices](devices.md)
- [Connect a calendar](calendar.md)
- [Use the board](use.md)
