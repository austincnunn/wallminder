# More options

These options are not on the board. For the usual options, see [Settings](settings.md).

## Change compose.yaml

The file `compose.yaml` is in the `wallminder` folder.

1. Open a terminal and type `cd wallminder`.
2. Open the file:
   - **Windows:** `notepad compose.yaml`
   - **Mac:** `open -e compose.yaml`
   - **Linux or Raspberry Pi:** `nano compose.yaml`
3. Make the change. Do not change the number of spaces at the start of each line.
4. Save the file. In nano, push Ctrl and O, then Enter. Then push Ctrl and X to close it.
5. Type `docker compose up -d`.

**Result:** The last line ends with `Started`.

If an error shows `yaml` and a line number, the number of spaces on that line is not correct.

## Options

Put these below `environment`. Remove the `#` and the space after it from the line `environment`. Write each option on its own line, two spaces more to the right:

    environment:
      HOSTS: board.example.com
      BOARD_NAME: Our house

| Option | What it does |
| --- | --- |
| `HOSTS` | The names with which you open the board, with spaces between them. The board always answers to number addresses and `localhost`. It refuses all other names, to keep dangerous websites out. |
| `PROXY` | The reverse proxy before the board. Write its address, a network such as `172.18.0.0/16`, or its name in compose.yaml. Put spaces between two or more. |
| `BOARD_NAME` | The name in the tab of the browser. The usual name is Wallminder. |
| `TZ` | A time zone, for example `Europe/Berlin`. The board uses it until you select one in Settings. The usual value is UTC. |

## Use a different port

If a different program uses port 8020, change the first number in the line `ports`. For example, write `ports: ["8021:8020"]`. Do not change the second number.

Then open the board with `:8021`. Use this number at all locations where this guide shows 8020.

## Use HTTPS

With an address that starts with `http://`, other people on the same network can read the password. There are two solutions:

- Use [Tailscale](away.md), which encrypts the connection.
- Put [a reverse proxy](internet.md#with-your-own-reverse-proxy) before the board, also at home.

## Sign in with your own service

This section is for people who operate a service such as Authelia, Authentik or Keycloak. The service must have OpenID Connect and an address that starts with `https://`. It signs you in to the same account as your password. Only the owner of the board can connect it.

1. On the board, open Settings, then "Devices and sign-in", then "Sign in with Authelia or a similar service".
2. Copy the redirect address. It ends in `/api/sso/callback`.
3. In your service, register the board as a confidential client. Use PKCE with S256 and the redirect address.
4. On the board, enter a name for the button and the address of the service. Then enter the client ID and the client secret.
5. In "Address of this board", enter the address with which people open the board. The redirect address changes with it.
6. Enter the people or the groups who can sign in.
7. Enter the password of the board and click "Save".

**Result:** The sign-in page has a button for your service.

Read these notes:

- Write each name on these lists exactly as it is in the service. Capital letters are important.
- All the people on these lists get into the account of the owner. For a person with their own account, see [Let a person sign in with your own service](people.md#let-a-person-sign-in-with-your-own-service).
- The board does not ask these people for a code from its authenticator app. Set up a second factor in your service.
- If you remove a person from the list, also remove the phones that the person added with a code.
- Keep "Allow the password too" on. Then you can sign in when the service does not operate.
- Do not put the service before the full address of the board. Phones and TVs with a code cannot go through it.

## Change the theme or the font on a wall TV

Open the board with `/#tv=ocean` instead of `/#tv`. The other names are `coral`, `forest`, `sand`, `purple` and `plain`. The theme `plain` is black and white.

To change the font, add a comma and the name of the font. For example, open `/#tv=ocean,lexend`. The names are `atkinson`, `lexend`, `bitter` and `shantell`.
