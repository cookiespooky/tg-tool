# Set up tg-tool with an AI assistant

Guide the owner one step at a time and wait after each step. Use their preferred language. Never ask them to paste a token, password, login code, private key, or session into chat.

## 1. Install and create storage

Check that Python is 3.10 or newer, create a virtual environment, install the package (`pip install -e ".[account]"`; without `[account]` if only the bot is needed), activate that environment as
shown literally in README, and copy `examples/` to a private storage folder. Run `tg-tool bot status` there. Keep
`tg-tool.yaml`, templates, and command programs in that folder; keep secrets in `~/.config/tg-tool/`.

## 2. Connect the intake bot first

Ask whether it will run locally or on a server. Create a bot with BotFather; the owner writes its token into the service environment, never chat.

- Local: set `bot_dir`, `bot_encryption: none`, and run the server with `TOKEN=... DIR=... ALLOW_PLAINTEXT=1 tg-tool bot-server`. This mode works without OpenSSL and must stay on the owner's computer.
- Server: run one bot process, create owner keys with `tg-tool bot keys`, install only the public certificate and token
  on the server, and adapt `examples/deploy-bot.sh` plus `schedulers/tg-tool-bot.service`. The example reuses one SSH
  control connection, installs the service and copies `STRINGS`. Never put the private key on the server. For a Life OS
  storage, first run `lifeos bot strings /private/storage/strings.json`; otherwise copy and translate
  `tg_tool/bot/strings.json`, preserving its keys and `{fields}`.

Pair once: a bot started without an owner prints `/pair <code>` to its log (the terminal locally; on a server
`journalctl -u <name>`, and the deployment example shows it). The owner sends that line to the bot themself — do not
copy the code into chat. Warn the owner: the code lies in that log until it is used, and whoever sends it first
becomes the owner, so pair right after the first start. `PAIR=new` for one start unpairs and issues another code.
Add the bot only to groups the owner belongs to. Do not configure any forwarding by default.

## 3. Configure commands

Edit `commands.json`. Each command needs a name and explicit `chats`. Use either `text` or a `program` array. Relative
paths are resolved from the storage folder; `{python}` is the portable interpreter placeholder. A program reads JSON
from stdin; it must not accept message text as arguments. Test with `tg-tool bot answer --dry-run --json`, including
punctuation such as `;`, `$()`, quotes and a newline. Install one scheduler (`macos-answer.sh` or
`windows-answer.ps1`) only after the dry run is correct.

## 4. Templates and notes

Set `bot_notes` and `bot_files` only if received items should become files. Adapt the example templates to the owner's storage; do not invent folder names or note fields. Test `tg-tool bot pull --notes --dry-run --json` before a real pull.

## 5. Personal account, optional and second

Explain first: automated account access can trigger Telegram limits, and a `.session` file is an account key. Keep it on the owner's computer. Create `~/.config/tg-tool/telegram.env` with `API_ID`, `API_HASH`, `PHONE`, and optionally `SESSION`, `TG_STATE`, `INCLUDE`, and `PROXY`. The owner enters values locally. `TG_STATE` should point to the same cooldown file used by any other software accessing that account.

Run `tg-tool account login` once in the owner's terminal, then `tg-tool account --list --dry-run --json`. Never sign in again merely to test: Telegram treats it as another device. Never run account commands without the owner's permission.
