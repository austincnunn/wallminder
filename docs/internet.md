# Open the board to the internet

After this procedure, you can open the board on all phones and computers. But all other people on the internet can also find the sign-in page.

If the board is only for your own devices, use [Tailscale](away.md). It is safer and has fewer steps.

> **Caution:** Do not open port 8020 on your router. Always put a reverse proxy before the board. Without it, there is no encryption, and other people can read your password.

A reverse proxy is a program that gets the visitors from the internet and sends them to the board. Select one:

| Method | You must have | Who can read the data |
| --- | --- | --- |
| [Tailscale Funnel](#with-tailscale-funnel) | A free Tailscale account | Only you |
| [Cloudflare Tunnel](#with-cloudflare-tunnel) | A free Cloudflare account and your own domain | You and Cloudflare |
| [Your own reverse proxy](#with-your-own-reverse-proxy) | A domain, an open port and experience | Only you |

## Before you start

The board cannot tell if a password is easy to find. Do these steps first:

1. [Change your password](account.md#change-your-name-or-password) to a passphrase that you do not use for other services.
2. [Set up an authenticator app](account.md#use-an-authenticator-app).
3. If there are [other people](people.md) on the board, tell them to do these steps also.

## With Tailscale Funnel

[Funnel](https://tailscale.com/docs/features/tailscale-funnel) gives the board an address such as `https://my-computer.tail1234.ts.net`. Tailscale calls Funnel a beta. Thus, it can change.

The name of the computer shows in a [public list of certificates](https://tailscale.com/docs/how-to/set-up-https-certificates). Strangers will find the board.

1. On the board's computer, [install Tailscale](https://tailscale.com/download) and sign in.
2. Open a terminal. On Windows, open PowerShell as an administrator.
3. Type this command. On Linux, put `sudo` before it.

       tailscale funnel --bg 8020

   **Result:** The terminal shows "Available on the internet" and your address.

   - If a link shows, open it and agree.
   - If a Mac shows "command not found", use `/Applications/Tailscale.app/Contents/MacOS/Tailscale` instead of `tailscale`.
4. [Tell the board its new name](#tell-the-board-its-new-name).

To undo this, type `tailscale funnel reset`.

## With Cloudflare Tunnel

[Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/) gives the board a name in your own domain, for example `https://board.example.com`. It is not necessary to open a port at home.

> **Note:** Cloudflare decrypts the data. Thus, it can read your board and your password.

1. [Add your domain to Cloudflare](https://developers.cloudflare.com/fundamentals/manage-domains/add-site/). It can be a day before the domain is active.
2. In the Cloudflare dashboard, open Networking, then Tunnels.
3. Click "Create a tunnel". Give it the name `wallminder` and click "Create Tunnel".
4. Select Docker. Copy only the long text after `--token`. Do not run the command that shows.

   > **Caution:** The token operates as a password. Do not share it.
5. In your `wallminder` folder, make a text file with the name `.env`. Put this line in it, with your own token:

       TUNNEL_TOKEN=eyJhIjoi...

6. [Open compose.yaml](options.md#change-composeyaml). Near the end, find the line `volumes:` that starts at the left edge. Put these lines immediately before it:

         tunnel:
           image: cloudflare/cloudflared:latest
           command: tunnel --no-autoupdate run
           environment:
             TUNNEL_TOKEN: ${TUNNEL_TOKEN}
           restart: unless-stopped

   Make sure that `tunnel:` starts exactly below `board:`.
7. Remove the `#` and the space after it from the lines `environment`, `HOSTS` and `PROXY`. Put your own name in `HOSTS`. Write `tunnel` in `PROXY`:

           environment:
             HOSTS: board.example.com
             PROXY: tunnel

8. Save the file. In that folder, type `docker compose up -d`.

   **Result:** Two lines end with `Started`. The dashboard shows that the tunnel is connected.
9. In the dashboard, open your tunnel, then Routes. Click "Add route", then "Published application".
10. Select your domain and a subdomain, for example `board`. As the Service URL, enter `http://board:8020`. Click "Add route".
11. Open your domain, then SSL/TLS, then "Edge Certificates". Turn on "Always Use HTTPS".
12. [Do a test](#do-a-test).

To undo this:

1. Delete the tunnel in the dashboard.
2. Remove the lines of steps 6 and 7 from compose.yaml.
3. Type `docker compose up -d --remove-orphans`.

## With your own reverse proxy

This section is for people who know how to operate a reverse proxy. With [Caddy](https://caddyserver.com), this is the full configuration:

    board.example.com {
        reverse_proxy 127.0.0.1:8020
    }

A different proxy must do all of these:

- It answers with `https`, and sends visitors from `http` to `https`.
- It keeps the `Host` header, and sends `X-Forwarded-Proto`.
- It adds the address of the visitor to the end of `X-Forwarded-For`, or replaces that header with it.
- It sends the `Content-Length` of an upload. Without it, you cannot restore a backup from a file.

Do not put the programs of other people on the same host name. A browser sends the cookie of the board to each port of a name.

Then [tell the board its new name](#tell-the-board-its-new-name).

## Tell the board its new name

The board does not answer to names that it does not know. It must also know the proxy. If it does not, the incorrect passwords of a stranger can prevent your sign-in.

1. [Open compose.yaml](options.md#change-composeyaml). Remove the `#` and the space after it from the lines `environment` and `HOSTS`.
2. Put the new name of the board in `HOSTS`, without `https://`:

       environment:
         HOSTS: board.example.com

3. Save the file. In that folder, type `docker compose up -d`.
4. Open the board at its new name and sign in. Open Settings, then "Devices and sign-in".

   **Result:** The board shows a line such as `PROXY: 172.18.0.1`. If it does not, the board knows the proxy. Then continue with step 6.
5. In compose.yaml, remove the `#` from the line `PROXY` and put that address in it.
6. If the proxy is on the board's computer, as with Funnel, change `"8020:8020"` to `"127.0.0.1:8020:8020"`. Then no person can go around the proxy.
7. Save the file and type `docker compose up -d` again.
8. [Do a test](#do-a-test).

After step 6, the board opens only at its new name, also at home. On the board's computer, `http://127.0.0.1:8020` operates also.

If the message about the proxy comes back later, the proxy has a new address. Put the new address in `PROXY`.

## Do a test

1. On a phone, turn off Wi-Fi. Open the `https` address of the board and sign in.
2. Open Settings, then "Devices and sign-in". Make sure that there is no message about a proxy.
3. Open the same address with `http://`. Make sure that the browser goes to `https`, or that no page opens.

> **Caution:** If the board shows that the connection is not encrypted, do not sign in. The board cannot always find this problem. Thus, make sure that the address starts with `https`.

From now on, [update](update.md) immediately when there is a new version.
