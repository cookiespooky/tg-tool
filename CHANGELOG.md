# Changelog

## Unreleased

- Remove payment events and templates from the intake bot; unknown inbox item kinds stay on the server and are reported as failed.

- Add `tg-tool graph`: the owner's circle from direct chats and the groups named in `graph_chats` — who wrote where,
  how often and when, read in small resumable portions, with no message text stored. Tables for the assistant
  (`people`, `chats`, `links`, `stats`), shared groups with one person on request (`common`), and links assigned by
  the owner or their assistant (`link`, `unlink`) kept apart from what Telegram returned.
- Add `tg-tool graph profiles`: the full profile of the people the owner has a direct chat with, one request per
  person, `--limit` people a run — the description, the personal channel, the business address, hours and intro, the
  birthday, the visible phone number, the contact flags, the number of shared groups. `collect` now keeps the account
  facts that come free with the dialog list. The page's table shows them all and its filter searches the profile text.
- Add `tg-tool graph photos` (the small profile photo of each person, one download each, shown on the nodes and in
  the card) and `graph common --all` (shared groups for everyone whose profile reports some, with the members count
  and kind Telegram returns). A group shared with two or more of the shown people is a node on the start view.
- The page's table has a filter under every column (contains, at least, on or after, yes/no); the people who pass
  are also the only ones the graph draws — a filter is a lens.
- The page shows everyone by default; collapsing the less active is a switch. Node sizes scale with the zoom.
- Add `tg-tool graph page`: the graph as one read-only HTML file that opens from the disk with no server, no build
  and no network — the named groups with the people between them, a view and a card for each group and person, a
  sortable table of people, observed links solid and assigned links dashed, dragging, Back, and a switch that hides
  every name. Sigma, Graphology and d3-force are included as published builds with their licenses.

## 0.1.0

- Make configurable bot commands reliable: owner identity reaches programs, built-in help is chat-aware, all
  whitespace separates arguments, failed programs get one attempt, and relative programs use the storage folder.
- Restore the full offline bot, note-template and account checks; add server deployment and Windows scheduler
  examples, portable command programs, packaged bot strings and literal cross-platform installation steps.
- Fix the example storage: plain `bot pull` with note templates works for a local unencrypted bot, a relative
  `bot_dir` counts from the storage folder (so the scheduler finds the inbox), a pull answers the commands it takes
  without `work_chats`, `bot send` without `--yes` shows the full text and files again, and the deployment example
  restarts a running service.
- Pair without a deploy step: a bot started without an owner issues a one-time code and prints `/pair <code>` to
  its log with a warning that the code stays there until used; `PAIR=new` unpairs and issues another.
- Prepare the first release: `--help` works outside a storage folder, README lists every setting, each server gets
  its own shared SSH connection, Telethon is an optional `[account]` extra, and the offline check runs in CI.
