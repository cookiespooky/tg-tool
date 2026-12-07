"""The tg-tool command."""

import sys


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in {"account", "bot", "bot-server"}:
        print("usage: tg-tool {account|bot|bot-server} ...", file=sys.stderr)
        return 2
    area = sys.argv.pop(1)
    if area == "account":
        from tg_tool.account import main as run
    elif area == "bot":
        from tg_tool.bot.client import main as run
    else:
        from tg_tool.bot.server import main as run
    result = run()
    return int(result or 0)


if __name__ == "__main__":
    raise SystemExit(main())
