#!/usr/bin/env python3
"""The intake bot's items as notes, written only by the storage's own templates — plain `tg-tool bot pull` in a storage
that sets `bot_notes` in tg-tool.yaml. Without that key plain `pull` is `pull --json` (items in STATE for the model).

    bot_notes: templates      # in tg-tool.yaml: the folder of the bot's note templates

The code adds no word of its own: every word, heading, property name and file name comes from that folder.

- `forward.md` — one forward (everything the owner sent the bot with gaps up to BATCH_GAP seconds) when it holds
  forwarded messages; the owner's own text in it is the `task` field (the comment on what was forwarded).
- `own.md` — the same action with nothing forwarded: what the owner wrote to the bot.
- `group.md` — a group's messages, one note per group and run.
- `payment.md` — a payment event, one note per event. The bot makes none: a program of your own may put
  `{"kind": "payment", "received": <time>, "source": …, "event": {…}, "raw": {…}}` into the inbox the same way.
- `profile.md` — a Telegram profile, one note per person: found again, in the folder `file.profile` leads to, by
  the property the template fills with `{{tg_id}}`; a new profile updates the fields, an empty answer keeps the known value, `seen_in` accumulates, and
  `person` (set by the review) is kept.
- `parts.json` — named small templates: the note file names (`file.<kind>`, a path from the storage root), a person
  (`person`), a forward's author and place (`author.<type>`, `place.<type>`, `type` from Telegram's
  `forward_origin`), a message line (`line.forward`, `line.group`), a file (`file.saved`, `file.not_stored`,
  `file.missing`), the payment title (`payment.title.<event>`, `payment.title.free`, `payment.title`), a profile's
  title, birth date and refusal (`profile.title`, `profile.birthdate`, `profile.getchat`), and `untitled` — the
  name part when a title cleans to nothing. A missing part renders empty; a missing note template is an error.

Templates: `{{field}}`; `{{field|json}}` (a JSON string; a list as a JSON array of strings), `{{field|date:%Y-%m-%d}}`
(a Unix time through strftime), `{{field|safe:60}}` (fit for a file name, at most 60 characters; empty → the part
`untitled`), filters chain left to right; `{{field|join:, }}` (a list joined; `\n` in the separator is a
newline); `{{?field}}…{{/field}}` renders once when the field is not empty, `{{^field}}…{{/field}}` when it is,
`{{#field}}…{{/field}}` over each item of a list (`{{.}}` is a plain item; an object's keys are fields). A section tag alone on its line takes the line with it.
An unknown field is an error naming the template.

Fields — every note: `at` (Unix time of the first message, or of receipt), `files` (the storage folder for files).
`forward`: `authors` (list), `places` (list), `written` (time of the earliest original), `count`, `task`,
`task_files` (list), `has_task` (a task or its files), `lines` (list of rendered `line.forward`), `metadata` (Telegram's messages as JSON). `own`:
`title` (its first line), `pieces` (list of texts and files). `group`: `chat`, `count`, `lines` (`line.group`),
`metadata`. `payment`: `event`, `title`, `product`, `amount` (with currency), `currency`, `buyer`, `status`,
`reason`, `contract`, `provider_time`, `source`, `event_json`. `profile`: `tg_id`, `name`, `username`, `bio`,
`personal_channel`, `birthdate`, `business_intro`, `person`, `seen_in` (list), `first_seen` (the kept value),
`received`, `getchat`, `title`. Line parts get `at`, `author` / `from`, `forwarded_from`, `content`; file parts —
`path`, `kind`, `name`, `reason`.
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from tg_tool import cli  # noqa: E402
from tg_tool.paths import BOT_CMD, ROOT, SETTINGS, cfg, path  # noqa: E402

KINDS = ("forward", "own", "group", "payment", "profile")


class TemplateError(Exception):
    pass


# --- the template language --------------------------------------------------

TAG = re.compile(r"\{\{([#^?/]?)\s*([\w.]+)((?:\|[^}]*)?)\s*\}\}")
STANDALONE = re.compile(r"^[ \t]*(\{\{[#^?/][^}]*\}\})[ \t]*\n", re.M)


def empty(v):
    return v is None or v == "" or v == [] or v is False


def _lookup(stack, name, where):
    for ctx in reversed(stack):
        if isinstance(ctx, dict) and name in ctx:
            return ctx[name]
    raise TemplateError(f"{where}: unknown field {{{{{name}}}}}")


class Renderer:
    def __init__(self, parts):
        self.parts = parts

    def safe(self, s, n):
        s = re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', " ", str(s or "").strip())
        return re.sub(r"\s+", " ", s)[:n].strip(" .") or self.part("untitled", {})

    def apply(self, v, filters, where):
        for f in filters:
            name, _, arg = f.partition(":")
            if name == "json":
                v = "[" + ", ".join(json.dumps(str(x), ensure_ascii=False) for x in v) + "]" if isinstance(v, list) \
                    else json.dumps("" if v is None else str(v), ensure_ascii=False)
            elif name == "date":
                v = datetime.fromtimestamp(v).strftime(arg) if v else ""
            elif name == "join":
                v = arg.replace("\\n", "\n").join(str(x) for x in v) if isinstance(v, list) else v
            elif name == "safe":
                v = self.safe(v, int(arg or 60))
            else:
                raise TemplateError(f"{where}: unknown filter {name}")
        return v

    def render(self, template, fields, where):
        return self._render(STANDALONE.sub(r"\1", template), [fields], where)

    def _render(self, t, stack, where):
        out, pos = [], 0
        while True:
            m = TAG.search(t, pos)
            if not m:
                out.append(t[pos:])
                return "".join(out)
            out.append(t[pos:m.start()])
            kind, name, filt = m.group(1), m.group(2), m.group(3)
            if kind == "/":
                raise TemplateError(f"{where}: {{{{/{name}}}}} without an opening tag")
            if not kind:
                v = _lookup(stack, name, where)
                v = self.apply(v, [x for x in filt.split("|") if x], where)
                out.append("" if v is None else str(v))
                pos = m.end()
                continue
            inner, pos = self._section(t, m, name, where)
            v = _lookup(stack, name, where)
            if kind == "^":
                if empty(v):
                    out.append(self._render(inner, stack, where))
            elif kind == "?":
                if not empty(v):
                    out.append(self._render(inner, stack, where))
            elif isinstance(v, list):
                for item in v:
                    out.append(self._render(inner, stack + [item if isinstance(item, dict) else {".": item}], where))
            elif not empty(v):
                out.append(self._render(inner, stack, where))

    @staticmethod
    def _section(t, m, name, where):
        depth, pos = 1, m.end()
        for x in TAG.finditer(t, pos):
            if x.group(2) != name or not x.group(1):
                continue
            depth += -1 if x.group(1) == "/" else 1
            if depth == 0:
                return t[m.end():x.start()], x.end()
        raise TemplateError(f"{where}: {{{{{m.group(1)}{name}}}}} is not closed")

    def part(self, name, fields):
        t = self.parts.get(name)
        return "" if t is None else self.render(t, fields, f"parts.json {name}")


# --- the notes -----------------------------------------------------------------

def load_templates(folder):
    if not folder.is_dir():
        raise TemplateError(f"no folder {folder}")
    try:
        parts = json.loads((folder / "parts.json").read_text(encoding="utf-8")) if (folder / "parts.json").is_file() else {}
    except ValueError as e:
        raise TemplateError(f"parts.json is not JSON: {e}")
    if not isinstance(parts, dict):
        raise TemplateError("parts.json must be one JSON object")
    notes = {}
    for k in KINDS:
        p = folder / f"{k}.md"
        if p.is_file():
            notes[k] = p.read_text(encoding="utf-8")
    return notes, {str(k): str(v) for k, v in parts.items()}


class Writer:
    def __init__(self, folder, blobs, decrypt, dry=False):
        self.notes, parts = load_templates(folder)
        self.r = Renderer(parts)
        self.blobs, self.decrypt, self.dry = blobs, decrypt, dry
        self.files = path("bot_files", cfg.get("tg_files") or cfg.get("mail_files") or "inbox/files")
        self.planned = set()

    def note(self, kind, fields):
        if kind not in self.notes:
            raise TemplateError(f"no template {kind}.md")
        return self.r.render(self.notes[kind], fields, f"{kind}.md")

    def target(self, kind, fields):
        name = self.r.part(f"file.{kind}", fields).strip()
        if not name:
            raise TemplateError(f"parts.json has no file.{kind}: where its notes go")
        p = (ROOT / name).resolve()
        if ROOT.resolve() not in p.parents:
            raise TemplateError(f"file.{kind} leads outside the storage: {name}")
        return p

    def fresh(self, p):
        """A name not taken yet: notes already in the storage are never overwritten."""
        q, i = p, 2
        while q.exists() or q in self.planned:
            q = p.with_name(f"{p.stem} {i}{p.suffix}")
            i += 1
        self.planned.add(q)
        return q

    def write(self, p, text):
        if not self.dry:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline='\n')
        return p

    # a person, a forward's origin, a file

    def person(self, u):
        if not u:
            return self.r.part("person", {"name": "", "username": ""})
        name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x) or u.get("title") or ""
        return self.r.part("person", {"name": name, "username": u.get("username") or ""})

    def origin(self, m):
        """(author, place, time) of a forwarded message; None when it is not a forward."""
        o = m.get("forward_origin")
        if not o:
            return None
        t = o.get("type") or "other"
        chat = o.get("sender_chat") if t == "chat" else o.get("chat") if t == "channel" else None
        f = {"user": self.person(o.get("sender_user")) if t == "user" else "", "name": o.get("sender_user_name") or "",
             "signature": o.get("author_signature") or "", "chat": self.person(chat or {}) if t in ("chat", "channel") else ""}
        key = t if f"author.{t}" in self.r.parts else "other"
        return self.r.part(f"author.{key}", f), self.r.part(f"place.{key}", f), o.get("date")

    def file(self, item):
        f = item.get("file")
        if not f:
            return ""
        base = {"kind": f.get("kind") or "", "name": f.get("name") or "", "path": "", "reason": f.get("skipped") or ""}
        if not f.get("stored"):
            return self.r.part("file.not_stored", base)
        data = self.blobs.get(f["stored"])
        if data is None:
            return self.r.part("file.missing", base)
        m = item["message"]
        name = f"{datetime.fromtimestamp(m.get('date', time.time())):%Y-%m-%d}_{m.get('message_id')}_{self.r.safe(f['name'], 120)}"
        target = self.files / name
        if not self.dry:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.decrypt(data))
        return self.r.part("file.saved", {**base, "path": target.relative_to(ROOT).as_posix()})

    @staticmethod
    def content(text, file):
        return " ".join(x for x in (text.replace("\n", "\n  "), file) if x)

    @staticmethod
    def metadata(items):
        return json.dumps([i["message"] for i in items], ensure_ascii=False, indent=1)

    # one note per action, group, event, person

    def forward(self, batch, text_of):
        fwd = [i for i in batch if self.origin(i["message"])]
        own = [i for i in batch if not self.origin(i["message"])]
        at = batch[0]["message"].get("date", int(time.time()))
        if not fwd:
            pieces, title = [], ""
            for i in own:
                t, f = text_of(i["message"]), self.file(i)
                title = title or t
                pieces += [x for x in (t, f) if x]
            fields = {"at": at, "files": self.files.relative_to(ROOT).as_posix(),
                      "title": title.splitlines()[0] if title else "", "pieces": pieces}
            return self.write(self.fresh(self.target("own", fields)), self.note("own", fields))
        authors, places, dates, lines = [], [], [], []
        for i in fwd:
            a, place, d = self.origin(i["message"])
            if a not in authors:
                authors.append(a)
            if place and place not in places:
                places.append(place)
            dates.append(d)
            lines.append(self.r.part("line.forward", {"at": d, "author": a,
                                                      "content": self.content(text_of(i["message"]), self.file(i))}))
        task = "\n\n".join(x for x in (text_of(i["message"]) for i in own) if x)
        task_files = [self.file(i) for i in own if i.get("file")]
        fields = {"at": at, "files": self.files.relative_to(ROOT).as_posix(), "authors": authors, "places": places,
                  "written": min((d for d in dates if d), default=None), "count": len(fwd), "task": task,
                  "task_files": task_files, "has_task": bool(task or task_files), "lines": lines, "metadata": self.metadata(batch)}
        return self.write(self.fresh(self.target("forward", fields)), self.note("forward", fields))

    def group(self, title, items, text_of):
        at = items[0]["message"].get("date", int(time.time()))
        lines = []
        for i in items:
            m = i["message"]
            o = self.origin(m)
            lines.append(self.r.part("line.group", {"at": m.get("date"), "from": self.person(m.get("from")),
                                                    "forwarded_from": o[0] if o else "",
                                                    "content": self.content(text_of(m), self.file(i))}))
        fields = {"at": at, "files": self.files.relative_to(ROOT).as_posix(), "chat": title, "count": len(items),
                  "lines": lines, "metadata": self.metadata(items)}
        return self.write(self.fresh(self.target("group", fields)), self.note("group", fields))

    def payment(self, item):
        e = item.get("event") or {}
        ev = e.get("event") or ""
        free = ev == "payment.success" and not e.get("amount")
        title = self.r.part("payment.title.free" if free and "payment.title.free" in self.r.parts else
                            f"payment.title.{ev}" if f"payment.title.{ev}" in self.r.parts else "payment.title", {})
        amount = f"{e.get('amount')} {e.get('currency') or ''}".strip() if e.get("amount") is not None else ""
        fields = {"at": item["received"], "files": self.files.relative_to(ROOT).as_posix(), "event": ev,
                  "title": title, "product": e.get("product") or "", "amount": amount, "currency": e.get("currency") or "",
                  "buyer": e.get("email") or "", "status": e.get("status") or "",
                  "reason": e.get("error") or e.get("reason") or "", "contract": e.get("id") or "",
                  "provider_time": e.get("at") or "", "source": item.get("source") or "",
                  "event_json": json.dumps(item.get("raw", {}), ensure_ascii=False, indent=1)}
        return self.write(self.fresh(self.target("payment", fields)), self.note("payment", fields))

    FIELDS = ("name", "username", "bio", "personal_channel", "birthdate", "business_intro", "person", "first_seen",
              "getchat")

    def profile_keys(self):
        """Which property of a profile note holds which field: read from the template's own frontmatter."""
        t = self.notes.get("profile", "")
        head = t.split("---", 2)[1] if t.startswith("---") else ""
        out = {}
        for line in head.splitlines():
            m = re.match(r"^(?:\{\{[#^?][^}]*\}\})*([\w-]+):\s*.*?\{\{(\w+)", line)
            if m and m.group(2) not in out:
                out[m.group(2)] = m.group(1)
        return out

    def profile(self, item, read_front):
        u, c = item["user"], item.get("chat") or {}
        tid = str(u["id"])
        keys = self.profile_keys()
        if "tg_id" not in keys:
            raise TemplateError("profile.md: no property holds {{tg_id}}, so a person's note cannot be found again")
        folder = self.target("profile", {**{k: "" for k in self.FIELDS}, "tg_id": tid, "title": tid, "seen_in": [],
                                         "received": item["received"], "files": ""}).parent
        old, found = {}, None
        for p in sorted(folder.glob("*.md")) if folder.is_dir() else []:
            try:
                f = read_front(p)
            except (OSError, IndexError):
                continue
            if f.get(keys["tg_id"]) == tid:
                old, found = {k: f.get(prop) for k, prop in keys.items()}, p
                break
        pc, bd = c.get("personal_chat") or {}, c.get("birthdate") or {}
        name = " ".join(x for x in (c.get("first_name") or u.get("first_name"), c.get("last_name") or u.get("last_name")) if x)
        new = {
            "tg_id": tid, "name": name, "username": c.get("username") or u.get("username") or "",
            "bio": c.get("bio") or "",
            "personal_channel": ((f"@{pc['username']}" if pc.get("username") else pc.get("title")) if pc else "") or "",
            "birthdate": self.r.part("profile.birthdate", {
                "day": f"{bd['day']:02d}" if bd.get("day") else "", "month": f"{bd['month']:02d}" if bd.get("month") else "",
                "year": str(bd["year"]) if bd.get("year") else ""}) if bd else "",
            "business_intro": (c.get("business_intro") or {}).get("title") or "",
            "person": old.get("person") or "",
            "seen_in": sorted(set(old.get("seen_in") or []) | ({item["seen_in"]} if item.get("seen_in") else set())),
            "first_seen": old.get("first_seen") or "", "received": item["received"],
            "getchat": self.r.part("profile.getchat", {"error": c["error"]}) if c.get("error") else "",
        }
        for k in ("bio", "personal_channel", "birthdate", "business_intro", "username"):
            if not new[k] and old.get(k):                    # a refusal or an empty answer keeps what is known
                new[k] = old[k]
        new["title"] = self.r.part("profile.title", new)
        new["files"] = self.files.relative_to(ROOT).as_posix()
        p = found or self.fresh(self.target("profile", new))
        if found:
            self.planned.add(found)
        return self.write(p, self.note("profile", new))


def write_notes(items, blobs, decrypt, text_of, read_front, batch_gap, dry=False):
    """Notes for decrypted items. Returns (notes, profiles, done items)."""
    w = Writer(path("bot_notes", "templates"), blobs, decrypt, dry=dry)
    profs = [i for i in items if i["kind"] == "profile"]
    pays = [i for i in items if i["kind"] == "payment"]
    msgs = sorted((i for i in items if i["kind"] not in ("profile", "payment")),
                  key=lambda i: (i["message"].get("date", 0), i["update_id"]))
    made, done, batch = [], [], []
    for i in [i for i in msgs if i["kind"] == "private"] + [None]:
        if batch and (i is None or i["message"].get("date", 0) - batch[-1]["message"].get("date", 0) > batch_gap):
            made.append(w.forward(batch, text_of))
            done += batch
            batch = []
        if i is not None:
            batch.append(i)
    groups = {}
    for i in msgs:
        if i["kind"] == "group":
            groups.setdefault(i["message"]["chat"].get("title") or str(i["message"]["chat"]["id"]), []).append(i)
    for title, its in groups.items():
        made.append(w.group(title, its, text_of))
        done += its
    for i in sorted(pays, key=lambda i: i["received"]):
        made.append(w.payment(i))
        done.append(i)
    seen = [w.profile(i, read_front) for i in sorted(profs, key=lambda i: i["received"])]
    return made, sorted(set(seen)), done + profs


def pull_notes(a, bp):
    """Plain `tg-tool bot pull` with `bot_notes`: take the items, write notes, delete from the server what is written."""
    if not bp.plaintext() and not bp.KEY.is_file():
        cli.fail(f"no private key {bp.KEY}: the bot's items cannot be read without it",
                 hint=f"{BOT_CMD} keys creates a pair; the bot must then be deployed with that certificate", args=a)
    folder = path("bot_notes", "templates")
    try:
        load_templates(folder)
    except TemplateError as e:
        cli.fail(f"bot_notes: {e}", hint=f"bot_notes in {SETTINGS} names the folder of the bot's note templates "
                 "(tg_tool/bot/notes.py lists them)", code=cli.USAGE, args=a)
    try:
        blobs = bp.fetch()
    except SystemExit as e:
        cli.fail(str(e.code), hint=f"check bot_host, bot_key and bot_dir in {SETTINGS}", args=a)
    items, failed = [], []
    for n in sorted(x for x in blobs if x.endswith(".json.cms")):
        try:
            item = json.loads(bp.decrypt(blobs[n]))
            item["_name"] = n
            items.append(item)
        except (RuntimeError, ValueError) as e:
            failed.append({"id": n[: -len(".json.cms")], "error": str(e)})
    dry = cli.dry(a)
    if items and not dry:
        bp.answer_items(items)                         # a command not answered on schedule is answered before its note
    try:
        made, seen, done = write_notes(items, blobs, bp.decrypt, bp.text_of, bp.read_front, bp.BATCH_GAP, dry=dry)
    except TemplateError as e:
        cli.fail(f"bot_notes: {e}", hint="fix the template; nothing was deleted on the server", code=cli.USAGE, args=a)
    names = []
    for i in done:
        names.append(i["_name"])
        if (i.get("file") or {}).get("stored"):
            names.append(i["file"]["stored"])
    if not dry:
        bp.remove(names)                               # from the server only what now lies in a note
    rel = lambda p: p.resolve().relative_to(ROOT.resolve()).as_posix()  # noqa: E731
    data = {"messages": len(done) - len([i for i in done if i["kind"] == "profile"]), "notes": [rel(p) for p in made],
            "profiles": [rel(p) for p in seen], "failed": failed, "dry_run": dry}

    def summary(d):
        if not d["notes"] and not d["profiles"] and not d["failed"]:
            return "Bot: nothing new."
        head = f"Bot: {d['messages']} messages, {len(d['notes'])} notes, {len(d['profiles'])} Telegram profiles" + \
            (" (dry run: nothing written or deleted)" if d["dry_run"] else "") + ":"
        return "\n".join([head] + [f"  {p}" for p in d["notes"] + d["profiles"]])
    cli.emit(a, data, summary)
    for f in failed:
        print(f"! {f['id']}: {f['error']} — left on the server", file=sys.stderr)
