#!/usr/bin/env python3
"""Example tg-tool command program: read one safe JSON payload from stdin and print one reply."""

import json
import sys


payload = json.load(sys.stdin)
sender = payload.get("sender") or {}
name = sender.get("first_name") or sender.get("username") or "there"
arguments = (payload.get("arguments") or "").strip()
print(f"Hello, {name}." + (f" Arguments: {arguments}" if arguments else " The command program is running."))
