#!/usr/bin/env python3
"""Offline check of `tg_tool/graph.py`: how a group's history is read in portions, what is counted, the tables, the
assigned links. An invented chat stands in for Telegram; nothing goes to the network.

    python3 tests/graph_check.py
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
tmp = Path(tempfile.mkdtemp(prefix="tg-tool-graph-check-"))
config = {"state": str(tmp / "state"), "graph_chats": ["Team room", "Second room"]}
os.environ.update(TG_TOOL_ROOT=str(tmp), TG_TOOL_CONF=str(tmp / "conf"), TG_TOOL_CONFIG_JSON=json.dumps(config))
sys.path.insert(0, str(ROOT))
from tg_tool import graph  # noqa: E402

FAILS = []


def check(what, cond):
    print(("  ✓ " if cond else "  ✗ ") + what)
    if not cond:
        FAILS.append(what)


OWNER, T0 = 1, 1_700_000_000
PEOPLE = {2: {"name": "Anna Example", "username": "anna_ex"}, 3: {"name": "Boris Example", "username": None},
          4: {"name": "Helper", "username": "helper_bot", "bot": True}, 5: {"name": "Anna Other", "username": "anna_o"}}


class Chat:
    """An invented group: message n was written at T0 + n by one of the people, by the owner, or by nobody (a
    service line or an anonymous admin)."""

    def __init__(self, count):
        self.count, self.calls, self.fail_after = count, 0, None

    def message(self, n):
        sender = [2, 3, OWNER, None, 2, 4][n % 6]
        return {"id": n, "date": T0 + n, "sender": sender, "out": sender == OWNER}

    async def fetch(self, offset, floor):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise RuntimeError("stopped")
        ids = [n for n in range(self.count, 0, -1) if (not offset or n < offset) and n > floor][:graph.PAGE]
        return [self.message(n) for n in ids], ids, PEOPLE


def new_graph():
    g = {"version": 1, "owner": OWNER, "people": {}, "chats": {"-10": {"title": "Team room", "people": {}, "messages": 0}},
         "dialogs": {}, "common": {}, "groups_seen": []}
    return g


def counted(g):
    return sum(p["count"] for p in g["chats"]["-10"]["people"].values())


def expect(count):
    """How many of messages 1..count were written by a person other than the owner."""
    return len([n for n in range(1, count + 1) if n % 6 in (0, 1, 4, 5)])


print("Reading a group in portions")
g, chat = new_graph(), Chat(250)
fresh = asyncio.run(graph.read_chat(g, -10, chat.fetch, 2, 0))
c = g["chats"]["-10"]
check("the first run takes the newest pages and no more than its limit",
      fresh == 200 and chat.calls == 2 and (c["top"], c["bottom"]) == (250, 51) and not c.get("complete"))
check("the owner's own messages and lines without an author are not people",
      str(OWNER) not in c["people"] and set(c["people"]) == {"2", "3", "4"})

chat.count, chat.calls = 280, 0
fresh = asyncio.run(graph.read_chat(g, -10, chat.fetch, 2, 0))
check("the next run takes what is new, then goes deeper, and notices the start of the chat",
      fresh == 80 and chat.calls == 2 and (c["top"], c["bottom"]) == (280, 1) and c.get("complete") is True)
check("every message is counted once", c["messages"] == 280 and counted(g) == expect(280))

chat.calls = 0
fresh = asyncio.run(graph.read_chat(g, -10, chat.fetch, 2, 0))
check("a run with nothing new costs one request and changes nothing", fresh == 0 and chat.calls == 1 and counted(g) == expect(280))

chat.count, chat.calls = 630, 0
fresh = asyncio.run(graph.read_chat(g, -10, chat.fetch, 1, 0))
check("more new messages than the page limit: the gap is closed anyway, nothing is skipped",
      fresh == 350 and chat.calls == 4 and c["top"] == 630 and counted(g) == expect(630))

chat.count, chat.calls, chat.fail_after = 900, 0, 2
before = json.dumps(g["chats"], sort_keys=True)
try:
    asyncio.run(graph.read_chat(g, -10, chat.fetch, 3, 0))
    stopped = False
except RuntimeError:
    stopped = True
check("a stop in the middle of new messages counts none of them and leaves the range as it was",
      stopped and json.dumps(g["chats"], sort_keys=True) == before)
chat.calls, chat.fail_after = 0, None
asyncio.run(graph.read_chat(g, -10, chat.fetch, 3, 0))
check("the run after the stop reads them all", c["top"] == 900 and c["messages"] == 900 and counted(g) == expect(900))

g2, chat2 = new_graph(), Chat(250)
asyncio.run(graph.read_chat(g2, -10, chat2.fetch, 5, T0 + 201))
c2 = g2["chats"]["-10"]
check("nothing older than the cutoff is counted", c2["messages"] == 50 and c2["bottom"] == 201 and not c2.get("complete"))
check("names come with the answers: no request is spent on them",
      g["people"]["2"] == {"name": "Anna Example", "username": "anna_ex", "bot": False} and g["people"]["4"]["bot"])
check("first and last are the dates of the person's messages",
      c["people"]["3"]["first"] == T0 + 1 and c["people"]["3"]["last"] == T0 + 895)

print("Direct chats and the tables")
graph.remember_people(g, {5: PEOPLE[5], 6: {"name": "Deleted", "deleted": True}, 777000: {"name": "Telegram"}})
graph.absorb_dialogs(g, [{"id": 2, "last": T0 + 5000, "last_from_me": True}, {"id": 5, "last": T0 + 10, "last_from_me": False},
                         {"id": 777000, "last": T0}, {"id": OWNER, "last": T0}], now=T0 + 6000)
check("a direct chat is a fact by itself; the owner and Telegram's own account are not people",
      set(g["dialogs"]) == {"2", "5"} and "6" not in g["people"] and "777000" not in g["people"])
g["chats"]["-20"] = {"title": "Second room", "people": {"2": {"count": 3, "first": T0, "last": T0 + 9},
                                                         "3": {"count": 1, "first": T0, "last": T0}}, "messages": 4}
rows = graph.people_rows(g, [])
ids = [r["id"] for r in rows]
check("people: bots are left out; a person from a direct chat only is in the table too", ids == [2, 3, 5])
anna = rows[0]
check("a row carries the direct chat, the groups with counts, the total and the latest date",
      anna["dialog"] == {"last": graph.iso(T0 + 5000), "last_from_me": True} and len(anna["chats"]) == 2
      and anna["messages"] == anna["chats"][0]["count"] + 3 and anna["last"] == graph.iso(T0 + 5000))
check("--chat and --min-chats narrow the table",
      [r["id"] for r in graph.people_rows(g, [], chat="second room")] == [2, 3]
      and [r["id"] for r in graph.people_rows(g, [], min_chats=1)] == [2, 3])
pairs = graph.observed_pairs(g)
check("observed pairs: who wrote in the same groups, at least two by default",
      len(pairs) == 1 and {pairs[0]["a"]["id"], pairs[0]["b"]["id"]} == {2, 3} and pairs[0]["shared"] == 2)
check("resolve: an id, an @username, a unique name",
      graph.resolve(g, "3") == 3 and graph.resolve(g, "@Anna_O") == 5 and graph.resolve(g, "boris") == 3)
try:
    graph.resolve(g, "Anna")
    amb = ""
except LookupError as e:
    amb = str(e)
check("an ambiguous name is refused and the matches are listed with ids", "matches 2 people" in amb and "id 5" in amb)
graph.save_graph(g)
stored = (tmp / "state" / "graph" / "graph.json").read_text(encoding="utf-8")
check("the stored graph holds no message text", '"text"' not in stored and '"message"' not in stored)

print("Profiles")
from types import SimpleNamespace as NS
gp = new_graph()
gp["people"] = {"2": {"name": "A", "username": None, "bot": False}, "3": {"name": "B", "username": None, "bot": False},
                "4": {"name": "Bot", "username": None, "bot": True}}
gp["dialogs"] = {"2": {"last": 10}, "3": {"last": 30}, "4": {"last": 50}}
gp.setdefault("profiles", {})
check("the queue: people with a direct chat, the most recent first, no bots, the limit kept",
      graph.profile_queue(gp, 0) == [3, 2] and graph.profile_queue(gp, 1) == [3])
gp["profiles"]["3"] = {"asked_at": 1}
check("someone already asked is not asked again unless told to",
      graph.profile_queue(gp, 0) == [2] and graph.profile_queue(gp, 0, again=True) == [3, 2])
full = NS(about="Bakes bread", common_chats_count=0, blocked=False, private_forward_name=None, stargifts_count=None,
          note=None, birthday=NS(day=5, month=3, year=None), personal_channel_id=900,
          business_location=NS(address="1 Example St"), business_intro=None,
          business_work_hours=NS(timezone_id="Europe/Paris", weekly_open=[NS(start_minute=540, end_minute=1080)]))
prof = graph._profile(full, [NS(id=900, title="Bread daily", username="bread_daily", participants_count=120)])
check("a profile keeps what the person published: the description, the channel, the business, the birthday",
      prof["about"] == "Bakes bread" and prof["channel"] == {"id": 900, "title": "Bread daily", "username": "bread_daily", "subscribers": 120}
      and prof["business"]["address"] == "1 Example St" and prof["business"]["open"] == [[540, 1080]]
      and prof["birthday"] == {"day": 5, "month": 3, "year": None})
check("zero shared groups is an answer and stays; empty fields are not stored",
      prof["common_chats_count"] == 0 and "note" not in prof and "blocked" not in prof)
graph.remember_people(gp, {2: {"name": "A", "username": None, "bot": False, "facts": {"contact": True, "phone": None}}})
graph.remember_people(gp, {2: {"name": "A", "username": None, "bot": False, "facts": {}}})
check("account facts ride along with the names and survive an answer that carries none",
      gp["people"]["2"]["facts"] == {"contact": True})

print("Commands")
env = {**os.environ, "PYTHONPATH": str(ROOT)}


def run(*args, ok=True):
    r = subprocess.run([sys.executable, "-m", "tg_tool", "graph", *args], env=env, text=True, capture_output=True,
                       encoding="utf-8")
    if ok and r.returncode:
        print(r.stderr)
    return r


r = run("people", "--json", "--top", "2")
data = json.loads(r.stdout)
check("people --json: rows with English keys, --top cuts and the total stays", len(data["people"]) == 2 and data["total"] == 3)
r = run("chats", "--json")
check("chats --json: what was read of each group", [c["title"] for c in json.loads(r.stdout)["chats"]] == ["Team room", "Second room"]
      and json.loads(r.stdout)["chats"][0]["messages_read"] == 900)
r = run("link", "2", "@anna_o", "--dry-run", "--kind", "introduced")
check("link --dry-run writes nothing", r.returncode == 0 and "Would assign" in r.stdout and not (tmp / "state" / "graph" / "links.json").exists())
r = run("link", "Boris", "2", "--kind", "reports to", "--basis", "said so in the planning call",
        "--source", "Team room, 2023-11-15", "--by", "assistant", "--json")
link = json.loads(r.stdout)["link"]
check("link: the kind, the basis, the source pointer and who assigned it",
      (link["a"]["id"], link["b"]["id"], link["kind"], link["by"]) == (3, 2, "reports to", "assistant")
      and link["source"] == "Team room, 2023-11-15")
r = run("link", "Boris", "2", "--kind", "reports to", "--basis", "corrected", "--json")
check("the same link again replaces its basis instead of doubling", json.loads(r.stdout)["replaced"] is True
      and len(json.loads((tmp / "state" / "graph" / "links.json").read_text(encoding="utf-8"))["links"]) == 1)
r = run("links", "--person", "Boris", "--json")
data = json.loads(r.stdout)
check("links --person: the observed layer and the assigned one side by side, never mixed",
      [x["shared"] for x in data["observed"]][:1] == [2] and data["assigned"][0]["basis"] == "corrected"
      and "kind" not in data["observed"][0])
check("the observed graph file is untouched by links", (tmp / "state" / "graph" / "graph.json").read_text(encoding="utf-8") == stored)
r = run("link", "2", "2", "--kind", "x", ok=False)
check("a link of a person to themself is a usage error", r.returncode == 2)
r = run("link", "Anna", "3", "--kind", "x", ok=False)
check("an ambiguous name stops the command and writes nothing", r.returncode == 2 and "matches 2 people" in r.stderr)
r = run("unlink", "2", "Boris", "--json")
check("unlink removes it whichever way the two are named", r.returncode == 0 and len(json.loads(r.stdout)["removed"]) == 1
      and json.loads((tmp / "state" / "graph" / "links.json").read_text(encoding="utf-8"))["links"] == [])
r = run("stats")
check("stats: counts only, not one name", "3 people" in r.stdout and "2 direct chats" in r.stdout
      and "Anna" not in r.stdout and "Boris" not in r.stdout)
empty = {**env, "TG_TOOL_CONFIG_JSON": json.dumps({"state": str(tmp / "empty-state")})}
r = subprocess.run([sys.executable, "-m", "tg_tool", "graph", "people"], env=empty, text=True, capture_output=True, encoding="utf-8")
check("an empty graph says to collect first", r.returncode == 1 and "collect" in r.stderr)

print("Collect, end to end against a stand-in client")
try:
    from telethon import functions, types
except ImportError:
    types = None
    print("  · telethon is not installed — skipped")
if types:
    import argparse
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS
    from tg_tool import account, tg_safe

    NOW = datetime.now(timezone.utc)
    SECRET = "the words of a message must never reach the graph"

    def user(uid, name, **kw):
        return types.User(id=uid, first_name=name, access_hash=uid * 7, **kw)

    def dialog(did, ent, title=None, group=False, out=False):
        return NS(id=did, entity=ent, title=title, is_user=not group, is_group=group, is_channel=False, date=NOW,
                  pinned=False, input_entity=("peer", did), message=NS(id=1, out=out))

    USERS = {2: user(2, "Anna", username="anna_ex"), 3: user(3, "Boris"), 9: user(9, "Robot", bot=True)}
    HISTORY = {-100: [types.Message(id=n, peer_id=types.PeerChat(100), date=NOW, message=SECRET, out=(n % 4 == 0),
                                    from_id=types.PeerUser(OWNER if n % 4 == 0 else (2 if n % 2 else 3)))
                      for n in range(1, 131)],
               -200: [types.Message(id=1, peer_id=types.PeerChat(200), date=NOW, message=SECRET, from_id=types.PeerUser(2))]}
    ASKED = []

    class Client:
        async def connect(self): pass
        async def disconnect(self): pass
        async def get_me(self): return NS(id=OWNER)

        async def get_dialogs(self, limit=100, **kw):
            return [dialog(2, USERS[2], out=True), dialog(9, USERS[9]), dialog(OWNER, user(OWNER, "Me")),
                    dialog(-100, NS(id=100), "Team room", group=True), dialog(-200, NS(id=200), "Not named", group=True),
                    dialog(-300, NS(id=300), "Second room", group=True)]

        async def __call__(self, req):
            assert isinstance(req, functions.messages.GetHistoryRequest), req
            did = req.peer[1]
            ASKED.append(did)
            rows = sorted(HISTORY.get(did, []), key=lambda m: -m.id)
            rows = [m for m in rows if (not req.offset_id or m.id < req.offset_id) and m.id > req.min_id][:req.limit]
            return NS(messages=rows, users=list(USERS.values()), chats=[])

    async def no_pause(self, kind="read"):
        pass
    tg_safe.Budget.pause = no_pause
    tg_safe.STATE = tmp / "tg_state.json"
    account.connect_client = lambda: Client()
    graph.DIR = tmp / "live-state" / "graph"
    graph.GRAPH, graph.LINKS = graph.DIR / "graph.json", graph.DIR / "links.json"
    args = argparse.Namespace(days=365, pages=1, max_calls=50, max_seconds=60, dry_run=True, json=False)
    result = asyncio.run(graph.collect(args))
    check("--dry-run reads and stores nothing", result["direct_chats"] == 1 and not graph.GRAPH.exists())
    args.dry_run, ASKED[:] = False, []
    result = asyncio.run(graph.collect(args))
    live = json.loads(graph.GRAPH.read_text(encoding="utf-8"))
    check("direct chats: the person, not the bot and not the owner; who wrote last comes with the list",
          set(live["dialogs"]) == {"2"} and live["dialogs"]["2"]["last_from_me"] is True)
    check("only the named groups are read; a group that is not named costs no request",
          set(ASKED) == {-100, -300} and set(live["chats"]) == {"-100", "-300"})
    check("the unnamed group is remembered as a candidate by its title only",
          [x["title"] for x in live["groups_seen"] if not x["listed"]] == ["Not named"] and result["candidates"] == 1)
    team = live["chats"]["-100"]
    check("one page per group in this run; the people are those who wrote, with names from the same answer",
          team["messages"] == 100 and set(team["people"]) == {"2", "3"} and live["people"]["2"]["username"] == "anna_ex")
    check("not a word of any message is stored", SECRET not in graph.GRAPH.read_text(encoding="utf-8"))
    result = asyncio.run(graph.collect(args))
    live = json.loads(graph.GRAPH.read_text(encoding="utf-8"))
    check("the second run goes deeper and reaches the start of the chat",
          live["chats"]["-100"]["messages"] == 130 and live["chats"]["-100"]["complete"] is True
          and result["chats"][0]["new_messages"] == 30)

print("\nall passed" if not FAILS else f"\nfailed: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
