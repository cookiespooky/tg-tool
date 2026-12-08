#!/usr/bin/env python3
"""Offline check for local plaintext intake and configurable commands."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
tmp = Path(tempfile.mkdtemp(prefix="tg-tool-bot-check-"))
bot = tmp / "bot"
(bot / "inbox").mkdir(parents=True)
(bot / "outbox").mkdir()
commands = tmp / "commands.json"
(tmp / "relative_program.py").write_text(
    "import json, sys\np=json.load(sys.stdin)\nprint('relative: ' + p['arguments'])\n", encoding="utf-8")
commands.write_text(json.dumps({"commands": [
    {"name": "hello", "words": ["hi"], "chats": ["Allowed"], "text": "Hello there", "description": "a greeting"},
    {"name": "echo", "chats": ["Allowed"], "program": [sys.executable, str(HERE / "echo_command.py")],
     "timeout": 2, "max_reply": 200, "description": "repeat arguments"},
    {"name": "owner", "chats": ["Allowed"],
     "program": [sys.executable, "-c", "import json,sys; print('owner' if json.load(sys.stdin)['sender']['is_owner'] else 'guest')"]},
    {"name": "relative", "chats": ["Allowed"], "program": ["{python}", "relative_program.py"]},
    {"name": "fail", "chats": ["Allowed"], "program": [sys.executable, "-c", "raise SystemExit(7)"]},
    {"name": "slow", "chats": ["Allowed"], "program": [sys.executable, "-c", "import time; time.sleep(2)"], "timeout": 0.05},
]}), encoding="utf-8")
config = {
    "bot_dir": str(bot), "bot_encryption": "none", "bot_commands": str(commands),
    "state": str(tmp / "state"), "bot_send_chats": ["Allowed"],
}
env = {**os.environ, "TG_TOOL_ROOT": str(tmp), "TG_TOOL_CONFIG_JSON": json.dumps(config),
       "TG_TOOL_CONF": str(tmp / "conf"), "PYTHONPATH": str(ROOT)}


def item(number, chat, text, owner=False):
    return {"kind": "group", "update_id": number, "received": 1,
            "from_owner": owner,
            "message": {"message_id": number, "date": 1, "text": text,
                        "from": {"id": 7, "first_name": "Example", "username": "example"},
                        "chat": {"id": -100, "title": chat}}}


os.environ.update(TOKEN="invented", DIR=str(bot), CERT=str(tmp / "missing.crt"), ALLOW_PLAINTEXT="1")
sys.path.insert(0, str(ROOT))
from tg_tool.bot import server  # noqa: E402
server.store(1, item(1, "Allowed", "/hello")["message"], "group", owner=999)

cases = ((2, "Allowed", "/echo ; $() ' quoted", False),
         (3, "Other", "/hello", False),
         (4, "Allowed", "/help", False),
         (5, "Allowed", "/start", False),
         (6, "Allowed", "/owner", True),
         (7, "Allowed", "/echo\nnext line", False),
         (8, "Allowed", "/fail", False),
         (9, "Allowed", "/slow", False),
         (10, "Allowed", "/relative works", False),
         (11, "Other", "/help", False))
for number, chat, text, owner in cases:
    name = f"20260101T{number:06d}_{number}.json.cms"
    (bot / "inbox" / name).write_text(json.dumps(item(number, chat, text, owner)), encoding="utf-8")

run = [sys.executable, "-m", "tg_tool", "bot", "answer", "--json"]
result = subprocess.run(run, env=env, text=True, capture_output=True)
assert result.returncode == 0, result.stderr
data = json.loads(result.stdout)
assert data["answered"] == 7 and len(data["failed"]) == 2, (result.stdout, result.stderr)
jobs = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((bot / "outbox").glob("*.json"))]
texts = [job["text"] for job in jobs]
assert texts[:2] == ["Hello there", "received: ; $() ' quoted"], texts
assert texts[2].startswith("Available commands:\n/hello — a greeting") and texts[3] == texts[2], texts
assert texts[4:] == ["owner", "received: next line", "relative: works"], texts
assert all(job["chat"] == -100 for job in jobs)

again = subprocess.run(run, env=env, text=True, capture_output=True)
assert json.loads(again.stdout)["answered"] == 0 and json.loads(again.stdout)["failed"] == [], again.stdout
assert "command error" not in again.stderr, again.stderr

dry_env = {**env, "TG_TOOL_STATE": str(tmp / "dry-state")}
dry = subprocess.run([*run, "--dry-run"], env=dry_env, text=True, capture_output=True)
assert dry.returncode == 0 and json.loads(dry.stdout)["answered"] == 7, (dry.stdout, dry.stderr)
assert not (tmp / "dry-state" / "bot_answered.json").exists()

# An explicit help command replaces the built-in one.
custom_bot = tmp / "custom-bot"
(custom_bot / "inbox").mkdir(parents=True)
(custom_bot / "outbox").mkdir()
(custom_bot / "inbox" / "20260101T000020_20.json.cms").write_text(
    json.dumps(item(20, "Allowed", "/help")), encoding="utf-8")
custom = {**env, "TG_TOOL_STATE": str(tmp / "custom-state"), "TG_TOOL_BOT_LOCAL": str(custom_bot / "inbox"),
          "TG_TOOL_COMMANDS_JSON": json.dumps({"commands": [
              {"name": "help", "chats": ["Allowed"], "text": "Custom help"}]})}
replaced = subprocess.run(run, env=custom, text=True, capture_output=True)
assert json.loads(replaced.stdout)["answered"] == 1, replaced.stdout
assert [json.loads(p.read_text(encoding="utf-8"))["text"] for p in custom_bot.joinpath("outbox").glob("*.json")] == ["Custom help"]

# The shipped example storage: a local plaintext bot with note templates, addressed from another folder.
import shutil  # noqa: E402
storage = tmp / "storage"
shutil.copytree(ROOT / "examples", storage)
example_bot = storage / ".tg-tool" / "bot"
(example_bot / "inbox").mkdir(parents=True)
(example_bot / "state.json").write_text(json.dumps({"owner": 1, "chats": {"-100": "Example team"}}), encoding="utf-8")
settings = storage / "tg-tool.yaml"
settings.write_text(settings.read_text(encoding="utf-8").replace("bot_send_chats: []", "bot_send_chats: [Example team]"),
                    encoding="utf-8")
elsewhere = tmp / "elsewhere"
elsewhere.mkdir()
example = {k: v for k, v in env.items() if k != "TG_TOOL_CONFIG_JSON"}
example.update(TG_TOOL_ROOT=str(storage), TG_TOOL_CONF=str(tmp / "no-keys"))


def tool(*args):
    return subprocess.run([sys.executable, "-m", "tg_tool", "bot", *args], env=example, cwd=elsewhere,
                          text=True, capture_output=True, encoding="utf-8")


status = tool("status", "--json")
assert status.returncode == 0 and json.loads(status.stdout)["owner"] == "paired", (status.stdout, status.stderr)

# The preview shows the words and the files the owner is asked to approve; nothing is sent without --yes.
attachment = tmp / "contract.pdf"
attachment.write_bytes(b"invented")
shown = tool("send", "Example team", "First line\nsecond line", "--file", str(attachment))
assert shown.returncode == 0, shown.stderr
assert "  First line\n  second line" in shown.stdout and "contract.pdf" in shown.stdout, shown.stdout
assert "Nothing sent" in shown.stdout and not list(example_bot.glob("outbox/*")), shown.stdout

# A command taken by a pull is answered by that pull: with templates, and with --json --answer, no work_chats needed.
(example_bot / "inbox" / "20260101T000030_30.json.cms").write_text(
    json.dumps(item(30, "Example team", "/hello")), encoding="utf-8")
plain = tool("pull")
assert plain.returncode == 0 and "1 notes" in plain.stdout, (plain.stdout, plain.stderr)
assert not list((example_bot / "inbox").glob("*")), "the item written as a note is deleted from the inbox"
replies = [json.loads(p.read_text(encoding="utf-8"))["text"] for p in (example_bot / "outbox").glob("*.json")]
assert replies == ["Hello!"], replies
(example_bot / "inbox" / "20260101T000031_31.json.cms").write_text(
    json.dumps(item(31, "Example team", "/hi")), encoding="utf-8")
taken = tool("pull", "--json", "--answer")
assert taken.returncode == 0 and json.loads(taken.stdout)["answered"] == 1, (taken.stdout, taken.stderr)

print("Bot check passed")
