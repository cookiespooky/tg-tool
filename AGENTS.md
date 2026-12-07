# tg-tool — instructions for AI agents

- Read `AI-SETUP.md` before configuring an installation. Ask the owner to enter secrets in files or the terminal, never in chat.
- Python 3.10+; run `./check` before a commit. Checks must use invented data and no network.
- The personal-account reader is read-only. Every Telegram request must go through `tg_safe.Budget`.
- Sending to a group requires both its name in `bot_send_chats` and `--yes`. Never retry an unknown network outcome blindly.
- A server bot requires encryption. Plaintext mode is only for a bot running locally on the owner's computer.
- Code, CLI output, and documentation are English. Keep names, chats, hosts, tokens, and personal paths out of the repository.
- Private-data checks use this project's own `~/.config/tg-tool/private-words` and `name-vaults` files.
- Do not add the acquaintance graph or chat search in this release.
