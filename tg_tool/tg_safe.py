# -*- coding: utf-8 -*-
"""Limits for working with a personal Telegram account.

The rules kept:
  * read only — nothing is written, nothing joined, nothing resolved beyond need;
  * a pause between requests, with a spread, so the rhythm does not look like a machine's;
  * a hard ceiling of requests per run;
  * a long FloodWait means «we are being slowed down» — the run stops, the progress is kept, the next run continues;
  * heavy operations (searching chats) are split into portions between runs.
"""
import asyncio, json, random, sys, time
from pathlib import Path

# The ban file is shared per account. account.py decides where it lies (TG_STATE in telegram.env) and sets it here before
# the first request: if another project uses the same account, both must look at one file.
STATE = Path.home() / ".config" / "tg-tool" / "tg_state.json"

# Ceilings per run. Modest on purpose.
MAX_CALLS = 220           # requests to the API in all
MAX_SECONDS = 900         # the time limit, 15 minutes
FLOOD_ABORT = 45          # a longer FloodWait stops the run
SEARCH_PAUSE = (2.5, 4.5) # the pause between search requests
READ_PAUSE = (0.9, 1.8)   # the pause between reading histories
RESOLVE_PAUSE = (1.5, 3.0)  # the pause between resolving @usernames


class Budget:
    """Counts requests and time, slows the run down and stops it."""

    def __init__(self, max_calls=MAX_CALLS, max_seconds=MAX_SECONDS):
        # A read or search ban is written after a FloodWait longer than 10 minutes — the whole account was slowed down,
        # and it is shared by everyone who uses it. While it holds, no script goes to the network. The resolve ban
        # concerns only @usernames — it is checked where they are resolved.
        left = max(cooldown_left(k) for k in ("read", "search"))
        if left:
            raise SystemExit(f"Telegram slowed the account down, {fmt_left(left)} more — not going to the network")
        self.calls = 0
        self.max_calls = max_calls
        self.t0 = time.monotonic()
        self.max_seconds = max_seconds
        self.stopped = None
        self.waits = 0                 # how many times Telegram asked to wait in this run, short or long

    def spent(self):
        return time.monotonic() - self.t0

    def check(self):
        """The reason to stop, or None."""
        if self.stopped:
            return self.stopped
        if self.calls >= self.max_calls:
            self.stopped = f"the request limit is spent ({self.max_calls})"
        elif self.spent() > self.max_seconds:
            self.stopped = f"the time limit is spent ({self.max_seconds} s)"
        return self.stopped

    async def pause(self, kind="read"):
        lo, hi = {"search": SEARCH_PAUSE, "read": READ_PAUSE,
                  "resolve": RESOLVE_PAUSE}[kind]
        await asyncio.sleep(random.uniform(lo, hi))

    async def call(self, coro_fn, kind="read"):
        """Runs a request within the budget and FloodWait."""
        from telethon.errors import FloodWaitError
        if self.check():
            raise Stop(self.stopped)
        self.calls += 1
        try:
            r = await coro_fn()
        except FloodWaitError as ex:
            self.waits += 1
            if kind == "resolve" or ex.seconds > 600:
                set_cooldown(ex.seconds, "resolve" if kind == "resolve" else kind)
            if ex.seconds > FLOOD_ABORT:
                self.stopped = (f"Telegram asks to wait {ex.seconds} s — "
                                f"stopping the run so the account is not punished")
                raise Stop(self.stopped) from ex
            print(f"  a pause Telegram asked for: {ex.seconds} s", file=sys.stderr)
            await asyncio.sleep(ex.seconds + 2)
            self.calls += 1
            r = await coro_fn()
        await self.pause(kind)
        return r

    def report(self):
        return (f"requests {self.calls}/{self.max_calls}, "
                f"time {self.spent():.0f} s"
                + (f", stopped: {self.stopped}" if self.stopped else ""))


class Stop(Exception):
    """The budget is spent or Telegram asked to slow down."""


# --- guarding against hitting the @username resolve limit again ---------------
# Telegram limits ResolveUsername separately and punishes for it for long.
# While the ban holds, not even trying — otherwise the term is extended.

def cooldown_left(kind="resolve"):
    """Seconds left until the ban ends. 0 — free to work."""
    st = load_state()
    until = (st.get("cooldown") or {}).get(kind, 0)
    return max(0, int(until - time.time()))


def set_cooldown(seconds, kind="resolve"):
    st = load_state()
    cd = st.setdefault("cooldown", {})
    cd[kind] = int(time.time() + seconds)
    save_state(st)


def fmt_left(sec):
    h, m = divmod(sec // 60, 60)
    return f"{h} h {m} min" if h else f"{m} min"


def load_state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text("utf-8"))
        except Exception:                             # noqa: BLE001
            pass
    return {}


def save_state(d):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8", newline='\n')
