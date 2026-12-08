#!/usr/bin/env python3
"""The owner's circle as a graph: people from direct chats and from the groups the owner named — who wrote where,
how often and when. No community is read, and no message text is stored anywhere.

What is observed and what is assigned are two layers that never mix:

- **observed** — written only by `collect` and `common`, from what Telegram returned: a direct chat exists and when it
  was last active; a person wrote in a listed group, how many times, first and last; the groups shared with a person.
  «Wrote in the chat» is the claim, not «is a member»: Telegram gives an ordinary member the history, not the list.
- **assigned** — written by `link`, by the owner or their assistant, by the owner's own principles: a kind, a short
  basis and a pointer to the source (a chat and a date). A pointer, not a quote — keep message text out of it.

    tg-tool graph collect            # direct chats from the dialog list, then the history of the listed groups
    tg-tool graph collect --days 400 --pages 5     # how far back, and how many pages of 100 per group in this run
    tg-tool graph people [--chat NAME] [--min-chats N] [--top N]   # the table of people
    tg-tool graph chats [--candidates]             # the listed groups; the groups seen in the dialog list
    tg-tool graph links [--person WHO] [--min N]   # who shares groups with whom, and every assigned link
    tg-tool graph common WHO         # the groups shared with one person: one request, only when asked
    tg-tool graph common --all [--limit 30]   # the same for everyone whose profile says there are shared groups
    tg-tool graph profiles [--limit 30]   # what each person says about themself: one request per person, in portions
    tg-tool graph photos [--limit 30]     # the small profile photo of each person: one download per person
    tg-tool graph link WHO WHO --kind "client of" --basis "…" --source "Team room, 2026-12-01"
    tg-tool graph unlink WHO WHO [--kind …]
    tg-tool graph stats              # counts and Telegram cooldowns; no names
    tg-tool graph page [--no-open]   # the graph as one page: a single file, opened in the browser (graph_page.py)

WHO is a numeric id, an @username, or a name (unique among the people of the graph). Every command takes `--json`;
`collect`, `common`, `profiles`, `link`, `unlink` and `page` take `--dry-run`. Only `collect`, `common` and `profiles` go to the network, through
the same request budget as `tg-tool account`.

Which groups: `graph_chats: [Title, …]` in the settings (falls back to `work_chats`). Nothing is guessed — a group
that is not named is not read. `collect` remembers the titles of the groups it saw in the dialog list, so
`chats --candidates` can show what could be named.

Cost. The dialog list is one request per 100 dialogs and already carries every direct chat. A group is one request
per 100 messages; each group keeps the range it has read, so the next run takes only what is new and then goes
deeper. People's names come with the same answers — no request is spent on them.

Profiles. `profiles` asks Telegram for the full profile of the people the owner has a direct chat with, the most
recent conversations first, `--limit` people a run, and skips those already asked (`--again` asks anew). It keeps
what the person published about themself and what the owner's own account knows of them: the description, the
personal channel, the business address, hours and intro, the birthday, the phone number when it is visible, the
contact flags, the number of groups shared with the owner. It is the most sensitive part of the graph files.

State: `graph/graph.json` (observed) and `graph/links.json` (assigned) in the state folder, never in git: they hold
the names of people who did not ask to be there.
"""
import argparse
import asyncio
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone

from tg_tool import cli
from tg_tool.paths import SETTINGS, STATE, cfg

GRAPH_CMD = os.environ.get("TG_TOOL_GRAPH_COMMAND") or "tg-tool graph"
DIR = STATE / "graph"
GRAPH, LINKS, PHOTOS = DIR / "graph.json", DIR / "links.json", DIR / "photos"
LISTED = [str(c).strip() for c in (cfg.get("graph_chats") or cfg.get("work_chats") or []) if str(c).strip()]
SERVICE = {777000, 42777}    # Telegram's own accounts: never people
PAGE = 100


# --- storage ------------------------------------------------------------------

def load_graph():
    g = {"version": 1, "owner": None, "people": {}, "chats": {}, "dialogs": {}, "common": {}, "profiles": {},
         "photos": {}, "groups_seen": []}
    try:
        g.update(json.loads(GRAPH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return g


def load_links():
    try:
        data = json.loads(LINKS.read_text(encoding="utf-8"))
        return data.get("links", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []


def _write(target, data):
    DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(DIR, 0o700)
    tmp = target.with_name(target.name + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(tmp, target)


def save_graph(g):
    g["updated"] = int(time.time())
    _write(GRAPH, g)


def save_links(links):
    _write(LINKS, {"version": 1, "links": links})


def iso(ts):
    return datetime.fromtimestamp(ts).isoformat(timespec="minutes") if ts else None


# --- observed: what a run adds (pure, no network) ----------------------------------

def remember_people(g, users):
    """Names from Telegram's own answers. A known person keeps the name until a newer answer carries one."""
    for uid, u in users.items():
        if int(uid) in SERVICE or u.get("deleted"):
            continue
        old = g["people"].get(str(uid), {})
        new = {"name": u.get("name") or old.get("name") or "",
               "username": u.get("username") or old.get("username"),
               "bot": bool(u.get("bot", old.get("bot", False)))}
        facts = {**old.get("facts", {}), **{k: v for k, v in (u.get("facts") or {}).items() if v is not None}}
        if facts:
            new["facts"] = facts                    # what the same answer said about the account: no request spent
        g["people"][str(uid)] = new


def absorb_dialogs(g, rows, now=None):
    """Direct chats from the dialog list: rows of {id, last, last_from_me}. The dialog itself is the fact; its
    history is not read."""
    now = int(now or time.time())
    for r in rows:
        if int(r["id"]) in SERVICE or r["id"] == g.get("owner"):
            continue
        g["dialogs"][str(r["id"])] = {"last": r.get("last"), "last_from_me": bool(r.get("last_from_me")),
                                      "seen_at": now}


def absorb_messages(g, chat_id, messages):
    """Count who wrote in a listed group. messages: {id, date, sender (a user id or None), out}. Only ids outside the
    range already read are counted, so reading a page twice changes nothing. Returns how many were new."""
    c = g["chats"][str(chat_id)]
    top, bottom = c.get("top") or 0, c.get("bottom") or 0
    fresh = 0
    for m in messages:
        if top and bottom and bottom <= m["id"] <= top:
            continue
        fresh += 1
        c["messages"] = c.get("messages", 0) + 1
        uid = m.get("sender")
        if uid is None or m.get("out") or uid == g.get("owner") or int(uid) in SERVICE:
            continue                                   # the owner is in every chat of theirs: not a node
        p = c["people"].setdefault(str(uid), {"count": 0, "first": m["date"], "last": m["date"]})
        p["count"] += 1
        p["first"], p["last"] = min(p["first"], m["date"]), max(p["last"], m["date"])
    ids = [m["id"] for m in messages]
    if ids:
        c["top"] = max(top, max(ids))
        c["bottom"] = min(bottom or min(ids), min(ids))
        dates = [m["date"] for m in messages if m["id"] == c["bottom"]]
        if dates:
            c["bottom_at"] = dates[0]
    return fresh


def plan(chat, pages):
    """What to ask Telegram next for one group, as (offset_id, min_id) steps decided one answer at a time:
    first whatever is newer than the range read, then older than it. Returns a small state machine."""
    return {"phase": "new" if chat.get("top") else "old", "offset": 0 if chat.get("top") else (chat.get("bottom") or 0),
            "floor": chat.get("top") or 0, "left": pages}


def advance(step, chat, answer_ids, cutoff_reached):
    """Move the plan after one answer. Returns False when this group is done for the run."""
    if step["phase"] == "new":                         # catching up is not counted against the page limit:
        closed = len(answer_ids) < PAGE or min(answer_ids) <= step["floor"] + 1
        if not closed:
            step["offset"] = min(answer_ids)           # more new messages than one page: keep closing the gap
            return True                                # the gap is closed whatever the page limit says
        step.update(phase="old", offset=chat.get("bottom") or 0)   # the limit is for going deeper
        return step["left"] > 0 and not chat.get("complete")
    step["left"] -= 1
    if not answer_ids or len(answer_ids) < PAGE:
        chat["complete"] = True                        # the beginning of the chat is reached
        return False
    if cutoff_reached:
        return False
    step["offset"] = min(answer_ids)
    return step["left"] > 0


async def read_chat(g, chat_id, fetch, pages, cutoff):
    """Read one listed group within the run's page limit: first what is newer than the range read, then older than
    it, down to cutoff. fetch(offset_id, min_id) returns (messages, every id of the answer, users). Messages newer
    than the range are counted only when the gap down to it is closed — a stop in the middle must not leave unread
    messages inside the range. Returns how many messages were new."""
    c = g["chats"][str(chat_id)]
    step, fresh, newer = plan(c, pages), 0, []
    while True:
        phase = step["phase"]
        msgs, ids, users = await fetch(step["offset"], step["floor"] if phase == "new" else 0)
        remember_people(g, users)
        old = [m for m in msgs if m["date"] < cutoff] if phase == "old" else []
        if phase == "new":
            newer += msgs
        else:
            fresh += absorb_messages(g, chat_id, [m for m in msgs if m not in old])
        more = advance(step, c, ids, bool(old))
        if phase == "new" and step["phase"] == "old":
            fresh += absorb_messages(g, chat_id, newer)
        if not more:
            return fresh


# --- tables (offline) -----------------------------------------------------------

def who(g, pid):
    p = g["people"].get(str(pid), {})
    return {"id": int(pid), "name": p.get("name") or None, "username": p.get("username")}


def label(p):
    name = p.get("name") or (f"@{p['username']}" if p.get("username") else f"id {p['id']}")
    return f"{name} (@{p['username']})" if p.get("username") and p.get("name") else name


def people_rows(g, links, chat=None, min_chats=0, bots=False):
    per = {}
    for cid, c in g["chats"].items():
        for pid, s in c.get("people", {}).items():
            per.setdefault(pid, []).append({"title": c.get("title"), "count": s["count"], "first": iso(s["first"]),
                                            "last": iso(s["last"]), "_last": s["last"]})
    ids = set(per) | set(g["dialogs"])
    linked = {}
    for ln in links:
        for k in ("a", "b"):
            linked[str(ln[k])] = linked.get(str(ln[k]), 0) + 1
    rows = []
    for pid in ids:
        if g["people"].get(pid, {}).get("bot") and not bots:
            continue
        chats = sorted(per.get(pid, []), key=lambda x: -x["count"])
        if chat and not any((c["title"] or "").lower() == chat.lower() for c in chats):
            continue
        if len(chats) < min_chats:
            continue
        d = g["dialogs"].get(pid)
        last = max([c["_last"] for c in chats] + ([d["last"]] if d and d.get("last") else []), default=None)
        rows.append({**who(g, pid),
                     "dialog": {"last": iso(d.get("last")), "last_from_me": d.get("last_from_me")} if d else None,
                     "chats": [{k: v for k, v in c.items() if k != "_last"} for c in chats],
                     "messages": sum(c["count"] for c in chats), "last": iso(last), "_last": last or 0,
                     "assigned_links": linked.get(pid, 0)})
    rows.sort(key=lambda r: (-len(r["chats"]), -r["_last"]))
    for r in rows:
        del r["_last"]
    return rows


def chat_rows(g):
    rows = []
    for cid, c in g["chats"].items():
        rows.append({"id": int(cid), "title": c.get("title"), "people": len(c.get("people", {})),
                     "messages_read": c.get("messages", 0), "read_from": iso(c.get("bottom_at")),
                     "read_to_start": bool(c.get("complete")), "read_at": iso(c.get("read_at")),
                     "listed": (c.get("title") or "").lower() in {x.lower() for x in LISTED}})
    return sorted(rows, key=lambda r: -r["people"])


def observed_pairs(g, minimum=2, person=None, bots=False):
    """Pairs of people who wrote in the same listed groups — shared groups, not acquaintance."""
    shared = {}
    for c in g["chats"].values():
        ids = sorted(p for p in c.get("people", {}) if bots or not g["people"].get(p, {}).get("bot"))
        if person is not None:
            if str(person) not in ids:
                continue
            pairs = [(str(person), x) for x in ids if x != str(person)]
        else:
            pairs = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]]
        for a, b in pairs:
            shared.setdefault((a, b), []).append(c.get("title"))
    rows = [{"a": who(g, a), "b": who(g, b), "chats": sorted(t), "shared": len(t)}
            for (a, b), t in shared.items() if len(t) >= minimum]
    return sorted(rows, key=lambda r: -r["shared"])


def assigned_rows(g, links, person=None):
    rows = []
    for ln in links:
        if person is not None and str(person) not in (str(ln["a"]), str(ln["b"])):
            continue
        rows.append({"a": who(g, ln["a"]), "b": who(g, ln["b"]), "kind": ln["kind"], "basis": ln.get("basis"),
                     "source": ln.get("source"), "by": ln.get("by"), "at": iso(ln.get("at"))})
    return rows


def resolve(g, text):
    """A person of the graph by id, @username or name. Ambiguity is an error that lists the matches."""
    t = str(text).strip()
    known = set(g["people"]) | set(g["dialogs"]) | {p for c in g["chats"].values() for p in c.get("people", {})}
    if t.lstrip("-").isdigit():
        if t in known:
            return int(t)
        raise LookupError(f"no person with id {t} in the graph")
    if t.startswith("@"):
        hits = [p for p in known if (g["people"].get(p, {}).get("username") or "").lower() == t[1:].lower()]
    else:
        names = {p: (g["people"].get(p, {}).get("name") or "") for p in known}
        hits = [p for p, n in names.items() if n.lower() == t.lower()] or \
               [p for p, n in names.items() if t.lower() in n.lower()]
    if len(hits) == 1:
        return int(hits[0])
    if not hits:
        raise LookupError(f"no person «{t}» in the graph")
    shown = ", ".join(f"{label(who(g, p))} — id {p}" for p in sorted(hits)[:8])
    raise LookupError(f"«{t}» matches {len(hits)} people: {shown}. Pass the id or the @username")


# --- the network: collect, common -----------------------------------------------

def _status(s):
    """When the person was online, as Telegram tells it: an exact time, or only how recently."""
    if s is None:
        return None
    kind = type(s).__name__.replace("UserStatus", "").lower()       # online, offline, recently, lastweek, lastmonth, empty
    at = getattr(s, "was_online", None) or (getattr(s, "expires", None) if kind == "online" else None)
    return {"kind": kind, "at": int(at.timestamp()) if at else None}


def _facts(u):
    """What a User object says besides the name. A «min» user (seen only as an author in a group) carries the
    flags unreliably, so nothing is taken from it."""
    if getattr(u, "min", False):
        return {}
    flag = lambda name: bool(getattr(u, name, False))
    return {"contact": flag("contact"), "mutual_contact": flag("mutual_contact"), "close_friend": flag("close_friend"),
            "phone": getattr(u, "phone", None), "premium": flag("premium"), "verified": flag("verified"),
            "scam": flag("scam"), "fake": flag("fake"), "has_photo": getattr(u, "photo", None) is not None,
            "seen": _status(getattr(u, "status", None)),
            "usernames": [x.username for x in (getattr(u, "usernames", None) or []) if getattr(x, "active", True)] or None}


def _user(u):
    from telethon import utils
    return {"name": utils.get_display_name(u) or "", "username": getattr(u, "username", None),
            "bot": bool(getattr(u, "bot", False)), "deleted": bool(getattr(u, "deleted", False)), "facts": _facts(u)}


def _profile(full, chats):
    """A UserFull as plain data: what the person published and what the owner's account knows of them. Interface
    switches (wallpaper, call settings, gift buttons) are left out — they say nothing about the person."""
    text = lambda x: (getattr(x, "text", x) or None) if x is not None else None
    out = {"about": full.about or None, "common_chats_count": full.common_chats_count,
           "blocked": bool(getattr(full, "blocked", False)),
           "private_forward_name": getattr(full, "private_forward_name", None),
           "gifts": getattr(full, "stargifts_count", None), "note": text(getattr(full, "note", None))}
    bd = getattr(full, "birthday", None)
    if bd:
        out["birthday"] = {"day": bd.day, "month": bd.month, "year": getattr(bd, "year", None)}
    cid = getattr(full, "personal_channel_id", None)
    if cid:
        ch = next((c for c in chats if c.id == cid), None)
        out["channel"] = {"id": cid, "title": getattr(ch, "title", None), "username": getattr(ch, "username", None),
                          "subscribers": getattr(ch, "participants_count", None)}
    loc, hours, intro = (getattr(full, k, None) for k in ("business_location", "business_work_hours", "business_intro"))
    business = {"address": getattr(loc, "address", None) if loc else None,
                "timezone": getattr(hours, "timezone_id", None) if hours else None,
                "open": [[w.start_minute, w.end_minute] for w in hours.weekly_open] if hours else None,
                "intro_title": getattr(intro, "title", None) if intro else None,
                "intro": getattr(intro, "description", None) if intro else None}
    if any(v for v in business.values()):
        out["business"] = business
    return {k: v for k, v in out.items() if v is not None and v is not False and v != ""}


def profile_queue(g, limit, again=False):
    """Who to ask next: people with a direct chat, the most recent conversation first, not asked yet."""
    ids = [p for p in g["dialogs"] if not g["people"].get(p, {}).get("bot") and (again or p not in g["profiles"])]
    ids.sort(key=lambda p: -(g["dialogs"][p].get("last") or 0))
    return [int(p) for p in ids[:limit]] if limit else [int(p) for p in ids]


async def profiles(args, g, queue):
    from telethon import functions, types
    from telethon.errors import RPCError
    from tg_tool import account
    from tg_tool.tg_safe import Budget, Stop
    b = Budget(max_calls=args.max_calls, max_seconds=args.max_seconds)
    result = {"asked": 0, "failed": [], "skipped": [], "stopped": None}
    client = account.connect_client()
    await client.connect()
    try:
        hashes, _ = await _hashes(client, b, args, queue)
        for uid in queue:
            ah = hashes[uid]
            if ah is None:                               # older than --days, or gone from the dialog list
                g["profiles"][str(uid)] = {"error": "NotInDialogs", "asked_at": int(time.time())}
                result["skipped"].append(uid)
                continue
            try:
                r = await b.call(lambda: client(functions.users.GetFullUserRequest(types.InputUser(uid, ah))))
            except Stop as e:
                result["stopped"] = str(e)
                break
            except RPCError as e:                        # this one person cannot be asked; the rest can
                g["profiles"][str(uid)] = {"error": type(e).__name__, "asked_at": int(time.time())}
                result["failed"].append(uid)
                continue
            remember_people(g, {u.id: _user(u) for u in r.users if u.id == uid})
            g["profiles"][str(uid)] = {**_profile(r.full_user, r.chats), "asked_at": int(time.time())}
            result["asked"] += 1
    finally:
        await client.disconnect()
        save_graph(g)                                    # what was asked is already paid for
    result.update(requests=b.report(), waits=b.waits)
    return result


def _message(m):
    from telethon import types, utils
    fid = utils.get_peer_id(m.from_id) if isinstance(m.from_id, types.PeerUser) else None
    return {"id": m.id, "date": int(m.date.timestamp()), "sender": fid, "out": bool(m.out)}


async def collect(args):
    from telethon import functions, types
    from tg_tool import account
    from tg_tool.tg_safe import Budget, Stop
    g, dry = load_graph(), cli.dry(args)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=args.days)
    b = Budget(max_calls=args.max_calls, max_seconds=args.max_seconds)        # exits while the account is cooled down
    result = {"direct_chats": 0, "chats": [], "candidates": 0, "warnings": [], "stopped": None, "dry_run": dry}
    client = account.connect_client()
    await client.connect()
    try:
        me = await b.call(lambda: client.get_me())
        if me is None:
            sys.exit(f"The session is not authorised: run {account.ACCOUNT_CMD} login again")
        g["owner"] = me.id
        dlgs = await account.dialogs(client, b, cutoff, lambda out: False)
        rows, users, groups, wanted = [], {}, [], {}
        listed = {t.lower(): t for t in LISTED}
        for d in dlgs:
            ent = d.entity
            if d.is_user:
                if ent.id == me.id or ent.id in SERVICE or getattr(ent, "bot", False) or getattr(ent, "deleted", False):
                    continue
                users[ent.id] = _user(ent)
                rows.append({"id": ent.id, "last": int(d.date.timestamp()) if d.date else None,
                             "last_from_me": bool(d.message and d.message.out)})
            elif d.is_group:                          # basic groups and supergroups; a channel holds no people
                title = (d.title or "").strip()
                is_listed = title.lower() in listed
                groups.append({"id": d.id, "title": title, "listed": is_listed})
                if is_listed:
                    wanted[title.lower()] = d
        remember_people(g, users)
        absorb_dialogs(g, rows)
        g["groups_seen"] = sorted(groups, key=lambda x: x["title"].lower())
        result["direct_chats"], result["candidates"] = len(rows), len([x for x in groups if not x["listed"]])
        for low, title in listed.items():
            if low not in wanted:
                result["warnings"].append(f"«{title}» is not among the groups of the last {args.days} days")
        try:
            for low, d in wanted.items():
                c = g["chats"].setdefault(str(d.id), {"title": d.title, "people": {}, "messages": 0})
                c["title"] = d.title
                async def fetch(offset, floor, peer=d.input_entity):
                    r = await b.call(lambda: client(functions.messages.GetHistoryRequest(
                        peer=peer, offset_id=offset, offset_date=None, add_offset=0, limit=PAGE,
                        max_id=0, min_id=floor, hash=0)))
                    return ([_message(m) for m in r.messages if isinstance(m, types.Message)],
                            [m.id for m in r.messages], {u.id: _user(u) for u in r.users})
                fresh = await read_chat(g, d.id, fetch, args.pages, cutoff.timestamp())
                c["read_at"] = int(time.time())
                result["chats"].append({"title": d.title, "new_messages": fresh, "people": len(c["people"]),
                                        "read_from": iso(c.get("bottom_at")), "read_to_start": bool(c.get("complete"))})
        except Stop as e:
            result["stopped"] = str(e)
    finally:
        await client.disconnect()
        if not dry:
            save_graph(g)                               # what was read is already paid for: keep it even after a stop
    result["requests"] = b.report()
    return result


def _access_hash(uid):
    """A user's access hash from the session file's entity cache, read-only. None when the session never saw them."""
    from tg_tool import account
    try:
        con = sqlite3.connect(f"file:{account.SESSION_FILE}?mode=ro", uri=True, timeout=10)
        try:
            row = con.execute("select hash from entities where id = ?", (uid,)).fetchone()
        finally:
            con.close()
        return row[0] if row else None
    except sqlite3.Error:
        return None


async def common(args, g, uid):
    from telethon import functions, types
    from tg_tool import account
    from tg_tool.tg_safe import Budget
    b = Budget(max_calls=args.max_calls, max_seconds=args.max_seconds)
    client = account.connect_client()
    await client.connect()
    try:
        ah = _access_hash(uid)
        if ah is None:                                   # not in the session's cache: the dialog list carries it
            dlgs = await account.dialogs(client, b, datetime.now(timezone.utc) - timedelta(days=args.days),
                                         lambda out: not any(d.is_user and d.entity.id == uid for d in out))
            ent = next((d.entity for d in dlgs if d.is_user and d.entity.id == uid), None)
            ah = getattr(ent, "access_hash", None)
        if ah is None:
            cli.fail(f"Telegram cannot be asked about id {uid}: the session has never seen this person closely",
                     hint="it works for people from direct chats and for those the session met before", args=args)
        r = await b.call(lambda: client(functions.messages.GetCommonChatsRequest(
            user_id=types.InputUser(uid, ah), max_id=0, limit=100)))
    finally:
        await client.disconnect()
    return [_chat(c) for c in r.chats]


def _chat(c):
    """A group from Telegram's answer, with everything the answer says about it. The id is the one the dialog
    list uses, so a shared group and a group read by `collect` are recognised as the same."""
    from telethon import utils
    flag = lambda name: bool(getattr(c, name, False))
    date = getattr(c, "date", None)
    out = {"id": utils.get_peer_id(c), "title": getattr(c, "title", None), "username": getattr(c, "username", None),
           "members": getattr(c, "participants_count", None),
           "kind": "supergroup" if flag("megagroup") else "channel" if flag("broadcast") else "group",
           "since": int(date.timestamp()) if date else None,      # a basic group: created; a supergroup: the owner joined
           "creator": flag("creator"), "admin": getattr(c, "admin_rights", None) is not None, "forum": flag("forum"),
           "verified": flag("verified"), "scam": flag("scam") or flag("fake"), "left": flag("left") or flag("deactivated")}
    return {k: v for k, v in out.items() if v is not None and v is not False}


async def _hashes(client, b, args, ids):
    """Access hashes for these people: from the session's cache, else from the dialog list (one request per 100
    dialogs, once). Returns {id: hash or None} and the User objects the dialog list carried."""
    from tg_tool import account
    hashes, users = {uid: _access_hash(uid) for uid in ids}, {}
    if any(h is None for h in hashes.values()):
        dlgs = await account.dialogs(client, b, datetime.now(timezone.utc) - timedelta(days=args.days), lambda out: False)
        for d in dlgs:
            if d.is_user and d.entity.id in hashes:
                users[d.entity.id] = d.entity
                hashes[d.entity.id] = hashes[d.entity.id] or getattr(d.entity, "access_hash", None)
    return hashes, users


def common_queue(g, limit, again=False):
    """Who to ask for shared groups: those whose profile says there are some, the most recent conversation first."""
    ids = [p for p, pr in g["profiles"].items() if pr.get("common_chats_count") and p in g["dialogs"]
           and (again or p not in g["common"])]
    ids.sort(key=lambda p: -(g["dialogs"][p].get("last") or 0))
    return [int(p) for p in (ids[:limit] if limit else ids)]


async def common_all(args, g, queue):
    from telethon import functions, types
    from telethon.errors import RPCError
    from tg_tool import account
    from tg_tool.tg_safe import Budget, Stop
    b = Budget(max_calls=args.max_calls, max_seconds=args.max_seconds)
    result = {"asked": 0, "failed": [], "skipped": [], "stopped": None}
    client = account.connect_client()
    await client.connect()
    try:
        hashes, _ = await _hashes(client, b, args, queue)
        for uid in queue:
            if hashes[uid] is None:
                result["skipped"].append(uid)
                continue
            try:
                r = await b.call(lambda: client(functions.messages.GetCommonChatsRequest(
                    user_id=types.InputUser(uid, hashes[uid]), max_id=0, limit=100)))
            except Stop as e:
                result["stopped"] = str(e)
                break
            except RPCError as e:
                g["common"][str(uid)] = {"chats": [], "error": type(e).__name__, "asked_at": int(time.time())}
                result["failed"].append(uid)
                continue
            g["common"][str(uid)] = {"chats": [_chat(c) for c in r.chats], "asked_at": int(time.time())}
            result["asked"] += 1
    finally:
        await client.disconnect()
        save_graph(g)
    result.update(requests=b.report(), waits=b.waits)
    return result


def photo_queue(g, limit, again=False):
    """Whose photo to fetch: people of direct chats who have one, the most recent conversation first."""
    ids = [p for p in g["dialogs"] if g["people"].get(p, {}).get("facts", {}).get("has_photo")
           and not g["people"].get(p, {}).get("bot") and (again or p not in g["photos"])]
    ids.sort(key=lambda p: -(g["dialogs"][p].get("last") or 0))
    return [int(p) for p in (ids[:limit] if limit else ids)]


async def photos(args, g, queue):
    """The small square of each profile photo, into graph/photos/<id>.jpg. A download is one request to the
    data centre that holds the file; the first one to each centre costs a few more for the key exchange."""
    from telethon.errors import RPCError
    from tg_tool import account
    from tg_tool.tg_safe import Budget, Stop
    b = Budget(max_calls=args.max_calls, max_seconds=args.max_seconds)
    result = {"fetched": 0, "failed": [], "skipped": [], "stopped": None}
    client = account.connect_client()
    await client.connect()
    try:
        dlgs = await account.dialogs(client, b, datetime.now(timezone.utc) - timedelta(days=args.days), lambda out: False)
        users = {d.entity.id: d.entity for d in dlgs if d.is_user}
        PHOTOS.mkdir(parents=True, exist_ok=True)
        os.chmod(PHOTOS, 0o700)
        for uid in queue:
            u = users.get(uid)
            if u is None or getattr(u, "photo", None) is None:
                g["photos"][str(uid)] = {"error": "NoPhoto", "at": int(time.time())}
                result["skipped"].append(uid)
                continue
            try:
                data = await b.call(lambda: client.download_profile_photo(u, file=bytes, download_big=False))
            except Stop as e:
                result["stopped"] = str(e)
                break
            except RPCError as e:
                g["photos"][str(uid)] = {"error": type(e).__name__, "at": int(time.time())}
                result["failed"].append(uid)
                continue
            if not data:
                g["photos"][str(uid)] = {"error": "Empty", "at": int(time.time())}
                result["failed"].append(uid)
                continue
            target = PHOTOS / f"{uid}.jpg"
            target.write_bytes(data)
            os.chmod(target, 0o600)
            g["photos"][str(uid)] = {"photo_id": getattr(u.photo, "photo_id", None), "bytes": len(data), "at": int(time.time()),
                                     "video": bool(getattr(u.photo, "has_video", False)),
                                     "personal": bool(getattr(u.photo, "personal", False))}
            result["fetched"] += 1
    finally:
        await client.disconnect()
        save_graph(g)
    result.update(requests=b.report(), waits=b.waits)
    return result


# --- commands -------------------------------------------------------------------

def need(g, args):
    if not (g["chats"] or g["dialogs"]):
        cli.fail("the graph is empty", hint=f"run {GRAPH_CMD} collect first", args=args)


def person_arg(g, text, args):
    try:
        return resolve(g, text)
    except LookupError as e:
        cli.fail(str(e), hint=f"{GRAPH_CMD} people lists everyone with ids", code=cli.USAGE, args=args)


def cmd_collect(args):
    result = asyncio.run(collect(args))

    def summary(d):
        out = [f"Graph: {d['direct_chats']} direct chats, {len(d['chats'])} groups read"
               + (" (dry run: nothing stored)" if d["dry_run"] else "") + f" · {d['requests']}"]
        out += [f"  {c['title']}: +{c['new_messages']} messages, {c['people']} people, read from {c['read_from'] or '—'}"
                + (" (to the start)" if c["read_to_start"] else "") for c in d["chats"]]
        if not LISTED:
            out.append(f"  no groups are named: add graph_chats: [Title, …] to {SETTINGS}; "
                       f"{GRAPH_CMD} chats --candidates shows the {d['candidates']} groups seen")
        out += [f"  ! {w}" for w in d["warnings"]]
        if d["stopped"]:
            out.append(f"  stopped: {d['stopped']} — the next run continues")
        return "\n".join(out)
    cli.emit(args, result, summary)


def cmd_people(args):
    g, links = load_graph(), load_links()
    need(g, args)
    rows = people_rows(g, links, chat=args.chat, min_chats=args.min_chats, bots=args.bots)
    total = len(rows)
    rows = rows[:args.top] if args.top else rows

    def summary(d):
        out = [f"People: {len(d['people'])} of {d['total']}"]
        for r in d["people"]:
            chats = ", ".join(f"{c['title']} ×{c['count']}" for c in r["chats"][:4]) or "—"
            out.append(f"  {label(r)} · id {r['id']} · direct {'yes' if r['dialog'] else 'no'} · last {r['last'] or '—'}"
                       f" · {chats}" + (f" · assigned links {r['assigned_links']}" if r["assigned_links"] else ""))
        return "\n".join(out)
    cli.emit(args, {"people": rows, "total": total}, summary)


def cmd_chats(args):
    g = load_graph()
    need(g, args)
    if args.candidates:
        rows = [x for x in g.get("groups_seen", []) if not x.get("listed")]
        cli.emit(args, {"candidates": rows}, lambda d: "\n".join(
            [f"Groups seen in the dialog list and not named in graph_chats: {len(d['candidates'])}"]
            + [f"  {x['title']}" for x in d["candidates"]]))
        return
    rows = chat_rows(g)
    cli.emit(args, {"chats": rows}, lambda d: "\n".join(
        [f"Groups in the graph: {len(d['chats'])}"]
        + [f"  {r['title']} · {r['people']} people · {r['messages_read']} messages read from {r['read_from'] or '—'}"
           + (" (to the start)" if r["read_to_start"] else "") + ("" if r["listed"] else " · no longer named")
           for r in d["chats"]]))


def cmd_links(args):
    g, links = load_graph(), load_links()
    need(g, args)
    pid = person_arg(g, args.person, args) if args.person else None
    observed = observed_pairs(g, minimum=1 if pid is not None and args.min is None else (args.min or 2),
                              person=pid, bots=args.bots)
    total = len(observed)
    observed = observed[:args.top] if args.top else observed
    assigned = assigned_rows(g, links, person=pid)

    def summary(d):
        out = [f"Shared groups (observed): {len(d['observed'])} of {d['observed_total']} pairs"]
        out += [f"  {label(r['a'])} — {label(r['b'])} · {r['shared']}: {', '.join(r['chats'])}" for r in d["observed"]]
        out.append(f"Assigned: {len(d['assigned'])}")
        out += [f"  {label(r['a'])} → {label(r['b'])} · {r['kind']}" + (f" · {r['basis']}" if r["basis"] else "")
                + (f" · source: {r['source']}" if r["source"] else "") + f" · by {r['by']}, {r['at']}"
                for r in d["assigned"]]
        return "\n".join(out)
    cli.emit(args, {"observed": observed, "observed_total": total, "assigned": assigned}, summary)


def _portion(args, what, queue_fn, run, done_key):
    """A command that asks Telegram about people in portions: the queue, a dry run, the report."""
    g = load_graph()
    need(g, args)
    queue = queue_fn(g, args.limit, args.again)
    left = len(queue_fn(g, 0, args.again)) - len(queue)
    if cli.dry(args) or not queue:
        result = {done_key: 0, "would_ask": len(queue), "failed": [], "skipped": [], "stopped": None, "requests": None,
                  "waits": 0}
    else:
        result = asyncio.run(run(args, g, queue))
        left += len(queue) - result[done_key] - len(result["failed"]) - len(result["skipped"])
    result.update(left=left, dry_run=cli.dry(args))

    def summary(d):
        if d["dry_run"]:
            return f"Would ask Telegram for {d['would_ask']} {what}, one request each; {d['left']} more after them"
        out = [f"{what.capitalize()}: {d[done_key]} {done_key}" + (f", {len(d['failed'])} refused" if d["failed"] else "")
               + (f", {len(d['skipped'])} skipped" if d["skipped"] else "") + f" · {d['left']} left"
               + (f" · {d['requests']}" if d["requests"] else "")
               + (f" · Telegram asked to wait {d['waits']} times" if d["waits"] else "")]
        if d["stopped"]:
            out.append(f"  stopped: {d['stopped']}")
        return "\n".join(out)
    cli.emit(args, result, summary)


def cmd_photos(args):
    _portion(args, "photos", photo_queue, photos, "fetched")


def cmd_common(args):
    if args.all:
        return _portion(args, "lists of shared groups", common_queue, common_all, "asked")
    g = load_graph()
    need(g, args)
    if len(args.args) != 1:
        cli.fail(f"usage: {GRAPH_CMD} common WHO", code=cli.USAGE, args=args)
    uid = person_arg(g, args.args[0], args)
    chats = asyncio.run(common(args, g, uid))
    if not cli.dry(args):
        g["common"][str(uid)] = {"chats": chats, "asked_at": int(time.time())}
        save_graph(g)
    cli.emit(args, {"person": who(g, uid), "chats": chats, "dry_run": cli.dry(args)}, lambda d: "\n".join(
        [f"Groups shared with {label(d['person'])}: {len(d['chats'])}"] + [f"  {c['title']}" for c in d["chats"]]))


def cmd_profiles(args):
    g = load_graph()
    need(g, args)
    queue = profile_queue(g, args.limit, args.again)
    left = len(profile_queue(g, 0, args.again)) - len(queue)
    if cli.dry(args) or not queue:
        result = {"asked": 0, "would_ask": len(queue), "failed": [], "skipped": [], "stopped": None, "requests": None}
    else:
        result = asyncio.run(profiles(args, g, queue))
        left += len(queue) - result["asked"] - len(result["failed"])
    result.update(left=left, known=len(g["profiles"]), dry_run=cli.dry(args))

    def summary(d):
        if d["dry_run"]:
            return f"Would ask Telegram for {d['would_ask']} profiles, one request each; {d['left']} more after them"
        out = [f"Profiles: {d['asked']} asked" + (f", {len(d['failed'])} refused" if d["failed"] else "")
               + f" · {d['known']} known, {d['left']} left" + (f" · {d['requests']}" if d["requests"] else "")]
        if d["skipped"]:
            out.append(f"  {len(d['skipped'])} skipped: not in the dialog list of the last --days days")
        if d["stopped"]:
            out.append(f"  stopped: {d['stopped']}")
        return "\n".join(out)
    cli.emit(args, result, summary)


def cmd_link(args, remove=False):
    g, links = load_graph(), load_links()
    need(g, args)
    if len(args.args) != 2:
        cli.fail(f"usage: {GRAPH_CMD} {'unlink' if remove else 'link'} WHO WHO" + ("" if remove else " --kind KIND"),
                 code=cli.USAGE, args=args)
    a, b = (person_arg(g, x, args) for x in args.args)
    if a == b:
        cli.fail("a link needs two different people", code=cli.USAGE, args=args)
    if remove:
        gone = [ln for ln in links if {ln["a"], ln["b"]} == {a, b} and (not args.kind or ln["kind"] == args.kind)]
        if not gone:
            cli.fail("no such assigned link", hint=f"{GRAPH_CMD} links --person {a} shows them", args=args)
        if not cli.dry(args):
            save_links([ln for ln in links if ln not in gone])
        cli.emit(args, {"removed": assigned_rows(g, gone), "dry_run": cli.dry(args)},
                 lambda d: f"{'Would remove' if d['dry_run'] else 'Removed'} {len(d['removed'])} assigned link(s).")
        return
    kind = (args.kind or "").strip()
    if not kind:
        cli.fail("a link needs --kind: what the first person is to the second, in the owner's words",
                 code=cli.USAGE, args=args)
    new = {"a": a, "b": b, "kind": kind, "basis": (args.basis or "").strip() or None,
           "source": (args.source or "").strip() or None, "by": (args.by or "owner").strip(), "at": int(time.time())}
    same = [ln for ln in links if ln["a"] == a and ln["b"] == b and ln["kind"] == kind]
    if not cli.dry(args):
        save_links([ln for ln in links if ln not in same] + [new])      # the same link again replaces its basis
    cli.emit(args, {"link": assigned_rows(g, [new])[0], "replaced": bool(same), "dry_run": cli.dry(args)},
             lambda d: f"{'Would assign' if d['dry_run'] else 'Assigned'}: {label(d['link']['a'])} → "
                       f"{label(d['link']['b'])} · {d['link']['kind']}" + (" (replaced)" if d["replaced"] else ""))


def cmd_stats(args):
    from tg_tool import tg_safe
    g, links = load_graph(), load_links()
    people = {p for p in set(g["dialogs"]) | {p for c in g["chats"].values() for p in c.get("people", {})}
              if not g["people"].get(p, {}).get("bot")}
    cool = {k: tg_safe.cooldown_left(k) for k in ("read", "search", "resolve")}
    data = {"people": len(people), "direct_chats": len(g["dialogs"]), "groups": len(g["chats"]),
            "messages_read": sum(c.get("messages", 0) for c in g["chats"].values()),
            "shared_groups_asked": len(g["common"]), "assigned_links": len(links),
            "groups_named": len(LISTED), "updated": iso(g.get("updated")),
            "cooldowns_seconds": {k: v for k, v in cool.items() if v}}
    cli.emit(args, data, lambda d: "\n".join(
        [f"Graph: {d['people']} people · {d['direct_chats']} direct chats · {d['groups']} groups "
         f"({d['messages_read']} messages read, none stored) · {d['assigned_links']} assigned links",
         f"Groups named in the settings: {d['groups_named']} · updated {d['updated'] or 'never'}",
         "Telegram cooldowns: " + (", ".join(f"{k} {tg_safe.fmt_left(v)}" for k, v in d["cooldowns_seconds"].items())
                                  or "none")]))


def build_parser():
    ap = argparse.ArgumentParser(prog=GRAPH_CMD, description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["collect", "people", "chats", "links", "common", "profiles", "photos", "link", "unlink",
                                       "stats", "page"])
    ap.add_argument("args", nargs="*", help="common: WHO; link and unlink: WHO WHO")
    ap.add_argument("--days", type=int, default=365, help="collect: how far back to read (default 365)")
    ap.add_argument("--pages", type=int, default=3, help="collect: pages of 100 messages per group in this run (default 3)")
    ap.add_argument("--max-calls", type=int, default=120, help="collect, common, profiles: the request ceiling of the run")
    ap.add_argument("--max-seconds", type=int, default=420, help="collect, common, profiles: the time ceiling of the run")
    ap.add_argument("--limit", type=int, default=30, help="profiles, photos, common --all: how many people in this run (default 30)")
    ap.add_argument("--again", action="store_true", help="profiles, photos, common --all: ask those already asked too")
    ap.add_argument("--all", action="store_true", help="common: everyone whose profile says there are shared groups")
    ap.add_argument("--chat", help="people: only those who wrote in this group")
    ap.add_argument("--min-chats", type=int, default=0, help="people: who wrote in at least N listed groups")
    ap.add_argument("--person", help="links: one person's shared groups and assigned links")
    ap.add_argument("--min", type=int, default=None, help="links: pairs sharing at least N groups (default 2; 1 with --person)")
    ap.add_argument("--top", type=int, default=0, help="people, links: the first N rows")
    ap.add_argument("--bots", action="store_true", help="people, links: keep bots")
    ap.add_argument("--candidates", action="store_true", help="chats: the groups seen in the dialog list and not named")
    ap.add_argument("--kind", help="link: what the first person is to the second; unlink: only this kind")
    ap.add_argument("--basis", help="link: why, in a few words — not a quote of a message")
    ap.add_argument("--source", help='link: where it comes from — a chat and a date, for example "Team room, 2026-12-01"')
    ap.add_argument("--by", help="link: who assigns it (default: owner; an assistant passes its own name)")
    ap.add_argument("--out", help="page: where to write the file (default: graph/page.html in the state folder)")
    ap.add_argument("--no-open", action="store_true", help="page: write the file and do not open the browser")
    cli.add_common(ap, writes=True)
    return ap


def main():
    args = build_parser().parse_intermixed_args()
    if args.cmd in ("collect", "common", "profiles", "photos"):
        try:
            import telethon  # noqa: F401
        except ImportError:
            cli.fail("reading the account needs the telethon package", hint="pip install 'tg-tool[account]'", args=args)
    if args.cmd == "page":
        from tg_tool import graph_page
        return graph_page.cmd_page(args)
    {"collect": cmd_collect, "people": cmd_people, "chats": cmd_chats, "links": cmd_links, "common": cmd_common,
     "profiles": cmd_profiles, "photos": cmd_photos, "link": cmd_link, "unlink": lambda a: cmd_link(a, remove=True), "stats": cmd_stats}[args.cmd](args)


if __name__ == "__main__":
    main()
