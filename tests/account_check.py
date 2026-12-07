#!/usr/bin/env python3
"""Offline checks for account state and the shared request budget."""

import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="tg-tool-account-check-"))
os.environ.update(TG_TOOL_ROOT=str(tmp), TG_TOOL_CONFIG_JSON="{}", TG_TOOL_CONF=str(tmp / "conf"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
account = importlib.import_module("tg_tool.account")
account.MARKS = tmp / "marks.json"
account.save_marks({"marks": {"1": {"id": 2}}})
assert json.loads(account.MARKS.read_text(encoding="utf-8"))["marks"]["1"]["id"] == 2
account.tg_safe.STATE = tmp / "shared-state.json"
account.tg_safe.set_cooldown(60, "resolve")
assert account.tg_safe.cooldown_left("resolve") > 0
print("Account check passed")
