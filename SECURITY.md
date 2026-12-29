# Security

## Report a problem privately

Found a way to get into a board, or to read or change something you shouldn't? Please don't open a public issue. Use
[Report a vulnerability](https://github.com/austincnunn/wallminder/security/advisories/new) on GitHub, which only the maintainer can read.

Say what you did, what happened, and which version Settings shows under About. Use made-up data, and leave out real passwords, addresses and
calendar links.

This is a hobby project, so there is no promised time for an answer or a fix, and no reward.

## Which versions get fixes

Only the newest one. [Update](docs/update.md#update) before you report.

## What it is made for

A board belongs on a home network, on something private like Tailscale, or behind a reverse proxy with https, as [Open the board to the
internet](docs/internet.md) shows. These are known limits and not new problems:

- Over plain `http`, others on the same network could read the password. See [Use HTTPS](docs/options.md#use-https).
- Someone with enough connections can slow the board down or fill it up. A slow connection is cut off, but the board can't hold off a real flood.
- Someone with about 10 internet addresses, which are easy to get, can use up the wrong tries that strangers share. For as long as that lasts, nobody can sign in with the password from a place where no device is signed in yet. A code from a signed-in device may still work.
- Someone who knows the password can use up the tries for the authenticator code too, except where a device of yours is signed in. Then change the password there.
- The board accepts any password of 8 characters or more, also a well-known one.
- Signing in with another service doesn't ask for a code from the board's own authenticator app.
- Without `PROXY`, all visitors who come through a reverse proxy count as one, for wrong passwords and for open connections. With it, the board doesn't limit how many
  connections one of them has open, so that is up to the proxy.
- The filter that keeps phone numbers and PINs out of map searches can't catch every one.
- The database and the backups aren't encrypted.
- Whoever runs the board can read what everyone on it has, in a backup or in the database.
- Someone the owner invited can make the board contact other computers on its network, by adding a calendar or an alert service with such an address. Only invite people you would let on that network.
- A browser sends the board's sign-in cookie to every other program on the same computer that it opens by the same name or number address, whatever
  its port. So only run programs there that you trust.
