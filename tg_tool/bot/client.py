#!/usr/bin/env python3
"""The intake bot's items: take them from the server, decrypt, hand them to the model.

The bot (`tg_tool/bot/server.py`) runs on a server (or on this machine) and takes what the owner forwards to it and
the messages of the groups the owner added it to. Everything it took lies there encrypted to a key whose private half
is only here, in `~/.config/tg-tool/bot/`. This command is the only place where it is read. It writes no notes
by itself: the model or the configured templates do that in the storage's language.

    tg-tool bot pull --json     # take what waits on the server into STATE/bot/, delete it there, return every item
                               # not yet marked seen (`new: true` — taken by this run); files go to STATE/bot/files/
    tg-tool bot pull            # the same with a short summary instead of JSON
    tg-tool bot pull --dry-run  # what waits on the server; store, delete and answer nothing
    tg-tool bot seen [id …]     # after review: drop the items the last `pull --json` returned (or the named ones)
    tg-tool bot status          # is the service alive, how much waits on the server, which groups
    tg-tool bot say "text"      # write to the owner as the bot (the model's question to them); the bot writes only to the owner
    tg-tool bot say "text" --file a.pdf                       # a file to the owner; the text may be empty ("")
    tg-tool bot send "<chat>" "text"   # show what would go to a group; with --yes send it. Only chats from bot_send_chats
    tg-tool bot send "<chat>" "text" --file a.pdf --file b.xlsx   # the same with files (documents, up to 50 MB each)
    tg-tool bot answer          # answer configured commands in work chats; run it from a scheduler
    tg-tool bot keys            # make the key pair if there is none, and show the certificate's path

`--answer` also replies to commands in work chats (it sends through the bot, so only with the flag); `--raw` adds
Telegram's original message to each item. Plain `pull` in a storage that sets `bot_notes` (a folder of note templates)
writes notes by those templates and deletes from the server what it wrote (`tg_tool/bot/notes.py`; `--dry-run`
names the notes and writes nothing). Without it, plain `pull` is `pull --json`. `pull --notes --json` is the plain `pull`
of a `bot_notes` storage with its result as JSON (the notes and profiles written, the items that failed) — what
the configured collector runs there, so the bot's items become notes as before instead of waiting in STATE.

Commands in work chats are defined by `bot_commands` in `tg-tool.yaml`. Each one names its allowed chats and either
fixed reply text or a program that receives the sender, chat, arguments and original message as JSON on stdin. The
answer goes through the server's `outbox/` as a `.json` file; the bot sends it only to a group on its list. `answer`
takes only metadata from the server and deletes nothing there; attempted messages are kept in STATE
(`bot_answered.json`) and not answered again.

Settings in the storage's `tg-tool.yaml`: `bot_host: root@server`, `bot_key: ~/.ssh/key` (optional),
`bot_name: tg-tool-bot-name` — a second bot on the same server (optional; default `tg-tool-bot`),
`bot_dir` — the bot state directory. With `bot_host` it is a server path; without `bot_host` it is a local path and
the command reads `<bot_dir>/inbox` on this computer. For tests only, `TG_TOOL_BOT_LOCAL=/path/to/inbox` remains available.
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path

from tg_tool.paths import BOT_CMD, CONF, ROOT, SETTINGS, STATE, cfg, path  # noqa: E402
from tg_tool import cli  # noqa: E402

KEYS = CONF / "bot"
KEY, CRT = KEYS / "owner.key", KEYS / "owner.crt"
# The bot's instance on the server: each owner has their own service, folders and user (the name without hyphens).
NAME = cfg.get("bot_name") or "tg-tool-bot"
if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", NAME):
    sys.exit(f"bot_name in {SETTINGS}: lower-case Latin letters, digits and hyphens only — «{NAME}»")
RUSER = NAME.replace("-", "")
REMOTE = cfg.get("bot_dir") or f"/var/lib/{NAME}"
BATCH_GAP = 5            # seconds between the messages of one forward
NAME_OK = re.compile(r"^\d{8}T\d{6}_\d+(p\d+)?\.(json|bin)\.cms$")
PROFILES = ROOT / (cfg.get("contacts") or "contacts") / "telegram"
ANSWERED = STATE / "bot_answered.json"
PENDING = STATE / "bot" / "pending"        # pull --json: decrypted items until `bot seen`
BOT_FILES = STATE / "bot" / "files"        # their files; kept after `seen`, the model moves what it keeps
LAST_PULL = STATE / "bot" / "last_pull.json"
WORK = {str(c).strip().lower() for c in (cfg.get("work_chats") or [])}   # for note writers outside this package; commands name their own chats
SEND = {str(c).strip().lower() for c in (cfg.get("bot_send_chats") or [])}   # where `bot send` may write; empty — nowhere
SENT = STATE / "bot_sent.jsonl"                                              # the log of what was sent: time, chat, text
SEND_MAX = 50_000_000                                                        # Bot API takes no larger document
CAPTION_MAX = 1024                                                           # a longer text goes as a message of its own


def die(msg):
    sys.exit(msg)


def local_dir():
    """Return the bot state directory for a real local bot or the test override."""
    test_dir = os.environ.get("TG_TOOL_BOT_LOCAL")
    if test_dir:
        return Path(test_dir).parent
    if not cfg.get("bot_host") and cfg.get("bot_dir"):
        return path("bot_dir")                    # a relative path counts from the storage root, not from cwd
    return None


def plaintext():
    """Whether the bot stores items unencrypted (a local bot only): then no key is needed to read them."""
    return str(cfg.get("bot_encryption", "required")).lower() in {"none", "off", "plaintext"}


# --- keys ------------------------------------------------------------------

def keys(quiet=False):
    if not (KEY.is_file() and CRT.is_file()):
        KEYS.mkdir(parents=True, exist_ok=True)
        os.chmod(KEYS, 0o700)
        r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", "3650",
                            "-subj", "/CN=tg-tool-bot-owner", "-keyout", str(KEY), "-out", str(CRT)],
                           capture_output=True, text=True, encoding='utf-8')
        if r.returncode:
            die("openssl made no keys: " + r.stderr.strip()[-300:])
        os.chmod(KEY, 0o600)
        if not quiet:
            print(f"Keys made: {KEYS}. The private key {KEY.name} is the only way to read the bot's items; "
                  "lose it and what was received but not pulled cannot be recovered.")
    if not quiet:
        print(CRT)
    return CRT


def decrypt(data):
    if plaintext():
        return data
    r = subprocess.run(["openssl", "cms", "-decrypt", "-binary", "-inform", "DER", "-inkey", str(KEY),
                        "-recip", str(CRT)], input=data, capture_output=True)
    if r.returncode:
        raise RuntimeError("did not decrypt: " + r.stderr.decode(errors="replace").strip()[-200:])
    return r.stdout


# --- the server ------------------------------------------------------------

def ssh_cmd():
    host = cfg.get("bot_host")
    if not host:
        die(f"{SETTINGS} has no bot_host (for example root@server) — where to take the bot's items from")
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]
    # %C is a hash of the host, port and user: a second storage with another server never reuses this one's connection
    if os.name != "nt":                   # Windows ssh has no connection sharing: "Failed to connect to new control master"
        cmd += ["-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/tg-tool-%C", "-o", "ControlPersist=5m"]
    if cfg.get("bot_key"):
        cmd += ["-i", os.path.expanduser(cfg["bot_key"])]
    return cmd + [host]


def remote(script, data=None):
    r = subprocess.run(ssh_cmd() + [script], input=data, capture_output=True)
    if r.returncode:
        die("the server: " + (r.stderr.decode(errors="replace").strip()[-300:] or f"code {r.returncode}"))
    return r.stdout


LIST_TAR = ('cd %s/inbox 2>/dev/null || exit 0; for j in *.json.cms; do [ -e "$j" ] || continue; b=${j%%.json.cms}; '
            'echo "$j"; [ -e "$b.bin.cms" ] && echo "$b.bin.cms"; done | tar -cf - -T - 2>/dev/null')
LIST_META = 'cd %s/inbox 2>/dev/null || exit 0; ls *.json.cms 2>/dev/null | tar -cf - -T - 2>/dev/null'


def fetch(meta_only=False):
    """{name: bytes} of everything complete that waits on the server (or in TG_TOOL_BOT_LOCAL); meta_only — no files."""
    local = local_dir()
    if local:
        d = local / "inbox"
        names = [f.name for f in d.glob("*.json.cms")]
        if not meta_only:
            names += [n.replace(".json.cms", ".bin.cms") for n in names if (d / n.replace(".json.cms", ".bin.cms")).exists()]
        return {n: (d / n).read_bytes() for n in names}
    raw = remote((LIST_META if meta_only else LIST_TAR) % REMOTE)
    if not raw:
        return {}
    out = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        for m in t.getmembers():
            n = os.path.basename(m.name)
            if m.isfile() and NAME_OK.match(n):
                out[n] = t.extractfile(m).read()
    return out


def remove(names):
    names = [n for n in names if NAME_OK.match(n)]
    if not names:
        return
    local = local_dir()
    if local:
        for n in names:
            (local / "inbox" / n).unlink(missing_ok=True)
        return
    remote(f"cd {REMOTE}/inbox && xargs rm -f --", "\n".join(names).encode())


# --- shared with the template note writer -----------------------------------

def text_of(m):
    return (m.get("text") or m.get("caption") or "").strip()


def read_front(p):
    """The properties of a bot note whose values are JSON (a string or a list), as its templates write them."""
    out = {}
    for line in p.read_text(encoding="utf-8").split("---", 2)[1].strip().splitlines():
        k, _, v = line.partition(": ")
        try:
            out[k] = json.loads(v)
        except ValueError:
            out[k] = v
    return out


# --- pull --json: items in STATE, no notes ---------------------------------------

def iso(ts):
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds") if ts else None


def person(u):
    """A Telegram user or chat as {id, name, username}; None when absent."""
    if not u:
        return None
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x) or u.get("title") or None
    return {"id": u.get("id"), "name": name, "username": u.get("username")}


def forward_record(m):
    """Where a forwarded message came from; None when the message is not a forward."""
    o = m.get("forward_origin")
    if not o:
        return None
    t = o.get("type")
    author = person(o.get("sender_user")) if t == "user" else \
        {"id": None, "name": o.get("sender_user_name"), "username": None} if t == "hidden_user" else None
    chat = person(o.get("sender_chat") if t == "chat" else o.get("chat") if t == "channel" else None)
    return {"type": t, "author": author, "chat": chat, "signature": o.get("author_signature"), "at": iso(o.get("date"))}


def file_record(item):
    f = item.get("file")
    if not f:
        return None
    reason = None
    if not f.get("stored"):
        reason = f.get("skipped") or "not stored by the bot"
    elif not item.get("_file"):
        reason = "missing on the server"
    return {"kind": f.get("kind"), "name": f.get("name"), "size": f.get("size"), "path": item.get("_file"),
            "not_saved": reason}


def record(item, new, raw=False):
    """One received item with English keys: what the model reads instead of a note."""
    kind = item.get("kind")
    out = {"id": item["_name"][: -len(".json.cms")], "kind": kind, "received": iso(item.get("received")), "new": new}
    if kind in ("private", "group"):
        m = item.get("message") or {}
        c = m.get("chat") or {}
        out.update({
            "at": iso(m.get("date")), "message_id": m.get("message_id"),
            "chat": {"id": c.get("id"), "title": c.get("title"), "type": c.get("type")},
            "from": person(m.get("from")), "from_owner": bool(item.get("from_owner")),
            "text": text_of(m), "forwarded": forward_record(m), "file": file_record(item),
            "reply_to": (m.get("reply_to_message") or {}).get("message_id")})
        if raw:
            out["telegram"] = m
    elif kind == "payment":
        e = item.get("event") or {}
        out.update({"source": item.get("source"), "event": e.get("event"), "product": e.get("product"),
                    "amount": e.get("amount"), "currency": e.get("currency"), "buyer": e.get("email"),
                    "status": e.get("status"), "reason": e.get("error") or e.get("reason"),
                    "contract": e.get("id"), "provider_time": e.get("at")})
        if raw:
            out["provider"] = item.get("raw")
    elif kind == "profile":
        u, c = item.get("user") or {}, item.get("chat") or {}
        pc, bd = c.get("personal_chat") or {}, c.get("birthdate") or {}
        out.update({
            "user": person({**u, **{k: c[k] for k in ("first_name", "last_name", "username") if c.get(k)}}),
            "bio": c.get("bio"),
            "personal_channel": (f"@{pc['username']}" if pc.get("username") else pc.get("title")) if pc else None,
            "birthdate": "-".join(f"{bd[k]:02d}" if k != "year" else str(bd[k]) for k in ("year", "month", "day") if bd.get(k)) or None,
            "business_intro": (c.get("business_intro") or {}).get("title"),
            "seen_in": item.get("seen_in"), "profile_error": c.get("error")})
        if raw:
            out["telegram"] = c
    return out


def batches(records):
    """Number the owner's private messages into forwards: what arrived with gaps up to BATCH_GAP seconds is one
    action, and the owner's own text in it is the comment on what was forwarded."""
    n, last = 0, None
    for r in records:
        if r["kind"] != "private":
            continue
        at = datetime.fromisoformat(r["at"]).timestamp() if r["at"] else 0
        if last is None or at - last > BATCH_GAP:
            n += 1
        r["batch"], last = n, at


def sort_key(r):
    return (r.get("at") or r.get("received") or "", r["id"])


def load_pending():
    out = []
    for p in sorted(PENDING.glob("*.json")) if PENDING.is_dir() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def store(item, blobs):
    """Decrypt the item's file into STATE/bot/files/ and keep the item in STATE/bot/pending/. Returns the server
    names that may now be deleted."""
    for d in (PENDING, BOT_FILES):
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
    rid = item["_name"][: -len(".json.cms")]
    names = [item["_name"]]
    f = item.get("file") or {}
    if f.get("stored") and f["stored"] in blobs:
        target = BOT_FILES / f"{rid}_{re.sub(r'[^A-Za-z0-9._-]+', '_', f.get('name') or 'file')[:120]}"
        target.write_bytes(decrypt(blobs[f["stored"]]))
        item["_file"] = str(target)
        names.append(f["stored"])
    tmp = PENDING / f"{rid}.json.part"
    tmp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8", newline='\n')
    tmp.replace(PENDING / f"{rid}.json")
    return names


def pull_json(a):
    if not plaintext() and not KEY.is_file():
        cli.fail(f"no private key {KEY}: the bot's items cannot be read without it",
                 hint=f"{BOT_CMD} keys creates a pair; the bot must then be deployed with that certificate", args=a)
    try:
        blobs = fetch()
    except SystemExit as e:                              # remote() and ssh_cmd() stop with a message
        cli.fail(str(e.code), hint=f"check bot_host, bot_key and bot_dir in {SETTINGS}", args=a)
    fresh_items, failed = [], []
    for n in sorted(x for x in blobs if x.endswith(".json.cms")):
        try:
            item = json.loads(decrypt(blobs[n]))
            item["_name"] = n
            fresh_items.append(item)
        except (RuntimeError, ValueError) as e:
            failed.append({"id": n[: -len(".json.cms")], "error": str(e)})
    dry = cli.dry(a)
    answered = 0
    if not dry:
        done, kept = [], []
        for item in fresh_items:
            try:
                done += store(item, blobs)
                kept.append(item)
            except (OSError, RuntimeError) as e:          # stays on the server and comes again next time
                failed.append({"id": item["_name"][: -len(".json.cms")], "error": str(e)})
        fresh_items = kept
        remove(done)                                     # from the server only what is safely in STATE
        if a.answer:                                     # each command names its own chats
            answered, _ = answer_items(fresh_items)
    new_ids = {i["_name"] for i in fresh_items}
    items = ([] if dry else [i for i in load_pending() if i["_name"] not in new_ids]) + fresh_items
    records = sorted((record(i, i["_name"] in new_ids, raw=a.raw) for i in items), key=sort_key)
    batches(records)
    if not dry:
        LAST_PULL.parent.mkdir(parents=True, exist_ok=True)
        LAST_PULL.write_text(json.dumps([r["id"] for r in records]), encoding="utf-8", newline='\n')
    data = {"items": records, "new": len(fresh_items), "waiting": len(records), "failed": failed,
            "answered": answered, "dry_run": dry, "mark_pending": bool(records) and not dry,
            "files": str(BOT_FILES)}

    def summary(d):
        kinds = {}
        for r in d["items"]:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        text = f"Bot: {d['new']} new" + (" (dry run: nothing stored or deleted)" if d["dry_run"] else "") + \
            f", {d['waiting']} to review" + (" — " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) if kinds else "")
        text += "".join(f"\n! {f['id']}: {f['error']} — left on the server" for f in d["failed"])
        return text + (f"\nafter review: {BOT_CMD} seen" if d["mark_pending"] else "")
    cli.emit(a, data, summary)
    if failed and not records:
        sys.exit(cli.FAILED)


def seen(a):
    """Drop reviewed items from STATE: the named ones, or all the last `pull --json` returned."""
    if a.args:
        ids = list(a.args)
    else:
        try:
            ids = json.loads(LAST_PULL.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            ids = []
    known = {p.stem for p in PENDING.glob("*.json")} if PENDING.is_dir() else set()
    marked = [i for i in ids if i in known]
    if not cli.dry(a):
        for i in marked:
            (PENDING / f"{i}.json").unlink(missing_ok=True)
        if not a.args:
            LAST_PULL.unlink(missing_ok=True)
    data = {"marked": marked, "unknown": [i for i in ids if i not in known],
            "left": len(known) - (0 if cli.dry(a) else len(marked)), "dry_run": cli.dry(a)}
    cli.emit(a, data, lambda d: f"Bot: {len(d['marked'])} marked seen" + (" (dry run)" if d["dry_run"] else "")
             + f", {d['left']} still to review" + (f"; unknown ids: {', '.join(d['unknown'])}" if d["unknown"] else ""))


# --- configurable commands --------------------------------------------------

def command_specs():
    """Load command definitions from a JSON file named by ``bot_commands``."""
    inline = os.environ.get("TG_TOOL_COMMANDS_JSON")
    if inline:
        try:
            return json.loads(inline).get("commands", [])
        except (ValueError, AttributeError) as exc:
            die(f"TG_TOOL_COMMANDS_JSON: {exc}")
    raw = cfg.get("bot_commands")
    if not raw:
        return []
    source = path("bot_commands")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        die(f"bot_commands: {exc}")
    specs = data.get("commands", data) if isinstance(data, dict) else data
    if not isinstance(specs, list):
        die("bot_commands must be a JSON list or an object with a commands list")
    return specs


def command_match(text, specs):
    parts = (text or "").strip().split(None, 1)
    first = parts[0] if parts else ""
    tail = parts[1] if len(parts) == 2 else ""
    word = first.lstrip("/").split("@", 1)[0].lower()
    if not first.startswith("/"):
        return None, ""
    if word in {"help", "start"}:
        return next((spec for spec in specs if spec.get("name") == "help"), {"name": "help"}), tail
    for spec in specs:
        words = [spec.get("name", ""), *(spec.get("words") or [])]
        if word in {str(value).lstrip("/").lower() for value in words if value}:
            return spec, tail
    return None, tail


def command_payload(item, tail):
    message = item.get("message") or {}
    user = message.get("from") or {}
    return {
        "sender": {**{key: user.get(key) for key in ("id", "first_name", "last_name", "username")},
                   "is_owner": bool(item.get("from_owner"))},
        "chat": message.get("chat") or {},
        "arguments": tail,
        "message": message,
    }


def command_reply(spec, item, tail, available):
    if spec.get("name") == "help" and "text" not in spec:
        rows = [s for s in available if s.get("description")]
        return "Available commands:\n" + "\n".join(f"/{s['name']} — {s['description']}" for s in rows)
    if "text" in spec:
        return str(spec["text"])
    program = spec.get("program")
    if not isinstance(program, list) or not program or not all(isinstance(x, str) for x in program):
        raise RuntimeError(f"/{spec.get('name', '?')}: set text or program as an argument list")
    program = [sys.executable if value == "{python}" else value for value in program]
    try:
        result = subprocess.run(program, input=json.dumps(command_payload(item, tail), ensure_ascii=False),
                                capture_output=True, text=True, encoding="utf-8",
                                timeout=float(spec.get("timeout", 10)), shell=False, cwd=ROOT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"/{spec.get('name', '?')}: {exc}") from exc
    if result.returncode:
        raise RuntimeError(f"/{spec.get('name', '?')}: program exited {result.returncode}: {result.stderr.strip()[-200:]}")
    limit = int(spec.get("max_reply", 4000))
    text = result.stdout.strip()
    if not text:
        raise RuntimeError(f"/{spec.get('name', '?')}: program returned an empty reply")
    return text[:limit]


def put_outbox(name, data):
    local = local_dir()
    if local:
        d = local / "outbox"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(data)
        return
    remote(f"umask 022; cat > {REMOTE}/outbox/{name}.part && chown {RUSER}: {REMOTE}/outbox/{name}.part && "
           f"mv {REMOTE}/outbox/{name}.part {REMOTE}/outbox/{name}", data)


def answer_items(items, dry_run=False):
    """Answer configured commands in allowed chats, at most once per inbox item."""
    try:
        done = set(json.loads(ANSWERED.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        done = set()
    sent, failed = 0, []
    specs = command_specs()
    for i in items:
        m = i.get("message") or {}
        chat = m.get("chat") or {}
        spec, tail = command_match(m.get("text") or "", specs)
        if i.get("kind") != "group" or not spec or i["_name"] in done:
            continue
        title = (chat.get("title") or "").strip().lower()
        available = [row for row in specs if title in {str(v).strip().lower() for v in (row.get("chats") or [])}]
        builtin_help = spec.get("name") == "help" and "text" not in spec and "program" not in spec
        allowed = {str(value).strip().lower() for value in (spec.get("chats") or [])}
        if (builtin_help and not available) or (not builtin_help and title not in allowed):
            continue
        try:
            text = command_reply(spec, i, tail, available)
        except RuntimeError as exc:
            failed.append(str(exc))
            print(f"command error: {exc}", file=sys.stderr)
            done.add(i["_name"])
            continue
        if not dry_run:
            put_outbox(f"{int(time.time() * 1000)}_{i['update_id']}.json",
                       json.dumps({"chat": chat["id"], "reply_to": m.get("message_id"), "text": text},
                                  ensure_ascii=False).encode())
        done.add(i["_name"])
        sent += 1
    if not dry_run:
        ANSWERED.parent.mkdir(parents=True, exist_ok=True)
        ANSWERED.write_text(json.dumps(sorted(done)[-500:], ensure_ascii=False), encoding="utf-8", newline='\n')
    return sent, failed


def answer(a):
    """Commands only: metadata from the server, answers into outbox; nothing on the server is deleted."""
    if not plaintext() and not KEY.is_file():
        die(f"no private key {KEY}: the bot's items cannot be read without it")
    if not command_specs():
        cli.emit(a, {"answered": 0, "failed": [], "dry_run": cli.dry(a)}, "Bot: no commands configured.")
        return
    items = []
    for n, b in sorted(fetch(meta_only=True).items()):
        try:
            item = json.loads(decrypt(b))
        except (RuntimeError, ValueError):
            continue
        item["_name"] = n
        items.append(item)
    n, failed = answer_items(items, dry_run=cli.dry(a))
    # A scheduler runs this every minute: without --json or --dry-run, say something only when something happened.
    quiet = not n and not failed and not cli.dry(a)
    cli.emit(a, {"answered": n, "failed": failed, "dry_run": cli.dry(a)},
             None if quiet else f"Bot: commands {'would be answered' if cli.dry(a) else 'answered'} — {n}")


def status(a):
    local = local_dir()
    if local:
        try:
            state = json.loads((local / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        waiting = len(list((local / "inbox").glob("*.json.cms"))) if (local / "inbox").is_dir() else 0
        chats = ", ".join((state.get("chats") or {}).values()) or "none"
        data = {"service": "local", "waiting": waiting, "owner": "paired" if state.get("owner") else "unpaired",
                "chats": state.get("chats") or {}}
        cli.emit(a, data, f"service: local · waiting: {waiting} · owner: {data['owner']} · chats: {chats}")
        return
    out = remote(f"systemctl is-active {NAME}; ls {REMOTE}/inbox 2>/dev/null | grep -c 'json.cms$'; "
                 f"python3 -c \"import json;s=json.load(open('{REMOTE}/state.json'));"
                 f"print('paired' if s.get('owner') else 'unpaired');print(', '.join(s.get('chats',{{}}).values()) or 'none')\" "
                 "2>/dev/null").decode().split("\n")
    out += [""] * 4
    data = {"service": out[0] or "?", "waiting": int(out[1] or 0), "owner": out[2] or "?", "chats": out[3] or "none"}
    cli.emit(a, data, f"service: {data['service']} · waiting on the server: {data['waiting']} · owner: {data['owner']} · chats: {data['chats']}")


def attachments(paths):
    """[(path, size)] of the files to send; a missing file or one over SEND_MAX is refused before anything goes."""
    out = []
    for raw in paths or []:
        p = Path(os.path.expanduser(raw))
        if not p.is_file():
            die(f"no such file: {raw}")
        size = p.stat().st_size
        if size > SEND_MAX:
            die(f"{p.name}: {size / 1e6:.1f} MB — the bot sends files up to {SEND_MAX // 1_000_000} MB")
        out.append((p, size))
    return out


def preview(name, chat_id, text, files):
    """What would go to the group, in full: the owner says yes to these words and files, not to a character count."""
    lines = [f"→ «{name}» ({chat_id}), {len(text)} characters" + (f", files {len(files)}" if files else "") + ":"]
    lines += ["  " + ln for ln in text.splitlines()]
    lines += [f"  📎 {p.name} · {size / 1024:.0f} KB" if size < 1_000_000 else f"  📎 {p.name} · {size / 1e6:.1f} MB"
              for p, size in files]
    if files and text and len(text) > CAPTION_MAX:
        lines.append(f"  (the text is longer than {CAPTION_MAX} characters — it goes as a message of its own before the files)")
    return "\n".join(lines)


def put_files(stamp, files):
    """Files go to outbox before the job: the bot takes a `.json` job only when its files are in place."""
    out = []
    for n, (p, _) in enumerate(files):
        name = f"{stamp}_{n}.bin"
        put_outbox(name, p.read_bytes())
        out.append({"path": name, "name": p.name})
    return out


def say(text, paths=(), a=None):
    text, files = text.strip(), attachments(paths)
    if not text and not files:
        die("an empty message")
    dry = cli.dry(a) if a is not None else False
    if not dry:
        stamp = int(time.time() * 1000)
        if files:
            put_outbox(f"{stamp}_say.json", json.dumps({"owner": True, "text": text, "files": put_files(stamp, files)},
                                                       ensure_ascii=False).encode())
        else:
            put_outbox(f"{stamp}.txt", text.encode())
    data = {"recipient": "owner", "text": text, "files": [p.name for p, _ in files], "dry_run": dry}
    cli.emit(a, data, ("Would send" if dry else "Sent") + " to the bot for the owner" +
             (f" (files: {len(files)})." if files else "."))


def keys_command(a):
    if cli.dry(a) and not (KEY.is_file() and CRT.is_file()):
        cli.emit(a, {"private_key": str(KEY), "certificate": str(CRT), "would_create": True, "dry_run": True},
                 f"Would create the key pair in {KEYS}")
        return
    certificate = keys(quiet=cli.wants_json(a))
    if cli.wants_json(a):
        cli.emit(a, {"private_key": str(KEY), "certificate": str(certificate), "would_create": False,
                     "dry_run": cli.dry(a)})


def server_chats():
    """{id: title} of the groups the bot listens to — from its state on the server (or in the local folder)."""
    local = local_dir()
    try:
        raw = (local / "state.json").read_bytes() if local else remote(f"cat {REMOTE}/state.json")
        return json.loads(raw).get("chats") or {}
    except (OSError, ValueError):
        return {}


def send(chat, text, a, paths=()):
    """A message to a group as the bot: only to a chat from bot_send_chats that the bot listens to; without yes — only shown.
    Files go as documents after it (a short text becomes the first one's caption)."""
    text = (sys.stdin.read() if text == "-" else text).strip()
    name = (chat or "").strip()
    files = attachments(paths)
    if not name or not (text or files):
        die(f'usage: {BOT_CMD} send "<chat>" "<text>" [--file path] (text «-» — from standard input)')
    if name.lower() not in SEND:
        die(f"«{name}» is not in bot_send_chats in {SETTINGS} — the bot does not write there" +
            (f" (allowed: {', '.join(sorted(cfg.get('bot_send_chats') or []))})" if SEND else " (the list is empty)"))
    ids = [cid for cid, title in server_chats().items() if str(title).strip().lower() == name.lower()]
    if len(ids) != 1:
        die(f"the bot does not listen to the group «{name}»" if not ids else f"the bot has several groups «{name}»: {', '.join(ids)}")
    dry, approved = cli.dry(a), bool(a.yes)
    data = {"chat": name, "chat_id": ids[0], "text": text, "files": [p.name for p, _ in files],
            "approved": approved, "sent": approved and not dry, "dry_run": dry}
    if not approved or dry:
        cli.emit(a, data, preview(name, ids[0], text, files) + "\nNothing sent" +
                 (" (dry run)." if dry else ": add --yes after the owner's yes."))
        return
    stamp = int(time.time() * 1000)
    job = {"chat": int(ids[0]), "text": text}
    if files:
        job["files"] = put_files(stamp, files)
    put_outbox(f"{stamp}_send.json", json.dumps(job, ensure_ascii=False).encode())
    SENT.parent.mkdir(parents=True, exist_ok=True)
    with SENT.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": stamp // 1000, "chat": name, "id": ids[0], "text": text,
                            **({"files": [p.name for p, _ in files]} if files else {})}, ensure_ascii=False) + "\n")
    cli.emit(a, data, "Sent to the bot: it passes it to the group within half a minute.")


def build_parser():
    ap = argparse.ArgumentParser(prog=BOT_CMD, description="items received by the intake bot")
    ap.add_argument("cmd", choices=["pull", "seen", "status", "say", "send", "keys", "answer"],
                    help="pull — take new items; seen — after review; status; say <text> — to the owner; "
                         "send <chat> <text> — to a group from bot_send_chats; answer — commands in work chats; keys — the key pair")
    ap.add_argument("args", nargs="*", help="say: the text; send: the chat, then the text; seen: item ids (default: what the last pull --json returned)")
    ap.add_argument("--raw", action="store_true", help="pull --json: add Telegram's original message to each item")
    ap.add_argument("--answer", action="store_true",
                    help="pull --json: also reply to commands in work chats (sends through the bot)")
    ap.add_argument("--notes", action="store_true",
                    help="pull: write notes by bot_notes even with --json (the JSON lists the notes); needs bot_notes")
    ap.add_argument("--yes", action="store_true", help="send: send it, not only show it (after the owner's yes)")
    ap.add_argument("--file", action="append", default=[], metavar="PATH",
                    help="say/send: attach a file (a document, up to 50 MB); repeat for several")
    cli.add_common(ap, writes=True)
    return ap


def main():
    # Intermixed: flags may stand anywhere (`send --yes <chat> <text>` as well as `send <chat> <text> --yes`).
    a = build_parser().parse_intermixed_args()
    a.text = " ".join(a.args)
    if a.cmd == "pull" and a.notes:
        if not cfg.get("bot_notes"):
            cli.fail(f"pull --notes needs bot_notes in {SETTINGS}", hint="without it use pull --json: the items for the model",
                     code=cli.USAGE, args=a)
        from tg_tool.bot import notes
        notes.pull_notes(a, sys.modules[__name__])
    elif a.cmd == "pull" and cli.wants_json(a):
        pull_json(a)
    elif a.cmd == "pull" and cfg.get("bot_notes"):  # notes by the storage's own templates (tg_tool/bot/notes.py)
        from tg_tool.bot import notes
        notes.pull_notes(a, sys.modules[__name__])
    elif a.cmd == "pull" and cli.dry(a):
        pull_json(a)
    elif a.cmd == "seen":
        seen(a)
    elif a.cmd == "pull":
        pull_json(a)
    elif a.cmd == "status":
        status(a)
    elif a.cmd == "keys":
        keys_command(a)
    elif a.cmd == "answer":
        answer(a)
    elif a.cmd == "send":
        send(a.args[0] if a.args else "", " ".join(a.args[1:]), a, a.file)
    else:
        say(a.text, a.file, a)


if __name__ == "__main__":
    main()
