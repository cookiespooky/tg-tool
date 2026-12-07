# tg-tool

`tg-tool` gives an AI assistant two narrow Telegram inputs without giving the model control of the owner's account:

- `tg-tool bot` receives forwards and messages from selected groups through an intake bot;
- `tg-tool account` reads new messages from a personal account without marking them read or sending anything.

The intake bot can run locally or on a server. Server inbox items are encrypted with the owner's certificate before touching disk. Personal-account requests share a cooldown file with other tools through `TG_STATE`.

## Install

Requires Python 3.10 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
cp -R examples my-telegram
cd my-telegram
tg-tool bot status
```

On Windows use `.venv\Scripts\python -m pip install -e .` and `.venv\Scripts\tg-tool`.

Settings live in `tg-tool.yaml`; state defaults to `.tg-tool/state`; secrets live outside it in `~/.config/tg-tool/`. Start with [AI-SETUP.md](AI-SETUP.md).

## Commands

```bash
tg-tool bot pull --json --dry-run
tg-tool bot seen --dry-run --json
tg-tool bot answer --dry-run --json
tg-tool bot send "Allowed group" "text" --dry-run
tg-tool account --list --json --dry-run
tg-tool account --json --dry-run
tg-tool account seen --dry-run --json
```

Bot commands are defined in `commands.json`. A reply is either fixed `text` or a `program` argument list. Programs receive one JSON object on stdin and never receive message text through a shell or command-line argument. They have a timeout and reply-length limit. `/help` is assembled from the commands allowed in that chat. Replies are recorded so each message is answered once.

The bundled server keeps the existing encrypted `.json.cms`/`.bin.cms` inbox format. Plaintext mode (`ALLOW_PLAINTEXT=1`, `bot_encryption: none`) is for local use only.

## Safety

`account` is read-only but Telegram may still rate-limit automated access. Use it sparingly. A Telethon session file is an account key: keep it only on the owner's machine and never commit it. Sending is never the default; a group message requires an allow-list entry and `--yes`.

Run `./check` on macOS/Linux or `python check.py` on Windows for offline checks. Optional private-data lists live in
`~/.config/tg-tool/private-words` (regular expressions) and `~/.config/tg-tool/name-vaults` (one vault path per line);
they are deliberately separate from Autoposter's lists. The project is MIT licensed.
