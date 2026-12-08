#!/usr/bin/env python3
"""Check the template language of `tg_tool/bot/notes.py` on a made-up vault; the notes end to end are in
`tests/bot_end_to_end_check.py` and `lava_check.py`."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
V = Path(tempfile.mkdtemp(prefix="tg-tool-notes-check-"))
(V / "tg-tool.yaml").write_text("owner: Check\nbot_notes: tpl\n", encoding="utf-8", newline='\n')
os.environ.update(TG_TOOL_ROOT=str(V), TG_TOOL_CONF=str(V / "conf"), PYTHONPATH=str(HERE.parent))
sys.path.insert(0, str(HERE.parent))
from tg_tool.bot import notes as botnotes  # noqa: E402

FAILS, COUNT = [], [0]


def check(cond, what):
    COUNT[0] += 1
    print(("✓ " if cond else "✗ ") + what)
    if not cond:
        FAILS.append(what)


def fails(fn, *args):
    try:
        fn(*args)
    except botnotes.TemplateError as e:
        return str(e)
    return ""


r = botnotes.Renderer({"untitled": "nameless", "who": "{{name}}{{?nick}} (@{{nick}}){{/nick}}"})
R = lambda tpl_, **f: r.render(tpl_, f, "t")  # noqa: E731

check(R("a {{x}} b", x="1") == "a 1 b" and R("{{x}}", x=None) == "", "a field; None is empty")
check(R("{{x|json}}", x='say "hi"') == '"say \\"hi\\""' and R("{{x|json}}", x=["a", 2]) == '["a", "2"]',
      "json: a string, a list as an array of strings")
check(R("{{t|date:%Y-%m-%d}}", t=86400 * 365 + 43200) == "1971-01-01" and R("{{t|date:%Y}}", t=None) == "", "date: strftime; no time — empty")
check(R("{{x|safe:8}}", x='a/b:c*d"e?f') == "a b c d" and R("{{x|safe:5}}", x="///") == "nameless",
      "safe: fit for a file name and cut; nothing left — the part untitled")
check(R("{{x|join:, |safe:60}}", x=["A", "B/C"]) == "A, B C" and R("{{x|join:\\n}}", x=["a", "b"]) == "a\nb",
      "join, chained with safe; \\n in the separator is a newline")
check(R("{{?x}}yes{{/x}}{{^x}}no{{/x}}", x=["a", "b"]) == "yes" and R("{{?x}}yes{{/x}}{{^x}}no{{/x}}", x=[]) == "no",
      "? renders once for a non-empty list; ^ when empty")
check(R("{{#x}}<{{.}}>{{/x}}", x=["a", "b"]) == "<a><b>" and R("{{#x}}{{k}}={{v}};{{/x}}", x=[{"k": 1, "v": 2}]) == "1=2;",
      "# over a list: plain items as {{.}}, objects by their keys")
check(R("{{#x}}{{?y}}{{y}}{{/y}}{{o}}{{/x}}", x=[{"y": "Y"}, {"y": ""}], o="!") == "Y!!", "a section sees the fields outside it")
check(R("{{?x}}{{?x}}in{{/x}}{{/x}}", x=1) == "in", "the same section nested")
check(R("head\n{{?x}}\nline\n{{/x}}\ntail\n", x="") == "head\ntail\n" and R("head\n{{?x}}\nline\n{{/x}}\ntail\n", x=1) == "head\nline\ntail\n",
      "a section tag alone on its line takes the line with it")
check(r.part("who", {"name": "Ann", "nick": "ann"}) == "Ann (@ann)" and r.part("absent", {}) == "", "a part; a missing part is empty")
check("unknown field {{nope}}" in fails(R, "{{nope}}"), "an unknown field is an error naming it")
check("not closed" in fails(lambda: R("{{?x}}a", x=1)), "an unclosed section is an error")
check("unknown filter" in fails(lambda: R("{{x|upper}}", x="a")), "an unknown filter is an error")

tpl = V / "tpl"
tpl.mkdir()
(tpl / "parts.json").write_text('{"file.own": "../outside.md", "file.group": "inbox/{{chat}}.md"}', encoding="utf-8", newline='\n')
(tpl / "profile.md").write_text("---\ntype: x\n---\n", encoding="utf-8", newline='\n')
w = botnotes.Writer(tpl, {}, lambda b: b)
check("leads outside the vault" in fails(w.target, "own", {}), "a file part that leads outside the vault is refused")
check("no file.payment" in fails(w.target, "payment", {}), "a kind with no file part is refused")
check("no template group.md" in fails(w.note, "group", {}), "a kind with no note template is refused")
check("holds {{tg_id}}" in fails(w.profile, {"user": {"id": 1}, "received": 0}, lambda p: {}),
      "a profile template with no property for tg_id is refused: the person could not be found again")
(tpl / "profile.md").write_text('---\n{{?x}}\ntg_id: {{tg_id|json}}\n{{/x}}\nseen: {{?seen_in}}{{seen_in|json}}{{/seen_in}}\n---\n',
                                encoding="utf-8", newline='\n')
w = botnotes.Writer(tpl, {}, lambda b: b)
check(w.profile_keys() == {"tg_id": "tg_id", "seen_in": "seen"}, "the properties of a profile are read from the template")
(tpl / "parts.json").write_text("[1]", encoding="utf-8", newline='\n')
check("one JSON object" in fails(botnotes.load_templates, tpl), "parts.json must be one object")

print(f"checks: {COUNT[0]}, failed: {len(FAILS)} · {V}")
raise SystemExit(bool(FAILS))
