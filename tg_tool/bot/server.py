#!/usr/bin/env python3
"""The intake bot: what the owner forwarded to the bot, and the messages of the groups the owner added it to — into an
encrypted inbox on the server. Nobody reads the owner's personal account for it.

What it does and does not do:

- Listens only to the Bot API by long polling (`getUpdates`): no incoming ports, no nginx.
- Takes messages only from the owner (in the private chat with the bot) and from the owner's groups: where they
  added the bot themself or where they are a member (an employee may add the bot to a work chat). Everything else is
  not stored and gets no answer; the bot leaves a group the owner is not in. A group missing from the list whose
  message comes in (the list was lost in a state move, the group became a supergroup with a new id) is checked by the
  same rule and taken again — otherwise its messages would be silently lost (as from 14.10 to 17.11).
- Every received message (all its metadata, as Telegram gave it) and its file are encrypted with the owner's public
  key (`openssl cms`, AES-256) before they touch the disk. The private key exists only on the owner's machine: on the
  server the stored items cannot be read — not by the service, not by root, not by whoever breaks into the server.
- Plain text on disk is only the state: the next update number, the owner's id, the groups' ids and titles, HMACs of
  the ids of people whose profile was already asked for (not reversible without the token), and when.
- Forwards nothing anywhere and answers no content by itself. To the owner — a «received» reaction and what was put
  into `outbox/` (so the model on the owner's machine can ask them something). To a listed group — only an answer
  the owner's machine put into `outbox/` as a `.json` file (`{"chat", "reply_to", "text"}`): so employees get the
  answer to a command like /tasks, and a group from `bot_send_chats` a `tg-tool bot send --yes` message. Such an
  answer never goes to someone else's chat. Files: the `.json` holds `"files": [{"path": "<name>.bin", "name":
  "Contract.pdf"}]`, the files lie next to it in `outbox/` and are put there before the `.json`; the bot sends them as
  documents (`sendDocument`) to the same place — a listed group or, with `"owner": true` instead of `"chat"`, the
  owner — and deletes them. A file without a `.json`, older than a day, is deleted unsent.
- The log holds message numbers and kinds, not text.
- About people seen in what it receives (the author of a group message, the author of a forward unless hidden) it asks
  for the profile (`getChat`) — once a week per person, encrypted the same way; `tg-tool bot pull` puts it into
  `contacts/telegram/`.
- The words it writes to people come from the file named by `STRINGS` — the owner's language, put there by the
  deploy; without it, the package's English `strings.json`.

Pairing the owner: the Bot API does not say who created a bot, so a bot started without an owner issues a one-time
code, keeps its hash in the state and prints the code to its log (the terminal; on a server the systemd journal).
Whoever first sends the bot `/pair <code>` becomes the owner, and the code is spent. Until then the code lies in that
log, and anyone who can read the log can pair first — the bot says so next to the code. A restart keeps the code that
was issued; `PAIR=new` for one start unpairs the owner and issues another.

Settings are environment variables (on the server `/etc/tg-tool-bot/env`, read by systemd):

    TOKEN=…        the bot's token from @BotFather
    DIR=…          the state folder (default /var/lib/tg-tool-bot)
    CERT=…         the owner's certificate that encrypts everything received (default /etc/tg-tool-bot/owner.crt)
    API=…          the Bot API address (default https://api.telegram.org; another one only in the check)
    STRINGS=…      the dictionary of the words to people (default: the package's English strings.json)
    PAIR=new       for one start: unpair the owner and issue a new pairing code
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN = os.environ.get("TOKEN", "")
API = os.environ.get("API", "https://api.telegram.org").rstrip("/")
DIR = Path(os.environ.get("DIR", "/var/lib/tg-tool-bot"))
CERT = Path(os.environ.get("CERT", "/etc/tg-tool-bot/owner.crt"))
ALLOW_PLAINTEXT = os.environ.get("ALLOW_PLAINTEXT") == "1"
POLL = int(os.environ.get("POLL", "25"))          # seconds of long polling; the outbox queue waits as long
FILE_MAX = 20_000_000                             # the Bot API gives no more
SEND_MAX = 50_000_000                             # the Bot API takes no more (sendDocument)
CAPTION_MAX = 1024                                # a document caption; longer text goes as a separate message
ORPHAN_AGE = 86400                                # an outbox file without its .json is deleted after a day
INBOX_MAX = 500_000_000                           # files stop being saved until the inbox is taken
PROFILE_DAYS = 7                                  # one person's profile is asked for no more often
RECHECK = 3600                                    # a group Telegram did not answer about is checked again no more often
MEMBER = ("creator", "administrator", "member")
SERVICE = ("new_chat_members", "left_chat_member", "new_chat_title", "pinned_message", "migrate_to_chat_id",
           "migrate_from_chat_id", "group_chat_created", "supergroup_chat_created")
INBOX, OUTBOX, STATE = DIR / "inbox", DIR / "outbox", DIR / "state.json"


def _strings():
    """The words the bot writes to people, in the owner's language: STRINGS, else the package's English strings.json."""
    here = Path(__file__).resolve().parent
    for p in (os.environ.get("STRINGS"), here / "strings.json"):
        try:
            if p:
                return json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


STRINGS = _strings()


def say(key, **fields):
    s = str(STRINGS.get(key, key))
    for k, v in fields.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def log(*a):
    print(*a, flush=True)


def load_state():
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        st = {}
    st.setdefault("offset", 0)
    st.setdefault("owner", None)
    st.setdefault("pair", None)
    st.setdefault("chats", {})
    return st


def save_state(st):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8", newline='\n')
    os.replace(tmp, STATE)


class ApiError(Exception):
    def __init__(self, code, text):
        super().__init__(f"{code}: {text}")
        self.code = code


def api(method, timeout=30, **params):
    if method == "getUpdates":
        params["timeout"] = POLL                         # long polling; the function's timeout is the HTTP wait
    data = json.dumps(params).encode()
    req = urllib.request.Request(f"{API}/bot{TOKEN}/{method}", data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            text = json.load(e).get("description", "")
        except Exception:
            text = ""
        raise ApiError(e.code, text) from None
    if not out.get("ok"):
        raise ApiError(out.get("error_code", 0), out.get("description", ""))
    return out["result"]


def upload(method, fields, field, name, data, timeout=300):
    """A request with a file (multipart/form-data): sendDocument. Errors as in api()."""
    boundary = "tgtool" + secrets.token_hex(16)
    quoted = name.replace("\\", "_").replace('"', "'").replace("\r", " ").replace("\n", " ")
    parts = []
    for k, v in fields.items():
        v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{quoted}"\r\n'
                 f'Content-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{API}/bot{TOKEN}/{method}", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            text = json.load(e).get("description", "")
        except Exception:
            text = ""
        raise ApiError(e.code, text) from None
    if not out.get("ok"):
        raise ApiError(out.get("error_code", 0), out.get("description", ""))
    return out["result"]


def fetch_file(file_id):
    info = api("getFile", file_id=file_id)
    with urllib.request.urlopen(f"{API}/file/bot{TOKEN}/{info['file_path']}", timeout=120) as r:
        return r.read(FILE_MAX + 1), info["file_path"]


def encrypt(data, out):
    """Encrypts the bytes with the owner's certificate into out. Plain text never reaches the disk: it goes to openssl by stdin."""
    tmp = out.with_name(out.name + ".tmp")
    if ALLOW_PLAINTEXT and not CERT.is_file():
        tmp.write_bytes(data)
        os.replace(tmp, out)
        return
    r = subprocess.run(["openssl", "cms", "-encrypt", "-binary", "-aes-256-cbc", "-outform", "DER",
                        "-out", str(tmp), str(CERT)], input=data, capture_output=True)
    if r.returncode:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("openssl: " + r.stderr.decode(errors="replace").strip()[-200:])
    os.replace(tmp, out)


def media_of(m):
    """(kind, file_id, name, size) of a message's attachment, or None. Stickers are not taken."""
    if m.get("photo"):
        p = max(m["photo"], key=lambda x: x.get("file_size", 0) or x.get("width", 0))
        return "photo", p["file_id"], f"photo_{m['message_id']}.jpg", p.get("file_size", 0)
    for kind, ext in (("document", ""), ("video", ".mp4"), ("audio", ".mp3"), ("voice", ".ogg"),
                      ("video_note", ".mp4"), ("animation", ".mp4")):
        d = m.get(kind)
        if d:
            return kind, d["file_id"], d.get("file_name") or f"{kind}_{m['message_id']}{ext}", d.get("file_size", 0)
    return None


def inbox_size():
    return sum(f.stat().st_size for f in INBOX.iterdir() if f.is_file())


def store(update_id, m, kind, owner=None):
    """A message with all its metadata and its file — into the inbox, encrypted. Metadata is written last: a record
    with .json.cms is whole. from_owner — whether the owner wrote it: their machine does not know their id."""
    name = f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime(m.get('date', time.time())))}_{update_id}"
    item = {"kind": kind, "update_id": update_id, "received": int(time.time()), "message": m,
            "from_owner": owner is not None and m.get("from", {}).get("id") == owner}
    md = media_of(m)
    if md:
        what, file_id, fname, size = md
        item["file"] = {"kind": what, "name": fname, "size": size}
        if size > FILE_MAX:
            item["file"]["skipped"] = "over 20 MB — the bot does not download that"
        elif inbox_size() > INBOX_MAX:
            item["file"]["skipped"] = "the inbox on the server is full — take it"
        else:
            try:
                data, _ = fetch_file(file_id)
                if len(data) > FILE_MAX:
                    item["file"]["skipped"] = "over 20 MB"
                else:
                    encrypt(data, INBOX / f"{name}.bin.cms")
                    item["file"]["stored"] = f"{name}.bin.cms"
                    item["file"]["size"] = len(data)
            except (ApiError, OSError, RuntimeError) as e:
                item["file"]["skipped"] = f"not downloaded: {type(e).__name__}"
    encrypt(json.dumps(item, ensure_ascii=False).encode(), INBOX / f"{name}.json.cms")
    log(f"stored {name} · {kind} · {'file ' + item['file']['kind'] if md else 'text'}")


def people_of(m, kind):
    """People seen in a message: the author of a group message and the author of a forward, unless they hid the account."""
    out = [m["from"]] if kind == "group" and m.get("from") else []
    o = m.get("forward_origin") or {}
    if o.get("type") == "user" and o.get("sender_user"):
        out.append(o["sender_user"])
    return [u for u in out if u.get("id") and not u.get("is_bot")]


def profiles(st, update_id, m, kind):
    """The Telegram profile of everyone seen in a message — into the inbox, encrypted; one person no more than once in
    PROFILE_DAYS. The bio, personal channel and birth date (getChat) only for an author in a group: about a forward's
    author who never wrote to the bot Telegram answers «chat not found» (checked 15.10 on a real bot), so what the
    forward carries stays: id, name, @name. The state keeps an HMAC with the token instead of the id: the state file
    does not tell whom the bot saw."""
    seen, now = st.setdefault("seen", {}), int(time.time())
    for n, u in enumerate(people_of(m, kind)):
        if u["id"] == st["owner"]:
            continue
        h = hmac.new(TOKEN.encode(), str(u["id"]).encode(), hashlib.sha256).hexdigest()[:20]
        if now - seen.get(h, 0) < PROFILE_DAYS * 86400:
            continue
        seen[h] = now
        info = {}
        if kind == "group":
            try:
                info = api("getChat", chat_id=u["id"])
            except (ApiError, OSError) as e:
                info = {"error": str(e)[:200]}
        item = {"kind": "profile", "update_id": update_id, "received": now, "user": u, "chat": info,
                "seen_in": m.get("chat", {}).get("title") if kind == "group" else "forward"}
        name = f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime(m.get('date', now)))}_{update_id}p{n}"
        encrypt(json.dumps(item, ensure_ascii=False).encode(), INBOX / f"{name}.json.cms")
        log(f"profile {name} · {'refused' if 'error' in info else 'stored'}")


def quiet(method, **params):
    try:
        return api(method, **params)
    except (ApiError, OSError) as e:
        log(f"{method}: {e}")


def waiting():
    return len([f for f in INBOX.iterdir() if f.name.endswith(".json.cms")])


def issue_pair(st):
    """A new one-time pairing code: its hash into the state, the code itself into the log — the only place it is
    shown, so the owner is whoever can read the log of the bot they started."""
    code = secrets.token_hex(6)
    st["owner"], st["pair"] = None, hashlib.sha256(code.encode()).hexdigest()
    save_state(st)
    log("not paired. Open the bot in Telegram and send it:")
    log(f"    /pair {code}")
    log("WARNING: this code stays in this log (on a server: the systemd journal) until it is used, and whoever sends "
        "it first becomes the owner. Pair now; the first use spends the code.")


def on_private(st, update_id, m):
    uid, text = m.get("from", {}).get("id"), (m.get("text") or "").strip()
    if st["owner"] is None:
        code = text[6:].strip() if text.startswith("/pair ") else ""
        if st["pair"] and code and hashlib.sha256(code.encode()).hexdigest() == st["pair"]:
            st["owner"], st["pair"] = uid, None
            quiet("sendMessage", chat_id=uid, text=say("bot.paired"))
            log("owner paired; the pairing code in the log is spent")
        return                                           # strangers and no code — silence
    if uid != st["owner"]:
        return
    if text == "/status":
        groups = ", ".join(st["chats"].values()) or say("bot.no_groups")
        quiet("sendMessage", chat_id=uid, text=say("bot.status", count=waiting(), groups=groups))
        return
    if text in ("/start", "/help"):
        quiet("sendMessage", chat_id=uid, text=say("bot.help"))
        return
    store(update_id, m, "private", st["owner"])
    quiet("setMessageReaction", chat_id=uid, message_id=m["message_id"], reaction=[{"type": "emoji", "emoji": "👌"}])
    profiles(st, update_id, m, "private")


def owner_in(chat_id, owner):
    """Whether the owner is in the group: True, False, or None — Telegram did not answer, no decision possible."""
    if owner is None:
        return False
    try:
        m = api("getChatMember", chat_id=chat_id, user_id=owner)
    except ApiError as e:
        return False if e.code == 400 and "not found" in str(e).lower() else None
    except OSError:
        return None
    return m.get("status") in MEMBER or (m.get("status") == "restricted" and bool(m.get("is_member")))


def admit(st, chat, who=None, again=False):
    """The owner's group goes on the list; the owner is told where the bot listens now."""
    cid = str(chat["id"])
    st["chats"][cid] = chat.get("title") or cid
    st.setdefault("checked", {}).pop(cid, None)
    how = say("bot.group.again" if again else "bot.group.by_owner" if who == st["owner"] else "bot.group.by_member")
    quiet("sendMessage", chat_id=st["owner"], text=say("bot.group", title=st["chats"][cid], how=how))
    log(f"group {'back' if again else 'added'} {cid}")


def reject(st, chat, why):
    quiet("leaveChat", chat_id=chat["id"])
    st.setdefault("checked", {})[str(chat["id"])] = int(time.time())   # its next messages, if they come, go without a check
    log(f"left group {chat['id']}: {why}")


def on_member(st, u):
    """The bot was added to a group or removed from it. Only the owner's groups are kept: added by them or they are in it."""
    chat, who = u["chat"], u.get("from", {}).get("id")
    status = u.get("new_chat_member", {}).get("status")
    if chat.get("type") not in ("group", "supergroup"):
        return
    cid = str(chat["id"])
    if status in ("member", "administrator"):
        if cid in st["chats"]:
            return
        if who is not None and who == st["owner"]:
            return admit(st, chat, who)
        inside = owner_in(chat["id"], st["owner"])
        if inside:
            admit(st, chat, who)
        elif inside is False:
            reject(st, chat, "the owner is not in it")
        else:                                            # Telegram did not answer — the group's first message decides
            st.setdefault("checked", {})[cid] = 0
            log(f"group {cid}: whether the owner is in it is unknown, will check on a message")
    elif status in ("left", "kicked"):
        if st["chats"].pop(cid, None):
            log(f"group removed {cid}")


def migrate(st, m):
    """The group became a supergroup: it has a new id. Its list entry moves to it."""
    old, new = (str(m["chat"]["id"]), str(m["migrate_to_chat_id"])) if m.get("migrate_to_chat_id") else \
               (str(m["migrate_from_chat_id"]), str(m["chat"]["id"]))
    if old in st["chats"] and new not in st["chats"]:
        st["chats"][new] = st["chats"].pop(old)
        log(f"group {old} became supergroup {new}")


def known(st, chat):
    """Whether to take this group's messages. An unknown one is checked: the owner in it — take, not — leave."""
    cid = str(chat.get("id"))
    if cid in st["chats"]:
        return True
    checked, now = st.setdefault("checked", {}), int(time.time())
    if now - checked.get(cid, 0) < RECHECK:
        return False
    inside = owner_in(chat["id"], st["owner"])
    if inside:
        admit(st, chat, again=True)
        return True
    if inside is False:
        reject(st, chat, "an unknown group without the owner")
    else:
        checked[cid] = now
    return False


def handle(st, u):
    if "my_chat_member" in u:
        return on_member(st, u["my_chat_member"])
    m = u.get("message")
    if not m:
        return
    chat = m.get("chat", {})
    if chat.get("type") == "private":
        return on_private(st, u["update_id"], m)
    if chat.get("type") not in ("group", "supergroup"):
        return
    if m.get("migrate_to_chat_id"):                     # the old group's last message: its id lives no more
        return migrate(st, m)
    if m.get("migrate_from_chat_id"):
        migrate(st, m)
    if st["owner"] is None or not known(st, chat):
        return
    cid = str(chat["id"])
    if chat.get("title") and st["chats"][cid] != chat["title"]:
        st["chats"][cid] = chat["title"]
    if not any(k in m for k in SERVICE):
        store(u["update_id"], m, "group", st["owner"])
        profiles(st, u["update_id"], m, "group")


OUT_FILE = re.compile(r"^[0-9A-Za-z_-]{1,80}\.bin$")


def out_files(r):
    """[(path, name for the recipient)] of a job's files, or None if any is unfit: not a plain name, missing, over
    SEND_MAX."""
    out = []
    for x in r.get("files") or []:
        p, name = str(x.get("path", "")), str(x.get("name", "")).strip() or "file"
        if not OUT_FILE.match(p) or not (OUTBOX / p).is_file() or (OUTBOX / p).stat().st_size > SEND_MAX:
            return None
        out.append((OUTBOX / p, name[:200]))
    return out


def send_outbox(st):
    """What the owner's machine put into outbox: .txt — to the owner; .json — to a listed group or (`owner`) to the
    owner, as text and files."""
    if st["owner"] is None:
        return
    for f in sorted(OUTBOX.glob("*.json")):
        files = []
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
            chat = str(st["owner"]) if r.get("owner") is True else str(r["chat"])
            text, files = str(r.get("text") or "").strip(), out_files(r)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            r = None
        if r is None or files is None:
            f.unlink(missing_ok=True)
            log(f"answer {f.name} unreadable or a file unfit — deleted")
            continue
        if not (r.get("owner") is True or chat in st["chats"]) or not (text or files):
            log(f"answer {f.name} not sent: group {chat} is not on the list")
        else:
            caption = text if files and len(text) <= CAPTION_MAX else ""
            body = "" if caption else text
            for n, i in enumerate(range(0, len(body), 4000)):
                extra = {"reply_parameters": {"message_id": int(r["reply_to"]), "allow_sending_without_reply": True}} \
                    if r.get("reply_to") and n == 0 else {}
                quiet("sendMessage", chat_id=int(chat), text=body[i:i + 4000], **extra)
            for n, (p, name) in enumerate(files):
                fields = {"chat_id": chat}
                if caption and n == 0:
                    fields["caption"] = caption
                try:
                    upload("sendDocument", fields, "document", name, p.read_bytes())
                except (ApiError, OSError) as e:
                    log(f"sendDocument: {e}")
            log(f"answer {'to the owner' if r.get('owner') is True else 'to group ' + chat} · {f.name}"
                + (f" · files {len(files)}" if files else ""))
        for p, _ in files or []:
            p.unlink(missing_ok=True)
        f.unlink(missing_ok=True)
    for p in OUTBOX.glob("*.bin"):
        try:
            if time.time() - p.stat().st_mtime > ORPHAN_AGE:
                p.unlink()
                log(f"file {p.name} without a job — deleted")
        except OSError:
            pass
    for f in sorted(OUTBOX.glob("*.txt")):
        try:
            text = f.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        for i in range(0, len(text), 4000):
            quiet("sendMessage", chat_id=st["owner"], text=text[i:i + 4000])
        f.unlink(missing_ok=True)
        log(f"sent to the owner {f.name}")


def main():
    if not TOKEN:
        sys.exit("no TOKEN")
    if not CERT.is_file() and not ALLOW_PLAINTEXT:
        sys.exit(f"no owner certificate {CERT}: without it what is received would be stored in the open — not starting")
    os.umask(0o077)
    INBOX.mkdir(parents=True, exist_ok=True)
    OUTBOX.mkdir(parents=True, exist_ok=True)
    st = load_state()
    log(f"started · owner {'paired' if st['owner'] else 'not paired'} · groups {len(st['chats'])}")
    if os.environ.get("PAIR") == "new" or (st["owner"] is None and not st["pair"]):
        issue_pair(st)
    elif st["owner"] is None:
        log("not paired: the code issued earlier is still valid and lies in the earlier log lines, readable by "
            "whoever can read this log; start once with PAIR=new for another")
    once, pause = os.environ.get("ONCE") == "1", 1
    while True:
        try:
            send_outbox(st)
            ups = api("getUpdates", timeout=POLL + 20, offset=st["offset"], limit=50,
                      allowed_updates=["message", "my_chat_member"])
            pause = 1
        except ApiError as e:
            if e.code in (401, 404):
                sys.exit(f"the Bot API refused the token: {e}")
            log(f"getUpdates: {e}")
            time.sleep(min(pause, 60))
            pause *= 2
            continue
        except OSError as e:
            log(f"network: {type(e).__name__}")
            if isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError) and pause == 1:
                log("this Python cannot verify Telegram's certificate: it has no root certificates. On macOS with "
                    "Python from python.org run «Install Certificates.command» from its folder in Applications; "
                    "anywhere — set SSL_CERT_FILE to a CA bundle (for example the one `python -m certifi` prints)")
            time.sleep(min(pause, 60))
            pause *= 2
            continue
        for u in ups:
            try:
                handle(st, u)
            except Exception as e:                       # one broken update must not stop the intake
                log(f"update {u.get('update_id')}: {type(e).__name__}: {e}")
            st["offset"] = u["update_id"] + 1
            save_state(st)
        if once and not ups:
            send_outbox(st)
            return


if __name__ == "__main__":
    main()
