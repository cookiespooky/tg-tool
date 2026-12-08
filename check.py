#!/usr/bin/env python3
"""Cross-platform offline project check."""

import compileall
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if not compileall.compile_dir(ROOT / "tg_tool", quiet=1) or not compileall.compile_dir(ROOT / "tests", quiet=1):
    raise SystemExit(1)
for check in ("account_check.py", "notes_check.py", "bot_check.py", "bot_end_to_end_check.py", "graph_check.py",
              "graph_page_check.py"):
    result = subprocess.run([sys.executable, str(ROOT / "tests" / check)])
    if result.returncode:
        raise SystemExit(result.returncode)

patterns = [re.compile(r"/Users/[A-Za-z]|/home/[a-z]|C:\\Users\\[A-Za-z]")]
words_file = Path(os.path.expanduser(os.environ.get("TG_TOOL_PRIVATE_WORDS", "~/.config/tg-tool/private-words")))
if words_file.is_file():
    patterns += [re.compile(line.strip(), re.I) for line in words_file.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
names_file = Path(os.path.expanduser(os.environ.get("TG_TOOL_NAME_VAULTS", "~/.config/tg-tool/name-vaults")))
if names_file.is_file():
    for raw in names_file.read_text(encoding="utf-8").splitlines():
        vault = Path(os.path.expanduser(raw.strip()))
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        for folder in ("personalities", "contacts"):
            for note in (vault / folder).glob("*.md") if (vault / folder).is_dir() else []:
                for word in note.stem.split():
                    if len(word) >= 4 and word[0].isupper() and word.isalpha():
                        patterns.append(re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.I))
for path in ROOT.rglob("*"):
    if not path.is_file() or path.resolve() == Path(__file__).resolve() or ".git" in path.parts or "__pycache__" in path.parts:
        continue
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        continue
    if any(pattern.search(text) for pattern in patterns):
        print(f"Private marker found in {path.relative_to(ROOT)}", file=sys.stderr)
        raise SystemExit(1)
print("tg-tool check passed")
