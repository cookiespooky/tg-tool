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
commands.write_text(json.dumps({"commands": [
    {"name": "hello", "words": ["hi"], "chats": ["Allowed"], "text": "Hello there", "description": "a greeting"},
    {"name": "echo", "chats": ["Allowed"], "program": [sys.executable, str(HERE / "echo_command.py")],
     "timeout": 2, "max_reply": 200, "description": "repeat arguments"},
]}), encoding="utf-8")
config = {
    "bot_dir": str(bot), "bot_encryption": "none", "bot_commands": str(commands),
    "state": str(tmp / "state"), "bot_send_chats": ["Allowed"],
}
env = {**os.environ, "TG_TOOL_ROOT": str(tmp), "TG_TOOL_CONFIG_JSON": json.dumps(config),
       "TG_TOOL_CONF": str(tmp / "conf"), "PYTHONPATH": str(ROOT)}


def item(number, chat, text):
    return {"kind": "group", "update_id": number, "received": 1,
            "message": {"message_id": number, "date": 1, "text": text,
                        "from": {"id": 7, "first_name": "Example", "username": "example"},
                        "chat": {"id": -100, "title": chat}}}


os.environ.update(TOKEN="invented", DIR=str(bot), CERT=str(tmp / "missing.crt"), ALLOW_PLAINTEXT="1")
sys.path.insert(0, str(ROOT))
from tg_tool.bot import server  # noqa: E402
server.store(1, item(1, "Allowed", "/hello")["message"], "group", owner=999)

for number, chat, text in ((2, "Allowed", "/echo ; $() ' quoted"),
                           (3, "Other", "/hello")):
    name = f"20260101T00000{number}_{number}.json.cms"
    (bot / "inbox" / name).write_text(json.dumps(item(number, chat, text)), encoding="utf-8")

run = [sys.executable, "-m", "tg_tool", "bot", "answer", "--json"]
result = subprocess.run(run, env=env, text=True, capture_output=True)
assert result.returncode == 0, result.stderr
assert json.loads(result.stdout)["answered"] == 2, result.stdout
jobs = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((bot / "outbox").glob("*.json"))]
assert [job["text"] for job in jobs] == ["Hello there", "received: ; $() ' quoted"], jobs
assert all(job["chat"] == -100 for job in jobs)

again = subprocess.run(run, env=env, text=True, capture_output=True)
assert json.loads(again.stdout)["answered"] == 0, again.stdout

dry_env = {**env, "TG_TOOL_STATE": str(tmp / "dry-state")}
dry = subprocess.run([*run, "--dry-run"], env=dry_env, text=True, capture_output=True)
assert dry.returncode == 0 and json.loads(dry.stdout)["answered"] == 2, (dry.stdout, dry.stderr)
assert not (tmp / "dry-state" / "bot_answered.json").exists()

print("Bot check passed")
