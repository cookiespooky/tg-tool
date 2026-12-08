# tg-tool — instructions for AI agents

- Read `AI-SETUP.md` before configuring an installation. Ask the owner to enter secrets in files or the terminal, never in chat.
- Python 3.10+; run `./check` before a commit. Checks must use invented data and no network.
- The personal-account reader is read-only. Every Telegram request must go through `tg_safe.Budget`.
- Sending to a group requires both its name in `bot_send_chats` and `--yes`. Never retry an unknown network outcome blindly.
- A server bot requires encryption. Plaintext mode is only for a bot running locally on the owner's computer.
- Code, CLI output, and documentation are English. Keep names, chats, hosts, tokens, and personal paths out of the repository.
- Private-data checks use this project's own `~/.config/tg-tool/private-words` and `name-vaults` files.
- The graph reads only direct chats and the groups named in `graph_chats`: never a community, never a member list,
  never a name lookup. It stores no message text. `graph profiles` stores people's own profiles (description,
  channel, business details, birthday, phone) — only on the owner's word, in portions, never all at once. What Telegram returned (observed) and what the owner or an
  assistant decided (assigned links) live in separate files and are never merged.
- `graph page` writes one self-contained, read-only HTML file: no server, no build step, no request to any address
  (its Content-Security-Policy forbids them). Names and titles reach the page as data and are put on screen as text,
  never as markup. The libraries in `tg_tool/page/vendor/` are published builds, unmodified, pinned by the hashes
  in `LICENSES.md`; the page's own code is plain JavaScript, and `views.js` must keep running under Node for the check.
- Do not add chat search.
