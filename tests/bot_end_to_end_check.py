#!/usr/bin/env python3
"""The intake bot end to end, no network and no server: a stand-in Bot API on 127.0.0.1, the real bot.py, real
encryption, the real `lifeos bot pull` on a made-up vault in another language (its data is Russian on purpose).

    python3 tests/bot_end_to_end_check.py
"""
import hashlib
import shutil
import json
import re
import os
import subprocess
import sys
import tempfile
import threading
import time
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NOTES = HERE / "not-present.py"
OWNER, STRANGER, T = 111, 999, 1791000000
PHOTO = b"\xff\xd8\xff\xe0" + "снимок-секрет".encode() + bytes(range(256)) * 20
CALLS = []


def msg(uid, mid, text=None, date=T, chat=None, **extra):
    m = {"message_id": mid, "date": date, "from": {"id": uid, "first_name": "Owner" if uid == OWNER else "Чужой"},
         "chat": chat or {"id": uid, "type": "private"}}
    if text is not None:
        m["text"] = text
    m.update(extra)
    return m


EVGENIA = {"type": "user", "date": T - 86400, "sender_user": {"id": 555, "first_name": "Client-C", "last_name": "Т", "username": "olga_t"}}
WORK = {"id": -200, "type": "supergroup", "title": "Мастерская заказы"}
ALIEN = {"id": -100, "type": "group", "title": "Чужая группа"}
STAFF = {"id": -300, "type": "supergroup", "title": "Рабочая сотрудников"}     # an employee added the bot, the owner is in the group
LOST = {"id": -400, "type": "supergroup", "title": "Старая рабочая"}          # the bot is in the group, but it is not on the list
NOBODY = {"id": -500, "type": "group", "title": "Без владельца"}              # the bot is in the group, the owner is not
OLD, NEW = {"id": -600, "type": "group", "title": "Склад"}, {"id": -100600, "type": "supergroup", "title": "Склад"}
OWNER_IN = {-200, -300, -400, -600, -100600}
UPDATES = [
    {"message": msg(STRANGER, 1, "привет, что ты умеешь?")},
    {"message": msg(STRANGER, 2, "/pair неверный")},
    {"message": msg(OWNER, 3, "/pair верный-код")},
    {"message": msg(STRANGER, 4, "секрет чужого после привязки")},
    {"message": msg(OWNER, 5, "поставь задачу: ответить про шрифт до понедельника", date=T + 10)},
    {"message": msg(OWNER, 6, "По шрифту надписи получилось некрасиво, вот пример", date=T + 11, forward_origin=EVGENIA)},
    {"message": msg(OWNER, 7, date=T + 11, forward_origin=EVGENIA, caption="пример шрифта",
                    photo=[{"file_id": "small", "file_size": 10, "width": 90}, {"file_id": "big", "file_size": len(PHOTO), "width": 960}])},
    {"message": msg(OWNER, 8, "мысль: бот должен собирать заметки сам", date=T + 300)},
    {"message": msg(OWNER, 9, date=T + 600, forward_origin={"type": "hidden_user", "date": T, "sender_user_name": "Скрытый"},
                    document={"file_id": "huge", "file_name": "архив.zip", "file_size": 25_000_000})},
    {"my_chat_member": {"chat": ALIEN, "from": {"id": STRANGER}, "new_chat_member": {"status": "member"}}},
    {"my_chat_member": {"chat": WORK, "from": {"id": OWNER}, "new_chat_member": {"status": "member"}}},
    {"message": msg(777, 10, "Беруши удерживается, остальное нет", date=T + 700, chat=WORK)},
    {"message": msg(778, 11, "сообщение чужой группы", date=T + 701, chat=ALIEN)},
    {"my_chat_member": {"chat": STAFF, "from": {"id": 777}, "new_chat_member": {"status": "member"}}},
    {"message": msg(777, 12, "отчёт по Ивушкиной готов", date=T + 710, chat=STAFF)},
    {"message": msg(777, 13, "зачёт счёта в компенсацию согласован", date=T + 720, chat=LOST)},
    {"message": msg(777, 14, "in a group without the owner", date=T + 730, chat=NOBODY)},
    {"my_chat_member": {"chat": OLD, "from": {"id": OWNER}, "new_chat_member": {"status": "member"}}},
    {"message": msg(777, 15, date=T + 740, chat=OLD, migrate_to_chat_id=NEW["id"])},
    {"message": msg(777, 16, date=T + 740, chat=NEW, migrate_from_chat_id=OLD["id"])},
    {"message": msg(777, 17, "сертификат после переезда", date=T + 750, chat=NEW)},
    {"message": msg(777, 18, "/tasks", date=T + 760, chat=WORK)},
    {"message": msg(OWNER, 19, "/tasks@WorkshopBot", date=T + 761, chat=WORK)},
    {"message": msg(777, 20, "/tasks", date=T + 762, chat=STAFF)},
    {"message": msg(4242421, 21, "/задачи", date=T + 763, chat=WORK)},
]
for n, u in enumerate(UPDATES):
    u["update_id"] = 1000 + n


class Api(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj):
        b = json.dumps({"ok": True, "result": obj}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(PHOTO)))
        self.end_headers()
        self.wfile.write(PHOTO)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        method = self.path.rsplit("/", 1)[1]
        if self.headers.get("Content-Type", "").startswith("multipart/form-data"):
            msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            p = {}
            for part in msg.iter_parts():
                if part.get_filename():
                    p["_name"], p["_data"] = part.get_filename(), part.get_payload(decode=True)
                else:
                    p[part.get_param("name", header="content-disposition")] = part.get_payload(decode=True).decode()
            p["chat_id"] = int(p["chat_id"])
            CALLS.append((method, p))
            return self.reply({"message_id": 1})
        p = json.loads(raw or b"{}")
        CALLS.append((method, p))
        if method == "getUpdates":
            return self.reply([u for u in UPDATES if u["update_id"] >= p.get("offset", 0)][:p.get("limit", 50)])
        if method == "getFile":
            return self.reply({"file_path": f"photos/{p['file_id']}.jpg"})
        if method == "getChatMember":
            inside = p["chat_id"] in OWNER_IN and p["user_id"] == OWNER
            return self.reply({"status": "member" if inside else "left", "user": {"id": p["user_id"]}})
        if method == "getChat" and p["chat_id"] == 777:
            return self.reply({"id": 777, "type": "private", "first_name": "Employee-G", "username": "marina",
                               "bio": "Керамика на заказ", "personal_chat": {"id": -5, "type": "channel", "title": "Глина", "username": "glina_shop"},
                               "birthdate": {"day": 3, "month": 7}})
        if method == "getChat":
            b = json.dumps({"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}).encode()
            self.send_response(400)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        self.reply(True)


FAILS, COUNT = [], [0]


def ok(cond, what):
    COUNT[0] += 1
    print(("  ✓ " if cond else "  ✗ ") + what)
    if not cond:
        FAILS.append(what)


def main():
    if not shutil.which("openssl"):
        print("skipped: no openssl")
        return
    tmp = Path(tempfile.mkdtemp(prefix="lifeos-bot-check-"))
    vault, conf, srv = tmp / "vault", tmp / "conf", tmp / "server"
    for d in (vault, conf, srv):
        d.mkdir()
    # the vault speaks its own language: a dictionary with a command word and one answer; the rest stays English
    (vault / "locales").mkdir()
    (vault / "locales" / "xx.json").write_text(json.dumps({
        "bot.command.tasks": "задачи",
        "bot.reply.unknown": "Не знаю, чей это аккаунт в Life OS. Попросите {owner} связать его с вами — и /tasks заработает."},
        ensure_ascii=False), encoding="utf-8", newline='\n')
    (vault / "tg-tool.yaml").write_text(f'lang: xx\nowner: Проверка\nwork_chats: ["Мастерская заказы"]\nbot_send_chats: ["Мастерская заказы"]\nbot_dir: "{srv}"\n', encoding="utf-8", newline='\n')
    (vault / "tasks").mkdir()
    for name, fm, line in (
            ("Employee-G — шрифт для вывески", 'kind: "задача"\nwho: "[[people/Employee-G]]"\nabout: "[[deals/Вывеска кафе]]"', "- [ ] Employee-G — шрифт для вывески 📅 2026-11-20"),
            ("Employee-G — какой размер букв", 'kind: "вопрос"\nwho: "[[people/Employee-G]]"', "- [ ] Employee-G — какой размер букв"),
            ("Employee-G — старое", 'kind: "задача"\nwho: "[[people/Employee-G]]"', "- [x] Employee-G — старое ✅ 2026-11-01"),
            ("Contractor-A — счёт поставщику", 'kind: "задача"\nwho: "[[people/Contractor-A]]"', "- [ ] Contractor-A — счёт поставщику"),
            ("Проверка — подписать договор", 'kind: "задача"\nwho: "[[people/Проверка]]"', "- [ ] Проверка — подписать договор")):
        (vault / "tasks" / f"{name}.md").write_text(f'---\ntype: "task"\n{fm}\n---\n\n# {name}\n\n{line}\n', encoding="utf-8", newline='\n')
    (vault / "contacts" / "telegram").mkdir(parents=True)
    (vault / "contacts" / "telegram" / "Employee-G (@marina).md").write_text(
        '---\ntype: "tg-profile"\ntg_id: "777"\nname: "Employee-G"\nperson: "[[personalities/Employee-G]]"\n---\n# Employee-G\n', encoding="utf-8", newline='\n')
    env = {**os.environ, "TG_TOOL_ROOT": str(vault), "TG_TOOL_CONF": str(conf), "PYTHONPATH": str(ROOT)}
    pull = [sys.executable, "-m", "tg_tool", "bot"]
    subprocess.run(pull + ["keys"], env=env, check=True, capture_output=True)
    (srv / "state.json").write_text(json.dumps({"pair": hashlib.sha256("верный-код".encode()).hexdigest()}), encoding="utf-8", newline='\n')

    httpd = HTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    benv = {**os.environ, "TOKEN": "t", "API": f"http://127.0.0.1:{httpd.server_port}", "DIR": str(srv),
            "CERT": str(conf / "bot" / "owner.crt"), "ONCE": "1", "POLL": "0"}
    r = subprocess.run([sys.executable, "-m", "tg_tool", "bot-server"], env=benv, capture_output=True, text=True, timeout=120, encoding='utf-8')
    local_status = subprocess.run(pull + ["status"], env=env, capture_output=True, text=True, encoding='utf-8')
    ok(local_status.returncode == 0 and "service: local" in local_status.stdout,
       "local bot_dir: status reads the bot directory without SSH")
    print("Intake")
    ok(r.returncode == 0, f"the bot ran without an error ({r.stderr.strip()[-200:]})")
    st = json.loads((srv / "state.json").read_text(encoding="utf-8"))
    ok(st["owner"] == OWNER and st["pair"] is None, "the owner is whoever sent the right code; the code is spent")
    ok(st["chats"] == {"-200": "Мастерская заказы", "-300": "Рабочая сотрудников", "-400": "Старая рабочая", "-100600": "Склад"},
       f"the list holds the owner's groups: added by them, added by a member, a lost one, one moved to a new id ({st['chats']})")
    left = sorted(p["chat_id"] for m, p in CALLS if m == "leaveChat")
    ok(left == [-500, -100], f"the bot left the groups without the owner: one a stranger added it to, and an unknown one ({left})")
    told = " ".join(p["text"] for m, p in CALLS if m == "sendMessage" and p["chat_id"] == OWNER)
    ok("Рабочая сотрудников" in told and "the owner is a member" in told
       and "Старая рабочая" in told and "restored after checking membership" in told,
       "the owner learned the bot listens to a member's group and again to the lost one")
    ok(not any(p.get("chat_id") == STRANGER for m, p in CALLS if m != "getUpdates"), "the bot answered a stranger nothing")
    stored = sorted(f.name for f in (srv / "inbox").iterdir())
    ok(len([n for n in stored if n.endswith(".json.cms") and "p" not in n.split("_")[1]]) == 13, f"13 messages taken: five from the owner and eight from their groups; the service ones about the move — none ({len(stored)} files)")
    ok(len([n for n in stored if n.endswith(".bin.cms")]) == 1, "one file saved — the photo; the 25 MB archive was not downloaded")
    blob = b"".join(f.read_bytes() for f in (srv / "inbox").iterdir()) + (srv / "state.json").read_bytes()
    ok(not any(s.encode() in blob for s in ("Ивушкин", "шрифт", "секрет", "Беруши", "мысль", "Client-C", "Керамика", "glina_shop")) and PHOTO[:40] not in blob,
       "the server's disk holds no word of the items and no piece of the photo in plain text")
    ok("шрифт" not in r.stdout and "мысль" not in r.stdout, "the service log holds no message text")
    ok(sum(1 for m, p in CALLS if m == "setMessageReaction") == 5, "the owner got a «taken» mark for each of their messages")
    asked = [p["chat_id"] for m, p in CALLS if m == "getChat"]
    ok(asked == [777, 4242421], f"a profile asked only of the authors in the group, once each; not of a forward's author, the owner, a hidden one or strangers ({asked})")
    ok(len([n for n in stored if "p" in n.split("_")[1]]) == 3, "all three profiles are in the inbox, encrypted")
    # as a whole value, not a substring: the same digits occur by chance in HMACs and timestamps (the check failed now and then)
    ok(not re.search(r'(?<![0-9a-f])(555|777|4242421)(?![0-9a-f])', json.dumps(st)), "the state holds no people's ids — only their HMACs")
    ok(os.name == "nt" or oct((srv / "inbox").stat().st_mode & 0o777) == "0o700",
       "the inbox folder is closed to other users (0700; Windows: no POSIX modes)")

    print("A question to the owner")
    (srv / "outbox" / "1.txt").write_text("Переслать ли это Contractor-A?", encoding="utf-8", newline='\n')
    CALLS.clear()
    subprocess.run([sys.executable, "-m", "tg_tool", "bot-server"], env=benv, capture_output=True, timeout=120)
    sent = [p for m, p in CALLS if m == "sendMessage"]
    ok(len(sent) == 1 and sent[0]["chat_id"] == OWNER and "Contractor-A" in sent[0]["text"], "the text from outbox went to the owner and to no one else")
    ok(not any(m == "getChat" for m, p in CALLS), "within a week the same person's profile is not asked again")
    ok(not list((srv / "outbox").glob("*.txt")), "what was sent from outbox is deleted")

    print("A message to a group (bot send)")
    local = {**env, "TG_TOOL_BOT_LOCAL": str(srv / "inbox")}
    r = subprocess.run(pull + ["send", "Рабочая сотрудников", "привет"], env=local, capture_output=True, text=True, encoding='utf-8')
    ok(r.returncode != 0 and "bot_send_chats" in r.stderr and not list((srv / "outbox").glob("*.json")),
       "a group the bot listens to but not in bot_send_chats — refused, outbox is empty")
    r = subprocess.run(pull + ["send", "мастерская заказы", "Завтра", "сверка", "в 10"], env=local, capture_output=True, text=True, encoding='utf-8')
    ok(r.returncode == 0 and "--yes" in r.stdout and not list((srv / "outbox").glob("*.json")),
       f"without --yes — only shown, nothing goes ({r.stderr.strip()[-200:]})")
    r = subprocess.run(pull + ["send", "Мастерская заказы", "-", "--yes"], env=local, input="Завтра сверка\nв 10", capture_output=True, text=True, encoding='utf-8')
    out = [json.loads(f.read_text(encoding="utf-8")) for f in (srv / "outbox").glob("*.json")]
    ok(r.returncode == 0 and out == [{"chat": -200, "text": "Завтра сверка\nв 10"}], f"with --yes a file for the group goes to outbox, the text from standard input ({out})")
    log = list(vault.rglob("bot_sent.jsonl"))
    ok(len(log) == 1 and "Завтра сверка" in log[0].read_text(encoding="utf-8"), "what was sent is logged in bot_sent.jsonl")
    CALLS.clear()
    subprocess.run([sys.executable, "-m", "tg_tool", "bot-server"], env=benv, capture_output=True, timeout=120)
    sent = [p for m, p in CALLS if m == "sendMessage"]
    ok(len(sent) == 1 and sent[0]["chat_id"] == -200 and sent[0]["text"] == "Завтра сверка\nв 10" and "reply_parameters" not in sent[0],
       "the bot sent the message to the group, not as a reply, and only there")
    r = subprocess.run(pull + ["send", "--yes", "Мастерская заказы", "Флаг", "впереди"], env=local, capture_output=True, text=True, encoding='utf-8')
    out = [json.loads(f.read_text(encoding="utf-8")) for f in (srv / "outbox").glob("*.json")]
    ok(r.returncode == 0 and out == [{"chat": -200, "text": "Флаг впереди"}], f"--yes before the chat works the same ({r.stderr.strip()[-200:]})")
    for f in (srv / "outbox").glob("*.json"):
        f.unlink()

    print("Files (bot send --file, bot say --file)")
    out_dir = srv / "outbox"
    doc = tmp / "Договор «Мастерская».pdf"
    doc.write_bytes(b"%PDF-1.4 " + bytes(range(256)) * 40)
    sheet = tmp / "смета.xlsx"
    sheet.write_bytes(b"PK" + b"x" * 5000)
    def run_bot():
        CALLS.clear()
        subprocess.run([sys.executable, "-m", "tg_tool", "bot-server"], env=benv, capture_output=True, timeout=120)
        return [(m, p) for m, p in CALLS if m in ("sendMessage", "sendDocument")]
    r = subprocess.run(pull + ["send", "Мастерская заказы", "Договор на подпись", "--file", str(doc)], env=local, capture_output=True, text=True, encoding='utf-8')
    ok(r.returncode == 0 and "--yes" in r.stdout and not list(out_dir.iterdir()),
       f"without --yes — shown with the file, nothing in outbox ({r.stderr.strip()[-200:]})")
    r = subprocess.run(pull + ["send", "Мастерская заказы", "x", "--file", str(tmp / "нет.pdf"), "--yes"], env=local, capture_output=True, text=True, encoding='utf-8')
    ok(r.returncode != 0 and "no such file" in r.stderr and not list(out_dir.iterdir()), "no file — refused before sending, outbox is empty")
    r = subprocess.run(pull + ["send", "Мастерская заказы", "Договор на подпись", "--file", str(doc), "--yes"], env=local, capture_output=True, text=True, encoding='utf-8')
    job = [json.loads(f.read_text(encoding="utf-8")) for f in out_dir.glob("*.json")]
    ok(r.returncode == 0 and len(job) == 1 and job[0]["files"][0]["name"] == doc.name and len(list(out_dir.glob("*.bin"))) == 1,
       f"with --yes — the job with the file and the file itself in outbox ({r.stderr.strip()[-200:]})")
    sent = run_bot()
    ok(len(sent) == 1 and sent[0][0] == "sendDocument" and sent[0][1]["chat_id"] == -200 and sent[0][1].get("caption") == "Договор на подпись"
       and sent[0][1]["_name"] == doc.name and sent[0][1]["_data"] == doc.read_bytes(),
       "a short text is the document's caption; the name (Cyrillic, quotes) and the content are intact")
    ok(not list(out_dir.iterdir()), "after sending outbox is empty: the file and the job are deleted")
    ok("Договор «Мастерская».pdf" in next(vault.rglob("bot_sent.jsonl")).read_text(encoding="utf-8"), "the sent log holds the file names")
    long_text = "Подробно. " * 120
    subprocess.run(pull + ["send", "Мастерская заказы", long_text, "--file", str(doc), "--file", str(sheet), "--yes"], env=local, capture_output=True, text=True, encoding='utf-8')
    sent = run_bot()
    ok([m for m, _ in sent] == ["sendMessage", "sendDocument", "sendDocument"] and sent[0][1]["text"] == long_text.strip()
       and not any("caption" in p for m, p in sent[1:]) and [p["_name"] for m, p in sent[1:]] == [doc.name, sheet.name],
       "a long text goes as a message before the files, the files in order, no caption")
    subprocess.run(pull + ["say", "", "--file", str(sheet)], env=local, capture_output=True, text=True, encoding='utf-8')
    sent = run_bot()
    ok(len(sent) == 1 and sent[0][0] == "sendDocument" and sent[0][1]["chat_id"] == OWNER and "caption" not in sent[0][1],
       "say --file — a file to the owner, no text")
    (out_dir / "1_0.bin").write_bytes(b"secret")
    (out_dir / "1_send.json").write_text(json.dumps({"chat": -100, "text": "x", "files": [{"path": "1_0.bin", "name": "a"}]}), encoding="utf-8", newline='\n')
    (out_dir / "2_send.json").write_text(json.dumps({"chat": -200, "text": "x", "files": [{"path": "../state.json", "name": "s"}]}), encoding="utf-8", newline='\n')
    sent = run_bot()
    ok(not sent and not list(out_dir.iterdir()) and (srv / "state.json").is_file(),
       "a file to a group off the list and a path outside outbox — not sent, the jobs and the file deleted, the state intact")
    (out_dir / "3_0.bin").write_bytes(b"old")
    os.utime(out_dir / "3_0.bin", (time.time() - 2 * 86400,) * 2)
    (out_dir / "4_0.bin").write_bytes(b"new")
    run_bot()
    ok(not (out_dir / "3_0.bin").exists() and (out_dir / "4_0.bin").exists(), "a file with no job older than a day is deleted, a fresh one waits")
    (out_dir / "4_0.bin").unlink()

    print("Another owner's key")
    other, before = tmp / "other", set(vault.rglob("*.md"))
    subprocess.run(pull + ["keys"], env={**env, "TG_TOOL_CONF": str(other)}, check=True, capture_output=True)
    r = subprocess.run(pull + ["pull"], env={**env, "TG_TOOL_CONF": str(other), "TG_TOOL_BOT_LOCAL": str(srv / "inbox")},
                       capture_output=True, text=True, encoding='utf-8')
    ok(set(vault.rglob("*.md")) == before and len(list((srv / "inbox").iterdir())) == len(stored),
       "another key reads no items, and nothing is deleted on the server")

    print("pull --json: items in STATE, no notes")
    srv2 = tmp / "server-json"
    shutil.copytree(srv / "inbox", srv2 / "inbox")
    jenv = {**env, "TG_TOOL_BOT_LOCAL": str(srv2 / "inbox")}
    pending = vault / ".tg-tool" / "state" / "bot" / "pending"
    notes_before = set(vault.rglob("*.md"))

    def jpull(*extra):
        p = subprocess.run(pull + ["pull", "--json", *extra], env=jenv, capture_output=True, text=True, encoding='utf-8')
        try:
            return p.returncode, json.loads(p.stdout), p.stderr
        except ValueError:
            return p.returncode, {"items": [], "new": -1, "waiting": -1}, p.stderr + p.stdout

    code, d, err = jpull("--dry-run")
    ok(code == 0 and d["new"] == len(stored) - 1 and d["dry_run"] and len(list((srv2 / "inbox").iterdir())) == len(stored)
       and not pending.exists(), f"--dry-run: all {len(stored) - 1} items listed, nothing stored or deleted ({err.strip()[-200:]})")
    p = subprocess.run(pull + ["pull", "--json"], env={**jenv, "TG_TOOL_CONF": str(other)}, capture_output=True, text=True, encoding='utf-8')
    ok(p.returncode != 0 and len(json.loads(p.stdout or "{}").get("failed", [])) == len(stored) - 1
       and len(list((srv2 / "inbox").iterdir())) == len(stored) and not pending.exists(),
       "with another key: every item named as failed, left on the server, a non-zero exit")
    code, d, err = jpull()
    items = d["items"]
    ok(code == 0 and d["new"] == len(stored) - 1 and not list((srv2 / "inbox").iterdir())
       and len(list(pending.glob("*.json"))) == len(stored) - 1,
       f"pull --json: every item moved from the server into STATE ({err.strip()[-200:]})")
    ok(set(vault.rglob("*.md")) == notes_before, "pull --json writes no notes")
    ok(not list((srv2 / "outbox").glob("*.json")) if (srv2 / "outbox").exists() else True,
       "pull --json answers no commands without --answer")

    def keys_of(x):
        if isinstance(x, dict):
            return set(x) | {k for v in x.values() for k in keys_of(v)}
        if isinstance(x, list):
            return {k for v in x for k in keys_of(v)}
        return set()
    ok(all(k.isascii() for k in keys_of(d)), "every key is English")
    olga = [i for i in items if (i.get("forwarded") or {}).get("author") and i["forwarded"]["author"]["username"] == "olga_t"]
    comment = next((i for i in items if "ответить про шрифт" in (i.get("text") or "")), {})
    thought = next((i for i in items if "мысль" in (i.get("text") or "")), {})
    ok(len(olga) == 2 and all(i["forwarded"]["at"] for i in olga), "forwards carry their author and when they were written")
    ok(comment.get("from_owner") and not comment.get("forwarded") and comment.get("batch") == olga[0].get("batch") == olga[1].get("batch")
       and thought.get("batch") not in (None, comment.get("batch")),
       "the owner's comment and what he forwarded share a batch; a later message is a batch of its own")
    photo = next((i["file"] for i in olga if i.get("file")), {})
    ok(photo.get("path") and Path(photo["path"]).read_bytes() == PHOTO and str(vault / ".tg-tool" / "state") in photo["path"],
       "the photo is decrypted into STATE/bot/files/ and its path is in the item")
    hidden = next((i for i in items if (i.get("forwarded") or {}).get("type") == "hidden_user"), {})
    ok(hidden.get("forwarded", {}).get("author", {}).get("name") == "Скрытый" and hidden.get("file", {}).get("not_saved"),
       "a hidden sender by name; a file the bot did not take says why")
    grp = [i for i in items if i["kind"] == "group"]
    ok({i["chat"]["title"] for i in grp} >= {"Мастерская заказы", "Рабочая сотрудников", "Склад"}
       and not any("чужой" in (i.get("text") or "") for i in items), "group messages with their chat; nothing from strangers")
    marina = next((i for i in items if i["kind"] == "profile" and (i.get("user") or {}).get("username") == "marina"), {})
    ok(marina.get("bio") == "Керамика на заказ" and marina.get("personal_channel") == "@glina_shop"
       and marina.get("birthdate") == "07-03" and marina.get("seen_in") == "Мастерская заказы",
       "a profile: bio, personal channel, birthdate, where seen")
    ok("telegram" not in comment, "Telegram's original message only with --raw")
    code, d, err = jpull()
    ok(code == 0 and d["new"] == 0 and d["waiting"] == len(stored) - 1 and not any(i["new"] for i in d["items"]),
       "a second pull returns what is not marked seen yet, as not new")
    code, d, err = jpull("--raw")
    ok(any("telegram" in i for i in d["items"]), "--raw adds Telegram's original message")
    p = subprocess.run(pull + ["seen", "nope", "--json"], env=jenv, capture_output=True, text=True, encoding='utf-8')
    ok(json.loads(p.stdout or "{}").get("unknown") == ["nope"] and len(list(pending.glob("*.json"))) == len(stored) - 1,
       "seen with an unknown id names it and drops nothing")
    p = subprocess.run(pull + ["seen", "--dry-run", "--json"], env=jenv, capture_output=True, text=True, encoding='utf-8')
    ok(len(json.loads(p.stdout or "{}").get("marked", [])) == len(stored) - 1 and len(list(pending.glob("*.json"))) == len(stored) - 1,
       "seen --dry-run drops nothing")
    p = subprocess.run(pull + ["seen"], env=jenv, capture_output=True, text=True, encoding='utf-8')
    code, d, err = jpull()
    ok(p.returncode == 0 and d["waiting"] == 0 and not list(pending.glob("*.json")) and Path(photo.get("path") or "/").exists(),
       "seen drops what the last pull returned; files stay for the model to move")

    print("Pull and notes by the vault's templates (bot_notes)")
    vault3, srv3 = tmp / "vault-templates", tmp / "server-templates"
    shutil.copytree(vault, vault3)
    shutil.copytree(srv / "inbox", srv3 / "inbox")
    shutil.copytree(ROOT / "examples" / "templates", vault3 / "templates" / "bot")
    with open(vault3 / "tg-tool.yaml", "a", encoding="utf-8", newline="\n") as f:
        f.write("bot_notes: templates/bot\n")
    tenv = {**env, "TG_TOOL_ROOT": str(vault3), "TG_TOOL_BOT_LOCAL": str(srv3 / "inbox")}
    md_before = sorted(vault3.rglob("*.md"))
    r = subprocess.run(pull + ["pull", "--dry-run", "--json"], env=tenv, capture_output=True, text=True, encoding="utf-8")
    ok(r.returncode == 0 and "items" in json.loads(r.stdout or "{}"), "pull --json stays the items, bot_notes or not")
    r = subprocess.run(pull + ["pull", "--dry-run"], env=tenv, capture_output=True, text=True, encoding="utf-8")
    ok(r.returncode == 0 and "dry run" in r.stdout and "inbox/forwarded/" in r.stdout and sorted(vault3.rglob("*.md")) == md_before
       and len(list((srv3 / "inbox").iterdir())) == len(stored), "pull --dry-run names the notes; nothing written, nothing deleted")
    r = subprocess.run(pull + ["pull", "--notes", "--dry-run", "--json"], env=tenv, capture_output=True, text=True, encoding="utf-8")
    d = json.loads(r.stdout or "{}")
    ok(r.returncode == 0 and d.get("dry_run") and len(d.get("notes", [])) == 7 and len(d.get("profiles", [])) == 3
       and "items" not in d and sorted(vault3.rglob("*.md")) == md_before and len(list((srv3 / "inbox").iterdir())) == len(stored),
       "pull --notes --json: the notes as JSON (what collect runs with bot_notes); --dry-run writes nothing")
    r = subprocess.run(pull + ["pull", "--notes", "--json"], env=jenv, capture_output=True, text=True, encoding="utf-8")
    ok(r.returncode == 2 and "bot_notes" in r.stderr, "pull --notes without bot_notes: a usage error")
    broken = vault3 / "templates" / "bot" / "group.md"
    good = broken.read_text(encoding="utf-8")
    broken.write_text(good.replace("{{chat}}", "{{no_such_field}}"), encoding="utf-8", newline="\n")
    r = subprocess.run(pull + ["pull"], env=tenv, capture_output=True, text=True, encoding="utf-8")
    ok(r.returncode == 2 and "no_such_field" in r.stderr and len(list((srv3 / "inbox").iterdir())) == len(stored),
       "a template with an unknown field: a usage error naming it, nothing deleted on the server")
    broken.write_text(good, encoding="utf-8", newline="\n")
    for f in set(vault3.rglob("*.md")) - set(md_before):
        f.unlink()                                       # notes written before the failing template
    shutil.rmtree(vault3 / "inbox" / "files", ignore_errors=True)
    r = subprocess.run(pull + ["pull"], env=tenv, capture_output=True, text=True, encoding="utf-8")
    ok(r.returncode == 0 and "7 notes, 3 Telegram profiles" in r.stdout, f"pull wrote the notes ({r.stdout.strip()[:80]}; {r.stderr.strip()[-200:]})")
    fw = sorted((vault3 / "inbox" / "forwarded").glob("*.md"))
    own = sorted((vault3 / "inbox").glob("*.md"))
    first = next((f.read_text(encoding="utf-8") for f in fw if "Client-C" in f.name), "")
    ok(first.startswith('---\ntype: "forwarded"') and "## Task\n\nпоставь задачу: ответить про шрифт до понедельника\n" in first,
       "a forward: the template's properties; the owner's comment in the template's task section")
    ok(first.count("Client-C Т (@olga_t):") == 2 and '"forward_origin"' in first, "each forwarded line by line.forward; the metadata at the end")
    files = list((vault3 / "inbox" / "files").glob("*"))
    ok(len(files) == 1 and files[0].read_bytes() == PHOTO and f"![[inbox/files/{files[0].name}]]" in first,
       "the photo is decrypted into the vault's files folder and embedded by file.saved")
    ok(len(own) == 1 and own[0].read_text(encoding="utf-8").endswith("---\nмысль: бот должен собирать заметки сам\n"),
       "the owner's own message: own.md, the text and nothing the code added")
    hidden = next((f.read_text(encoding="utf-8") for f in fw if "hidden account" in f.name), "")
    ok("архив.zip — not saved:" in hidden, "a hidden sender and a file not stored — in the template's words")
    grp = next((f.read_text(encoding="utf-8") for f in fw if "Мастерская" in f.name), "")
    ok('type: "chat-log"' in grp and "Беруши удерживается" in grp, "a group's messages — group.md")
    ok(not any(x in f.read_text(encoding="utf-8") for f in fw + own for x in ("секрет чужого", "сообщение чужой группы")),
       "nothing from strangers reached the vault")
    prof = {f.name: f.read_text(encoding="utf-8") for f in (vault3 / "contacts" / "telegram").glob("*.md")}
    mar = prof.get("Employee-G (@marina).md", "")
    ok(len(prof) == 3 and '"[[personalities/Employee-G]]"' in mar and "Керамика на заказ" in mar and '"Мастерская заказы"' in mar,
       f"profiles: found again by tg_id, person kept, bio and where seen added ({sorted(prof)})")
    ok(not list((srv3 / "inbox").iterdir()), "what was written is deleted on the server")
    r = subprocess.run(pull + ["pull"], env=tenv, capture_output=True, text=True, encoding="utf-8")
    ok("nothing new" in r.stdout and sorted((vault3 / "inbox" / "forwarded").glob("*.md")) == fw, "a second pull duplicates nothing")
    russian = ("Задание", "Переслано", "Сообщения", "Метаданные", "аккаунт скрыт", "не сохранён", "Описания нет")
    ok(not any(w in f.read_text(encoding="utf-8") for f in vault3.rglob("*.md") for w in russian),
       "no word of the code's own: the notes carry only the templates' words and the messages")

    print("Pairing by the code in the log")
    fresh = tmp / "fresh-server"
    fresh.mkdir()
    fenv = {**benv, "DIR": str(fresh)}
    start = [sys.executable, "-m", "tg_tool", "bot-server"]
    r = subprocess.run(start, env=fenv, capture_output=True, text=True, timeout=120, encoding='utf-8')
    code = re.search(r"^    /pair ([0-9a-f]{12})$", r.stdout, re.M)
    st = json.loads((fresh / "state.json").read_text(encoding="utf-8"))
    ok(r.returncode == 0 and code and st["owner"] is None
       and st["pair"] == hashlib.sha256(code.group(1).encode()).hexdigest(),
       "a bot started without an owner issues a code: the code in its log, only the hash in the state")
    ok("WARNING" in r.stdout and "stays in this log" in r.stdout and "until it is used" in r.stdout,
       "next to the code: a warning that it stays in the log until it is used")
    r = subprocess.run(start, env=fenv, capture_output=True, text=True, timeout=120, encoding='utf-8')
    ok(json.loads((fresh / "state.json").read_text(encoding="utf-8"))["pair"] == st["pair"] and "/pair " not in r.stdout
       and "still valid" in r.stdout, "a restart keeps the issued code and does not print it again")
    UPDATES.append({"update_id": 5000, "message": msg(4242, 90, f"/pair {code.group(1)}")})
    r = subprocess.run(start, env=fenv, capture_output=True, text=True, timeout=120, encoding='utf-8')
    st = json.loads((fresh / "state.json").read_text(encoding="utf-8"))
    ok(st["owner"] == 4242 and st["pair"] is None, "whoever sends the code becomes the owner; the code is spent")
    r = subprocess.run(start, env={**fenv, "PAIR": "new"}, capture_output=True, text=True, timeout=120, encoding='utf-8')
    st = json.loads((fresh / "state.json").read_text(encoding="utf-8"))
    again = re.search(r"^    /pair ([0-9a-f]{12})$", r.stdout, re.M)
    ok(st["owner"] is None and again and again.group(1) != code.group(1) and "WARNING" in r.stdout,
       "PAIR=new unpairs the owner and issues another code")

    httpd.shutdown()
    print(f"\nchecks: {COUNT[0]}, failed: {len(FAILS)} · work folder {tmp}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
