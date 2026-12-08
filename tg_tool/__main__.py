"""The tg-tool command."""

import sys


USAGE = """usage: tg-tool {account|bot|bot-server|graph} ...

  bot          the intake bot's items: pull, seen, status, say, send, answer, keys
  account      new messages of the personal account, read-only: login, seen, files
  bot-server   run the intake bot itself (settings are environment variables)
  graph        the owner's circle from direct chats and named groups: collect, people, chats, links, link, stats, page

`tg-tool <area> --help` lists an area's commands. `bot`, `account` and `graph` run in a storage folder — one with
tg-tool.yaml in it or above it, or named by TG_TOOL_ROOT. Setup: README.md and AI-SETUP.md."""


def main():
    if len(sys.argv) > 1 and sys.argv[1] in {"-h", "--help"}:
        print(USAGE)
        return 0
    if len(sys.argv) < 2 or sys.argv[1] not in {"account", "bot", "bot-server", "graph"}:
        print(USAGE, file=sys.stderr)
        return 2
    area = sys.argv.pop(1)
    if area == "bot-server" and {"-h", "--help"} & set(sys.argv[1:]):
        from tg_tool.bot import server
        print(server.__doc__)
        return 0
    if area == "account":
        from tg_tool.account import main as run
    elif area == "bot":
        from tg_tool.bot.client import main as run
    elif area == "graph":
        from tg_tool.graph import main as run
    else:
        from tg_tool.bot.server import main as run
    result = run()
    return int(result or 0)


if __name__ == "__main__":
    raise SystemExit(main())
