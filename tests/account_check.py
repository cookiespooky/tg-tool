#!/usr/bin/env python3
"""Check tg_tool.account without the network: proxy from PROXY, message records, text and JSON output, seen, the digest view."""

import contextlib
import io
import json
import os
import re
import socket
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

V = Path(tempfile.mkdtemp(prefix="tg-tool-account-check-"))
(V / "tg-tool.yaml").write_text("owner: Check\nwork_chats: [Team room]\ntg_files_skip: [Family]\n", encoding="utf-8", newline='\n')
os.environ["TG_TOOL_ROOT"] = str(V)
os.environ["TG_TOOL_CONF"] = str(V / "conf")
os.environ["TG_TOOL_CONFIG_JSON"] = '{"owner":"Check","work_chats":["Team room"],"tg_files_skip":["Family"]}'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tg_tool import account as tg  # noqa: E402

fails = []


def check(name, cond):
    print(("  ✓ " if cond else "  ✗ ") + name)
    if not cond:
        fails.append(name)


def proxy_for(value):
    tg.ENV = {"PROXY": value} if value is not None else {}
    try:
        return tg.proxy()
    except SystemExit as e:
        return f"exit: {e}"


# --- proxy --------------------------------------------------------------------
check("no PROXY — direct", proxy_for(None) is None)
check("empty PROXY — direct", proxy_for("  ") is None)
try:
    import python_socks  # noqa: F401
    have_socks = True
except ImportError:
    have_socks = False
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen()     # proxy "on"
port = srv.getsockname()[1]
dead = socket.socket(); dead.bind(("127.0.0.1", 0)); dead_port = dead.getsockname()[1]; dead.close()  # "off"
if have_socks:
    check("http", proxy_for(f"http://127.0.0.1:{port}") == ("http", "127.0.0.1", port, True, None, None))
    check("socks5 with a password", proxy_for(f"socks5://u%40x:p%3Aw@127.0.0.1:{port}")
          == ("socks5", "127.0.0.1", port, True, "u@x", "p:w"))
else:
    check("no python-socks — a clear refusal", "python-socks" in str(proxy_for(f"http://127.0.0.1:{port}")))
if have_socks:                              # without python-socks the refusal comes before the proxy is tried
    with contextlib.redirect_stderr(io.StringIO()):
        check("proxy does not answer — direct", proxy_for(f"http://127.0.0.1:{dead_port}") is None)
srv.close()
check("no port — refusal", str(proxy_for("http://127.0.0.1")).startswith("exit:"))
check("foreign scheme — refusal", str(proxy_for("ftp://127.0.0.1:21")).startswith("exit:"))

# --- records and rendering ---------------------------------------------------
try:
    from telethon import types
except ImportError:
    types = None
if types is None:
    print("  · telethon is not installed — record checks skipped")
else:
    at = datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc)
    doc = types.Document(id=1, access_hash=0, file_reference=b"", date=at, mime_type="application/pdf", size=10,
                         dc_id=1, attributes=[types.DocumentAttributeFilename("invoice.pdf")])
    voice = types.Document(id=2, access_hash=0, file_reference=b"", date=at, mime_type="audio/ogg", size=10, dc_id=1,
                           attributes=[types.DocumentAttributeAudio(duration=3, voice=True)])
    msg = lambda i, **kw: types.Message(id=i, peer_id=types.PeerUser(7), date=at, **kw)
    plain = tg.message_record(msg(1, message="Hello\nsecond line", mentioned=True), "Alice")
    check("record keys", set(plain) == {"id", "at", "from", "mentioned", "media", "file_name", "saved", "not_saved",
                                        "text", "truncated"})
    check("record: text, sender, mention, no media", plain["text"] == "Hello\nsecond line" and plain["from"] == "Alice"
          and plain["mentioned"] and plain["media"] is None)
    long = tg.message_record(msg(2, message="x" * (tg.TEXT_MAX + 5)), "me")
    check("long text is cut and marked", len(long["text"]) == tg.TEXT_MAX and long["truncated"])
    f = tg.message_record(msg(3, message="", media=types.MessageMediaDocument(document=doc)), "Alice",
                          saved="inbox/files/2026-11-20_3_invoice.pdf")
    check("document: kind file, its name, saved path", f["media"] == "file" and f["file_name"] == "invoice.pdf"
          and f["saved"].endswith("invoice.pdf"))
    check("voice is not an attachment to save", not tg.is_attachment(msg(4, message="", media=types.MessageMediaDocument(document=voice))))
    check("photo is an attachment to save", tg.is_attachment(msg(5, message="", media=types.MessageMediaPhoto())))
    import asyncio
    dest = V / "inbox" / "files"
    out_path, mark = asyncio.run(tg.save_media(None, None, msg(3, message="", media=types.MessageMediaDocument(document=doc)),
                                               dest, dry=True))
    check("dry run: the path it would get, nothing downloaded", mark == "would" and out_path.name.endswith("invoice.pdf")
          and not dest.exists())
    line = tg.message_line(f)
    check("text line: time, sender, file, path", re.match(r"^  \[\d\d\.11 \d\d:30\] Alice: \[file: invoice\.pdf\] → inbox/files/", line))
    check("mention gets a star", "★ Alice:" in tg.message_line(plain))
    check("auto files: direct yes, others' group no, work group yes, skipped chat no",
          tg.auto_files_here("Bob", "direct") and not tg.auto_files_here("Big community", "group")
          and tg.auto_files_here("Team room", "group") and not tg.auto_files_here("Family", "direct"))
    dialog = {"key": "7", "title": "Alice (@alice)", "name": "Alice", "username": "alice", "kind": "direct", "new": 2,
              "more": True, "limit": 50, "last_from": "them", "messages": [plain, f]}
    text = tg.render({"dialogs": [dialog], "not_found": None})
    check("render: dialog head in English", text.startswith("## Alice (@alice) — direct · new 2+ · last from: them"))
    check("render: says older messages exist", "(the last 50 shown, there are older ones)" in text)
    check("render has no Cyrillic", not re.search("[а-яА-ЯёЁ]", text))
    check("channel DM label", tg.kind_label({"kind": "channel_dm", "channel": "My channel"}) == "channel «My channel» DM")


# --- seen ---------------------------------------------------------------------
class A:
    json = True


tg.save_marks({"marks": {}, "pending": {"run_at": 1_700_000_000, "marks": {"7": 12}}})
out = io.StringIO()
with contextlib.redirect_stdout(out):
    tg.seen(A())
got = json.loads(out.getvalue())
check("seen --json: count and time", got["marked"] == 1 and "run_at" in got)
check("seen moves pending into marks", tg.load_marks()["marks"]["7"]["id"] == 12 and "pending" not in tg.load_marks())
out = io.StringIO()
with contextlib.redirect_stdout(out):
    tg.seen(A())
check("seen with nothing pending", json.loads(out.getvalue())["marked"] == 0)


class Dry(A):
    dry_run = True


tg.save_marks({"marks": {}, "pending": {"run_at": 1_700_000_000, "marks": {"8": 5}}})
out = io.StringIO()
with contextlib.redirect_stdout(out):
    tg.seen(Dry())
check("seen --dry-run: says what it would mark, moves nothing", json.loads(out.getvalue())["marked"] == 1
      and json.loads(out.getvalue())["dry_run"] and "8" not in tg.load_marks()["marks"] and "pending" in tg.load_marks())
check("parser: --dry-run", "--dry-run" in tg.build_parser().format_help())

check("parser: --json and English help", "--json" in tg.build_parser().format_help()
      and not re.search("[а-яА-ЯёЁ]", tg.build_parser().format_help()))

print("all passed" if not fails else "failed: " + "; ".join(fails))
sys.exit(1 if fails else 0)
