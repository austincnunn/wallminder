# Help out

This is a hobby project, so a reply can take a while, and not every idea fits. For anything bigger than a small fix, open an issue first and
say what you want to change, so nobody works for nothing.

- **A problem:** open an issue with what you did, what you expected and what happened, and the version from Settings, under About.
- **A security problem:** report it privately, as [SECURITY.md](SECURITY.md) says.
- **A change:** read [AGENTS.md](AGENTS.md) first. It is written for AI helpers, but the rules and commands are the same for people.

New packages are welcome when they are clearly better than our own code. AGENTS.md says what one needs.

Never put real addresses, calendar links, passwords or keys in an issue, a picture or a test.

## The license of your change

Wallminder is under the [GNU AGPL, version 3 only](LICENSE), and your change comes under it too. You keep the copyright on your own work.

Only offer what you wrote yourself, or say where it came from and under which license.

The official apps for iPhone, Apple TV and Android are separate, and their code isn't public or under this license. They use the same themes and countdown rules. So if you
change `themes.json`, `leave.mjs`, or `PARTS` or `DAY_STARTS` in `app.py`, please add this to your pull request: "Austin Nunn may also use this change in
the official Wallminder apps, under other terms." Other changes don't need it.

Running a changed version that others use? Change the "source code" link at the bottom of Settings, in `index.html`, so that it leads to your version.

## Run it from the code

You need Docker, and this folder on your computer.

1. In this folder, build Wallminder: `docker build -t ghcr.io/austincnunn/wallminder:1 .`
2. Copy `install/compose.yaml` to a new folder of its own.
3. Follow [the install guide](docs/install.md) from step 6, in that new folder.

To work on the code itself, a test copy is quicker and needs no Docker. [AGENTS.md](AGENTS.md#run-a-test-copy) shows how.
