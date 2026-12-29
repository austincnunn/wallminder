# Your account

Each person on the board has an account with a name and a password. To add a person, see [People and families](people.md). You cannot turn off sign-in.

## Change your name or password

1. Open Settings, then "Devices and sign-in", then "Your account".
2. Type the new name or the new password. A password must have 8 characters or more. A passphrase of random words is best.
3. Type your current password.
4. If a person who must not have access knows the password, keep the mark at "Sign out all other devices, TVs too".
5. Click "Save".

**Result:** The board shows "Saved".

## Use an authenticator app

An authenticator app makes a new code every 30 seconds. With it, a stolen password is not sufficient to sign in. Use it if your board is on the internet.

1. Open Settings, then "Devices and sign-in", then "Authenticator app".
2. Click "Set it up".
3. Scan the QR code with the authenticator app on your phone.
4. Enter the code that the app shows, and your password.
5. Click "Turn on".
6. Save the 8 recovery codes. Do not keep them only on your phone. The board does not show them again.

Devices that are signed in stay signed in. Devices that you add with a code from the board do not ask for a code from the app.

## Sign in without your phone

1. Enter your name and password.
2. As the code, enter one of your recovery codes. Each code operates one time.
3. Open Settings, then "Devices and sign-in", then "Authenticator app".
4. Type your password and click "Turn off". Then set it up again on your new phone.

If you do not have a recovery code, ask the owner of the board for [a new code](people.md#help-a-person-who-cannot-sign-in). If you are the owner, use the subsequent procedure.

## Sign in without the password

This procedure is for the owner of the board. Other people [get a new code from the owner](people.md#help-a-person-who-cannot-sign-in).

Use this procedure if you lost the password, the name or the recovery codes. You must have access to the board's computer.

> **Caution:** This procedure signs out all your devices, and turns off your alerts and your authenticator app. It also removes the connection to a sign-in service. Your chores stay. Other people stay signed in. If you use your own map server, you must enter it again.

1. Open a terminal and go to the `wallminder` folder.
2. Type this command:

       docker compose exec board python app.py reset-password

   **Result:** The terminal shows "The owner is signed out everywhere" and a new setup code. `docker compose logs` does not show this code.
3. Open the board. Enter the code, a name and a new password.
4. Click "Next" or "Skip" until the board shows. Your answers are still there.
5. Sign in again on your phones and computers. [Give each TV a new code](devices.md#put-the-board-on-a-wall-tv).
6. If another person accessed your account, open "People" in Settings. Remove any person that you do not know.

## Stop the access of a person

This procedure is for a person who knows your password. If the person has their own account, [remove them](people.md#remove-a-person).

1. [Change the password](#change-your-name-or-password). Keep the mark at "Sign out all other devices, TVs too".
2. Open "People" in Settings. If there is a person that you do not know, remove them.
3. Open "Devices and sign-in". Look at "Sign in with Authelia or a similar service". If you did not set it up, remove it.
4. Open Alerts. If a service that you did not set up is on, turn it off.
5. If the person knows the name of your ntfy channel, [make a new name](alerts.md#with-ntfy).
6. Open "Home and maps", then "Map services". Make sure that you know each server. A map server gets the addresses of your appointments.
