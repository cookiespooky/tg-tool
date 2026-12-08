#!/usr/bin/env python3
"""The graph as one page: `tg-tool graph page` writes a single HTML file into the state folder and opens it.

The file carries everything — the data, the page's code and the drawing libraries — so it opens from the disk with
no server, no build step and no request to any address (its Content-Security-Policy forbids them all). It is
read-only: the page changes nothing in the graph.

    tg-tool graph page                 # write graph/page.html in the state folder and open it in the browser
    tg-tool graph page --no-open       # only write it (an assistant on a machine with no screen)
    tg-tool graph page --out FILE      # somewhere else

The page holds what the graph files hold: names, dates and counts of people who did not ask to be there, their
profiles when `graph profiles` asked for them, and no message text. Keep it where the graph files are kept — out of git and off shared disks. Its «Hide names» switch
replaces every name and title with a number on screen; the file itself still contains them.
"""
import base64
import json
import os
import time
import webbrowser
from pathlib import Path

from tg_tool import cli

PAGE = Path(__file__).resolve().parent / "page"
# Order matters: each library finds the ones before it as globals (`graphology`, `Sigma`, `d3`).
VENDOR = ("graphology.umd.min.js", "sigma.min.js", "d3-dispatch.min.js", "d3-quadtree.min.js", "d3-timer.min.js",
          "d3-force.min.js")
SCRIPTS = ("theme.js", "views.js", "canvas.js", "app.js")


def photos(g, folder):
    """The small profile photos `graph photos` fetched, as base64 by person id — inside the file like everything."""
    out = {}
    for pid, meta in (g.get("photos") or {}).items():
        path = Path(folder) / f"{pid}.jpg"
        if not meta.get("error") and path.is_file():
            out[pid] = base64.b64encode(path.read_bytes()).decode("ascii")
    return out


def payload(g, links, listed=(), now=None):
    """What the page is given: the two graph files joined, with nothing added. Timestamps stay unix seconds — the
    page formats them in the reader's own time zone."""
    listed = {t.lower() for t in listed}
    ids = set(g["dialogs"]) | set(g["common"])
    for c in g["chats"].values():
        ids |= set(c.get("people", {}))
    for ln in links:
        ids |= {str(ln["a"]), str(ln["b"])}
    ids.discard(str(g.get("owner")))                    # the owner is in every chat of theirs: not a node
    people = []
    for pid in sorted(ids, key=int):
        p, d, common = g["people"].get(pid, {}), g["dialogs"].get(pid), g["common"].get(pid)
        people.append({
            "id": int(pid), "name": p.get("name") or "", "username": p.get("username"), "bot": bool(p.get("bot")),
            "dialog": {"last": d.get("last"), "last_from_me": bool(d.get("last_from_me"))} if d else None,
            "common": {"chats": [{"id": c.get("id"), "title": c.get("title") or "", "members": c.get("members"),
                                  "kind": c.get("kind")} for c in common.get("chats", [])],
                       "asked_at": common.get("asked_at")} if common else None,
            # Asked with `graph profiles`; None — not asked yet. `facts` came free with other answers.
            "facts": p.get("facts") or None, "profile": g.get("profiles", {}).get(pid)})
    chats = [{"id": int(cid), "title": c.get("title") or "", "messages": c.get("messages", 0),
              "read_from": c.get("bottom_at"), "complete": bool(c.get("complete")), "read_at": c.get("read_at"),
              "listed": (c.get("title") or "").lower() in listed,
              "people": [[int(pid), s["count"], s["first"], s["last"]] for pid, s in c.get("people", {}).items()
                         if pid != str(g.get("owner"))]}
             for cid, c in g["chats"].items()]
    return {"version": 1, "generated": int(now or time.time()), "updated": g.get("updated"), "people": people,
            "chats": chats,
            "links": [{"a": int(ln["a"]), "b": int(ln["b"]), "kind": ln["kind"], "basis": ln.get("basis"),
                       "source": ln.get("source"), "by": ln.get("by"), "at": ln.get("at")} for ln in links]}


def embed(data):
    """JSON for a <script type="application/json"> block. A name is somebody else's input: «</script>» in it must
    not end the block, so every «<» leaves as an escape that JSON reads back as the same character."""
    return (json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _script(path):
    text = path.read_text(encoding="utf-8")
    if "</script" in text.lower():
        raise ValueError(f"{path.name} holds a closing script tag and cannot be inlined")
    return f"<script>\n{text}\n</script>"


def render(data):
    """The whole page as one string."""
    scripts = [_script(PAGE / "vendor" / name) for name in VENDOR] + [_script(PAGE / name) for name in SCRIPTS]
    out = (PAGE / "page.html").read_text(encoding="utf-8")
    for key, value in (("{{style}}", (PAGE / "page.css").read_text(encoding="utf-8")),
                       ("{{scripts}}", "\n".join(scripts)), ("{{data}}", embed(data))):
        head, mark, tail = out.partition(key)           # the data goes in last, and is never searched for a mark
        out = head + value + tail if mark else out
    return out


def write(target, html):
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    tmp.write_text(html, encoding="utf-8", newline="\n")
    os.chmod(tmp, 0o600)                                # names of people: the owner's eyes only
    os.replace(tmp, target)


def cmd_page(args):
    from tg_tool import graph
    g, links = graph.load_graph(), graph.load_links()
    graph.need(g, args)
    target = Path(os.path.expanduser(args.out)).resolve() if args.out else graph.DIR / "page.html"
    data = payload(g, links, graph.LISTED)
    data["photos"] = photos(g, graph.PHOTOS)
    html = render(data)
    dry = cli.dry(args)
    opened = False
    if not dry:
        write(target, html)
        if not args.no_open:
            try:
                opened = bool(webbrowser.open(target.as_uri()))
            except webbrowser.Error:
                opened = False
    result = {"page": str(target), "people": len(data["people"]), "groups": len(data["chats"]),
              "assigned_links": len(data["links"]), "photos": len(data["photos"]), "bytes": len(html.encode("utf-8")), "opened": opened,
              "dry_run": dry}

    def summary(d):
        head = f"{'Would write' if d['dry_run'] else 'Wrote'} {d['page']} — {d['people']} people, {d['groups']} groups, " \
               f"{d['assigned_links']} assigned links, {d['bytes'] // 1024} KB"
        if d["dry_run"]:
            return head
        tail = "opened in the browser" if d["opened"] else "open it in a browser: it works from the file, with no network"
        return f"{head}\n  {tail}\n  it holds names: keep it out of git and off shared disks, like the graph files"
    cli.emit(args, result, summary)
