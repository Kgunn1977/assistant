"""Session runner (map part "runner"): starts every Claude run, holds the queue and the daily limit.

How a job goes. `helper`, `once` and `main` make a job and give it to `take_turn`, which saves it in the queue and answers {"queued": number}. One
queue thread picks the next job that may start and calls the same function again with `job=`, on a thread of its own: that adds the card's record or
the day's notes when a new session needs them, and gives the job to `take_turn` again, which runs it. Nothing waits inside another turn.
When a run ends, the function in the job's `asker` is called again with the args saved there and done={"job", "ok", "words", "why"} (for the sorting,
sent and rule check briefs also "rows": the answer's lines cut in their fields). On a failed run ok is False, and what its kind says in FAILS has
already been done here: the one asked back only notes it. The answer is saved before it is handed on, so a stop in between hands it on at the next
start; a stop in the middle of handing it on may give it twice, with the same job number.

A job: {job, role (card, main, sorting, builder), card, sub_card, kind, brief, input, message, messages, asker, yes, yours, turn, date, folder, queued,
state (waiting, running, answered; cut: a run the stop cut off, not yet seen to), tries}. `messages` are the store numbers it reads, or {id, mailbox, message_id, date, channel, thread} (sorting).
Tables: runner_jobs, runner_usage (90 days), runner_sessions ("card:7" or "main", and the Claude session's id).

A run: the fixed line proven in P2, P7, P18, sent whole on every turn. Its message goes in on standard input, its brief as an added system prompt from
a file that is removed when the turn ends. The pass and the sign-in are in the run's environment only. Its one tool server is desk\\door_mcp.py. It
starts in the card's own folder (<data>\\cards\\<card>), or an empty one, never in the data folder, and with a Claude settings folder of its own
(<data>\\claude). Each run is in a Windows job object, so stopping it, or the desk ending in any way, also ends what it started.
"""
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from desk import dbx
from desk.index import line

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = """
CREATE TABLE IF NOT EXISTS runner_jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, state TEXT NOT NULL, card TEXT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runner_usage (id INTEGER PRIMARY KEY, job TEXT, card TEXT, tokens INTEGER NOT NULL, seconds REAL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS runner_usage_at ON runner_usage(at);
CREATE TABLE IF NOT EXISTS runner_sessions (name TEXT PRIMARY KEY, session TEXT NOT NULL)
"""
HELPERS = 5                                  # runs at once; one place more for what he types to the main session (P18)
TIMEOUT = {"builder": 3600}                  # seconds for one run; all others TIMEOUT_ANY (the plan names no number)
TIMEOUT_ANY = 900
ADDED_S = {"check": 30, "tool": 90, "timed job": 3600, "start": 1.5, "send": 60}     # seconds for an addition: the last two are a connector's
HOLD_S = {"signin": 1800, "usage": 900}       # seconds until one job tries again after a refused sign-in, or what else in WAITS (all as the usage limit)
IN_A_ROW, ASIDE_S = 3, 1800                  # a job held up by its own answer this often in a row is set aside, and tried again this often, holding up no other
AGAIN_S = (1, 5, 30, 120, 600, 1800)         # seconds until what was not taken (an answer, a failure's line) is handed on again; the last one goes on
WAITS = {"usage": "Claude's own usage limit is reached", "busy": "Claude is overloaded", "net": "Claude cannot be reached from this computer",
         "org": "Claude refuses this sign-in's organization"}
LOOK_S = 5                                  # how often the queue looks by itself: the add-on's link, a new sign-in, a new day
ASKERS = ("cards.press", "cards.say", "cards.judge", "sort.batch", "sort.sent", "rules.propose", "rules.edit", "main.help", "main.chat", "main.card_replied",
          "main.open_page", "main.new_day", "changes.apply", "changes.reapply", "setup.style")
CARD_JOBS = ("card_edit", "card_check")     # the single runs that belong to a card: its words edited, then the card judged
ONCE = {"card_edit": "sorting", "card_check": "sorting","sorting": "sorting", "sent": "sorting", "rule_check": "sorting", "style": "sorting", "builder": "builder"}   # brief: role
FIELDS = {"sorting": 3, "sent": 5, "rule_check": 3}                # how many fields an answer's line has; " | " after that is words
KINDS = {"write": "Write this card.", "new_message": "A new message arrived.", "button": "{first name} pressed one of your buttons.",
         "words": "{first name} typed this.", "main_question": "A question from the main session.", "due": "The card is due.", "reopen": "The card was reopened.",
         "again": "{first name} pressed Try again: write the card again.", "fix": "The card check sent the card back.",
         "answer": "The main session's answer to your request."}
NEVER = "Bash,PowerShell,Write,Edit,NotebookEdit,WebFetch"
DOOR = {"card": ("look", "mail", "act", "ask", "added"), "main": ("look", "mail", "act", "main", "added")}
# Claude Code's own switches: no "@path" in the input is read, and no CLAUDE.md or AGENTS.md is, at the start or beside a file it reads
READS_NOTHING = {"CLAUDE_CODE_DISABLE_ATTACHMENTS": "1", "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"}
_MENTION = re.compile(r"(?<![\w.%+'-])@(?=\S)")
_PLACE = re.compile(r"\{(first name|about me|style note|look-back span|report back|today|additions folder|notes|areas|area names)\}")


def _areas_text(areas):
    """The areas setting as brief lines: name, the addresses that go to it, the role, the people worked closely with, and the notes."""
    out = []
    for a in areas if isinstance(areas, list) else []:
        if not isinstance(a, dict) or not a.get("name"):
            continue
        bits = [f"- {a['name']}" + (f" (mail to {', '.join(a['mailboxes'])})" if a.get("mailboxes") else "")]
        if a.get("role"):
            bits.append(f"role: {a['role']}")
        people = [p.get("name", "") + (f" <{p['address']}>" if p.get("address") else "") for p in a.get("people") or [] if isinstance(p, dict)]
        if people:
            bits.append("works closely with: " + ", ".join(people))
        if a.get("notes"):
            bits.append(f"notes: {a['notes']}")
        out.append("; ".join(bits))
    return "\n".join(out)
_REFUSED = re.compile(r"failed to authenticate|authentication_(error|failed)|not logged in|please run /login|claude auth login|"
                      r"oauth token (has expired|revoked)|invalid (bearer token|api key)", re.I)
_USED_UP = re.compile(r"(hit|reached) your [\w -]{0,30}limit|(usage|session|weekly|5-hour) limit (is |was )?reached|\brate_limit(_error)?\b", re.I)
_ORG = re.compile(r"oauth_org_not_allowed|not allowed for this organi[sz]ation|organi[sz]ation (has been|is|was) disabled|\b403\b.{0,200}organi[sz]ation|"
                  r"billing_error", re.I | re.S)
_BUSY = re.compile(r"\b529\b|overloaded", re.I)
_NET = re.compile(r"unable to connect to api|connection error|request timed out|fetch failed|getaddrinfo|ENOTFOUND|ECONNRE|ETIMEDOUT|FailedToOpenSocket", re.I)
_LONG = re.compile(r"prompt is too long", re.I)
_STOPPED = re.compile(r"rate_limit|overloaded|authentication|oauth_org|billing")       # the last message's error: there is no answer, whatever the exit code
_RESETS = re.compile(r"\bresets?\b(?: at)?:?\s*([^|.\n\"}]{2,50})", re.I)
_GONE = "No conversation found"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EPOCH = dt.datetime(1970, 1, 1)


def _today():
    d = dt.datetime.now()
    return f"{d:%A, %B} {d.day}, {d.year}"


def _when(v):
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).replace(tzinfo=None) if v else None
    except ValueError:
        return None


def _slash(v):
    """' | ' inside words becomes '/', everywhere in an input."""
    if isinstance(v, str):
        return v.replace(" | ", "/")
    if isinstance(v, dict):
        return {k: _slash(x) for k, x in v.items()}
    return [_slash(x) for x in v] if isinstance(v, (list, tuple)) else v


def _words(v):
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1, default=str)


def _id(m):
    return m.get("id") if isinstance(m, dict) else m


def _sum(u, *names):
    return sum(int(u.get(k) or 0) for k in names) if isinstance(u, dict) else 0


def _tokens(u):
    return _sum(u, "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def _hide(text, secret):
    """Takes the secret out of a text, and any 16 letters or more of it: an error text may hold only a part."""
    text, i = text.replace(secret, "[removed]"), 0
    while i + 16 <= len(secret):
        n = 16
        if secret[i:i + n] not in text:
            i += 1
            continue
        while i + n < len(secret) and secret[i:i + n + 1] in text:
            n += 1
        text = text.replace(secret[i:i + n], "[removed]")
    return text


def _typed(job):
    return bool(job["yours"] and (job["kind"] == "words" if job["role"] == "card" else (job["asker"] or {}).get("call") == "main.chat"))


def _key(job):
    """What may have only one turn at a time: a card (its helper, its edit and its check), the main session."""
    if job["role"] == "main":
        return "main"
    return "card:" + job["card"] if job["card"] and (job["role"] == "card" or job["brief"] in CARD_JOBS) else None


def _order(job):
    """His typing; then what he pressed (the Card button too); then turns on cards that exist, checks and the other runs; then new cards from arriving
    mail, newest message first."""
    if _typed(job):
        return (0, 0, job["job"])
    if job["yours"]:
        return (1, 0, job["job"])
    if job["kind"] == "write":
        when = _when(job["date"]) or _when(job["queued"]) or EPOCH
        return (3, -(when - EPOCH).total_seconds(), job["job"])  # not .timestamp(): Windows refuses it for dates about 1970
    return (2, 0, job["job"])


class _Limits(ctypes.Structure):               # JOBOBJECT_EXTENDED_LIMIT_INFORMATION; only flags is used
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wt.DWORD), ("sizes", ctypes.c_size_t * 2), ("active", wt.DWORD), ("affinity", ctypes.c_size_t),
                ("priority", wt.DWORD * 2), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


class _Box:
    """A Windows job object around one run: closing it ends the run and everything it started; so does the desk's own end."""

    def __init__(self, proc):
        self.k = k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wt.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
        k.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        k.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        k.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
        k.CloseHandle.argtypes = [wt.HANDLE]
        self.h, self.lock = k.CreateJobObjectW(None, None), threading.Lock()
        limits = _Limits(flags=0x2000)                                                      # kill on close
        self.ok = bool(self.h and k.SetInformationJobObject(self.h, 9, ctypes.byref(limits), ctypes.sizeof(limits)) and
                       k.AssignProcessToJobObject(self.h, int(proc._handle)))

    def end(self):
        with self.lock:
            if self.h:
                self.k.TerminateJobObject(self.h, 1)
                self.k.CloseHandle(self.h)
                self.h = None


class Runner:
    def __init__(self, desk):
        self.desk = desk
        self._db = dbx.open(desk.data_dir)
        self._db.ensure(SCHEMA)
        self._claude = None                        # the program's command, found when first needed; tests put a stand-in here
        self._cond = threading.Condition()
        self._live = {}                            # job number -> {"job", "key", "place", "proc", "box", "pass", "ended"}
        self._halt = self._poke = False
        # every run waits: {"kind": "signin" or one of WAITS, "print" of the sign-in then in use ("": none saved), "next": when one job may try, "probe": it}
        self._held = None
        self._aside, self._wait = {}, {}           # job number -> when it is tried again: one set aside; one whose answer or cut-off was not taken
        self._banner = None
        self._added, self._added_bad = [], {}      # your additions' processes that run now; name -> why a timed job failed the last time
        self._need_link = set()                    # jobs taken up at start that use mail: they wait until the add-on is linked
        with self._db.read() as con:
            self._old = {r["id"] for r in con.execute("SELECT id FROM runner_jobs")}       # an earlier desk's jobs, left alone until resume
        self._thread = threading.Thread(target=self._loop, name="desk-runner", daemon=True)

    # ------------------------------------------------------------------------------------------------------- helper
    def helper(self, card=None, message=None, kind=None, sub_card=None, messages=None, yes=None, yours=False, asker=None, shown=False, not_shown=None,
               own_sent=False, date=None, job=None):
        """Starts or continues the session for one card.  Takes: card, message (words, or anything JSON-able), kind (write, new_message, button, words,
        main_question, due, reopen, again, fix, answer), sub_card, messages (store numbers it takes up), yes (the press's one-use yes {id, type,
        items}), yours (your press or words started it), asker {"call", "args"} or none, shown and not_shown (how it stood when asked: not used, the
        turn's record is made when the turn starts, see _seen), own_sent (the card was made from a question or promise in your own sent mail), date
        (kind write: the newest message's date, for the queue's order).  Gives: {"queued": job}; its final words go to the asker.  Internal: job (the
        queue, when its turn has come): the result of take_turn."""
        if job is None:
            if kind not in KINDS:
                raise ValueError(f"no such kind: {kind}")
            self._card_folder(card)                                                      # refuses a card id that cannot name a folder
            of = message.get("of", message) if isinstance(message, dict) else {}
            rule_press = bool(yours and kind == "button" and isinstance(of, dict) and of.get("pressed") == "Make a rule")
            return self.take_turn(job=self._job(
                "card", "card", card=card, sub_card=sub_card, kind=kind, message=message, messages=messages, yes=yes, yours=yours, asker=asker, date=date,
                turn={"yours": bool(yours), "rule_press": rule_press, "own_sent": bool(own_sent), "words": _words(message) if kind == "words" and yours else None}))
        try:
            record = self.desk.cards.record(card=job["card"], for_card=job["card"], role="card")
        except Exception as e:  # noqa: BLE001 - without it a new session would write from nothing, and what you have been shown is not known
            return self.take_turn(job=job, broken=f"the card's record could not be read: {type(e).__name__}: {e}")
        job["turn"].update(self._seen(record))
        fill = {n: self.desk.settings.get(s) for n, s in (("first name", "first_name"), ("about me", "about_me"), ("look-back span", "look_back_days"),
                                                          ("report back", "report_back"), ("areas", "areas"))}
        fill["style note"] = self._style_note()
        if self._session("card:" + job["card"]) is None:
            out = {"gone": True}
        else:
            out = self.take_turn(job=job, fill=fill)
        if out.get("gone"):                        # a first turn, or Claude no longer holds the session (or it grew too long): a new one from the record
            out = self.take_turn(job=job, fill=fill, before="The card's record:\n" + _words(record), new=True)
        return out

    @staticmethod
    def _seen(record):
        """What you have been shown, as the card's record says it when the turn starts: record["seen"] = {"shown": bool, "not_shown": [sub-cards]}.
        Where it does not say, nothing counts as shown."""
        record = record if isinstance(record, dict) else {}
        seen, card = record.get("seen"), record.get("card")
        if isinstance(seen, dict):
            return {"shown": seen.get("shown") is True, "not_shown": [str(s) for s in seen.get("not_shown") or []]}
        subs = (card.get("sub_cards") if isinstance(card, dict) else None) or []
        return {"shown": False, "not_shown": [str(s.get("sub_card")) for s in subs if isinstance(s, dict)]}

    # --------------------------------------------------------------------------------------------------------- once
    def once(self, brief=None, input=None, asker=None, yours=False, card=None, messages=None, folder=None, job=None):  # noqa: A002 - the map's word
        """A single run with no memory.  Takes: brief (card_edit, card_check, sorting, sent, rule_check, style, builder), input (words, or anything JSON-able),
        asker {"call", "args"}, yours (the check of a turn your press or words started, or your Approve), card, messages (what it reads: store
        numbers; for sorting {id, mailbox, message_id, date, channel, thread} each), folder (builder: its additions folder, a full path).
        Gives: {"queued": job}; its answer goes to the asker.  Internal: job, as in helper."""
        if job is None:
            if brief not in ONCE:
                raise ValueError(f"no such brief for a single run: {brief}")
            if not asker:
                raise ValueError("say who asks")
            if brief == "builder" and not (folder and os.path.isabs(folder) and os.path.isdir(folder)):
                raise ValueError("a builder run names its additions folder")
            if brief == "sorting" and not (messages and all(isinstance(m, dict) and m.get("id") for m in messages)):
                raise ValueError("a batch run names its messages: id, mailbox, message_id, date (a text: channel, message_id, thread)")
            return self.take_turn(job=self._job(ONCE[brief], brief, card=card, message=input if brief == "builder" else _slash(input), messages=messages,
                                                yours=yours, asker=asker, folder=folder))
        return self.take_turn(job=job, fill={"first name": self.desk.settings.get("first_name"), "areas": self.desk.settings.get("areas")})

    # --------------------------------------------------------------------------------------------------------- main
    def main(self, message=None, message_id=None, card=None, asker=None, yours=False, job=None):
        """Starts or continues today's main session.  Takes: message, message_id (your own chat message's "chat:..." id; kept only when main.chat
        asks), card (the open card, or the card that asks), asker {"call", "args"}, yours (your press started it).  Gives: {"queued": job}; its final
        words go to the asker.  A second call for the midnight notes while one is in the queue answers that one.  Internal: job, as in helper."""
        if job is None:
            call = (asker or {}).get("call")
            own = call == "main.chat" and str(message_id or "").startswith("chat:")
            return self.take_turn(job=self._job("main", "main", card=card, message=message, yours=own or yours, asker=asker,
                                                kind="notes" if call == "main.new_day" else None,
                                                turn={"yours": bool(own or yours), "message_id": message_id if own else None,
                                                      "card": None if own or card is None else str(card),       # the card whose request this is
                                                      "words": _words(message) if own else None}))
        fill = {n: self.desk.settings.get(s) for n, s in (("first name", "first_name"), ("about me", "about_me"), ("areas", "areas"))}
        fill["style note"] = self._style_note()
        notes = line(self.desk, "main.notes", lambda: self.desk.main.notes(), default={})
        fill["notes"] = notes.get("notes") if isinstance(notes, dict) else notes
        out = self.take_turn(job=job, fill=fill)
        return self.take_turn(job=job, fill=fill, new=True) if out.get("gone") else out      # the notes are in its brief

    # ---------------------------------------------------------------------------------------------------- take_turn
    def take_turn(self, job, fill=None, before=None, new=False, broken=None):
        """One turn.  Takes: job (see the top of this file). A new one (no number yet) is saved in the queue; one still waiting is left there for the
        queue; one whose answer was saved is handed on; a running one is run: with fill (what goes in the brief's placeholders), before (the card's
        record), new (start a new session), or broken (why it cannot be run, or was cut off: it counts as a failed run).
        Gives: {"queued": job} / {"ok": True, "words", "tokens", "seconds"} / {"ok": False, "why"} (with "again": True when it is tried once more) /
        {"gone": True} (the session is gone, or too long to go on: the one who asked starts a new one) / {"held": "signin" or one of WAITS} (Claude
        takes no run: the job waits) / {"ended": True}."""
        if not job.get("job"):
            return {"queued": self._save(job)}
        if job["state"] == "answered":
            return self._hand_on(job)
        if job["state"] == "waiting":
            self._wake()
            return {"queued": job["job"]}
        began = time.monotonic()
        if broken:
            got = {"ok": False, "why": broken}
        else:
            try:
                got = self._turn(job, fill or {}, before, new)
            except Exception as e:  # noqa: BLE001 - a run that cannot even start is a failed run
                self.desk.log.exception("job %s could not be run", job["job"])
                got = {"ok": False, "why": f"it could not be started ({type(e).__name__})"}
        live = self._live.get(job["job"]) or {}
        if got.get("tokens"):
            self.count(job=job, tokens=got["tokens"], seconds=round(time.monotonic() - began, 1))
        if live.get("ended"):
            return {"ended": True}                              # its card closed: not a failure, and what it said is dropped
        if self._halt:
            return {"ended": True}                              # the desk is stopping: resume finds the job cut off
        if got.get("acted"):
            job["yes"] = None                                   # a one-use yes dies with a turn that could have used it
        job["begun"] = bool(job.get("begun") or got.get("tokens"))
        if got.get("gone"):
            return got
        if got.get("held"):                                     # Claude takes no run now: not a failure, it waits
            self._held_up(job, got)
            return {"held": got["held"]}
        if got.get("on_again"):
            self._say(None)
        if got["ok"]:
            self._answer(job, {"ok": True, "words": got["words"], "why": None})
            self._hand_on(job)
            return {k: got.get(k) for k in ("ok", "words", "tokens", "seconds")}
        self.desk.log.warning("job %s (%s) failed: %s", job["job"], job["brief"], got["why"])
        if not job["tries"] and job["kind"] != "notes" and not job.get("final"):
            self._change(job, state="waiting", tries=1, limited=0, yes=job["yes"])
            return {"ok": False, "why": got["why"], "again": True}
        self._answer(job, {"ok": False, "words": None, "why": got["why"]}, untold=True)
        self._hand_on(job)
        return {"ok": False, "why": got["why"]}

    def _held_up(self, job, got):
        """A run Claude did not take: the job waits. After an answer of its own it goes behind the others; after IN_A_ROW of them it is set aside: it is
        tried again every ASIDE_S, holds up no other, and its card says that it waits."""
        kind, n = got["held"], (job.get("limited") or 0) + (1 if got.get("own") else 0)
        self._change(job, state="waiting", limited=n)
        if n < IN_A_ROW or not got.get("own"):
            if kind != "signin" and got.get("own"):
                self._say(f"{WAITS[kind]}. Everything waits and goes on {got.get('until') or 'as soon as Claude lets it'}.")
            elif kind == "signin" and got.get("first"):
                self._say(None)                                 # another hold's banner, if one was up
                self._signin_card()
            return
        why = "Claude's sign-in was refused for it" if kind == "signin" else WAITS[kind]
        if n == IN_A_ROW and (job["role"] == "card" or job["brief"] in CARD_JOBS):
            line(self.desk, "cards.note", lambda: self.desk.cards.note(card=job["card"], line=f"Waiting on Claude, not failed: {why}. It is tried again by itself."))
        elif n == IN_A_ROW:
            line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
                "kind": "problem", "key": "claude-waiting", "title": "Some work waits on Claude", "text": f"{why}. Nothing failed; it is tried again by itself."}))
        with self._cond:
            alone = not [j for j in self._rows() if j["state"] == "waiting" and j["job"] not in self._aside]
            clear = alone and self._held is not None and self._held["kind"] != "signin" and self._held["probe"] is None
            if clear:                                           # nothing else is known to wait: what comes next is simply tried
                self._held = None
        if clear:
            self._say(None)

    def _told(self, job, step, name, call):
        """One line of a failure, once only, also when a later one of them has to be tried again. An error goes up."""
        if step not in job.setdefault("told", []):
            line(self.desk, name, call, raises=True)
            job["told"].append(step)

    def _failed(self, job, why):
        """What the job's kind says in FAILS, once it has failed for good. An error goes up: the job is kept, and what is missing is done later."""
        card, args = job["card"], (job["asker"] or {}).get("args") or {}
        if job["brief"] == "card_edit":
            return                                              # cards.judge hears it and goes on with the helper's own words
        if job["role"] == "card" or job["brief"] == "card_check":
            self._told(job, "failed", "cards.failed", lambda: self.desk.cards.failed(card=card, why=why))
        elif job["brief"] == "sorting":
            self._open_each(job)
        elif job["brief"] == "builder":
            self._told(job, "undo", "changes.undo", lambda: self.desk.changes.undo(change=args.get("change")))
        elif job["brief"] in ("rule_check", "style"):
            rule = args.get("rule")
            note = {"kind": "problem", "key": "style-note", "title": "The style note was not written", "text": "The old one stays. " + why,
                    "buttons": [{"face": "Try again", "does": {"call": "setup.style", "args": {}}}]}
            if job["brief"] == "rule_check":
                note = {"kind": "problem", "key": f"rule-check-{rule}", "title": "A rule could not be checked", "text": why, "rule": rule,
                        "buttons": [{"face": "Try again", "does": {"call": "rules.check", "args": {"rule": rule}}}]}
            self._told(job, "note", "cards.open_note", lambda: self.desk.cards.open_note(content=note))
        elif job["role"] == "main" and job["kind"] != "notes":
            call = (job["asker"] or {}).get("call")
            self._chat_failed(job, why)
            if card and call != "main.chat":
                self._told(job, "card", "cards.note", lambda: self.desk.cards.note(card=card, line="There is no answer from the main session: " + why))

    def _open_each(self, job):
        """A batch failed twice: each message gets its card, and is sorted once it has it. One that gets none is tried again later, the others are not."""
        bad, told = None, job.setdefault("told", [])
        for m in job["messages"]:
            names = ("channel", "message_id", "thread") if m.get("channel") not in (None, "email") else ("mailbox", "message_id", "date")
            try:
                if f"open {m['id']}" not in told:
                    got = line(self.desk, "cards.open", lambda: self.desk.cards.open(**{k: m.get(k) for k in names}), default={"none": 1}, raises=True)   # noqa: B023
                    if isinstance(got, dict) and got.get("none"):
                        continue                                 # cards is not built
                    if not isinstance(got, dict) or got.get("card") is None:
                        raise RuntimeError(f"message {m['id']} got no card")
                    told.append(f"open {m['id']}")
                self._told(job, f"mark {m['id']}", "store.mark", lambda: self.desk.store.mark(ids=[m["id"]], state="sorted"))    # noqa: B023
            except Exception as e:  # noqa: BLE001 - the others still get theirs
                bad = e
        if bad is not None:
            raise bad

    def _chat_failed(self, job, why):
        """The chat says a main session turn did not go through, and offers your own message to send again."""
        own = job["turn"].get("message_id")
        self._told(job, "chat", "web.refresh", lambda: self.desk.web.refresh(change={
            "chat": {"failed": why, "message_id": own, "send_again": job["message"] if own else None}}))

    def _answer(self, job, done, untold=False):
        """Saved before it is handed on. untold: what the failure's kind asks (_failed) is still to do."""
        job.update(state="answered", done={"job": job["job"], **done}, untold=untold)
        n = FIELDS.get(job["brief"])
        if n and done["ok"]:
            job["done"]["rows"] = [[f.strip() for f in x.split(" | ", n - 1)] for x in done["words"].splitlines() if x.strip()]
        self._change(job, state="answered", done=job["done"])

    def _hand_on(self, job):
        """Calls the one who asked again, with the answer and what was saved with the job; a failure first has its own lines (_failed). What is not taken
        is handed on again after AGAIN_S; an answer refused that often counts as a failure, so it is shown and never just dropped."""
        asker, done, taken = job["asker"], job["done"], True
        if self._halt:
            return {"ok": False, "why": "the desk is stopping: handed on at the next start"}
        if job.get("untold"):
            try:
                self._failed(job, done["why"])
            except Exception as e:  # noqa: BLE001 - kept until it is taken
                return self._later(job, "its failure's line", e)
            self._change(job, untold=False)
        if asker:
            name = asker["call"]
            if getattr(self.desk, name.split(".")[0], None) is None:
                self.desk.log.info("the answer of job %s is dropped: %s is not built yet", job["job"], name.split(".")[0])
            else:
                try:
                    self._askers()[name]({**(asker.get("args") or {}), "done": done})
                except Exception as e:  # noqa: BLE001 - kept, and handed on again
                    if (job.get("handed") or 0) < len(AGAIN_S):
                        return self._later(job, name, e)
                    self.desk.log.error("the answer of job %s was never taken by %s: %s: %s", job["job"], name, type(e).__name__, e)
                    if done["ok"] and job["kind"] != "notes":
                        self._answer(job, {"ok": False, "words": None, "why": "its answer could not be taken"}, untold=True)
                        return self._hand_on(job)
                    taken = False                               # the failure has been told; the notes are asked for again by the engine
        self._drop(job["job"])
        if job["kind"] == "notes" and done["ok"] and taken:
            self._drop_session("main")                          # the notes are kept, so tomorrow starts fresh
        return {"ok": done["ok"], "words": done["words"], "why": done["why"]}

    def _later(self, job, what, e):
        n = job.get("handed") or 0
        self.desk.log.error("job %s, %s, is tried again later: %s: %s", job["job"], what, type(e).__name__, e)
        with self._cond:
            self._wait[job["job"]] = time.monotonic() + AGAIN_S[min(n, len(AGAIN_S) - 1)]
        self._change(job, handed=n + 1)
        return {"ok": False, "why": "its answer was not taken"}

    def _askers(self):
        """The only ones who can be asked back (take_turn's list)."""
        return {"cards.press": lambda a: self.desk.cards.press(**a), "cards.say": lambda a: self.desk.cards.say(**a),
                "cards.judge": lambda a: self.desk.cards.judge(**a), "sort.batch": lambda a: self.desk.sort.batch(**a),
                "sort.sent": lambda a: self.desk.sort.sent(**a), "rules.propose": lambda a: self.desk.rules.propose(**a),
                "rules.edit": lambda a: self.desk.rules.edit(**a), "main.help": lambda a: self.desk.main.help(**a),
                "main.chat": lambda a: self.desk.main.chat(**a), "main.card_replied": lambda a: self.desk.main.card_replied(**a),
                "main.open_page": lambda a: self.desk.main.open_page(**a), "main.new_day": lambda a: self.desk.main.new_day(**a),
                "changes.apply": lambda a: self.desk.changes.apply(**a), "changes.reapply": lambda a: self.desk.changes.reapply(**a),
                "setup.style": lambda a: self.desk.setup.style(**a)}

    def _hold(self, kind, mark):
        """Every run waits; one job tries again after HOLD_S. Gives: True when it was not so already."""
        with self._cond:
            first = self._held is None or self._held["kind"] != kind
            self._held = {"kind": kind, "print": mark, "next": time.monotonic() + HOLD_S.get(kind, HOLD_S["usage"]), "probe": None}
            return first

    def _set_aside(self, job):
        """This job's own answer holds up no other: if it was the one trying, the next one tries at once."""
        with self._cond:
            self._aside[job["job"]] = time.monotonic() + ASIDE_S
            if self._held is not None and self._held["probe"] == job["job"]:
                self._held.update(next=0, probe=None)

    def _say(self, banner):
        """The page's banner, when it changes."""
        if banner != self._banner:
            self._banner = banner
            line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"banner": banner}))

    def _signin_card(self):
        line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "problem", "key": "claude-signin", "title": "Claude's sign-in is refused or has expired",
            "text": "No card can be written. Make a new sign-in with claude setup-token and save it here. Everything in line goes on by itself after that."}))

    # -------------------------------------------------------------------------------------------------- the run itself
    def _turn(self, job, fill, before, new):
        token = self.desk.accounts.secret(name="claude signin")
        with self._cond:
            if self._held is not None and self._held["probe"] != job["job"]:
                return {"held": self._held["kind"]}             # another run was refused a moment ago, and it is said already
        if not token:
            return {"held": "signin", "first": self._hold("signin", "")}
        key = _key(job) if job["role"] in ("card", "main") else None
        sid = None if new or not key else self._session(key)
        resume = sid is not None
        sid = sid or str(uuid.uuid4())
        model = self.desk.settings.get("ai_model") or "opus"
        added = line(self.desk, "changes.load", lambda: self.desk.changes.load(kind="brief", brief=job["brief"]), default={})
        brief = self._brief(job, fill, (added or {}).get("lines") if isinstance(added, dict) else None)
        message = self._message(job, fill, before)
        cwd = self._card_folder(job["card"]) if job["role"] == "card" else job["folder"] or os.path.join(self.desk.data_dir, "runs", "empty", job["role"])
        os.makedirs(cwd, exist_ok=True)
        path = os.path.join(self.desk.data_dir, "runs", f"brief-{job['job']}.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        turn = {**job["turn"], "yes": job["yes"]}
        given = self.desk.tools.issue_pass(role=job["role"], card=job["card"] if job["role"] == "card" else None, turn=turn)["pass"]
        live = self._live.setdefault(job["job"], {"job": job, "key": _key(job)})
        box = None
        try:
            with open(path, "w", encoding="utf-8", errors="replace") as f:
                f.write(brief)
            args = self._line(job["role"], model, path, sid, resume, bool(key), job["folder"])
            with self._cond:
                if live.get("ended") or self._halt:
                    return {"ended": True}
                if key:
                    self._keep_session(key, sid)                # before it starts, so a run cut off is carried on, not begun twice
                proc = subprocess.Popen(args, cwd=cwd, env=self._env(given, token), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, creationflags=NO_WINDOW)
                box = _Box(proc) if os.name == "nt" else None
                live.update(proc=proc, box=box)
                live["pass"] = given
            began, late = time.monotonic(), False
            try:
                out, err = proc.communicate(message.encode("utf-8", "replace"), timeout=TIMEOUT.get(job["role"], TIMEOUT_ANY))
            except subprocess.TimeoutExpired:
                late = True
                self._kill(live)
                out, err = proc.communicate()
            got = self._read(out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), proc.returncode, late, resume)
            got["seconds"] = round(time.monotonic() - began, 1)
            for secret in (given, token):                       # before anything is cut, so no part of one is left
                for k in ("why", "words", "until"):
                    if got.get(k):
                        got[k] = _hide(got[k], secret)
            if got.get("why"):
                got["why"] = got["why"][-300:]
            if got.get("long") and resume and not job.get("anew"):
                self._change(job, anew=1)                       # too long to go on: once, a new session from the card's record or the day's notes
                got["gone"] = True
            if got.get("gone"):
                with self._cond:
                    if not live.get("ended"):
                        self._forget_session(key)
            if got.get("held"):
                got["own"] = True
                if (job.get("limited") or 0) + 1 >= IN_A_ROW:
                    self._set_aside(job)
                else:
                    got["first"] = self._hold(got["held"], self._print(token))
            elif got.get("ok") or got["tokens"]:                # Claude took the run
                with self._cond:
                    if self._held is not None and self._held["probe"] == job["job"]:
                        self._held, got["on_again"] = None, True
            return got
        finally:
            self.desk.tools.issue_pass(end=given)
            live.update(proc=None, box=None)
            live["pass"] = None
            if box:
                box.end()
            try:
                os.remove(path)
            except OSError:
                pass

    def _line(self, role, model, brief, sid, resume, memory, folder):
        """The whole restricted line, the same on every turn. No pass, no sign-in, no words of a message."""
        tools, allowed, never, more = "", [], NEVER, []
        servers = {}
        if role in DOOR:
            py = sys.executable
            quiet = os.path.join(os.path.dirname(py), "pythonw.exe")
            servers = {"door": {"command": quiet if os.path.isfile(quiet) else py, "args": ["-I", os.path.join(HERE, "door_mcp.py")]}}
            tools, allowed = "Read,Glob,Grep,WebSearch", ["mcp__door__" + t for t in DOOR[role]] + ["WebSearch"]
        elif role == "builder":                                  # P9: it can write and edit only in its additions folder
            where = os.path.realpath(folder).replace("\\", "/")
            where = "//" + where[0].lower() + where[2:] if where[1:2] == ":" else where
            tools, allowed, never = "Read,Glob,Grep,Write,Edit", [f"Write({where}/**)", f"Edit({where}/**)"], "Bash,PowerShell,NotebookEdit,WebFetch,WebSearch"
            more = ["--add-dir", HERE]                           # the desk's program files, to read
        out = [*self._program(), "-p", "--disable-slash-commands", "--model", model, "--output-format", "stream-json", "--verbose", "--tools", tools]
        if allowed:
            out += ["--allowedTools", ",".join(allowed)]
        out += ["--disallowedTools", never, "--mcp-config", json.dumps({"mcpServers": servers}), "--strict-mcp-config", "--setting-sources", "", "--restricted",
                "--permission-mode", "default", "--permission-prompts", "none", "--append-system-prompt-file", brief, "--system-prompt-snapshot", "off", *more]
        return out + (["--resume" if resume else "--session-id", sid] if memory else ["--no-session-persistence"])

    def _program(self):
        if self._claude is None:
            found = shutil.which("claude")
            if not found:
                raise FileNotFoundError("the claude program is not on this computer")
            self._claude = [found]
        return self._claude

    def _env(self, given, token):
        env = {k: v for k, v in os.environ.items() if not re.match(r"CLAUDE|ANTHROPIC", k, re.I)}
        config = os.path.join(self.desk.data_dir, "claude")
        os.makedirs(config, exist_ok=True)
        env.update(CLAUDE_CODE_OAUTH_TOKEN=token, CLAUDE_CONFIG_DIR=config, DESK_PASS=given, DESK_DOOR=f"http://127.0.0.1:{self.desk.port}/door", **READS_NOTHING)
        return env

    @staticmethod
    def _read(out, err, code, late, resume):
        """What a run said: its last result line. Only what Claude itself reports as an error is read as one, never the words of an answer."""
        res, acted, last, rate, used, retry = {}, False, "", {}, {}, None      # last: the last message's own error; a notice before it does not count
        for x in out.splitlines():
            try:
                e = json.loads(x)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            if e.get("type") == "result":
                res = e
            elif e.get("type") == "rate_limit_event":
                rate = e.get("rate_limit_info") or {}
            elif e.get("subtype") == "api_retry":
                retry = e
            elif e.get("type") == "assistant":
                last, retry, m = str(e.get("error") or ""), None, e.get("message") if isinstance(e.get("message"), dict) else {}
                content, n = m.get("content"), str(m.get("id") or len(used))
                used[n] = max(used.get(n, 0), _tokens(m.get("usage")))           # one message comes in several events, with the same usage
                acted = acted or any(isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "mcp__door__mail"
                                     for c in (content if isinstance(content, list) else []))
        # a run that ended says it all; one that was stopped has only what its messages said
        models = res.get("modelUsage") if isinstance(res.get("modelUsage"), dict) else {}
        tokens = max(_tokens(res.get("usage")), sum(used.values()), sum(
            _sum(u, "inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens") for u in models.values()))
        got = {"tokens": tokens, "acted": acted}
        if late:
            if retry is not None:                                # Claude Code was still trying to reach Claude
                status = retry.get("error_status")
                return {**got, "held": "net" if status is None else "usage" if status == 429 else "busy"}
            return {**got, "ok": False, "why": "it took too long"}
        stopped = bool(res.get("is_error") or _STOPPED.search(last))
        if code == 0 and res and not stopped:
            return {**got, "ok": True, "words": str(res.get("result") or "")}
        own = " ".join(x for x in (last, str(res.get("result") or "") if stopped else "", " ".join(map(str, res.get("errors") or []))) if x)
        said = (own + " " + err[-2000:]).strip()
        own = own if res else said                               # what its other programs wrote on stderr says nothing about Claude
        if resume and _GONE in said:
            return {**got, "gone": True}
        if _LONG.search(own):
            return {**got, "ok": False, "why": own, "long": True}
        if _USED_UP.search(said) or rate.get("status") == "rejected":
            until, at = _RESETS.search(said), rate.get("resetsAt")
            until = "when it resets: " + until[1].strip() if until else None
            if rate.get("status") == "rejected" and isinstance(at, (int, float)):
                try:
                    t = dt.datetime.fromtimestamp(at)
                    until = f"{t:%A} at {t.hour % 12 or 12}:{t:%M %p}"
                except (OSError, OverflowError, ValueError):
                    pass
            return {**got, "held": "usage", "until": until}
        for kind, words in (("org", _ORG), ("busy", _BUSY), ("net", _NET)):
            if words.search(own):
                return {**got, "held": kind}
        if _REFUSED.search(said):
            return {**got, "held": "signin"}
        return {**got, "ok": False, "why": said or f"it ended without an answer ({code})"}            # cut by _turn, once the secrets are out

    def _brief(self, job, fill, lines):
        with open(os.path.join(HERE, "briefs", job["brief"] + ".md"), encoding="utf-8") as f:
            text = f.read()
        if "{writing guide}" in text:                            # put in first, so its own places are filled too
            with open(os.path.join(HERE, "briefs", "writing.md"), encoding="utf-8") as f:
                text = text.replace("{writing guide}", f.read().strip().replace("# Writing guide", "## Writing guide", 1))
        days =fill.get("look-back span") or 365
        v = {"first name": fill.get("first name") or "the owner", "about me": fill.get("about me") or "(nothing noted)", "today": _today(),
             "style note": fill.get("style note") or "(none yet)", "look-back span": "the last year" if days == 365 else f"the last {days} days",
             "report back": "on" if fill.get("report back") is True else "off", "additions folder": job["folder"] or "(none)",
             "notes": fill.get("notes") or "(none)", "areas": _areas_text(fill.get("areas")) or "(none given)",
             "area names": ", ".join(a["name"] for a in fill.get("areas") or [] if isinstance(a, dict) and a.get("name")) or "none"}
        text = _PLACE.sub(lambda m: str(v[m[1]]), text)          # in one pass: words put in are not filled again
        return text + ("\n\n" + "\n".join(map(str, lines)) if lines else "")

    def _message(self, job, fill, before):
        name, top = fill.get("first name") or "the owner", []
        if job["tries"] or job.get("begun"):
            top.append("This turn was begun before and did not finish. Look at what is already done, and do not do it twice.")
        if job["role"] == "card":
            top.append(KINDS[job["kind"]].replace("{first name}", name))
            if job["sub_card"]:
                top.append(f"It is about sub-card {job['sub_card']} only.")
        elif job["role"] == "main" and job["kind"] != "notes":
            own = job["turn"].get("message_id")
            top.append(f"{name}'s own message in this chat." if own else f"This turn was not started by {name}'s own chat message.")
            if job["card"]:
                top.append(f"The open card is {job['card']}." if own else f"It is about card {job['card']}.")
        if not top:
            top.append("What this run is given:")                # so no words of a message ever stand first, where "/", "!" or "#" could be a command
        return self._plain("\n\n".join(x for x in (before, "\n".join(top), _words(job["message"]) if job["message"] is not None else "") if x))

    @staticmethod
    def _plain(text):
        """Claude Code reads the file an "@path" in its input names, by itself, before the model sees the words. "@ path" names none. Addresses stay."""
        return _MENTION.sub("@ ", text)

    def _style_note(self):
        try:
            v = self.desk.settings.get("style_note")
        except ValueError:
            return ""                                            # settings has no such choice yet
        return v if isinstance(v, str) else ""

    def _card_folder(self, card):
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,60}", str(card)):
            raise ValueError("not a card's id")
        return os.path.join(self.desk.data_dir, "cards", str(card))

    # ------------------------------------------------------------------------------------------------------- resume
    def resume(self):
        """At start: takes up the saved queue in the same order, sees to what the stop cut off, and then to the messages left over.
        Takes: nothing.  Gives: {"taken_up": jobs still in line, "failed": cards whose run was cut off, "sorted": messages given to the sorter}."""
        with self._cond:
            old = [j for j in self._rows() if j["job"] in self._old]
            for p in glob.glob(os.path.join(glob.escape(os.path.join(self.desk.data_dir, "runs")), "brief-*.md")):      # of turns killed with the desk
                if os.path.basename(p)[6:-3] not in map(str, self._live):
                    self._remove(p)
        link = line(self.desk, "mailsvc.listen", lambda: self.desk.mailsvc.listen())
        linked = isinstance(link, dict) and bool(link.get("linked"))
        taken, failed, went, cut = [], 0, set(), {j["job"] for j in old if j["state"] in ("running", "cut")}
        for j in old:
            if j["job"] in cut:
                failed += self._safely(j, lambda: self._cut(j, went)) or 0               # noqa: B023 - called at once
        for j in sorted((j for j in old if j["job"] not in cut), key=_order):
            if j["state"] == "waiting":
                if j["role"] in ("card", "main") and not linked:
                    self._need_link.add(j["job"])
                taken.append(j["job"])
            self._safely(j, lambda: self.take_turn(job=j))       # noqa: B023 - called at once
        with self._cond:
            self._old = set()
        self._wake()
        left = []
        try:
            left = self._left_over(went)
        except Exception as e:  # noqa: BLE001 - tried again at the next start
            self.desk.log.error("messages left over were not seen to: %s: %s", type(e).__name__, e)
        return {"taken_up": len(taken), "failed": failed, "sorted": len(left) + len(went)}

    def _safely(self, job, call):
        try:
            return call()
        except Exception as e:  # noqa: BLE001 - one job must not keep the others from being taken up
            self.desk.log.error("job %s was not taken up: %s: %s", job["job"], type(e).__name__, e)

    def _cut(self, j, went):
        """Sees to a cut-off run; what is not taken is kept in the queue (state cut) and tried again, its messages with it."""
        self._change(j, state="cut")
        try:
            return self._cut_off(j, went)
        except Exception as e:  # noqa: BLE001
            self._later(j, "what its cut-off asks", e)
            return 0

    def _cut_off(self, j, went):
        """A run the stop cut off: a card's counts as failed; the others start again from the step that asked; never as a bare run. An error goes up.
        Gives: 1 for a card's, else 0."""
        why, args = "the desk stopped while it was working", (j["asker"] or {}).get("args") or {}
        call = (j["asker"] or {}).get("call")
        if j["role"] == "card" or (j["brief"] == "card_check" and (j.get("handed") or 0) >= len(AGAIN_S)):      # a check nobody can start: shown as failed
            line(self.desk, "cards.failed", lambda: self.desk.cards.failed(card=j["card"], why=why), raises=True)
        elif j["brief"] in CARD_JOBS:
            line(self.desk, "cards.judge", lambda: self.desk.cards.judge(**args), raises=True)
        elif j["brief"] in ("sorting", "sent"):
            ids = [_id(m) for m in j["messages"]]
            if ids:
                line(self.desk, "sort.new_mail", lambda: self.desk.sort.new_mail(ids=ids), raises=True)
                went.update(ids)
        elif j["brief"] == "rule_check":
            line(self.desk, "rules.check", lambda: self.desk.rules.check(rule=args.get("rule")), raises=True)
        elif j["kind"] != "notes":                               # the notes: the engine asks again at its next look
            # a chat message (the chat says it was cut off, and main.chat hears it), a builder run (its saved copy put back, and its card told), the style
            # note, and a main session turn that a card, a page or an answer started: they end as failed, and the one that asked is told
            if call == "main.chat":
                why = "Your message was cut off: " + why + "."
            j["final"] = True
            self._safely(j, lambda: self.take_turn(job=j, broken=why))
            return 0
        self._drop(j["job"])
        return int(j["role"] == "card")

    def _left_over(self, went):
        """Messages not marked sorted, on no card, in no queued job and not held. Gives: the ones given to the sorter."""
        setup = _when(self.desk.settings.get("setup_finished"))
        first = _when(self.desk.settings.get("text_link_first_connected"))
        if setup is None or getattr(self.desk, "store", None) is None:
            return []                                            # nothing until first run has reached the sorter
        busy = set(went) | {_id(m) for j in self._rows() for m in j["messages"]}
        rows = [m for m in self.desk.store.get(state="new") if not m.get("hand_on") and not m.get("card") and m["id"] not in busy]   # hand_on: the collector's
        if not rows:
            return []
        hand, rest = (line(self.desk, "gate.drafts", lambda: self.desk.gate.drafts()) or {}).get("handovers") or [], []
        for m in rows:
            when = _when(m.get("date"))
            if m["channel"] == "text" and (first is None or when is None or when < max(setup, first)):
                continue
            if m["direction"] == "out":
                mine = self._handover(m, hand)
                if mine is not None:
                    if mine["state"] == "not_known":
                        line(self.desk, "gate.check_sent", lambda: self.desk.gate.check_sent(draft=mine["id"]))         # noqa: B023
                    elif mine["state"] != "sending":
                        line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=[m["id"]], state="sorted"))      # noqa: B023
                    continue
            got = line(self.desk, "cards.add_message", lambda: self.desk.cards.add_message(thread=m["thread"], message=m["id"]), default="failed")   # noqa: B023
            if got != "failed" and not (isinstance(got, dict) and got.get("added")):
                rest.append(m["id"])
        if rest:
            line(self.desk, "sort.new_mail", lambda: self.desk.sort.new_mail(ids=rest))
        return rest

    def _handover(self, m, hand):
        """The hand-over an own message is the copy of, or None: an email by its Message-ID, the others as the gate matches them, once."""
        for h in hand:
            if m["message_id"] in ((h.get("message_id"), h.get("matched_to")) if m["channel"] == "email" else (h.get("matched_to"),)):
                return h
        if m["channel"] == "email":
            return None
        got = line(self.desk, "gate.drafts", lambda: self.desk.gate.drafts(match={
            "channel": "text" if m["channel"] == "text" else "addition", "conversation": m["thread"], "words": m["body"], "time": m["date"],
            "message_id": m["message_id"], "number": m["from_key"]})) or {}
        return next((h for h in hand if h["id"] == got["match"]), None) if got.get("match") is not None else None

    # ------------------------------------------------------------------------------------ addition, limit, count, end
    def addition(self, addition=None, start=True, request=None, message=None):
        """Starts an added connector, timed job, check or tool as its own hidden process, or stops it.  Takes: addition {name, kind, pass, folder, file}
        (changes), start (False: stop it), request (a check's or tool's, as JSON on its standard input); or message {addition, to, body, files,
        conversation, id}: the gate's send on a connector's own channel, after your Send.
        Gives: {"running": bool, "why"} for a connector or timed job (it is never waited for; what went wrong with a timed job is said at its next start);
        {"ok": True, "answer"} or {"ok": False, "why"} for a check or tool; {"stopped": True}; for a send {"sent": True, False or None, "why", "id" (its own)}."""
        if message is not None:
            return self._added_send(message)
        name, kind = addition["name"], addition.get("kind")
        if not start:
            with self._cond:
                mine = [v for v in self._added if v["name"] == name]
                self._added_bad.pop(name, None)
            for v in mine:
                v["ended"] = True
                self._kill(v)
            return {"stopped": True}
        if kind in ("connector", "timed job"):
            with self._cond:
                bad, on = self._added_bad.pop(name, None), any(v["name"] == name for v in self._added)
            if bad:
                return {"running": False, "why": bad}
            if on:
                return {"running": True}
        live = self._added_start(addition)
        if kind == "timed job":
            threading.Thread(target=self._added_job, args=(live,), name=f"desk-added-{name}", daemon=True).start()
            return {"running": True}
        if kind == "connector":
            threading.Thread(target=self._added_lines, args=(live,), name=f"desk-added-{name}", daemon=True).start()
            try:
                live["proc"].wait(ADDED_S["start"])
            except subprocess.TimeoutExpired:
                return {"running": True}
            live["over"].wait(5)
            return {"running": False, "why": "it ended at once: " + (live["said"].strip()[-200:] or f"code {live['proc'].returncode}")}
        out, why = self._added_wait(live, json.dumps(request or {}, default=str), ADDED_S[kind])
        if why:
            return {"ok": False, "why": why}
        if kind == "check":
            return {"ok": True, "answer": out.strip()}
        try:
            return {"ok": True, "answer": json.loads(out)}
        except ValueError:
            return {"ok": False, "why": "its answer is not JSON"}

    def _added_start(self, a):
        """Its own process: no window, no setting of the desk or of Claude, no store path; its pass, and its own key if one is kept, in its environment."""
        given = self.desk.tools.issue_pass(role="addition", card=a["name"], turn={"yours": False}, tools=a.get("pass") or [])["pass"]
        live = {"name": a["name"], "kind": a["kind"], "pass": given, "said": "", "over": threading.Event(), "asked": {}, "lock": threading.Lock()}
        try:
            key = self.desk.accounts.secret(name="addition:" + a["name"])
            env = {k: v for k, v in os.environ.items() if not re.match(r"CLAUDE|ANTHROPIC|DESK|PYTHON", k, re.I)}
            env.update(DESK_PASS=given, DESK_DOOR=f"http://127.0.0.1:{self.desk.port}/door", **({"DESK_KEY": key} if key else {}))
            with self._cond:
                if self._halt:
                    raise RuntimeError("the desk is stopping")
                live["proc"] = subprocess.Popen([sys.executable, "-E", "-s", "-B", "-X", "utf8", a["file"]], cwd=a["folder"], env=env, stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT if a["kind"] == "connector" else subprocess.PIPE,
                                                creationflags=NO_WINDOW)
                live["box"] = _Box(live["proc"]) if os.name == "nt" else None
                self._added.append(live)
        except Exception:
            self.desk.tools.issue_pass(end=given)
            raise
        return live

    def _added_over(self, live):
        """Its process ended: its pass too, and whatever it started."""
        self.desk.tools.issue_pass(end=live["pass"])
        self._kill(live)
        for pipe in (live["proc"].stdin, live["proc"].stdout):
            try:
                pipe.close()
            except OSError:                                     # a send it never read
                pass
        with self._cond:
            if live in self._added:
                self._added.remove(live)
        for wait in list(live["asked"].values()):
            wait["event"].set()
        live["over"].set()

    def _added_wait(self, live, words, seconds):
        """Waits for a check, tool or timed job.  Gives: (what it printed, why it failed or None)."""
        try:
            try:
                out, err = live["proc"].communicate(words.encode("utf-8", "replace"), timeout=seconds)
            except subprocess.TimeoutExpired:
                self._kill(live)
                return "", f"it did not end within {seconds} seconds"
            if live.get("ended") or self._halt:
                return "", "it was stopped"
            if live["proc"].returncode:
                said = _hide(err.decode("utf-8", "replace"), live["pass"]).strip().splitlines()
                return "", "it failed: " + (said[-1][:250] if said else f"code {live['proc'].returncode}")
            return out.decode("utf-8", "replace"), None
        finally:
            self._added_over(live)

    def _added_job(self, live):
        _, why = self._added_wait(live, "", ADDED_S["timed job"])
        if why and not live.get("ended") and not self._halt:
            self.desk.log.error("the timed job %s: %s", live["name"], why)
            with self._cond:
                self._added_bad[live["name"]] = why

    def _added_lines(self, live):
        """Reads a connector's lines until it ends: its answers to sends."""
        for raw in live["proc"].stdout:
            words = raw.decode("utf-8", "replace")
            live["said"] = _hide(words, live["pass"])
            try:
                got = json.loads(words)
            except ValueError:
                continue
            wait = live["asked"].get(str(got.get("answer"))) if isinstance(got, dict) else None
            if wait:
                wait["got"] = got
                wait["event"].set()
        if not live.get("ended") and not self._halt:
            self.desk.log.error("the connector %s ended; it is started again at the next look", live["name"])
        self._added_over(live)

    def _added_send(self, m):
        """One send, handed to the running connector as one JSON line; its answer is one line too. No clear answer: not known."""
        with self._cond:
            live = next((v for v in self._added if v["name"] == m.get("addition") and v["kind"] == "connector"), None)
        if live is None or live["proc"].poll() is not None:
            return {"sent": False, "why": f"the connector {m.get('addition')} is not running"}
        wait = live["asked"][str(m["id"])] = {"event": threading.Event(), "got": None}
        try:
            with live["lock"]:
                live["proc"].stdin.write(json.dumps({"send": m}, default=str).encode() + b"\n")
                live["proc"].stdin.flush()
            wait["event"].wait(ADDED_S["send"])
        except OSError:
            pass
        finally:
            live["asked"].pop(str(m["id"]), None)
        got = wait["got"] or {}
        if got.get("sent") not in (True, False):
            return {"sent": None, "why": f"no clear answer from the connector {m['addition']}"}
        return {"sent": got["sent"], "why": str(got.get("why") or "")[:300], **({"id": str(got["id"])} if got.get("id") else {})}

    def limit(self, job=None):
        """Holds background work when the daily limit is reached; what you type and press (and the check of such a turn) still runs. The page's banner
        says so.  Takes: job, or nothing (only the banner is brought up to date).  Gives: {"go": True} / {"go": False, "why"}."""
        if job and job["yours"]:
            return {"go": True}
        most = int(self.desk.settings.get("daily_ai_limit"))               # 0: no limit
        over = bool(most) and self._total() >= most
        n = sum(1 for j in self._rows() if j["state"] == "waiting" and not j["yours"]) if over else 0
        self._say(f"Today's AI limit is reached. Waiting in line: {n}. What you type and press still works." if n else None)
        return {"go": False, "why": "today's AI limit is reached"} if over else {"go": True}

    def count(self, job=None, tokens=None, seconds=None):
        """Records the tokens a run used, all kinds added together.  Takes: job, tokens, seconds; or nothing (only the total).  Gives: {"today": n}."""
        if tokens is not None:
            with self._db.write() as con:
                con.execute("INSERT INTO runner_usage(job, card, tokens, seconds, at) VALUES(?,?,?,?,?)",
                            (f"{job['job']} {job['brief']}", job["card"], int(tokens), seconds, dt.datetime.now().isoformat(timespec="seconds")))
                con.execute("DELETE FROM runner_usage WHERE at<?", ((dt.datetime.now() - dt.timedelta(days=90)).isoformat(),))
        return {"today": self._total()}

    def _total(self):
        with self._db.read() as con:
            return con.execute("SELECT COALESCE(SUM(tokens),0) FROM runner_usage WHERE at>=?", (dt.date.today().isoformat(),)).fetchone()[0]

    def end(self, card):
        """A card closed: the running turn's pass ends at once, its run is stopped, its turns and check in line are dropped, and its session is deleted.
        Not a failure; the record stays.  Takes: card.  Gives: {"ended": True}."""
        key = f"card:{card}"
        with self._cond:
            runs = [v for v in self._live.values() if v["key"] == key]
            for v in runs:
                v["ended"] = True
            passes = [v["pass"] for v in runs if v.get("pass")]
            for j in self._rows():
                if _key(j) == key:
                    self._drop(j["job"])
        for p in passes:
            self.desk.tools.issue_pass(end=p)
        for v in runs:
            self._kill(v)
        self._drop_session(key)
        self._wake()
        return {"ended": True}

    @staticmethod
    def _kill(live):
        proc, box = live.get("proc"), live.get("box")
        if box and box.ok:
            box.end()
        elif proc:
            proc.kill()
        if proc:
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass

    # ------------------------------------------------------------------------------------------------------ sessions
    def _session(self, name):
        with self._db.read() as con:
            r = con.execute("SELECT session FROM runner_sessions WHERE name=?", (name,)).fetchone()
        return r["session"] if r else None

    def _keep_session(self, name, sid):
        with self._db.write() as con:
            con.execute("INSERT INTO runner_sessions(name, session) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET session=excluded.session", (name, sid))

    def _forget_session(self, name):
        with self._db.write() as con:
            con.execute("DELETE FROM runner_sessions WHERE name=?", (name,))

    def _drop_session(self, name):
        """Forgets the session and deletes Claude's own files of it."""
        sid = self._session(name)
        if sid is None:
            return
        self._forget_session(name)
        for p in glob.glob(os.path.join(glob.escape(os.path.join(self.desk.data_dir, "claude", "projects")), "*", sid + "*")):
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else self._remove(p)

    def _remove(self, path):
        try:
            os.remove(path)
        except OSError as e:
            self.desk.log.error("a closed card's session file could not be deleted: %s", type(e).__name__)

    # ----------------------------------------------------------------------------------------------------- the queue
    @staticmethod
    def _print(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def _job(self, role, brief, card=None, sub_card=None, kind=None, message=None, messages=None, yes=None, yours=False, asker=None, turn=None, date=None,
             folder=None):
        if asker is not None:
            if asker.get("call") not in ASKERS:
                raise ValueError(f"{asker.get('call')} cannot be asked back")
            asker = {"call": asker["call"], "args": {k: v for k, v in (asker.get("args") or {}).items() if k != "done"}}
        turn = {"yours": bool(yours), "shown": False, "not_shown": [], "own_sent": False, "message_id": None, "words": None, **(turn or {})}
        return {"role": role, "brief": brief, "card": None if card is None else str(card), "sub_card": sub_card, "kind": kind, "message": message,
                "messages": list(messages or []), "yes": yes, "yours": bool(yours), "asker": asker, "turn": turn, "date": date, "folder": folder,
                "queued": dt.datetime.now().isoformat(), "state": "waiting", "tries": 0}

    def _save(self, job):
        data = json.dumps(job, default=str)
        with self._cond:
            if job["kind"] == "notes":
                for j in self._rows():
                    if j["kind"] == "notes" and j["state"] != "answered":
                        return j["job"]
            with self._db.write() as con:
                n = con.execute("INSERT INTO runner_jobs(state, card, data) VALUES('waiting',?,?)", (job["card"], dbx.safe(data))).lastrowid
        self._wake()
        return n

    def _rows(self):
        with self._db.read() as con:
            rows = con.execute("SELECT id, state, data FROM runner_jobs ORDER BY id").fetchall()
        return [{**json.loads(r["data"]), "job": r["id"], "state": r["state"]} for r in rows]

    def _change(self, job, **new):
        job.update(new)
        with self._db.write() as con:
            con.execute("UPDATE runner_jobs SET state=?, data=? WHERE id=?",
                        (job["state"], dbx.safe(json.dumps({k: v for k, v in job.items() if k not in ("job", "state")}, default=str)), job["job"]))

    def _drop(self, n):
        self._wait.pop(n, None)
        self._aside.pop(n, None)
        with self._db.write() as con:
            con.execute("DELETE FROM runner_jobs WHERE id=?", (n,))

    def _wake(self):
        with self._cond:
            if not self._halt and self._thread.ident is None:
                self._thread.start()
            self._poke = True
            self._cond.notify_all()

    def _loop(self):
        """The queue's one thread: starts each job whose time has come, on a thread of its own."""
        while True:
            with self._cond:
                if self._halt:
                    return
                self._poke = False
            try:
                job = self._next()
            except Exception as e:  # noqa: BLE001 - the queue must outlive one bad look
                self.desk.log.exception("the queue's look failed: %s", e)
                job = None
            with self._cond:
                if self._halt:
                    return
                if job is None:
                    if not self._poke:                           # nothing came while it looked
                        self._cond.wait(LOOK_S)
                    continue
                again = job["state"] != "waiting"                # no run: only what was not taken is handed on again
                with self._db.write() as con:                    # taken once only, and not when its card has closed meanwhile
                    mine = con.execute("UPDATE runner_jobs SET state=? WHERE id=? AND state=?", (
                        job["state"] if again else "running", job["job"], job["state"])).rowcount == 1
                if mine and again:
                    t = threading.Thread(target=self._again, args=(job,), name=f"desk-run-{job['job']}", daemon=True)
                    self._live[job["job"]] = {"job": job, "key": _key(job), "place": False, "thread": t}
                    t.start()
                elif mine:
                    job["state"] = "running"
                    t = threading.Thread(target=self._work, args=(job,), name=f"desk-run-{job['job']}", daemon=True)
                    self._live[job["job"]] = {"job": job, "key": _key(job), "place": not (job["role"] == "main" and _typed(job)), "thread": t}
                    t.start()

    def _next(self):
        with self._cond:
            rows = [j for j in self._rows() if j["job"] not in self._old and j["job"] not in self._live]
            live = list(self._live.values())
        now, waiting, keys = time.monotonic(), [j for j in rows if j["state"] == "waiting"], {v["key"] for v in live}
        for j in rows:                                           # what was not taken the last time: no run, so no hold or limit counts
            if j["state"] in ("answered", "cut") and now >= self._wait.get(j["job"], 0) and not (_key(j) and _key(j) in keys):
                return j
        if not waiting:
            if self._banner:
                self.limit()
            return None
        trying = False
        if self._held is not None:
            token = self.desk.accounts.secret(name="claude signin")
            if token and self._print(token) != self._held["print"]:
                self._held = None                                # a new sign-in: at once, and nothing counts as held up before it
                self._aside.clear()
                for j in waiting:
                    if j.get("limited"):
                        self._change(j, limited=0)
                self._say(None)
            elif not token or live or now < self._held["next"]:
                return None
            else:
                trying = True                                    # one job tries whether Claude takes runs again
        if self._need_link:
            link = line(self.desk, "mailsvc.listen", lambda: self.desk.mailsvc.listen())
            if isinstance(link, dict) and link.get("linked"):
                self._need_link.clear()
        full, go, first = sum(v["place"] for v in live) >= HELPERS, None, {}
        for j in waiting:
            if j["kind"] == "write":
                first.setdefault(_key(j), j)                     # a card not yet written: nothing for it goes before its "Write this card"
        # one that was held up goes behind the others: your own behind your own, the rest behind the rest; behind all when one job tries for all
        for j in sorted(waiting, key=lambda j: (not trying and not j["yours"], j.get("limited") or 0, _order(j))):
            yours, w = j["yours"], first.get(_key(j))
            if w is not None and w["job"] < j["job"]:
                if not yours:
                    continue                                     # it waits with it
                j = w                                            # you wait for this card, so it is written now
            if j["job"] in self._need_link or (_key(j) and _key(j) in keys) or (full and not (j["role"] == "main" and _typed(j))) or \
                    now < self._aside.get(j["job"], 0):
                continue
            if not yours:
                go = self.limit(job=j)["go"] if go is None else go
                if not go:
                    continue
            if trying:
                with self._cond:
                    if self._held is not None:
                        self._held["probe"] = j["job"]
            return j
        return None

    def _work(self, job):
        try:
            {"card": self.helper, "main": self.main}.get(job["role"], self.once)(job=job)
        except Exception as e:  # noqa: BLE001
            self.desk.log.exception("job %s ended badly: %s", job["job"], e)
            if not self._halt:
                self._safely(job, lambda: self.take_turn(job=job, broken=f"it could not be run ({type(e).__name__})"))
        finally:
            with self._cond:
                self._live.pop(job["job"], None)
                self._poke = True
                self._cond.notify_all()

    def _again(self, job):
        """What was not taken is handed on once more."""
        try:
            self._cut(job, set()) if job["state"] == "cut" else self.take_turn(job=job)
        except Exception as e:  # noqa: BLE001
            self.desk.log.error("job %s could not be handed on: %s: %s", job["job"], type(e).__name__, e)
            self._wait[job["job"]] = time.monotonic() + AGAIN_S[-1]
        finally:
            with self._cond:
                self._live.pop(job["job"], None)
                self._poke = True
                self._cond.notify_all()

    def _stop(self):
        """Stops the queue and every run (the desk's stop, and tests). Jobs cut off stay in the queue as running, for resume."""
        with self._cond:
            self._halt = True
            self._cond.notify_all()
            live, added = list(self._live.values()), list(self._added)
        for v in live + added:
            self._kill(v)
        for v in added:
            v["over"].wait(5)
        for t in [self._thread] + [v.get("thread") for v in live]:
            if t is not None and t.ident is not None and t is not threading.current_thread():
                t.join(5)
