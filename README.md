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
source .venv/bin/activate
cp -R examples my-telegram
cd my-telegram
tg-tool bot status
```

On Windows, from the repository root:

```powershell
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\Activate.ps1
Copy-Item -Recurse examples my-telegram
Set-Location my-telegram
tg-tool bot status
```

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

Bot commands are defined in `commands.json`. A reply is either fixed `text` or a `program` argument list. A relative
program or script path is resolved from the storage folder containing `tg-tool.yaml`; use the exact `{python}` item
for the current cross-platform Python interpreter, as in the included `command_status.py` example. Programs receive
one JSON object on stdin and never receive message text through a shell or command-line argument:

```json
{
  "sender": {"id": 7, "first_name": "Example", "last_name": null, "username": "example", "is_owner": false},
  "chat": {"id": -100, "title": "Example team"},
  "arguments": "text after the command",
  "message": {"message_id": 1, "text": "/status text after the command"}
}
```

Programs have a timeout and reply-length limit. Built-in `/help` and `/start` list described commands allowed in the
current chat; they stay silent where no command is allowed. A configured `help` command replaces the built-in one.
Every message gets one attempt: a failed or timed-out program is logged once and is not retried on the next schedule.

The bundled server keeps the existing encrypted `.json.cms`/`.bin.cms` inbox format. Plaintext mode (`ALLOW_PLAINTEXT=1`, `bot_encryption: none`) is for local use only.
A bot started without an owner prints a one-time `/pair <code>` line to its log; whoever sends it to the bot first
becomes the owner. The code stays in that log (on a server, the systemd journal) until it is used, so pair right
after the first start. Start once with `PAIR=new` to unpair and issue another code.
Server deployment examples are `examples/deploy-bot.sh` and `schedulers/tg-tool-bot.service`; the deployment needs
the public owner certificate and a `STRINGS` JSON file, never the private key. Command schedulers are included for
macOS and Windows.

## Safety

`account` is read-only but Telegram may still rate-limit automated access. Use it sparingly. A Telethon session file is an account key: keep it only on the owner's machine and never commit it. Sending is never the default; a group message requires an allow-list entry and `--yes`.

Run `./check` on macOS/Linux or `python check.py` on Windows for offline checks. Optional private-data lists live in
`~/.config/tg-tool/private-words` (regular expressions) and `~/.config/tg-tool/name-vaults` (one vault path per line);
they are deliberately separate from Autoposter's lists. The project is MIT licensed.
