#!/usr/bin/env python3
"""New messages in the user's Telegram account: direct chats; groups on request; the owner's channel DMs by config.

Reads the personal account and returns what arrived since the last mark. Matching messages to people, tasks and
notes is the agent's job; this script only fetches.

Read-only, and it changes nothing in the account. The session is opened from its database read-only and kept in
memory: the file is not locked and no new authorisation happens. No Read* request is ever sent — unread stays
unread; updates are not received and the "online" status is not set. Attachments of new messages — photos and
documents — are saved by the run itself, but only from direct chats, the owner's channel and work groups
(`work_chats`), never from other people's communities; video, voice, video notes and stickers are not downloaded.
Turn off with `tg_auto_files: no` in tg-tool.yaml; skip a chat with `tg_files_skip: [name, ...]`. Anything else —
the `files` command for a named chat. Every request goes through tg_safe.Budget: jittered pauses, a ceiling, and a
long FloodWait stops the run and writes the ban into the account's shared state file.

Settings — ~/.config/tg-tool/telegram.env (never in git):

    API_ID=...        # my.telegram.org -> API development tools; every installation has its own
    API_HASH=...
    PHONE=+...        # only for login
    SESSION=...       # optional: a ready .session file (default ~/.config/tg-tool/telegram.session)
    TG_STATE=...      # optional: shared ban file, if another project uses the same account
    INCLUDE=...       # optional: take missing keys from another file of the same kind
    PROXY=...         # optional: http://host:port or socks5://[user:pass@]host:port where Telegram is blocked;
                      # needs python-socks. If the proxy does not answer, connects directly

Marks: tg_marks.json in the storage state folder (`state:` in tg-tool.yaml, default .tg-tool/state), written only by
this script, never in git. Per dialog — the id of the last message seen. A run puts what it showed into `pending`;
`seen` moves it into the marks: marks move only after the messages were handled, so a failed run loses nothing. A
dialog without a mark shows the last FIRST_DAYS days; nothing older than MAX_DAYS is listed. Message texts are
stored nowhere; attachments go to `tg_files` (default inbox/files) and their path is in the message record.

    tg-tool account login                  # once: sign in with the code Telegram sends; session in ~/.config/tg-tool
    tg-tool account [--json]               # direct chats (and the DMs of tg_channel from tg-tool.yaml)
    tg-tool account --chats                # plus the groups you are in
    tg-tool account --chat <name>          # one dialog or group by part of its title or @username
    tg-tool account --chat <name> --back 40    # the last 40 messages, older than the mark; marks untouched
    tg-tool account --list                 # what is new: titles and counters, no texts
    tg-tool account files --chat <name> --back 40   # save documents from the last 40 messages of a chat to tg_files
    tg-tool account seen                   # mark what was shown as seen
    --dry-run on a run, files and seen: reads as usual, downloads no file, moves no mark; says what it would do
"""

import argparse
import asyncio
import json
import os
import re
import socket
import sqlite3
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tg_tool.paths import CONF, STATE, ROOT, cfg, env_file, path  # noqa: E402
from tg_tool import cli, tg_safe  # noqa: E402
from tg_tool.tg_safe import Budget, Stop  # noqa: E402

ENV = env_file("telegram.env")
SESSION_FILE = Path(os.path.expanduser(ENV.get("SESSION") or str(CONF / "telegram.session")))
if ENV.get("TG_STATE"):
    tg_safe.STATE = Path(os.path.expanduser(ENV["TG_STATE"]))
else:
    tg_safe.STATE = CONF / "tg_state.json"

MARKS = STATE / "tg_marks.json"
CHANNEL = cfg.get("tg_channel") or None   # the owner's channel with direct messages; none — skipped
FIRST_DAYS = 3          # a dialog without a mark: how many days back to look
MAX_DAYS = 30           # the dialog list is not paged deeper than this
LIMIT_DM = 50           # messages from one direct chat
LIMIT_CHAT = 30         # messages from one group; mentions are fetched separately
LIMIT_MENTIONS = 10
TEXT_MAX = 600
SERVICE = {777000, 42777}   # Telegram service accounts: login codes live there, never shown
CALLS = {"dm": 60, "chats": 120}
SECONDS = 300
FILE_MAX = 30_000_000   # larger files are not downloaded
FILES_DEFAULT = 10      # files per `files` run unless told otherwise
AUTO_FILES = str(cfg.get("tg_auto_files", "yes")).strip().lower() not in ("no", "false", "0")
AUTO_MAX = 20           # attachments per ordinary run; the rest — the `files` command
AUTO_FILE_MAX = 10_000_000   # a run does not take larger ones: it runs under a shared time limit
AUTO_SKIP = [str(c).lower() for c in (cfg.get("tg_files_skip") or [])]
WORK_CHATS = [str(c).lower() for c in (cfg.get("work_chats") or [])]


def creds():
    if not (ENV.get("API_ID") and ENV.get("API_HASH")):
        sys.exit(f"No API_ID and API_HASH in {CONF / 'telegram.env'}. Get them at https://my.telegram.org -> "
                 "API development tools -> create an application. The file format is documented in README.md.")
    return int(ENV["API_ID"]), ENV["API_HASH"]


def proxy():
    """Telethon proxy from PROXY in telegram.env; no line — direct connection."""
    url = (ENV.get("PROXY") or "").strip()
    if not url:
        return None
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "socks5", "socks4") or not u.hostname or not u.port:
        sys.exit(f"PROXY in {CONF / 'telegram.env'}: expected http://host:port or socks5://[user:pass@]host:port")
    try:
        import python_socks  # noqa: F401 — Telethon reaches the proxy through it
    except ImportError:
        sys.exit("PROXY needs the python-socks package: pip install 'tg-tool[proxy]' or 'python-socks[asyncio]'")
    try:                                     # proxy is off (for example, a VPN is on instead) — go direct
        socket.create_connection((u.hostname, u.port), timeout=2).close()
    except OSError:
        print(f"Proxy {u.hostname}:{u.port} does not answer — connecting directly.", file=sys.stderr)
        return None
    user = urllib.parse.unquote(u.username) if u.username else None
    password = urllib.parse.unquote(u.password) if u.password else None
    return (u.scheme, u.hostname, u.port, True, user, password)


# --- marks -------------------------------------------------------------------

def load_marks():
    if MARKS.exists():
        try:
            return json.loads(MARKS.read_text("utf-8"))
        except ValueError:
            sys.exit(f"{MARKS} is damaged — fix it by hand before going on")
    return {"marks": {}}


def save_marks(st):
    MARKS.parent.mkdir(parents=True, exist_ok=True)
    tmp = MARKS.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8", newline='\n')
    tmp.replace(MARKS)


def seen(args):
    st = load_marks()
    p = st.pop("pending", None)
    if not p:
        cli.emit(args, {"marked": 0, "dry_run": cli.dry(args)}, "Nothing to mark: everything shown is already marked.")
        return
    for key, mid in p["marks"].items():
        old = st["marks"].get(key, {}).get("id", 0)
        st["marks"][key] = {"id": max(old, mid), "at": p["run_at"]}
    if not cli.dry(args):
        save_marks(st)
    at = datetime.fromtimestamp(p["run_at"])
    cli.emit(args, {"marked": len(p["marks"]), "run_at": at.isoformat(timespec="minutes"), "dry_run": cli.dry(args)},
             f"{'Would mark' if cli.dry(args) else 'Marked'} dialogs: {len(p['marks'])} (run of {at:%d.%m %H:%M}).")


# --- session -----------------------------------------------------------------

def login(args):
    """One-time sign-in: the code arrives in Telegram; the two-factor password is asked for and stored nowhere."""
    from telethon.sync import TelegramClient as SyncClient
    api_id, api_hash = creds()
    if not ENV.get("PHONE"):
        sys.exit(f"No PHONE in {CONF / 'telegram.env'} — the account number in international format")
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    client = SyncClient(str(SESSION_FILE.with_suffix("")), api_id, api_hash, proxy=proxy())
    client.start(phone=ENV["PHONE"])
    me = client.get_me()
    cli.emit(args, {"name": me.first_name, "username": me.username, "session": str(SESSION_FILE)},
             f"Signed in as {me.first_name} (@{me.username or 'no username'}). Session — {SESSION_FILE}")
    client.disconnect()
    os.chmod(SESSION_FILE, 0o600)


def session():
    """The auth key from the session file, opened read-only, into an in-memory session."""
    from telethon.crypto import AuthKey
    from telethon.sessions import MemorySession
    if not SESSION_FILE.exists():
        sys.exit(f"No session {SESSION_FILE}: run tg-tool account login first")
    con = sqlite3.connect(f"file:{SESSION_FILE}?mode=ro", uri=True, timeout=10)
    try:
        dc, addr, port, key = con.execute(
            "select dc_id, server_address, port, auth_key from sessions").fetchone()
    finally:
        con.close()
    s = MemorySession()
    s.set_dc(dc, addr, port)
    s.auth_key = AuthKey(key)
    return s


# --- records -----------------------------------------------------------------

def _types():
    from telethon import types
    return types


def file_name(doc):
    types = _types()
    return next((a.file_name for a in getattr(doc, "attributes", [])
                 if isinstance(a, types.DocumentAttributeFilename)), None)


def is_document(m):
    """A file document: not a sticker, voice or video note. Photos are a separate flag."""
    types = _types()
    md = m.media
    if not (isinstance(md, types.MessageMediaDocument) and md.document):
        return False
    return not any(isinstance(a, types.DocumentAttributeSticker)
                   or (isinstance(a, types.DocumentAttributeAudio) and a.voice)
                   or (isinstance(a, types.DocumentAttributeVideo) and a.round_message)
                   for a in md.document.attributes)


def safe_name(fn):
    fn = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", (fn or "no-name").strip()).lstrip(".")
    return fn[:150] or "no-name"


def media_kind(m):
    """(kind, file name): kind is photo, voice, audio, video_note, video, sticker, file, attachment — or None."""
    types = _types()
    md = m.media
    if md is None:
        return None, None
    if isinstance(md, types.MessageMediaPhoto):
        return "photo", None
    if isinstance(md, types.MessageMediaDocument) and md.document:
        for a in getattr(md.document, "attributes", []):
            if isinstance(a, types.DocumentAttributeAudio):
                return ("voice" if a.voice else "audio"), None
            if isinstance(a, types.DocumentAttributeVideo):
                return ("video_note" if a.round_message else "video"), None
            if isinstance(a, types.DocumentAttributeSticker):
                return "sticker", None
        return "file", file_name(md.document)
    return "attachment", None


def is_attachment(m):
    """What a run saves by itself: photos and documents; not video or audio (heavy and rarely to the point)."""
    types = _types()
    if isinstance(m.media, types.MessageMediaPhoto):
        return True
    return is_document(m) and not any(isinstance(a, (types.DocumentAttributeVideo, types.DocumentAttributeAudio))
                                      for a in m.media.document.attributes)


def auto_files_here(title, kind):
    """Save this dialog's attachments without a command: direct, own channel, work groups; never others' groups."""
    t = title.lower()
    if not AUTO_FILES or any(x in t for x in AUTO_SKIP):
        return False
    return kind != "group" or any(w in t for w in WORK_CHATS)


async def save_media(client, b, m, dest, limit=FILE_MAX, dry=False):
    """Save a message attachment. Returns (path or None, mark): 'new', 'had', 'would' (dry: the path it would get)
    or the reason it was skipped."""
    doc = getattr(m.media, "document", None)
    fn = safe_name(file_name(doc) if doc else f"photo_{m.id}.jpg")
    size = getattr(doc, "size", 0) or 0
    out = dest / f"{m.date.astimezone():%Y-%m-%d}_{m.id}_{fn}"
    if size > limit:
        return None, f"{size // 1_000_000} MB — over the limit"
    if out.exists() and (not size or out.stat().st_size == size):
        return out, "had"
    if dry:
        return out, "would"
    dest.mkdir(parents=True, exist_ok=True)
    try:
        await b.call(lambda: client.download_media(m, file=str(out)))
    except BaseException:
        out.unlink(missing_ok=True)             # never leave a half-downloaded file
        raise
    return out, "new"


def shown_path(out):
    try:
        return out.relative_to(ROOT.resolve()).as_posix()
    except Exception:
        return str(out)


def message_record(m, who, saved=None, skipped=None):
    """One message as data. `who` is 'me' for the owner's own messages, otherwise the sender's display name."""
    kind, fname = media_kind(m)
    text = m.message or ""
    return {"id": m.id, "at": m.date.astimezone().isoformat(timespec="minutes"), "from": who,
            "mentioned": bool(m.mentioned), "media": kind, "file_name": fname,
            "saved": saved, "not_saved": skipped,
            "text": text[:TEXT_MAX], "truncated": len(text) > TEXT_MAX}


def display(ent):
    from telethon import utils
    return utils.get_display_name(ent) or str(getattr(ent, "id", "?"))


def username(ent):
    return getattr(ent, "username", None)


def title_of(ent):
    u = username(ent)
    return f"{display(ent)} (@{u})" if u else display(ent)


def sender(m, users, me_id, peer_name):
    from telethon import utils
    if m.out:
        return "me"
    fid = utils.get_peer_id(m.from_id) if m.from_id else None
    if fid is None or fid == me_id:
        return peer_name
    ent = users.get(fid)
    return title_of(ent) if ent else str(fid)


# --- text rendering (without --json) -------------------------------------------

MEDIA_LABEL = {"photo": "[photo]", "voice": "[voice]", "audio": "[audio]", "video_note": "[video note]",
               "video": "[video]", "sticker": "[sticker]", "attachment": "[attachment]"}


def message_line(r):
    media = (f"[file: {r['file_name']}]" if r["file_name"] else "[file]") if r["media"] == "file" \
        else MEDIA_LABEL.get(r["media"], "")
    note = f"→ {r['saved']}" if r["saved"] else (f"not saved: {r['not_saved']}" if r["not_saved"] else "")
    text = " ".join(x for x in (media, note, r["text"] + ("…" if r["truncated"] else "")) if x)
    when = datetime.fromisoformat(r["at"]).strftime("%d.%m %H:%M")
    return f"  [{when}] {'★ ' if r['mentioned'] else ''}{r['from']}: " + text.replace("\n", "\n      ")


def kind_label(d):
    return f"channel «{d['channel']}» DM" if d["kind"] == "channel_dm" else d["kind"]


def render(result):
    out = []
    for d in result["dialogs"]:
        out.append(f"\n## {d['title']} — {kind_label(d)} · new {d['new']}{'+' if d['more'] else ''}"
                   f" · last from: {d['last_from']}")
        if d["more"]:
            out.append(f"  (the last {d['limit']} shown, there are older ones)")
        out += [message_line(r) for r in d["messages"]]
    if result.get("not_found"):
        out.append(f"Nothing new, or no dialog «{result['not_found']}» among dialogs of the last {MAX_DAYS} days.")
    return "\n".join(out).lstrip("\n")


# --- reading -----------------------------------------------------------------

async def dialogs(client, b, cutoff, searching):
    """The dialog list in pages of 100 until cutoff. While searching(list) is true, page deeper: this is how the
    channel is found once and how an old dialog is found for --back."""
    out, ids, kw = [], set(), {}
    while True:
        page = await b.call(lambda: client.get_dialogs(limit=100, **kw))
        fresh = [d for d in page if d.id not in ids]
        for d in fresh:
            ids.add(d.id)
            out.append(d)
        if not fresh or len(page) < 100:
            break
        last = fresh[-1]
        if last.date and last.date < cutoff and not last.pinned and not searching(out):
            break
        kw = dict(offset_date=last.date, offset_id=last.message.id if last.message else 0,
                  offset_peer=last.input_entity)
    return out


async def monoforum(client, b, st, dlgs, warn):
    """The input peer of the channel's direct messages. Cached in the marks so dialogs are not paged every time."""
    from telethon import functions, types, utils
    if not CHANNEL:
        return None, None
    c = st.get("channel")
    if c:
        return types.InputPeerChannel(c["mono_id"], c["mono_hash"]), c["mono_id"]
    ch = next((d.entity for d in dlgs if d.is_channel and d.title == CHANNEL), None)
    if ch is None:
        warn(f"channel «{CHANNEL}» is not among the dialogs")
        return None, None
    mono_id = getattr(ch, "linked_monoforum_id", None)
    if not mono_id:
        warn(f"channel «{CHANNEL}» has direct messages turned off")
        return None, None
    try:
        peer = await client.get_input_entity(types.PeerChannel(mono_id))
    except ValueError:
        full = await b.call(lambda: client(functions.channels.GetFullChannelRequest(ch)))
        mono = next((x for x in full.chats if x.id == mono_id), None)
        if mono is None:
            warn("the channel's direct messages were not returned")
            return None, None
        peer = utils.get_input_peer(mono)
    st["channel"] = {"mono_id": peer.channel_id, "mono_hash": peer.access_hash}
    return peer, mono_id


def matches(d, q):
    """--chat: part of the title or @username, case-insensitive."""
    q = q.lower().lstrip("@")
    return q in (d.name or "").lower() or q in (getattr(d.entity, "username", None) or "").lower()


def is_new(key, top_id, top_date, marks, cutoff_new):
    mk = marks.get(key)
    if mk:
        return top_id > mk["id"]
    return top_date is not None and top_date >= cutoff_new


async def history(client, b, peer, key, marks, cutoff_new, limit, mono=None, back=False):
    from telethon import functions, types, utils
    mk = 0 if back else marks.get(key, {}).get("id", 0)
    if mono is None:
        req = functions.messages.GetHistoryRequest(
            peer=peer, offset_id=0, offset_date=None, add_offset=0, limit=limit,
            max_id=0, min_id=mk, hash=0)
    else:
        req = functions.messages.GetSavedHistoryRequest(
            peer=peer, offset_id=0, offset_date=None, add_offset=0, limit=limit,
            max_id=0, min_id=mk, hash=0, parent_peer=mono)
    r = await b.call(lambda: client(req))
    msgs = [m for m in r.messages if isinstance(m, types.Message)
            and m.id > mk and (mk or back or m.date >= cutoff_new)]
    users = {utils.get_peer_id(u): u for u in list(r.users) + list(r.chats)}
    return sorted(msgs, key=lambda m: m.id), users, len(msgs) >= limit


def connect_client():
    from telethon import TelegramClient
    api_id, api_hash = creds()
    return TelegramClient(session(), api_id, api_hash, receive_updates=False, flood_sleep_threshold=0,
                          proxy=proxy())


async def run(args):
    from telethon import functions, types, utils
    st = load_marks()
    marks = st["marks"]
    now = datetime.now(timezone.utc)
    cutoff_new = now - timedelta(days=FIRST_DAYS)
    oldest = min((mk["at"] for mk in marks.values()), default=cutoff_new.timestamp())
    cutoff = max(min(cutoff_new, datetime.fromtimestamp(oldest, timezone.utc)), now - timedelta(days=MAX_DAYS))
    groups = bool(args.chats or args.chat)
    b = Budget(max_calls=CALLS["chats" if groups else "dm"], max_seconds=SECONDS)  # exits while banned
    run_at = time.time()
    dry = cli.dry(args)
    pending, autosaved, would = {}, 0, 0
    files_dest = path("tg_files", cfg.get("mail_files") or "inbox/files")
    result = {"dialogs": [], "warnings": [], "stopped": None, "files_saved": 0, "not_found": None, "dry_run": dry}
    warn = result["warnings"].append

    client = connect_client()
    await client.connect()
    try:
        me = await b.call(lambda: client.get_me())
        if me is None:
            sys.exit("The session is not authorised: run tg-tool account login again")
        if args.chat:
            hit = lambda out: not any(matches(d, args.chat) for d in out)
        elif CHANNEL and "channel" not in st:
            hit = lambda out: not any(d.is_channel and d.title == CHANNEL for d in out)
        else:
            hit = lambda out: False
        dlgs = await dialogs(client, b, cutoff, hit)

        todo = []      # (key, peer, entity, kind, dialog)
        for d in dlgs:
            ent = d.entity
            if getattr(ent, "monoforum", False):
                continue
            if args.chat:
                if not matches(d, args.chat):
                    continue
            elif d.is_user:
                if ent.bot or ent.is_self or ent.id in SERVICE:
                    continue
            elif not (args.chats and d.is_group):
                continue
            key = str(d.id)
            if args.back or is_new(key, d.message.id if d.message else 0, d.date, marks, cutoff_new):
                kind = "direct" if d.is_user else "group" if d.is_group else "channel"
                todo.append((key, d.input_entity, ent, kind, d))
        if args.chat and not todo:
            result["not_found"] = args.chat

        mono, mono_id = (None, None)
        if not args.chat:
            mono, mono_id = await monoforum(client, b, st, dlgs, warn)
            if mono:
                threads = await b.call(lambda: client(functions.messages.GetSavedDialogsRequest(
                    offset_date=None, offset_id=0, offset_peer=types.InputPeerEmpty(),
                    limit=100, hash=0, parent_peer=mono)))
                tusers = {utils.get_peer_id(u): u for u in list(threads.users) + list(threads.chats)}
                tops = {(utils.get_peer_id(m.saved_peer_id) if m.saved_peer_id else None, m.id): m
                        for m in threads.messages if isinstance(m, types.Message)}
                for td in threads.dialogs:
                    pid = utils.get_peer_id(td.peer)
                    top = tops.get((pid, td.top_message))
                    key = f"{mono_id}/{pid}"
                    if is_new(key, td.top_message, top.date if top else None, marks, cutoff_new):
                        ent = tusers.get(pid)
                        todo.append((key, utils.get_input_peer(ent) if ent else td.peer, ent, "channel_dm", td))

        def head(ent, kind, key):
            row = {"key": key, "title": title_of(ent) if ent is not None else key.split("/")[-1],
                   "name": display(ent) if ent is not None else key.split("/")[-1],
                   "username": username(ent) if ent is not None else None, "kind": kind}
            if kind == "channel_dm":
                row["channel"] = CHANNEL
            return row

        if args.list:
            result["dialogs"] = [{**head(ent, kind, key), "unread": getattr(d, "unread_count", 0)}
                                 for key, _, ent, kind, d in todo]
            return result, b

        for key, peer, ent, kind, d in todo:
            limit = args.back or (LIMIT_CHAT if kind == "group" else LIMIT_DM)
            msgs, users, cut = await history(client, b, peer, key, marks, cutoff_new, limit,
                                             mono if kind == "channel_dm" else None, back=bool(args.back))
            if kind == "group" and cut and d.unread_mentions_count and not args.back:
                mk = marks.get(key, {}).get("id", 0)
                r = await b.call(lambda: client(functions.messages.GetUnreadMentionsRequest(
                    peer=peer, offset_id=0, add_offset=0, limit=LIMIT_MENTIONS, max_id=0, min_id=mk)))
                have = {m.id for m in msgs}
                msgs = sorted(msgs + [m for m in r.messages if isinstance(m, types.Message)
                                      and m.id not in have], key=lambda m: m.id)
                users.update({utils.get_peer_id(u): u for u in list(r.users) + list(r.chats)})
            if not msgs:
                continue
            row = head(ent, kind, key)
            auto = auto_files_here(row["title"], kind)
            records = []
            for m in msgs:
                saved = skipped = None
                if auto and is_attachment(m):
                    if autosaved >= AUTO_MAX:
                        skipped = f"limit of {AUTO_MAX} per run — tg-tool account files --chat"
                    else:
                        out, mark = await save_media(client, b, m, files_dest, AUTO_FILE_MAX, dry=dry)
                        saved, skipped = (shown_path(out), None) if out else (None, mark)
                        autosaved += mark == "new"
                        would += mark == "would"
                records.append(message_record(m, sender(m, users, me.id, row["name"]), saved, skipped))
            row.update({"new": len(msgs), "more": cut, "limit": limit,
                        "last_from": "me" if msgs[-1].out else "them", "messages": records})
            result["dialogs"].append(row)
            if not args.back:
                top = d.message.id if hasattr(d, "message") and d.message else d.top_message
                pending[key] = max(top, msgs[-1].id)
    except Stop as ex:
        result["stopped"] = str(ex)
    finally:
        await client.disconnect()
        if pending and not dry:
            old = st.get("pending", {}).get("marks", {})
            st["pending"] = {"run_at": run_at, "marks": {**old, **pending}}
        if not dry:
            save_marks(st)
        result["files_saved"] = autosaved
        if dry:
            result["files_would_save"] = would      # `saved` in a message record is then the path it would get
        result["mark_pending"] = bool(pending) and not dry
    return result, b


def finish(args, result, b):
    if args.list:
        cli.emit(args, result, lambda r: "\n".join(f"{d['title']} — {kind_label(d)}, unread {d['unread']}"
                                                  for d in r["dialogs"]))
        print(f"\nWith new: {len(result['dialogs'])}. {b.report()}", file=sys.stderr)
        return
    result["budget"] = b.report()
    cli.emit(args, result, render)
    for w in result["warnings"]:
        print(f"! {w}", file=sys.stderr)
    if result["stopped"]:
        print(f"\n! run stopped: {result['stopped']}", file=sys.stderr)
    print(f"\nDialogs with new: {len(result['dialogs'])}."
          + (f" Attachments saved: {result['files_saved']}." if result["files_saved"] else "")
          + (f" Dry run: {result.get('files_would_save', 0)} attachments would be saved, marks untouched."
             if result["dry_run"] else "")
          + f" {b.report()}", file=sys.stderr)
    if result["mark_pending"]:
        print("After handling: tg-tool account seen", file=sys.stderr)


async def files(args):
    """Documents from the latest messages of one chat — to the storage's tg_files folder. Marks untouched."""
    from telethon import types
    dest = path("tg_files", cfg.get("mail_files") or "inbox/files")
    limit, most = args.back or 40, args.max or FILES_DEFAULT
    now = datetime.now(timezone.utc)
    b = Budget(max_calls=CALLS["chats"], max_seconds=600)
    client = connect_client()
    await client.connect()
    dry = cli.dry(args)
    result = {"chat": None, "scanned": 0, "found": 0, "saved": [], "already": 0, "skipped": [], "stopped": None,
              "limit_reached": False, "dry_run": dry}
    try:
        if await b.call(lambda: client.get_me()) is None:
            sys.exit("The session is not authorised: run tg-tool account login again")
        dlgs = await dialogs(client, b, now - timedelta(days=MAX_DAYS),
                             lambda out: not any(matches(d, args.chat) for d in out))
        hits = [d for d in dlgs if matches(d, args.chat) and not getattr(d.entity, "monoforum", False)]
        if len(hits) != 1:
            cli.fail(f"«{args.chat}»: " + ("several match — " + ", ".join(title_of(d.entity) for d in hits)
                                           if hits else f"not among dialogs of the last {MAX_DAYS} days"),
                     hint="pass a longer part of the title or the @username", code=cli.USAGE, args=args)
        d = hits[0]
        msgs, _, _ = await history(client, b, d.input_entity, str(d.id), {}, now, limit, back=True)
        wanted = [m for m in msgs if is_document(m) or (args.photos and isinstance(m.media, types.MessageMediaPhoto))]
        result.update(chat=title_of(d.entity), scanned=len(msgs), found=len(wanted))
        for m in reversed(wanted):                      # newest first
            if len(result["saved"]) >= most:
                result["limit_reached"] = True
                break
            out, mark = await save_media(client, b, m, dest, dry=dry)      # dry: `saved` lists what it would save
            if out is None:
                result["skipped"].append({"id": m.id, "reason": mark})
            elif mark == "had":
                result["already"] += 1
            else:
                result["saved"].append({"id": m.id, "at": m.date.astimezone().isoformat(timespec="minutes"),
                                        "path": str(out)})
    except Stop as ex:
        result["stopped"] = str(ex)
    finally:
        await client.disconnect()
    result["budget"] = b.report()

    def summary(r):
        lines = [f"{r['chat']}: files in the last {r['scanned']} messages: {r['found']}"]
        lines += [f"  [{x['id']}] {x['reason']}, skipped" for x in r["skipped"]]
        lines += [f"  [{x['id']}] {datetime.fromisoformat(x['at']):%d.%m %H:%M} → {x['path']}" for x in r["saved"]]
        if r["limit_reached"]:
            lines.append(f"limit of {most} files per run — the rest next run or with --max")
        return "\n".join(lines)
    cli.emit(args, result, summary)
    if result["stopped"]:
        print(f"\n! run stopped: {result['stopped']}", file=sys.stderr)
    print(f"files {'that would be saved' if dry else 'saved'}: {len(result['saved'])}" + (f", already there: {result['already']}" if result["already"] else "")
          + f". {b.report()}", file=sys.stderr)


def build_parser():
    ap = argparse.ArgumentParser(prog="tg-tool account", description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", choices=["seen", "login", "files"],
                    help="seen: mark what was shown; login: sign in once; files: save documents of one chat")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--chats", action="store_true", help="also the groups you are in")
    g.add_argument("--chat", metavar="NAME", help="one dialog or group by part of its title or @username")
    ap.add_argument("--list", action="store_true", help="titles and counters only, no texts")
    ap.add_argument("--back", type=int, metavar="N", help="with --chat: the last N messages; marks untouched")
    ap.add_argument("--max", type=int, metavar="N", help=f"files: files per run (default {FILES_DEFAULT})")
    ap.add_argument("--photos", action="store_true", help="files: save photos together with documents")
    cli.add_common(ap, writes=True)
    return ap


def main():
    ap = build_parser()
    args = ap.parse_args()
    if args.cmd == "files" and not args.chat:
        ap.error("files works only on a named chat: files --chat <name> [--back N]")
    if args.back and not args.chat:
        ap.error("--back only together with --chat")
    if args.cmd == "seen":
        seen(args)
        return
    try:
        import telethon  # noqa: F401
    except ImportError:
        cli.fail("the personal-account reader needs the telethon package", hint="pip install 'tg-tool[account]'", args=args)
    if args.cmd == "login":
        if cli.dry(args):
            cli.fail("login has no dry run: it signs in and writes the session", hint="run tg-tool account login without --dry-run",
                     code=cli.USAGE, args=args)
        login(args)
    elif args.cmd == "files":
        asyncio.run(files(args))
    else:
        result, b = asyncio.run(run(args))
        finish(args, result, b)


if __name__ == "__main__":
    main()
