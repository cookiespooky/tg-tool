

## 6. The graph of the owner's circle, optional

It uses the same personal-account session and needs the same permission. Explain what it reads: the dialog list and
the history of the groups the owner names — no community, no member list, and no message text is stored.

1. Run `tg-tool graph collect --dry-run`: with no `graph_chats` it reads only the dialog list. Show the owner
   `tg-tool graph chats --candidates` after a real `collect` and let them choose the groups; write the exact titles
   into `graph_chats`. Never add a group the owner did not name.
2. Run `tg-tool graph collect`. A stop on a Telegram limit is normal: the next run continues. Do not raise
   `--pages`, `--max-calls` or the run frequency to finish faster.
3. Read the tables with `--json`: `graph people`, `graph chats`, `graph links`. They are facts about who wrote
   where; a shared group is not an acquaintance, and silence in a group is not absence.

4. `tg-tool graph page` shows the owner the result: one file in the state folder, opened in their browser, read-only,
   with nothing loaded from the internet. On a machine with no screen run it with `--no-open` and tell the owner
   where the file is. It holds the same names as the graph files — never commit it, send it or put it on a server.

Assigning links by the owner's principles is your work, not the tool's:

- Ask the owner which kinds of links matter and what counts as a basis; keep that as a short file in the storage
  (for example `graph-principles.md`) and reread it before each pass.
- Assign a link only when it says more than «both wrote in the same group» — that is already in the observed layer.
- When the basis is in the messages, read the chat with `tg-tool account --chat <name> --back N` for the period the
  owner named, not everything. The text goes to you and nowhere else: record the conclusion with
  `tg-tool graph link A B --kind … --basis … --source "<chat>, <date>" --by <your name>`. The basis is a few words
  of yours and the source is a pointer — never paste a message into them.
- An uncertain link is a question to the owner, not a link.
