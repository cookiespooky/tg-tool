# tg-tool

`tg-tool` gives an AI assistant two narrow Telegram inputs without giving the model control of the owner's account:

- `tg-tool bot` receives forwards and messages from selected groups through an intake bot;
- `tg-tool account` reads new messages from a personal account without marking them read or sending anything;
- `tg-tool graph` builds the owner's circle from direct chats and the groups they name: who wrote where and when,
  with no message text stored.

The intake bot can run locally or on a server. Server inbox items are encrypted with the owner's certificate before touching disk. Personal-account requests share a cooldown file with other tools through `TG_STATE`.

## Install

Requires Python 3.10 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[account]"
source .venv/bin/activate
cp -R examples my-telegram
cd my-telegram
tg-tool bot status
```

On Windows, from the repository root:

```powershell
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -e ".[account]"
.venv\Scripts\Activate.ps1
Copy-Item -Recurse examples my-telegram
Set-Location my-telegram
tg-tool bot status
```

The intake bot and its client use only the standard library; `[account]` adds Telethon for the personal-account
reader (`[proxy]` adds `python-socks` as well). A server that runs only the bot installs the package without extras.
`tg-tool --help` and `tg-tool <area> --help` work in any folder; every other command runs in a storage folder.

Settings live in `tg-tool.yaml` ([Settings](#settings)); state defaults to `.tg-tool/state`; secrets live outside the
storage in `~/.config/tg-tool/`. Start with [AI-SETUP.md](AI-SETUP.md).

## Commands

```bash
tg-tool bot pull --json --dry-run
tg-tool bot seen --dry-run --json
tg-tool bot answer --dry-run --json
tg-tool bot send "Allowed group" "text" --dry-run
tg-tool account --list --json --dry-run
tg-tool account --json --dry-run
tg-tool account seen --dry-run --json
tg-tool graph collect --dry-run
tg-tool graph people --json
tg-tool graph links --person "@someone" --json
tg-tool graph stats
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
If the bot's log repeats `network: URLError` with a note about certificates, this Python has no root certificates:
on macOS with Python from python.org run `Install Certificates.command` from its folder in Applications, or set
`SSL_CERT_FILE` to a CA bundle.

A bot started without an owner prints a one-time `/pair <code>` line to its log; whoever sends it to the bot first
becomes the owner. The code stays in that log (on a server, the systemd journal) until it is used, so pair right
after the first start. Start once with `PAIR=new` to unpair and issue another code.
Server deployment examples are `examples/deploy-bot.sh` and `schedulers/tg-tool-bot.service`; the deployment needs
the public owner certificate and a `STRINGS` JSON file, never the private key. Command schedulers are included for
macOS and Windows; the Windows one (`schedulers/windows-answer.ps1`) has not been run on a real machine yet.

## Graph

`tg-tool graph collect` reads the dialog list — every direct chat is already there, its history is not read — and
the history of the groups named in `graph_chats`, a few pages of 100 messages per run. Each group keeps the range
it has read: the next run takes what is new, then goes deeper. Nothing is guessed: a group that is not named is not
read, and communities are out of scope. People's names come with the same answers, so a first run over ten groups
costs a few dozen requests through the same budget as `tg-tool account`.

The graph keeps two layers apart:

- **observed** — what Telegram returned: a direct chat and when it was last active; that a person *wrote* in a group,
  how many times, first and last. Telegram shows an ordinary member the history, not the member list, so «wrote in
  the chat» is the claim, never «is a member». `graph common WHO` adds the groups shared with one person: one
  request, only when asked. `graph profiles` adds what each person of a direct chat published about themself —
  the description, the personal channel, the business details, the birthday, a visible phone number — one request
  per person, 30 people a run unless `--limit` says otherwise.
- **assigned** — what the owner or their assistant decided by the owner's own principles:
  `graph link WHO WHO --kind "client of" --basis "…" --source "Team room, 2026-12-01" --by assistant`. The source
  is a pointer to a chat and a date, not a quote; `graph unlink` removes a link.

`tg-tool graph page` writes the graph as one HTML file into the state folder (`graph/page.html`) and opens it in
the browser; `--no-open` only writes it, `--out FILE` puts it elsewhere. The file carries its data, its code and its
drawing libraries, so it opens from the disk with no server and no build step, and its Content-Security-Policy
forbids every request — nothing is loaded from the internet. The page is read-only:

- the start view has no node for the owner: the named groups are the anchors and each person rests between the
  groups they wrote in; people known only from a direct chat are one collapsed node that opens into their own view;
- solid lines are observed (wrote in the group), dashed lines are assigned links, with their kind shown on hover;
- a click opens a group or a person with a card beside the graph — groups, counts, dates, assigned links with their
  basis and source; nodes can be dragged, `Back` and `Esc` return;
- the `People` tab is the same people as a sortable table;
- `Hide names` replaces every name and title with a number on screen, for showing the page to someone else. The
  file itself still holds the names: treat it like the graph files.

`graph people`, `graph chats`, `graph links` and `graph stats` are tables read offline, with `--json` for the
assistant. No message text is stored anywhere: an assistant that needs the words reads the chat with
`tg-tool account --chat … --back N` and records only its conclusion. The files (`graph/graph.json`,
`graph/links.json` in the state folder) hold the names of people who did not ask to be there — keep them out of git
and off shared disks.

## Settings

`tg-tool.yaml` in the storage folder is a flat list of `key: value` lines; a list is `[one, two]`, a comment starts
with ` #`. Relative paths count from the storage folder. Every key is optional.

| key | meaning |
| --- | --- |
| `state` | folder for marks, pulled items and logs; default `.tg-tool/state` |
| `bot_dir` | the bot's state folder: a local path without `bot_host`, a server path with it (default `/var/lib/<bot_name>`) |
| `bot_host` | `user@server` reached by SSH; without it the bot is local |
| `bot_key` | SSH key for `bot_host` |
| `bot_name` | the service, user and folders on the server; default `tg-tool-bot` |
| `bot_encryption` | `none` for a local bot started with `ALLOW_PLAINTEXT=1`; otherwise items are decrypted with the owner's key |
| `bot_send_chats` | group titles `bot send` may write to; empty — nowhere |
| `bot_commands` | JSON file with the commands `bot answer` replies to |
| `bot_notes` | folder of note templates; with it plain `bot pull` writes notes, without it returns items as JSON |
| `bot_files` | where files from the bot's items go when notes are written; default `tg_files`, then `inbox/files` |
| `tg_files` | where the account reader saves attachments; default `inbox/files` |
| `tg_auto_files` | `no` stops the account reader from saving attachments by itself |
| `tg_files_skip` | chats whose attachments are never saved automatically |
| `work_chats` | groups (by part of the title) whose attachments the account reader saves automatically |
| `graph_chats` | groups whose history `graph collect` reads, by exact title; without it `work_chats` is used; empty — direct chats only |
| `tg_channel` | the owner's channel whose direct messages are read together with direct chats |

`~/.config/tg-tool/telegram.env` holds the personal account's settings, one `KEY=value` per line, never in git:

| key | meaning |
| --- | --- |
| `API_ID`, `API_HASH` | from my.telegram.org → API development tools; every installation has its own |
| `PHONE` | the account's number; used only by `account login` |
| `SESSION` | a ready `.session` file; default `~/.config/tg-tool/telegram.session` |
| `TG_STATE` | the cooldown file shared with any other software that uses the same account |
| `INCLUDE` | another file of the same kind to take missing keys from |
| `PROXY` | `http://host:port` or `socks5://[user:pass@]host:port` where Telegram is blocked; needs `[proxy]` |

The owner's key pair lives in `~/.config/tg-tool/bot/` (`tg-tool bot keys`). Environment variables move the defaults:
`TG_TOOL_ROOT` (the storage folder), `TG_TOOL_CONF` (the secrets folder), `TG_TOOL_STATE` (the state folder). A program that runs tg-tool under its own name sets `TG_TOOL_SETTINGS_NAME`,
`TG_TOOL_BOT_COMMAND` and `TG_TOOL_ACCOUNT_COMMAND`, and messages name its settings file and commands. The bot
itself takes only environment variables — `TOKEN`, `DIR`, `CERT`, `STRINGS`, `ALLOW_PLAINTEXT`, `PAIR`; `tg-tool
bot-server --help` describes them.

## Safety

`account` is read-only but Telegram may still rate-limit automated access. Use it sparingly. A Telethon session file is an account key: keep it only on the owner's machine and never commit it. Sending is never the default; a group message requires an allow-list entry and `--yes`.

Run `./check` on macOS/Linux or `python check.py` on Windows for offline checks. Optional private-data lists live in
`~/.config/tg-tool/private-words` (regular expressions) and `~/.config/tg-tool/name-vaults` (one vault path per line);
they are deliberately separate from Autoposter's lists. The project is MIT licensed; the libraries the graph page is drawn with (Sigma, Graphology, d3-force — MIT and ISC)
are in `tg_tool/page/vendor/` with their licenses.
