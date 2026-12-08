# Changelog

## Unreleased

- Add `tg-tool graph`: the owner's circle from direct chats and the groups named in `graph_chats` — who wrote where,
  how often and when, read in small resumable portions, with no message text stored. Tables for the assistant
  (`people`, `chats`, `links`, `stats`), shared groups with one person on request (`common`), and links assigned by
  the owner or their assistant (`link`, `unlink`) kept apart from what Telegram returned.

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
