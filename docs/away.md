# Use the board away from home

Use [Tailscale](https://tailscale.com). It makes a private connection between your devices at all locations. The board does not go on the internet.
The [Personal plan](https://tailscale.com/pricing) is free for a maximum of 6 people.

If you want to use devices without Tailscale, see [Open the board to the internet](internet.md).

> **Caution:** Do not open a port on your router for the board. Without encryption, other people can read your password.

## Set it up

1. On the board's computer, [install Tailscale](https://tailscale.com/download) and sign in.
2. On your phone, install the Tailscale app. Sign in to the same account.
3. In the app, open the board's computer and copy its address. It starts with `100.`, for example `100.101.102.103`.
4. On the phone, turn off Wi-Fi. This makes sure that the connection operates away from home.
5. In the browser of the phone, open `http://`, that address and `:8020`. For example, open `http://100.101.102.103:8020`.
6. Enter your name and password.

**Result:** The phone shows your board.

To find the board easily, [put it on your home screen](devices.md#install-the-board-as-an-app).

The browser can show "Not secure", because the address starts with `http`. Tailscale encrypts the connection, thus other people cannot read it.

## Get an https address

An address that starts with `https://` is necessary for [alerts](alerts.md#on-a-phone-or-computer) in a browser. It also removes the "Not secure" message. Tailscale [Serve](https://tailscale.com/docs/features/tailscale-serve) gives you such an address. The board stays private.

> **Note:** The name of the computer shows in a [public list of certificates](https://tailscale.com/docs/how-to/set-up-https-certificates). If the name is private, change it in Tailscale first.

1. On the board's computer, open a terminal. On Windows, open PowerShell as an administrator.
2. Type this command. On Linux, put `sudo` before it.

       tailscale serve --bg 8020

   **Result:** The terminal shows an address, for example `https://my-computer.tail1234.ts.net`.

   - If a link shows, open it and agree. Then type the command again if no address shows.
   - If a Mac shows "command not found", use `/Applications/Tailscale.app/Contents/MacOS/Tailscale` instead of `tailscale`.
   - If you use [a different port](options.md#use-a-different-port), type its number instead of 8020.
3. [Open compose.yaml](options.md#change-composeyaml). Remove the `#` and the space after it from the lines `environment` and `HOSTS`.
4. Put your name in the line `HOSTS`, without `https://`:

       environment:
         HOSTS: my-computer.tail1234.ts.net

   Make sure that `environment` starts exactly below `volumes`, and that `HOSTS` starts two spaces after it.
5. Save the file. In the `wallminder` folder, type `docker compose up -d`.
6. On your phone, open the `https` address and sign in.
7. Open Settings, then "Devices and sign-in". If the board shows a line that starts with `PROXY:`, add that line below `HOSTS`. Then type `docker compose up -d` again.

**Result:** The board opens at the `https` address, and Settings does not show a message about a proxy.

The `PROXY` line tells the board that Tailscale sends it the visitors. Then the incorrect passwords of one person do not stop the others.

To undo this, type `tailscale serve reset`. This removes all that Tailscale serves from this computer.
