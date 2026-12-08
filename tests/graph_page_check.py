#!/usr/bin/env python3
"""Offline check of `tg-tool graph page`: what the page is given, that the file is self-contained and that a hostile
name cannot break out of it, and — when Node is installed — what each view shows. Invented people only.

    python3 tests/graph_page_check.py
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
tmp = Path(tempfile.mkdtemp(prefix="tg-tool-page-check-"))
config = {"state": str(tmp / "state"), "graph_chats": ["Team room", "Second room"]}
os.environ.update(TG_TOOL_ROOT=str(tmp), TG_TOOL_CONF=str(tmp / "conf"), TG_TOOL_CONFIG_JSON=json.dumps(config))
sys.path.insert(0, str(ROOT))
from tg_tool import graph, graph_page  # noqa: E402

FAILS = []


def check(what, cond):
    print(("  ✓ " if cond else "  ✗ ") + what)
    if not cond:
        FAILS.append(what)


OWNER, T0 = 1, 1_700_000_000
HOSTILE = "</script><img src=x onerror=alert(1)> Mallory"


def person(count, first=T0, last=T0 + 50):
    return {"count": count, "first": first, "last": last}


G = {"version": 1, "owner": OWNER, "updated": T0 + 900, "groups_seen": [],
     "people": {"2": {"name": "Anna Example", "username": "anna_ex", "bot": False,
                      "facts": {"contact": True, "phone": "10000000000", "seen": {"kind": "recently", "at": None}}},
                "3": {"name": HOSTILE, "username": None, "bot": False},
                "4": {"name": "Helper", "username": "helper_bot", "bot": True},
                "5": {"name": "Boris Sample", "username": "boris_s", "bot": False},
                "6": {"name": "Clara Sample", "username": None, "bot": False},
                "7": {"name": "Dora Sample", "username": None, "bot": False},
                "8": {"name": "Never Seen", "username": None, "bot": False}},
     "dialogs": {"2": {"last": T0 + 500, "last_from_me": True, "seen_at": T0}, "6": {"last": T0 + 100, "last_from_me": False},
                 "7": {"last": T0 + 300, "last_from_me": False}},
     "chats": {"-10": {"title": "Team room", "messages": 40, "bottom_at": T0, "complete": True, "read_at": T0 + 900,
                       "people": {"2": person(9), "3": person(5), "4": person(20), str(OWNER): person(3)}},
               "-20": {"title": "Second room", "messages": 12, "bottom_at": T0 + 5, "read_at": T0 + 900,
                       "people": {"2": person(2), "5": person(7)}},
               "-30": {"title": "Old room", "messages": 3, "people": {"5": person(1)}}},
     "profiles": {"2": {"about": "Bakes <b>bread</b> to order", "common_chats_count": 2, "asked_at": T0 + 20,
                        "channel": {"id": 900, "title": "Bread daily", "username": "bread_daily", "subscribers": 120}}},
     "common": {"2": {"chats": [{"id": 77, "title": "Team room"}, {"id": 78, "title": "School friends"}], "asked_at": T0 + 9},
                "6": {"chats": [{"id": 78, "title": "School friends", "members": 14, "kind": "group"},
                                {"id": 79, "title": "Only Clara"}], "asked_at": T0 + 9}}}
LINKS = [{"a": 6, "b": 2, "kind": "client of", "basis": "ordered a project", "source": "Team room, 2026-12-01", "by": "assistant", "at": T0},
         {"a": 2, "b": 6, "kind": "mentor of", "basis": None, "source": None, "by": "owner", "at": T0}]

print("What the page is given")
data = graph_page.payload(G, LINKS, ["Team room", "Second room"], now=T0 + 1000)
by_id = {p["id"]: p for p in data["people"]}
check("everyone from a direct chat, a group or a link — and nobody else; the owner is not a person of the graph",
      sorted(by_id) == [2, 3, 4, 5, 6, 7])
check("a person carries the direct chat as collected and the shared groups by title",
      by_id[2]["dialog"] == {"last": T0 + 500, "last_from_me": True} and by_id[3]["dialog"] is None
      and [c["title"] for c in by_id[2]["common"]["chats"]] == ["Team room", "School friends"] and by_id[4]["bot"] is True)
check("a profile that was asked comes over as stored, with the facts that cost nothing; the rest say «not asked»",
      by_id[2]["profile"]["channel"]["title"] == "Bread daily" and by_id[2]["facts"]["contact"] is True
      and by_id[3]["profile"] is None and by_id[3]["facts"] is None)
chats = {c["id"]: c for c in data["chats"]}
check("a group carries who wrote, how often and when, and whether it is still named",
      sorted(chats[-10]["people"]) == [[2, 9, T0, T0 + 50], [3, 5, T0, T0 + 50], [4, 20, T0, T0 + 50]]
      and chats[-10]["complete"] is True and chats[-10]["listed"] and not chats[-30]["listed"])
check("assigned links come over whole, apart from the observed", len(data["links"]) == 2
      and data["links"][0] == {"a": 6, "b": 2, "kind": "client of", "basis": "ordered a project",
                               "source": "Team room, 2026-12-01", "by": "assistant", "at": T0})
check("no field of the page can hold message text: a person is their own profile and nothing they wrote in a chat",
      set(by_id[2]) == {"id", "name", "username", "bot", "dialog", "common", "facts", "profile"}
      and set(chats[-10]) == {"id", "title", "messages", "read_from", "complete", "read_at", "listed", "people"})

photo_dir = Path(tempfile.mkdtemp(prefix="tg-tool-photos-"))
(photo_dir / "2.jpg").write_bytes(b"\xff\xd8fake")
shots = graph_page.photos({"photos": {"2": {"photo_id": 1}, "3": {"error": "NoPhoto"}, "5": {"photo_id": 2}}}, photo_dir)
check("photos ride inside the file as base64: only those fetched and present on disk", list(shots) == ["2"] and shots["2"] == "/9hmYWtl")

print("One file, nothing from outside")
html = graph_page.render(data)
block = re.search(r'<script type="application/json" id="graph-data">(.*?)</script>', html, re.S)
check("a name with a closing script tag in it stays inside the data", block is not None
      and json.loads(block.group(1)) == data and HOSTILE not in html and "<img src=x" not in html)
check("a line separator in a name cannot break the block", " " not in graph_page.embed({"n": "a b"})
      and json.loads(graph_page.embed({"n": "a b<"})) == {"n": "a b<"})
tags = re.findall(r"<(script|link|img|iframe|object|embed|video|audio|source)\b([^>]*)>", html, re.I)
check("the page loads nothing: every script is inline, and there is no link, image or frame",
      all(tag == "script" and "src" not in attrs.lower() for tag, attrs in tags)
      and len(tags) == 1 + len(graph_page.VENDOR) + len(graph_page.SCRIPTS))
check("the browser is told to refuse every request",
      "Content-Security-Policy" in html and "default-src 'none'" in html and "unsafe-eval" not in html)
check("the template's marks are all filled", "{{style}}" not in html.split("<script", 1)[0] and "{{scripts}}" not in html.split("graph-data", 1)[0])
licenses = (graph_page.PAGE / "vendor" / "LICENSES.md").read_text(encoding="utf-8")
check("each library is the published build named in LICENSES.md, byte for byte", all(
    f"{hashlib.sha256((graph_page.PAGE / 'vendor' / name).read_bytes()).hexdigest()}  {name}" in licenses
    for name in graph_page.VENDOR))
check("every file the page is built from is in the package", all(
    any((graph_page.PAGE / name).match(f"*/{pattern}") for pattern in ("page/*.html", "page/*.css", "page/*.js", "page/vendor/*"))
    for name in ("page.html", "page.css", *graph_page.SCRIPTS, *(f"vendor/{v}" for v in graph_page.VENDOR)))
    and '"page/vendor/*"' in (ROOT / "setup.py").read_text(encoding="utf-8"))

print("The command")
graph.DIR = tmp / "state" / "graph"
graph.GRAPH, graph.LINKS = graph.DIR / "graph.json", graph.DIR / "links.json"
args = argparse.Namespace(out=None, no_open=True, dry_run=False, json=False)
try:
    graph_page.cmd_page(args)
    refused = False
except SystemExit as e:
    refused = e.code == 1
check("an empty graph makes no page", refused and not (graph.DIR / "page.html").exists())
graph.save_graph(dict(G))
graph.save_links(LINKS)
opened = []
graph_page.webbrowser.open = lambda url: opened.append(url) or True
args.dry_run = True
graph_page.cmd_page(args)
check("--dry-run writes nothing and opens nothing", not (graph.DIR / "page.html").exists() and not opened)
args.dry_run = False
graph_page.cmd_page(args)
page = graph.DIR / "page.html"
check("--no-open writes the page into the state folder and leaves the browser alone", page.is_file() and not opened
      and "graph-data" in page.read_text(encoding="utf-8"))
check("the page is for the owner's eyes only", os.name == "nt" or (page.stat().st_mode & 0o077) == 0)
args.no_open, args.out = False, str(tmp / "elsewhere" / "circle.html")
graph_page.cmd_page(args)
check("--out writes it elsewhere; without --no-open the browser gets a file address",
      (tmp / "elsewhere" / "circle.html").is_file() and len(opened) == 1 and opened[0].startswith("file://"))

print("What each view shows")
node = shutil.which("node")
if not node:
    print("  skipped: no node")
else:
    script = r"""
const fs = require('fs'), path = require('path')
const [dir, dataFile] = process.argv.slice(1)
new Function(fs.readFileSync(path.join(dir, 'views.js'), 'utf8'))()
const V = globalThis.TG.views
const data = JSON.parse(fs.readFileSync(dataFile, 'utf8'))
const model = V.buildModel(data)
const ids = (nb, kind) => nb.nodes.filter((n) => n.kind === kind).map((n) => n.id).sort()
const edges = (nb, kind) => nb.edges.filter((e) => e.kind === kind).map((e) => e.source + '>' + e.target).sort()
const out = {}
const home = V.getNeighborhood({ type: 'home' }, model, {})
out.home = { center: home.center, layout: home.layout, users: ids(home, 'user'), chats: home.nodes.filter((n) => n.kind === 'chat' && !n.shared).map((n) => n.id).sort(), more: ids(home, 'more'),
  presence: edges(home, 'presence').length, assigned: home.edges.filter((e) => e.kind === 'assigned'), labels: home.nodes.map((n) => n.label) }
out.open = (() => { const nb = V.getNeighborhood({ type: 'home' }, model, { collapseInactive: false }); return { users: ids(nb, 'user'), more: ids(nb, 'more'), presence: edges(nb, 'presence').length } })()
const hidden = V.getNeighborhood({ type: 'home' }, model, { hideNames: true })
out.shared = { nodes: home.nodes.filter((n) => n.shared).map((n) => [n.id, n.label, !!n.inert]), edges: edges(home, 'commonGroup'), hidden: hidden.nodes.filter((n) => n.shared).map((n) => n.label) }
out.lens = ids(V.getNeighborhood({ type: 'home' }, model, { only: new Set([2, 6]), collapseInactive: false }), 'user')
out.bots = ids(V.getNeighborhood({ type: 'home' }, model, { includeBots: true }), 'user')
out.cross = ids(V.getNeighborhood({ type: 'home' }, model, { onlyIntersections: true }), 'user')
out.hidden = hidden.nodes.map((n) => [n.label, n.initials])
const one = V.getNeighborhood({ type: 'home' }, model, { chats: new Set([-20]) })
out.one = { center: one.center, layout: one.layout, users: ids(one, 'user') }
const chat = V.getNeighborhood({ type: 'chat', id: -10 }, model, { maxNodes: 2 })
out.chat = { center: chat.center, users: ids(chat, 'user'), more: chat.nodes.filter((n) => n.kind === 'more').map((n) => [n.label, n.action]), hidden: chat.meta.hiddenCount }
out.chatAll = ids(V.getNeighborhood({ type: 'chat', id: -10 }, model, { maxNodes: 2, collapseInactive: false }), 'user')
const user = V.getNeighborhood({ type: 'user', id: 2 }, model, {})
out.user = { center: user.center, nodes: user.nodes.map((n) => [n.id, n.label, !!n.inert]), common: edges(user, 'commonGroup'), assigned: edges(user, 'assigned') }
const direct = V.getNeighborhood({ type: 'direct' }, model, {})
out.direct = { layout: direct.layout, users: ids(direct, 'user'), edges: direct.edges.length }
const bare = V.buildModel({ people: data.people.filter((p) => p.dialog), chats: [], links: [] })
const start = V.getNeighborhood({ type: 'home' }, bare, {})
out.bare = { center: start.center, layout: start.layout, users: ids(start, 'user') }
const leaves = [1, 2, 3, 4, 5, 6].map((i) => ({ id: 'user:' + i }))
const star = { nodes: [{ id: 'chat:1' }, ...leaves], edges: leaves.map((n) => ({ source: 'chat:1', target: n.id })) }
out.modes = [V.layoutModeFor(home, 'anchored'), V.layoutModeFor(star, 'anchored'), V.layoutModeFor({ nodes: [], edges: [] }, 'clustered')]
out.names = [V.describeCenter({ type: 'user', id: 3 }, model, false), V.describeCenter({ type: 'user', id: 3 }, model, true), V.describeCenter({ type: 'chat', id: -10 }, model, true)]
console.log(JSON.stringify(out))
"""
    data_file = tmp / "data.json"
    data_file.write_text(json.dumps(data), encoding="utf-8")
    run = subprocess.run([node, "-e", script, str(graph_page.PAGE), str(data_file)], capture_output=True, text=True)
    if run.returncode:
        check("the views run under Node: " + run.stderr.strip()[-300:], False)
    else:
        v = json.loads(run.stdout)
        home = v["home"]
        check("the start has no owner: the groups are the anchors, people rest between the ones they wrote in",
              home["center"] == "home" and home["layout"] == "comparison"
              and home["chats"] == ["chat:-10", "chat:-20", "chat:-30"] and home["presence"] == 5)
        check("a person with an assigned link is on the start even without a group; bots are not",
              home["users"] == ["user:2", "user:3", "user:5", "user:6"] and "user:4" in v["bots"])
        check("people known only from a direct chat are one collapsed node", home["more"] == ["group:direct"]
              and "1 from direct chats only" in home["labels"])
        check("with collapsing off they stand on the start themselves, joined to nothing",
              v["open"]["more"] == [] and len(v["open"]["users"]) == len(home["users"]) + 1 and v["open"]["presence"] == home["presence"])
        check("a group shared with two of the shown people is a node joined to both; one person's group and a named group are not",
              v["shared"]["nodes"] == [["shared:78", "School friends", True]]
              and v["shared"]["edges"] == ["shared:78>user:2", "shared:78>user:6"] and v["shared"]["hidden"] == ["Shared group 2"])
        check("a lens draws only the people it names", v["lens"] == ["user:2", "user:6"])
        check("two links between the same two people are one dashed edge with both kinds",
              len(home["assigned"]) == 1 and home["assigned"][0]["label"] == "client of · mentor of")
        check("«only people who join two or more groups» keeps them and the linked", v["cross"] == ["user:2", "user:5", "user:6"])
        check("hidden names: numbers instead of every name and title, and no initials",
              all(re.fullmatch(r"(Person|Group|Shared group) \d+|\d+ from direct chats only", label) and not initials for label, initials in v["hidden"])
              and v["names"] == [HOSTILE, "Person 2", "Group 3"])
        check("a single group is drawn as its own view", v["one"] == {"center": "chat:-20", "layout": "radial", "users": ["user:2", "user:5", "user:6"]})
        check("a group: who wrote, the most active first; the tail is one node that opens",
              v["chat"]["center"] == "chat:-10" and v["chat"]["users"] == ["user:2"] and v["chat"]["hidden"] == 1
              and v["chat"]["more"] == [["+ 1 less active", "expand"]] and v["chatAll"] == ["user:2", "user:3"])
        check("a person: their groups, a shared group that is only a title, the people linked to them",
              v["user"]["center"] == "user:2"
              and [n for n in v["user"]["nodes"] if n[2]] == [["common:2:0", "School friends", True]]
              and {n[0] for n in v["user"]["nodes"]} == {"user:2", "chat:-10", "chat:-20", "common:2:0", "user:6"}
              and v["user"]["common"] == ["common:2:0>user:2"] and len(v["user"]["assigned"]) == 1)
        check("direct chats: everyone with one, joined by assigned links only",
              v["direct"] == {"layout": "spiral", "users": ["user:2", "user:6", "user:7"], "edges": 1})
        check("with no groups collected yet the start is the direct chats themselves",
              v["bare"] == {"center": "direct", "layout": "spiral", "users": ["user:2", "user:6", "user:7"]})
        check("links arrange a view only when enough nodes join two things — not a group with its writers; an empty view keeps its layout",
              v["modes"] == ["clustered", "anchored", "clustered"])

shutil.rmtree(tmp, ignore_errors=True)
print("\nall passed" if not FAILS else f"\nfailed: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
