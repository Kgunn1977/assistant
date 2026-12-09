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

A run (0.1.35 design 4.2): one line for every role, sent whole on every turn: every built-in tool, the door, every server he has, his plugins'
skills, and one gate check before each call (gate_hook.py, which reads the run's pass from runs\\pass-<job>; the door bridge reads the same file).
Its message goes in on standard input, its brief as an added system prompt from a file; both files are removed when the turn ends. No pass and no
sign-in is in the run's environment: every run is on the assistant's own normal Claude sign-in in %USERPROFILE%\\.assistant-app. It starts in the
card's own folder (<data>\\cards\\<card>), or an empty one, never in the data folder. Each run is in a Windows job object, so stopping it, or the
desk ending in any way, also ends what it started.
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

from assistant import app as _app, dbx
from assistant.index import line

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = """
CREATE TABLE IF NOT EXISTS runner_jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, state TEXT NOT NULL, card TEXT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runner_usage (id INTEGER PRIMARY KEY, job TEXT, card TEXT, tokens INTEGER NOT NULL, seconds REAL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS runner_usage_at ON runner_usage(at);
CREATE TABLE IF NOT EXISTS runner_sessions (name TEXT PRIMARY KEY, session TEXT NOT NULL)
"""
HELPERS = 5                                  # runs at once; one place more for what he types to the main session (P18)
SILENT_S = 600                               # no run has a fixed time: one that prints nothing for this long is stopped (row 291); an add-on's program too
ADDED_S = {"start": 1.5, "send": 60}         # seconds a connector has to start, and to answer one send (waits, never a kill of its work)
HOLD_S = {"signin": 1800, "usage": 900}       # seconds until one job tries again after a refused sign-in, or what else in WAITS (all as the usage limit)
IN_A_ROW, ASIDE_S = 3, 1800                  # a job held up by its own answer this often in a row is set aside, and tried again this often, holding up no other
AGAIN_S = (1, 5, 30, 120, 600, 1800)         # seconds until what was not taken (an answer, a failure's line) is handed on again; the last one goes on
WAITS = {"usage": "Claude's own usage limit is reached", "busy": "Claude is overloaded", "net": "Claude cannot be reached from this computer",
         "org": "Claude refuses this sign-in's organization"}
APP_LOOK_S = 600                                    # connectors are looked up at most this often (app_look)
APP_LOOK_FAILED_S = 3600                            # and after a failed look, at most this often
LOOK_S = 5                                  # how often the queue looks by itself: the add-on's link, a new sign-in, a new day
ASKERS = ("cards.press", "cards.say", "cards.judge", "sort.batch", "sort.sent", "rules.propose", "rules.edit", "main.help", "main.chat", "main.card_replied",
          "main.open_page", "main.new_day", "changes.apply", "changes.reapply", "setup.style", "setup.first_run", "runner._judged",
          "runner._looked", "changes.app_answer")
CARD_JOBS = ("card_edit", "card_check")     # the single runs that belong to a card: its words edited, then the card judged
ONCE = {"card_edit": "checker", "card_check": "checker", "sorting": "sorting", "sent": "sorting", "rule_check": "checker", "style": "checker",
        "area_name": "checker", "tool_check": "checker", "addon_check": "checker", "builder": "builder"}   # brief: role (checkers read, never act)
FIELDS = {"sorting": 3, "sent": 5, "rule_check": 3}                # how many fields an answer's line has; " | " after that is words
KINDS = {"write": "Write this card.", "new_message": "A new message arrived.", "button": "{first name} pressed one of your buttons.",
         "words": "{first name} typed this.", "main_question": "A question from the main session.", "due": "The card is due.", "reopen": "The card was reopened.",
         "again": "{first name} pressed Try again: write the card again.", "fix": "The card check sent the card back.",
         "answer": "The main session's answer to your request.", "rebuild": "The assistant was updated: write this card again from what it holds."}
# every run (0.1.35 design 4.2): his Claude app's connectors and servers, every built-in tool, one gate check before each call, on the assistant's own
# normal sign-in (the owner's answer 1)
APP_HOME = ".assistant-app"                     # in his Windows user folder: every run's own Claude folder and sign-in
APP_ATTACH_S = 5                                # a task run's prompt is held this long, so its connector has attached (P6; 5 s since decision 163)
_UNLINKED = re.compile(r'MCP server "claude\.ai [^"]*" needs to be connected')     # a claude.ai connector's own answer when it is not (row 353)
APP_LEAST = (2, 1, 295)                        # the Claude Code that knows a hook's "onFailure": "block"
HOOK_S = 600                                    # the hook's own time limit, well past the gate's judge (JUDGE_S, 240 s), so a judged call is never cut off
LOOK_WORDS = ("Call no tool. For every tool you have whose name starts with mcp__, write one line: its full name, then \" :: \", then its "
              "description exactly as you were given it, on one line. Write nothing else.")      # the look-up run: each tool and what it does
OWN_PLUGINS = ("assistant", "desk")             # never passed to a run: its mail tools would only repeat the door's mail (row 301)
OWN_SERVERS = ("assistant-mail", "desk-mail", "door")
_URL = re.compile(r"(?:https?|ftp)://[^\s\"'<>`|)\]]+", re.I)
SIGNED_OUT = "The assistant needs you to sign in to Claude again: press Sign in on the card at the top."
# row 295: runs read CLAUDE.md and "@path" as Claude does, and have the user's own skills and CLAUDE.md (copied into the runs' own Claude folder);
# never the user's Claude sign-ins or permission settings (row 275 (4)): an "@" naming one of these is not read
_MENTION = re.compile(r"(?<![\w.%+'-])@(?=\S)")
_GUARDED = re.compile(r"credential|\.claude|assistant-app|claude_desktop|claude-data|cookies|login data|web data|local state|key4\.db|logins\.json|"
                      r"password|token|\.ssh|\.aws", re.I)
OWN_SETUP = ("skills", "CLAUDE.md")                  # of the user's own Claude folder, what every run is given (row 295); nothing else of it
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


def _now_words():
    """The local date and time, for every run's input, so "in 2 hours" or "at 3 today" become an exact time (row 235, changed 12/7)."""
    d = dt.datetime.now()
    return f"{d:%A, %B} {d.day}, {d.year}, {d.hour % 12 or 12}:{d:%M %p}"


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


def _said(message):
    """What the user typed in a card turn, without the notes the program wraps around it ({note, of}; decision 204)."""
    while isinstance(message, dict) and set(message) == {"note", "of"}:
        message = message["of"]
    return message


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


def _app_home():
    """%USERPROFILE%\\.assistant-app: the connector runs' own Claude folder."""
    return os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), APP_HOME)


def _own_setup():
    """Row 295: the user's own skills (~\\.claude\\skills) and CLAUDE.md, made the same in the runs' own Claude folder before a run starts, so every
    run has them as Claude does; one the user removed goes there too. Nothing else of the user's Claude folder (sign-ins, settings) is copied."""
    mine, ours = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".claude"), _app_home()
    if os.path.normcase(os.path.abspath(mine)) == os.path.normcase(os.path.abspath(ours)):
        return
    for name in OWN_SETUP:
        src, dst = os.path.join(mine, name), os.path.join(ours, name)
        try:
            if os.path.isdir(src):
                if os.path.isdir(dst):
                    shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"))
            elif os.path.isfile(src):
                shutil.copyfile(src, dst)
            elif os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
            elif os.path.isfile(dst):
                os.remove(dst)
        except OSError:
            pass                                             # a run still starts; it lacks only what could not be copied


def _json_file(path):
    """A JSON file's content, or None when it is missing or cannot be read."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _tool_parts(tool):
    """mcp__<server>__<tool> -> (server, tool part)."""
    m = re.match(r"mcp__(.+?)__(.+)$", str(tool))
    return (m[1], m[2]) if m else ("", str(tool))


def _typed(job):
    return bool(job.get("yours") and (job.get("kind") == "words" if job.get("role") == "card" else (job.get("asker") or {}).get("call") == "main.chat"))


def _owner(job):
    """The add-on change a run belongs to (row 251): a builder's or a layout check's change, from its asker; what it raises closes with it."""
    a = job.get("asker") or {}
    change = (a.get("args") or {}).get("change") if a.get("call") == "changes.apply" else None
    return job.get("owner") or (f"change-{change}" if change is not None else None)


def _key(job):
    """What may have only one turn at a time: a card (its helper, its edit and its check), the main session."""
    if job["role"] == "main":
        return "main"
    if job.get("session"):                                     # a building's builder session (row 316)
        return job["session"]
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
        self._need_link = set()                    # jobs taken up at start that read mail: they wait until the add-on is linked; no other does (row 297)
        with self._db.read() as con:
            self._old = {r["id"] for r in con.execute("SELECT id FROM runner_jobs")}       # an earlier desk's jobs, left alone until resume
        self._thread = threading.Thread(target=self._loop, name="assistant-runner", daemon=True)
        self._app_lock = threading.RLock()         # app_tools.json: one writer at a time; app_look queues its run while holding it
        self._app_looked = self._app_look_failed = None                    # when connectors were last looked up (app_look)
        self._judging = set()                      # tools whose mark judge is in line now
        self._app_attached = False                 # a run has been given a claude.ai connector's tools since the assistant started (fault 9)

    # ------------------------------------------------------------------------------------------------------- helper
    def helper(self, card=None, message=None, kind=None, sub_card=None, messages=None, yes=None, yours=False, asker=None, shown=False, not_shown=None,
               own_sent=False, date=None, job=None):
        """Starts or continues the session for one card.  Takes: card, message (words, or anything JSON-able), kind (write, new_message, button, words,
        main_question, due, reopen, again, fix, answer), sub_card, messages (store numbers it takes up), yes (the press's one-use yes {id, type,
        items}), yours (your press or words started it), asker {"call", "args"} or none, shown and not_shown (how it stood when asked: not used, the
        turn's record is made when the turn starts, see _seen), own_sent (the card was made from a question or promise in your own sent mail), date
        (kind write: the newest message's date, for the queue's order).  Gives: {"queued": job}, with "held": why while no helper can run (Claude
        signed out, its usage limit, its runs refused; decision 59: cards.open_note then shows a system problem in the program's words); its final
        words go to the asker.  Internal: job (the queue, when its turn has come): the result of take_turn."""
        if job is None:
            if kind not in KINDS:
                raise ValueError(f"no such kind: {kind}")
            self._card_folder(card)                                                      # refuses a card id that cannot name a folder
            of = message.get("of", message) if isinstance(message, dict) else {}
            rule_press = bool(yours and kind == "button" and isinstance(of, dict) and of.get("pressed") == "Make a rule")
            out = self.take_turn(job=self._job(
                "card", "card", card=card, sub_card=sub_card, kind=kind, message=message, messages=messages, yes=yes, yours=yours, asker=asker, date=date,
                turn={"yours": bool(yours), "rule_press": rule_press, "own_sent": bool(own_sent), "words": _words(_said(message)) if kind == "words" and yours else None}))
            with self._cond:
                held = (self._held or {}).get("kind")
            if held:
                out["held"] = "Claude's sign-in is refused or has expired" if held == "signin" else WAITS.get(held, held)
            return out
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
    def once(self, brief=None, input=None, asker=None, yours=False, card=None, messages=None, folder=None, job=None, addon=None):  # noqa: A002 - the map's word
        """A single run with no memory.  Takes: brief (card_edit, card_check, sorting, sent, rule_check, style, area_name, builder), input (words, or anything JSON-able),
        asker {"call", "args"}, yours (the check of a turn your press or words started, or your Approve), card, messages (what it reads: store
        numbers; for sorting {id, mailbox, message_id, date, channel, thread} each), folder (builder: its additions folder, a full path),
        addon (builder in building mode, row 316: "<add-on id>:<its building's number>": the run keeps one session for that building, resumed
        each turn, and its pass says which add-on it builds).
        Gives: {"queued": job}; its answer goes to the asker.  Internal: job, as in helper."""
        if job is None and addon is not None:
            if brief != "builder":
                raise ValueError("only a builder run keeps a building's session")
            aid = str(addon).rsplit(":", 1)[0]
            made = self._job(ONCE[brief], brief, message=input, yours=yours, asker=asker, folder=folder,
                             turn={"yours": bool(yours), "addon": aid, "building": True})
            if not (folder and os.path.isabs(folder) and os.path.isdir(folder)):
                raise ValueError("a builder run names its additions folder")
            made["session"] = "build:" + str(addon)
            made["owner"] = "build-" + str(addon)      # row 259: what its turns raise waiting for an Allow closes when its building ends
            return self.take_turn(job=made)
        if job is not None and job.get("session"):
            fill = {"first name": self.desk.settings.get("first_name"), "areas": self.desk.settings.get("areas")}
            out = self.take_turn(job=job, fill=fill)
            return self.take_turn(job=job, fill=fill, new=True) if out.get("gone") else out      # its input holds the whole talk, so a new one loses nothing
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
    def main(self, message=None, message_id=None, card=None, asker=None, yours=False, job=None, addon=None):
        """Starts or continues today's main session.  Takes: message, message_id (your own chat message's "chat:..." id; kept only when main.chat
        asks), card (the open card, or the card that asks), asker {"call", "args"}, yours (your press started it), addon (the add-on whose section
        the words came from, kept on the turn: rows 269, 270).  Gives: {"queued": job}; its final
        words go to the asker.  A second call for the midnight notes while one is in the queue answers that one.  Internal: job, as in helper."""
        if job is None:
            call = (asker or {}).get("call")
            own = call == "main.chat" and str(message_id or "").startswith("chat:")
            return self.take_turn(job=self._job("main", "main", card=card, message=message, yours=own or yours, asker=asker,
                                                kind="notes" if call == "main.new_day" else None,
                                                turn={"yours": bool(own or yours), "message_id": message_id if own else None,
                                                      "card": None if own or card is None else str(card),       # the card whose request this is
                                                      # the user's own words, never the input around them (what is open, decision 250)
                                                      "words": _words(((asker or {}).get("args") or {}).get("words", message)) if own else None,
                                                      **({"addon": str(addon)} if addon else {})}))
        fill = {n: self.desk.settings.get(s) for n, s in (("first name", "first_name"), ("about me", "about_me"), ("areas", "areas"))}
        fill["style note"] = self._style_note()
        notes = line(self.desk, "main.notes", lambda: self.desk.main.notes(), default={})
        fill["notes"] = notes.get("notes") if isinstance(notes, dict) else notes
        out = self.take_turn(job=job, fill=fill)
        return self.take_turn(job=job, fill=fill, new=True) if out.get("gone") else out      # the notes are in its brief

    # ------------------------------------------------------------------------------------------- apprun (note 49)
    def apprun(self, connector=None, task=None, asker=None, action=None, press=None, job=None, read=None):
        """A task run (0.1.35 design 4.6): every tool under the gate, with the connectors it names first (one, or several split by commas, row 314), on the assistant's own normal sign-in in
        %USERPROFILE%\\.assistant-app; what sends, deletes or pays waits for the user's Allow on the asking card.
        Takes: connector (its server name, as in its tools' names; none for a job that names none, row 274), task (what to look up or do, in plain words), asker {"call", "args"} (the asking
        card's cards.say, main.chat or an add-on's changes.app_answer); or read {tool, input} instead of task: an exact read, one reading tool called once with that input, its own
        result the answer's words (decision 167); or action (a waiting call's id, from the gate, of any tool) and press (your press, with its id): the
        Allow run of that one call. Internal: job.  Gives: {"queued": job} (its answer goes to the asker) / {"ok": False, "why"} (a press refused; nothing started)."""
        if job is not None:
            return self._app_go(job)
        if action is not None:
            return self._app_press(action, press)
        if read:
            tool, given = str(read["tool"]), read.get("input") or {}
            if tool in self._app_plan(connector)["off"]:        # switched off in the Claude app: never called, as for every run (decision 167)
                return {"ok": False, "why": f"{tool} is switched off in the Claude app"}
            task = (f"Call the tool {tool} exactly once, with exactly this input, and then answer only: done. Call no other tool.\n\nThe input:\n"
                    + json.dumps(given, ensure_ascii=False))
        if not task or (read and not connector):
            raise ValueError("a task run says what to do; an exact read names its connector")       # row 274: a job may name no connector
        if not asker:
            raise ValueError("say who asks")
        j = self._job("apprun", "apprun", message=task if read else (f"Connector: {connector}\n\n" if connector else "") + f"What to do: {task}", asker=asker)
        j["app"] = {"connector": str(connector or ""), "task": str(task)[:300]}
        if read:
            j["app"].update(tool=tool, read={"tool": tool, "input": given})
        return self.take_turn(job=j)

    def app_look(self):
        """Looks up which connectors and servers his Claude app offers: one connector run that calls no tool, whose offered tools are learned as any
        connector run's are (decision 157). Never while one is in the queue; at most once in 10 minutes, and after a failed look once an hour or
        after a new sign-in.  Takes: nothing.  Gives: {"queued": job}, {"queued": None} (one is in the queue or looked lately) or {"failed": why}."""
        with self._app_lock:
            now = time.monotonic()
            if any((r.get("asker") or {}).get("call") == "runner._looked" for r in self._rows()):
                return {"queued": None}
            if self._app_looked is not None and now - self._app_looked < (APP_LOOK_FAILED_S if self._app_look_failed else APP_LOOK_S):
                return {"failed": self._app_look_failed} if self._app_look_failed else {"queued": None}
            self._app_looked, self._app_look_failed = now, None
            known = self._app_known()                           # descriptions are asked for only while a known tool has none, so most looks stay short
            told = all(t in (c.get("descriptions") or {}) for c in known.values() for t in c["tools"]) and known
            j = self._job("apprun", "apprun", message="Say the word ready. Call no tool." if told else LOOK_WORDS, asker={"call": "runner._looked", "args": {}})
            j["app"] = {"connector": "", "task": "look up the connectors", "look": True}
            got = self.take_turn(job=j)
        return got

    def _looked(self, done=None, **_):
        """The look-up run's end: its offered tools are already learned by the run itself; the list is written again so its date says it was looked
        up today. A failed look, or one offered no connector, is kept instead, so the chat says why rather than nothing or "being looked up"."""
        with self._app_lock:
            known = self._app_known()
            if (done or {}).get("ok") and (done or {}).get("offered_any"):
                for row in str((done or {}).get("words") or "").splitlines():   # each tool's own description, as the run was given it (the gate's judge reads it)
                    name, _, said = row.strip().strip("-* `").partition(" :: ")
                    c = known.get(_tool_parts(name.strip("` "))[0])
                    if c and name.strip("` ") in c["tools"] and said.strip():
                        c.setdefault("descriptions", {})[name.strip("` ")] = said.strip()[:2000]
                self._app_keep(known)
            else:
                self._app_look_failed = ((done or {}).get("why") or "the look-up run failed") if not (done or {}).get("ok")                     else "no connectors were offered to the look-up run"
        return {"ok": True}

    def app_signin(self):
        """The appsignin card's Sign in button: starts claude auth login --claudeai in %USERPROFILE%\\.assistant-app, with no window; a browser page
        opens and you press Authorize.  Takes: nothing.  Gives: {"started": True}."""
        self._app_looked = self._app_look_failed = None                # a new sign-in may let the connectors be looked up at once
        subprocess.Popen([*self._program(), "auth", "login", "--claudeai"], env=self._env(None, None, app=True), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return {"started": True}

    def _app_go(self, job):
        """A connector job's turn, from the queue: the version check, the sign-in check, and an Allow run's message from the gate's kept action."""
        ok = self._app_version()
        if not ok.get("ok"):
            return self.take_turn(job=job, broken=ok["why"])
        if not os.path.isfile(os.path.join(_app_home(), ".credentials.json")):
            out = self._app_signin_check()
            if out:
                return self.take_turn(job=job, broken=out)
        n = job["app"].get("action")
        if n is not None:
            kept = self._app_action(n)
            if kept is None:
                return self.take_turn(job=job, broken="the allowed action is no longer kept")
            given = json.dumps(kept.get("input"), ensure_ascii=False)
            filed = (" A value that starts with saved-file: names a file the user picked, saved at the path it gives; give that value exactly as "
                     "written, and the assistant hands the tool the file's whole content in its place.") if "saved-file:" in given else ""   # row 310
            job["message"] = (f"Call the tool {kept['tool']} exactly once, with exactly this input, and then say its result in plain words. "
                              f"Call no other tool.{filed} \n\nThe input:\n{given}")
        return self.take_turn(job=job, fill={"first name": self.desk.settings.get("first_name")})

    def _app_press(self, action, press):
        """Your Allow: asked again whether an Allow run could make the call now, then the gate makes the action allowed, then one final run."""
        if not (press or {}).get("id"):
            return {"ok": False, "why": "an Allow is taken only from your own press"}
        kept = self._app_action(action)
        if kept is None:
            return {"ok": False, "why": "That action is no longer waiting for your Allow."}
        can = self._can_allow(kept.get("connector"), kept.get("tool"))
        if not can["ok"]:
            return {"ok": False, "why": can["why"]}
        got = self.desk.gate.app_allow(action=action, press=press)
        if not (isinstance(got, dict) and got.get("allowed")):
            return {"ok": False, "why": (got or {}).get("why") if isinstance(got, dict) else "it was not allowed"}
        asker = kept.get("asker") if isinstance(kept.get("asker"), dict) and kept["asker"].get("call") in ASKERS else None
        if got.get("screen"):                                    # a website step (owner's answer 3b): the Allow covers that task in its own turn
            return self._site_task(kept, press, asker)
        j = self._job("apprun", "apprun", asker=asker, yours=True)
        j.update(app={"connector": kept.get("connector") or "", "tool": kept["tool"], "action": action, "card": kept.get("card")}, final=True)
        return self.take_turn(job=j)

    def _app_needs(self, words):
        """The claude.ai connectors these words ask for (fault 9, row 353): each working one (a run has been offered its tools, and it has not
        since said it needs to be connected) whose name ("Ramp" for claude_ai_Ramp) stands in them as a word, outside any mail or web address.
        words: the user's own, or a task run's task; never the mail or the card a run reads."""
        text = re.sub(r"\S+@\S+|https?://\S+|www\.\S+", " ", str(words or ""))
        return [s for s, c in self._app_known().items() if s.startswith("claude_ai_") and c.get("works") is True and
                re.search(r"(?<![\w])" + re.escape(s[len("claude_ai_"):].replace("_", " ")) + r"(?![\w])", text, re.I)]

    def _app_unlinked(self, results):
        """A claude.ai connector that answered that it needs to be connected is not one the user has, until a run is offered its tools again
        (row 353). Its kept marks stay, so nothing switched off comes back on. results: a run's tool results [{tool, text, error}]."""
        gone = {_tool_parts(r["tool"])[0] for r in results or [] if r.get("error") and _UNLINKED.search(r.get("text") or "")}
        if not gone:
            return
        with self._app_lock:
            known = self._app_known()
            hit = [s for s in gone if s.startswith("claude_ai_") and s in known]
            for s in hit:
                known[s]["works"] = False
            if hit:
                self._app_keep(known)

    def _site_task(self, kept, press, asker):
        """The user's Allow on a step inside a website (fault 4): the card's own helper (or the main chat, when it asked) goes on with that task in
        a turn of its own, whose pass lets steps inside websites run until the turn ends; a step that sends, buys, pays or deletes still waits
        for its own Allow."""
        yes = {"id": str(press["id"]), "type": "screen", "items": [kept["id"]]}
        said = {"pressed": "Allow", "it_says": f"{kept.get('text') or 'A step inside a website'}. You may work inside websites for this task until this "
                                              "turn ends: make that step and go on with the task. A step that sends, buys, pays or deletes still waits for its "
                                              "own Allow.", "hears_back": True}
        if (asker or {}).get("call") == "main.chat" or kept.get("card") is None:      # queued as main and helper queue their own turns
            return self.take_turn(job=self._job("main", "main", message=json.dumps(said, ensure_ascii=False), yours=True, asker=asker, yes=yes,
                                                turn={"yours": True, "message_id": None, "card": None, "words": None}))
        card = str(kept["card"])
        self._card_folder(card)
        return self.take_turn(job=self._job("card", "card", card=card, kind="button", message=said, yes=yes, yours=True,
                                            asker=asker if (asker or {}).get("call") == "cards.say" else {"call": "cards.say", "args": {"card": card}},
                                            turn={"yours": True, "rule_press": False, "own_sent": False, "words": None}))

    def _app_action(self, n):
        """The gate's kept action n (waiting or allowed): {id, tool, connector, card, text, state}, and input and asker when the gate gives them
        (it keeps them as JSON text); or None."""
        got = line(self.desk, "gate.app_waiting", lambda: self.desk.gate.app_waiting(), default={})
        for a in (got.get("actions") if isinstance(got, dict) else None) or []:
            if isinstance(a, dict) and str(a.get("id")) == str(n):
                a = dict(a)
                for k in ("input", "asker"):
                    if isinstance(a.get(k), str):
                        try:
                            a[k] = json.loads(a[k])
                        except ValueError:
                            pass
                return a
        return None

    def _app_got(self, job, got):
        """A task run's result: an exact read's words are its tool's own result; its words and failure words go through app.redact. What waits for
        an Allow was kept by the gate at the call itself (no hand-back in words)."""
        got = dict(got)
        read = job["app"].get("read")
        if read and got.get("ok"):                              # an exact read: its words are the tool's own result, never the run's retelling
            want = json.dumps(read["input"], sort_keys=True, default=str)
            hit = next((r for r in got.get("results") or [] if r["tool"] == read["tool"] and json.dumps(r["input"], sort_keys=True, default=str) == want), None)
            got = ({**got, "ok": False, "words": None, "why": f"the run did not call {read['tool']}"} if hit is None else
                   {**got, "ok": False, "words": None, "why": "the tool failed: " + hit["text"][:300]} if hit["error"] else
                   {**got, "words": hit["text"]})
        for k in ("why", "words"):
            if isinstance(got.get(k), str):                     # ids and cursors come back whole; only real secrets are hidden (row 300)
                got[k] = _app.redact(got[k], long_words=False)
        if job["app"].get("action") is not None:
            job["message"] = None                                # the exact input is kept only in the gate's action
        return got

    def _app_done(self, job, done):
        """What a task run's answer becomes, once: an Allow run's ending settled by the gate; for a run whose call the gate kept for an Allow (on the
        asking card, or a card of its own), its asker hears that it waits (an add-on's ask answers allow meanwhile)."""
        job["app"]["settled"] = True
        if done["ok"]:
            line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(key="appsignin", reason="The assistant's sign-in works again.",
                                                                                   evidence=f"run {job['job']} answered"))
        if job["app"].get("action") is not None:
            return self._app_ended(job, done)
        mine = json.dumps(job.get("asker"), default=str)
        waits = [a for a in (line(self.desk, "gate.app_waiting", lambda: self.desk.gate.app_waiting(), default={}) or {}).get("actions") or []
                 if isinstance(a, dict) and a.get("state") == "waiting" and json.dumps(a.get("asker"), default=str) == mine]
        if done["ok"] and waits and job.get("asker"):
            said = "; ".join(f"card {a.get('card')}: {a.get('text')}" for a in waits)
            return {**done, "words": ((done["words"] or "") + "\n\nWaiting for your Allow on " + said).strip(), "allow": True}
        return done

    def _app_ended(self, job, done):
        """Every ending of an Allow run: the gate settles it (app_end); the run's own words never decide it."""
        n = job["app"]["action"]
        now = self._app_action(n)                                # still allowed (not called): the card it is on now, as cards.close moved it
        end = line(self.desk, "gate.app_end", lambda: self.desk.gate.app_end(action=n, answered=bool(done["ok"])), default={}) or {}
        state, say = end.get("state"), str(end.get("say") or "")
        if state == "used":
            words = f"{say} " + (done["words"] if done["ok"] and done.get("words") else "Its result could not be read; look in the app.")
            out = {"ok": True, "words": words.strip(), "why": None}
        elif state == "dropped":
            words = say + (f" It said: {done['words']}" if done.get("words") else "")
            out = {"ok": False, "words": None, "why": words.strip()}
        else:
            words = say + (f" Why: {done['why']}" if done.get("why") else "") + (" Its Allow button is back on its card." if state == "waiting" else "")
            out = {"ok": False, "words": None, "why": words.strip()}
        was = job["app"].get("card")
        card = end.get("card") or (now or {}).get("card") or was
        if end.get("closed"):                                    # its card has closed: to an allow card of its own first, so the line has an open card
            moved = line(self.desk, "gate.app_move", lambda: self.desk.gate.app_move(action=n), default={}) or {}
            to = [m.get("card") for m in moved.get("moved") or [] if isinstance(m, dict) and str(m.get("action")) == str(n)]
            if to and to[-1] is not None:
                line(self.desk, "cards.note", lambda: self.desk.cards.note(card=to[-1], line=out["words"] or out["why"]))
            return out
        if card is not None and ((job["asker"] or {}).get("call") in ("main.chat", "changes.app_answer") or str(card) != str(was)):     # on an allow card: a line there too
            line(self.desk, "cards.note", lambda: self.desk.cards.note(card=card, line=out["words"] or out["why"]))
        return out

    def _can_allow(self, connector, tool):
        """The one check of whether an Allow run could make this call now (any tool, 0.1.35), built by the code that builds every run.
        Gives: {"ok": True} / {"ok": False, "why"} (plain words)."""
        v = self._app_version()
        if not v.get("ok"):
            return {"ok": False, "why": v["why"]}
        if not str(tool).startswith("mcp__") or str(tool).startswith(("mcp__door__", "mcp__claude-in-chrome__")):
            return {"ok": True}                                  # a built-in tool, the door or the browser: always on the line
        connector = _tool_parts(tool)[0]                          # row 301: the tool's own server, wherever the call came from
        plan = self._app_plan(connector, tool=tool)
        if not plan["present"]:
            return {"ok": False, "why": "That connector is switched off or gone in the Claude app; turn it on there to allow it."}
        if tool in plan["off"]:
            return {"ok": False, "why": "That tool is switched off in the Claude app; switch it on there to allow it."}
        return {"ok": True}

    def _app_version(self):
        try:
            said = subprocess.run([*self._program(), "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                                  creationflags=NO_WINDOW).stdout
        except (OSError, subprocess.SubprocessError) as e:
            return {"ok": False, "why": f"Claude Code could not be asked its version ({type(e).__name__})"}
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", said or "")
        if not m or tuple(map(int, m.groups())) < APP_LEAST:
            return {"ok": False, "why": "Claude Code on this computer is too old for this: it needs version 2.1.295 or newer. Update Claude Code, then press again."}
        return {"ok": True}

    def _app_signin_check(self):
        """claude auth status --json in the connector runs' folder. Signed out: the appsignin card, and the words for the asker; else None."""
        try:
            said = subprocess.run([*self._program(), "auth", "status", "--json"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                                  env=self._env(None, None, app=True), creationflags=NO_WINDOW).stdout
            if json.loads(said or "{}").get("loggedIn") is True:
                return None
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
            pass
        line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "problem", "key": "appsignin", "title": "The assistant needs you to sign in to Claude again",
            "text": "The assistant's own Claude sign-in has ended, so no card can be written. Press Sign in, then Authorize on the page that opens.",
            "buttons": [{"face": "Sign in", "does": {"call": "runner.app_signin", "args": {}}}]}))
        return SIGNED_OUT

    # the connector runs' servers and tool lists: every file read at the call
    @staticmethod
    def _tool_mark(tool, judged=None):
        """The judge's mark (0.1.35 design 4.4): reads, changes (inside that app, and the app can change it back) or acts, judged by what the tool
        does, never by how its name sounds (A10); a tool not yet judged acts."""
        return judged if judged in ("reads", "changes") else "acts"

    def _app_file(self):
        return os.path.join(self.desk.data_dir, "app_tools.json")

    def _app_known(self):
        """app_tools.json as INTERFACES (batch 0) gives it: {"connectors": {server: {"first_listed", "tools": {tool: {"marks": reads or acts,
        "evidence"}}, "later": [tools first seen after the server was first listed], "works": a claude.ai connector's only: true once a run was
        offered its tools, false once it said it needs to be connected (row 353)}}, "left_out": [{name, why}]}. A tool not yet judged acts.
        Gives: {server: {"first_listed", "tools": {tool: mark}, "evidence": {tool: evidence}, "later", "works"}}."""
        data = _json_file(self._app_file())
        conns = data.get("connectors") if isinstance(data, dict) else None
        out = {}
        for s, c in (conns or {}).items():
            if isinstance(c, dict):
                tools = {str(t): v if isinstance(v, dict) else {} for t, v in (c.get("tools") or {}).items()}
                out[str(s)] = {"first_listed": c.get("first_listed"), "tools": {t: v.get("marks") if v.get("marks") in ("reads", "changes") else "acts" for t, v in tools.items()},
                               "evidence": {t: v["evidence"] for t, v in tools.items() if v.get("evidence")}, "later": list(c.get("later") or []), "works": c.get("works"),
                               "descriptions": {t: str(v["description"]) for t, v in tools.items() if v.get("description")}}
        return out

    def _app_keep(self, known):
        """Writes app_tools.json in its INTERFACES shape, with left_out: every tool he switched off in the Claude app, read now."""
        off = self._app_off(known)
        conns = {s: {"first_listed": c.get("first_listed"), "later": c.get("later") or [], **({"works": c["works"]} if c.get("works") is not None else {}),
"tools": {t: {"marks": m, **({"evidence": c["evidence"][t]} if (c.get("evidence") or {}).get(t) else {}),
                                   **({"description": c["descriptions"][t]} if (c.get("descriptions") or {}).get(t) else {})}
                               for t, m in c["tools"].items()}} for s, c in known.items()}
        part = self._app_file() + ".part"
        with open(part, "w", encoding="utf-8") as f:
            json.dump({"connectors": conns, "left_out": [{"name": t, "why": "switched off in the Claude app"} for t in sorted(off)]}, f, indent=1)
        os.replace(part, self._app_file())

    def _app_learn(self, offered):
        """The tools a run was offered: each new one kept as acts until judged; every tool not yet judged with the three marks (0.1.35 design 4.4:
        reads, changes, acts) is judged once (brief tool_check), so after the update each known tool is judged again once."""
        judge = []
        with self._app_lock:
            known = self._app_known()
            first = {s for s in known}
            for tool in offered or []:
                server = _tool_parts(tool)[0]
                if not server:
                    continue
                c = known.setdefault(server, {"first_listed": dt.datetime.now().isoformat(timespec="seconds"), "tools": {}, "evidence": {}, "later": []})
                if server.startswith("claude_ai_"):
                    c["works"] = True                            # offered to a run: connected (row 353)
                if tool in c["tools"]:
                    if (c["evidence"].get(tool) or {}).get("judged") != 3 and server not in OWN_SERVERS and tool not in self._judging:
                        judge.append(tool)
                    continue
                c["tools"][tool] = "acts"
                if server in first:
                    c["later"].append(tool)
                if server not in OWN_SERVERS and tool not in self._judging:
                    judge.append(tool)
            self._judging |= set(judge)
            if offered:
                self._app_keep(known)
        for tool in judge:
            line(self.desk, "runner.once", lambda t=tool: self.once(brief="tool_check", input=f"The tool: {t}", asker={"call": "runner._judged", "args": {"tool": t}}))

    def _judged(self, tool, done):
        """The judge's answer on one tool: reads, changes or acts (its first word); no answer or anything else keeps it acts. A withheld word acts."""
        said = (done.get("words") or "").strip().lower() if done.get("ok") else ""
        word = next((w for w in ("reads", "changes", "acts") if said.startswith(w)), None)
        with self._app_lock:
            self._judging.discard(tool)
            known = self._app_known()
            c = known.get(_tool_parts(tool)[0])
            if c and tool in c["tools"]:
                c["tools"][tool] = Runner._tool_mark(tool, word)
                if word:
                    c["evidence"][tool] = {"judge": c["tools"][tool], "judged": 3}
                self._app_keep(known)

    def _app_plan(self, connector, tool=None):
        """Every run's servers and what he switched off (0.1.35 design 4.2: every run is offered every server; the gate decides each call).
        connector: whether that one would be in the run (present). Gives: {servers, disallowed (only what he switched off in the Claude app), off,
        marks, present}."""
        found, known = self._app_found(), self._app_known()
        off = self._app_off(known)
        kept = _json_file(self._app_file())
        if known and sorted(off) != sorted(str((x or {}).get("name")) for x in ((kept.get("left_out") if isinstance(kept, dict) else None) or [])):
            with self._app_lock:                                # apptools list reads left_out from the file: it follows his switches at each run
                self._app_keep(self._app_known())
        marks = {t: m for c in known.values() for t, m in c["tools"].items()}
        servers = {}
        for name, cfg in found.items():
            mine = [t for t in marks if _tool_parts(t)[0] == name]
            if mine and all(t in off for t in mine):
                self.desk.log.info("the server %s is left out of connector runs: every tool of it is switched off in the Claude app", name)
                continue
            servers[name] = cfg
        present = connector in known and known[connector].get("works") is not False if str(connector).startswith("claude_ai_") else connector in servers
        return {"servers": servers, "disallowed": sorted(set(off)), "off": off, "marks": marks, "present": present}

    def _plugin_dirs(self):
        """His enabled synced plugins and his enabled Claude Code plugins, as folders for --plugin-dir (their skills, design 4.2); never the
        assistant's own."""
        home, out = os.environ.get("USERPROFILE") or os.path.expanduser("~"), []
        on = {}
        for p in glob.glob(os.path.join(os.environ.get("LOCALAPPDATA") or "", "Claude-Data", "claude_*", "plugin-list", "*", "*", "plugins.json")):
            d = _json_file(p)
            for it in (d.get("plugins") if isinstance(d, dict) else d) or []:
                if isinstance(it, dict) and it.get("name"):
                    on[str(it["name"])] = it.get("enabled", True) is not False
        for m in sorted(glob.glob(os.path.join(home, ".claude", "plugins", "synced", "*", "manifest.json"))):
            d = _json_file(m)
            for it in (d.get("plugins") if isinstance(d, dict) else d) or []:
                name = str(it.get("name") or "") if isinstance(it, dict) else ""
                if name and name not in OWN_PLUGINS and on.get(name) is not False:
                    out.append(os.path.join(os.path.dirname(m), f"{name}~g{it['generation']}" if it.get("generation") else name))
        settings = _json_file(os.path.join(home, ".claude", "settings.json"))
        installed = _json_file(os.path.join(home, ".claude", "plugins", "installed_plugins.json"))
        installed = (installed.get("plugins") if isinstance(installed, dict) else None) or {}
        for pid, yes in ((settings.get("enabledPlugins") if isinstance(settings, dict) else None) or {}).items():
            if yes is not True or pid.endswith("@synced") or pid.split("@")[0] in OWN_PLUGINS:
                continue
            rec = installed.get(pid)
            rec = rec[-1] if isinstance(rec, list) and rec else rec
            if isinstance(rec, dict) and rec.get("installPath"):
                out.append(rec["installPath"])
        return [d for d in out if os.path.isdir(d)]

    def _app_dir(self):
        """The Claude app's settings folder: the newest Claude-Data\\claude_*\\claude_desktop_config.json's (never %LOCALAPPDATA%\\Claude's old copy)."""
        local = os.environ.get("LOCALAPPDATA") or ""
        files = glob.glob(os.path.join(local, "Claude-Data", "claude_*", "claude_desktop_config.json")) if local else []
        return os.path.dirname(max(files, key=os.path.getmtime)) if files else None

    def _app_off(self, known):
        """Every tool he switched off in the Claude app (mcp-user-tool-toggles.json), by full tool name, of the tools known."""
        where = self._app_dir()
        entries = _json_file(os.path.join(where, "mcp-user-tool-toggles.json")) if where else None
        if not isinstance(entries, (list, dict)):
            self.desk.log.info("the Claude app's list of switched-off tools was not found or could not be read: no tool is taken off by it")
            return set()
        off, names, ids, new = set(), set(), {}, []
        for e in map(str, entries):
            if e.startswith("newtools="):
                new.append(e.split("=", 1)[1])
            elif e.startswith("local:") and e.count(":") >= 2:
                _, server, name = e.split(":", 2)
                off.add(f"mcp__{server}__{name}")
            elif ":" in e:
                i, name = e.split(":", 1)
                names.add(name)
                ids.setdefault(i, set()).add(name)
        ai = {s: c for s, c in known.items() if s.startswith("claude_ai_")}
        off |= {t for c in ai.values() for t in c["tools"] if _tool_parts(t)[1] in names}       # a run names a connector, never its id
        for i in new:
            mine = ids.get(i)
            hit = [s for s, c in ai.items() if any(_tool_parts(t)[1] in mine for t in c["tools"])] if mine else []
            if not mine:                                         # row 298: it switches off only its own connector's new tools, never every one's
                self.desk.log.info("newtools=%s names no tool of its own, so its connector cannot be told: no connector's new tools are switched off by it", i)
            for s in hit:
                off |= set(ai[s]["later"])
        return off

    def _app_found(self):
        """Every server a connector run is given with --mcp-config, read now: the Claude app's own servers and desktop extensions, the app's synced
        plugins it has on, his enabled Claude Code plugins, his own local servers. Never the assistant's own."""
        home, servers = os.environ.get("USERPROFILE") or os.path.expanduser("~"), {}
        where = self._app_dir()
        if where:
            data = _json_file(os.path.join(where, "claude_desktop_config.json"))
            if isinstance(data, dict):
                self._app_add(servers, data.get("mcpServers"), None)
            else:
                self.desk.log.info("the Claude app's settings could not be read: none of its servers is passed")
            for m in sorted(glob.glob(os.path.join(where, "Claude Extensions", "*", "manifest.json"))):
                d = _json_file(m)
                cfg = (d.get("server") or {}).get("mcp_config") if isinstance(d, dict) and isinstance(d.get("server"), dict) else None
                if not isinstance(cfg, dict):
                    self.desk.log.info("a desktop extension could not be read and is left out: %s", os.path.basename(os.path.dirname(m)))
                    continue
                self._app_add(servers, {str(d.get("name") or os.path.basename(os.path.dirname(m))): cfg}, os.path.dirname(m), "${__dirname}")
        else:
            self.desk.log.info("the Claude app's settings were not found: none of its servers is passed")
        on = {}
        for p in glob.glob(os.path.join(os.environ.get("LOCALAPPDATA") or "", "Claude-Data", "claude_*", "plugin-list", "*", "*", "plugins.json")):
            d = _json_file(p)
            for it in (d.get("plugins") if isinstance(d, dict) else d) or []:
                if isinstance(it, dict) and it.get("name"):
                    on[str(it["name"])] = it.get("enabled", True) is not False
        for m in sorted(glob.glob(os.path.join(home, ".claude", "plugins", "synced", "*", "manifest.json"))):
            d = _json_file(m)
            for it in (d.get("plugins") if isinstance(d, dict) else d) or []:
                name = str(it.get("name") or "") if isinstance(it, dict) else ""
                if not name or name in OWN_PLUGINS or on.get(name) is False:
                    continue
                self._app_plugin(servers, os.path.join(os.path.dirname(m), f"{name}~g{it['generation']}" if it.get("generation") else name))
        settings = _json_file(os.path.join(home, ".claude", "settings.json"))
        settings = settings if isinstance(settings, dict) else {}
        installed = _json_file(os.path.join(home, ".claude", "plugins", "installed_plugins.json"))
        installed = (installed.get("plugins") if isinstance(installed, dict) else None) or {}
        for pid, yes in (settings.get("enabledPlugins") or {}).items():
            if yes is not True or pid.endswith("@synced") or pid.split("@")[0] in OWN_PLUGINS:
                continue                                         # a synced plugin: the app's plugin list decides
            rec = installed.get(pid)
            rec = rec[-1] if isinstance(rec, list) and rec else rec
            if isinstance(rec, dict) and rec.get("installPath"):
                self._app_plugin(servers, rec["installPath"])
        for f in (os.path.join(home, ".claude.json"), os.path.join(home, ".claude", "settings.json")):
            d = _json_file(f)
            if isinstance(d, dict):
                self._app_add(servers, d.get("mcpServers"), None)
                # row 301: also every server he added to Claude Code for a project folder, and his organization's managed ones
                for p in (d.get("projects") or {}).values() if isinstance(d.get("projects"), dict) else []:
                    if isinstance(p, dict):
                        self._app_add(servers, {k: v for k, v in (p.get("mcpServers") or {}).items() if k not in servers}, None)
        managed = _json_file(os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "ClaudeCode", "managed-mcp.json"))
        if isinstance(managed, dict):
            self._app_add(servers, managed.get("mcpServers"), None)
        return servers

    def _app_plugin(self, servers, folder):
        """A plugin's servers, from its .mcp.json and its .claude-plugin\\plugin.json mcpServers, ${CLAUDE_PLUGIN_ROOT} filled."""
        d = _json_file(os.path.join(folder, ".mcp.json"))
        if isinstance(d, dict):
            self._app_add(servers, d.get("mcpServers", d), folder)
        p = _json_file(os.path.join(folder, ".claude-plugin", "plugin.json"))
        given = p.get("mcpServers") if isinstance(p, dict) else None
        if isinstance(given, str):
            given = _json_file(os.path.join(folder, given))
            given = given.get("mcpServers", given) if isinstance(given, dict) else None
        self._app_add(servers, given, folder)

    def _app_add(self, servers, given, folder, var="${CLAUDE_PLUGIN_ROOT}"):
        for name, cfg in (given.items() if isinstance(given, dict) else []):
            if name in OWN_SERVERS or not isinstance(cfg, dict):
                continue
            if not cfg.get("command") and not cfg.get("url"):
                self.desk.log.info("the server %s has neither a command nor an address and is left out", name)
                continue
            if folder:
                fill = lambda v: v.replace(var, folder) if isinstance(v, str) else v       # noqa: E731
                cfg = {**cfg, **{k: fill(cfg[k]) for k in ("command", "url") if k in cfg}}
                if isinstance(cfg.get("args"), list):
                    cfg["args"] = [fill(a) for a in cfg["args"]]
            servers[str(name)] = cfg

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
        said = self._record_start(job)
        if broken:
            got = {"ok": False, "why": broken}
        else:
            try:
                got = self._turn(job, fill or {}, before, new)
            except Exception as e:  # noqa: BLE001 - a run that cannot even start is a failed run
                self.desk.log.exception("job %s could not be run", job["job"])
                got = {"ok": False, "why": f"it could not be started ({type(e).__name__})"}
        if job["role"] == "apprun":
            got = self._app_got(job, got)
        for call in got.get("calls") or []:                    # its tool calls outside the door (note 51)
            self.desk.log.info("record %s %s", "tool", {"role": job["role"], "card": job["card"], "job": job["job"], **call})
        try:
            out = self._after_turn(job, got, began)
        except Exception as e:
            self.desk.log.info("record %s %s", "run", {**said, "seconds": round(time.monotonic() - began, 1), "tokens": got.get("tokens") or 0,
                                                       "ending": "failed", "why": f"{type(e).__name__}: {e}"})
            raise
        ending = ("ended" if out.get("ended") else "gone" if out.get("gone") else "held" if out.get("held") else "ok" if out.get("ok")
                  else "tried again" if out.get("again") else "failed")
        why = out.get("held") if ending == "held" else out.get("why")
        self.desk.log.info("record %s %s", "run", {**said, "seconds": round(time.monotonic() - began, 1), "tokens": got.get("tokens") or 0,
                                                   "ending": ending, **({"why": why} if why else {})})
        return out

    def _record_start(self, job):
        """The run's start line in the log (note 51). Gives: its fields, which the end line repeats."""
        settings = getattr(self.desk, "settings", None)
        model = (settings.get("ai_model") if settings is not None else None) or "opus"       # every run, a task run too (row 290)
        said = {"job": job["job"], "role": job["role"], "brief": job["brief"], "card": job["card"], "model": model}
        self.desk.log.info("record %s %s", "run", said)
        return said

    def _after_turn(self, job, got, began):
        """What a turn's result does: counted, held, answered, tried again or failed (take_turn's every ending)."""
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
            self._answer(job, {"ok": True, "words": got["words"], "why": None, **({"offered_any": got["offered_any"]} if "offered_any" in got else {})})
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
        elif job["brief"] == "builder" and job.get("session"):
            self._chat_failed(job, why)                         # a building's turn (row 316): the chat says so and offers the words again
        elif job["brief"] == "builder":
            self._told(job, "undo", "changes.undo", lambda: self.desk.changes.undo(change=args.get("change")))
        elif job["brief"] in ("rule_check", "style"):
            rule = args.get("rule")
            note = {"kind": "problem", "key": "style-note", "title": "The style note was not written", "text": "The old one stays. " + why,
                    "buttons": [{"face": "Try again", "does": {"call": "setup.style", "args": {}}}]}
            if job["brief"] == "rule_check":
                note = {"kind": "problem", "key": f"rule-check-{rule}", "title": "A rule could not be checked", "text": why, "rule": rule, "top": True,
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
        own, said = job["turn"].get("message_id"), job["message"]
        if job.get("session"):                                  # a building's builder turn: the user's own words, never the run's whole input
            args = (job.get("asker") or {}).get("args") or {}
            own, said = args.get("message_id") or None, args.get("words")
        self._told(job, "chat", "web.refresh", lambda: self.desk.web.refresh(change={
            "chat": {"failed": why, "message_id": own, "send_again": said if own else None}}))

    def _answer(self, job, done, untold=False):
        """Saved before it is handed on. untold: what the failure's kind asks (_failed) is still to do."""
        if job["role"] == "apprun" and not job["app"].get("settled"):
            done = self._app_done(job, done)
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
            return {"ok": False, "why": "the assistant is stopping: handed on at the next start"}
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
                "setup.style": lambda a: self.desk.setup.style(**a), "setup.first_run": lambda a: self.desk.setup.first_run(**a),
                "runner._judged": lambda a: self._judged(**a), "runner._looked": lambda a: self._looked(**a),
                "changes.app_answer": lambda a: self.desk.changes.app_answer(**a)}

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
            "kind": "problem", "key": "appsignin", "title": "The assistant needs you to sign in to Claude again",
            "text": "No card can be written until you sign in. Press Sign in, then Authorize on the page that opens. Everything in line goes on by itself after that.",
            "buttons": [{"face": "Sign in", "does": {"call": "runner.app_signin", "args": {}}}]}))

    # -------------------------------------------------------------------------------------------------- the run itself
    def _turn(self, job, fill, before, new):
        app = job["role"] == "apprun"                           # a task run (the old connector run): the connector model
        with self._cond:
            if self._held is not None and self._held["probe"] != job["job"]:
                return {"held": self._held["kind"]}             # another run was refused a moment ago, and it is said already
        if not os.path.isfile(os.path.join(_app_home(), ".credentials.json")):   # every run is on the assistant's own normal sign-in (owner's answer 1)
            if self._app_signin_check():
                return {"held": "signin", "first": self._hold("signin", "")}
        token = None
        key = _key(job) if job["role"] in ("card", "main") or job.get("session") else None
        sid = None if new or not key else self._session(key)
        resume = sid is not None
        sid = sid or str(uuid.uuid4())
        model = self.desk.settings.get("ai_model") or "opus"                       # every run, a task run too (row 290)
        added = line(self.desk, "changes.load", lambda: self.desk.changes.load(kind="brief", brief=job["brief"]), default={})
        brief = self._brief(job, fill, (added or {}).get("lines") if isinstance(added, dict) else None)
        message = self._message(job, fill, before)
        cwd = self._card_folder(job["card"]) if job["role"] == "card" else job["folder"] or os.path.join(self.desk.data_dir, "runs", "empty", job["role"])
        os.makedirs(cwd, exist_ok=True)
        path = os.path.join(self.desk.data_dir, "runs", f"brief-{job['job']}.md")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        turn = {**job["turn"], "yes": job["yes"]}
        if isinstance(job["yes"], dict) and job["yes"].get("type") == "screen":
            turn["screen"] = True                                # the user's Allow of a website task: its steps run in this turn (fault 4)
        pass_file = os.path.join(self.desk.data_dir, "runs", f"pass-{job['job']}")
        seen = sorted(set(_URL.findall(message + "\n" + brief)))                # the addresses this run may open from the start (design 4.3)
        if app:
            read = job["app"].get("read")
            asker = job.get("asker") or None
            given = self.desk.tools.issue_pass(role="apprun", job=job["job"], action=job["app"].get("action"), cwd=cwd, seen=seen, asker=asker,
                                               show_card=((asker or {}).get("args") or {}).get("card") if (asker or {}).get("call") == "cards.say" else None,
                                               run_tools=[read["tool"]] if read else None, turn={},
                                               exact=json.dumps(read["input"], sort_keys=True, default=str) if read else None)["pass"]
        else:
            given = self.desk.tools.issue_pass(role=job["role"], card=job["card"] if job["role"] == "card" else None, turn=turn, job=job["job"], cwd=cwd,
                                               seen=seen, folder=job["folder"] if job["role"] == "builder" else None, owner=_owner(job))["pass"]
        live = self._live.setdefault(job["job"], {"job": job, "key": _key(job)})
        box = None
        try:
            with open(path, "w", encoding="utf-8", errors="replace") as f:
                f.write(brief)
            with open(pass_file, "w", encoding="utf-8") as f:        # the hook's and the door bridge's, never the run's environment or prompt
                f.write(given)
            args = self._line(job["role"], model, path, sid, resume, bool(key), job["folder"], pass_file=pass_file)
            with self._cond:
                if live.get("ended") or self._halt:
                    return {"ended": True}
                if key:
                    self._keep_session(key, sid)                # before it starts, so a run cut off is carried on, not begun twice
                proc = subprocess.Popen(args, cwd=cwd, env=self._env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, creationflags=NO_WINDOW)
                box = _Box(proc) if os.name == "nt" else None
                live.update(proc=proc, box=box)
                live["pass"] = given
            began = time.monotonic()
            named = [n.strip() for n in str((job.get("app") or {}).get("connector") or "").split(",") if n.strip()] if app else []   # row 314: one or several
            need = [n for n in named if n.startswith("claude_ai_")] if app and (named or job["app"].get("look")) else \
                self._app_needs(message if app else job["turn"].get("words"))    # fault 9; row 274: a job naming none too; row 353: else only the user's own words
            if need and APP_ATTACH_S and (app or not self._app_attached or job.get("tries")):     # held until it attached; a first empty line goes at
                try:                                            # once, since Claude Code stops waiting for its input after 3 s with none (decision 161)
                    proc.stdin.write(b"\n")
                    proc.stdin.flush()
                except OSError:
                    pass
                time.sleep(APP_ATTACH_S * (3 if job.get("tries") else 1))     # a second try, after its connector had not attached: longer
            out, err, late = self._talk(live, message.encode("utf-8", "replace"))      # no fixed time: only a silent run is stopped (row 291)
            got = self._read(out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), proc.returncode, late, resume)
            got["seconds"] = round(time.monotonic() - began, 1)
            for secret in (given, token):                       # before anything is cut, so no part of one is left
                for k in ("why", "words", "until"):
                    if got.get(k) and secret:
                        got[k] = _hide(got[k], secret)
            if got.get("why"):
                got["why"] = got["why"][-300:]
            self._app_learn(got.get("offered"))                 # every run's offered tools are learned, whatever its role (fault 5)
            self._app_unlinked(got.get("results"))
            if any(str(t).startswith("mcp__claude_ai_") for t in got.get("offered") or []):
                self._app_attached = True                       # warm: the claude.ai connectors attach at a run's start from now on
            if app:
                got["offered_any"] = bool(got.get("offered"))   # a look-up run (_looked) is judged by what it was offered, not by the list kept
                late_ = [n for n in named if got.get("ok") and got.get("offered") is not None and not any(t.startswith(f"mcp__{n}__") for t in got["offered"])]
                if late_:                                       # row 314: every connection it names must have attached
                    got = {**got, "ok": False, "words": None, "why": f"{', '.join(late_)} had not attached when the run began, so it was given none of its tools"}   # tried once more, longer
            elif need and got.get("ok") and got.get("offered") is not None and not job.get("final") and not job.get("tries") and \
                    not any(t.startswith(f"mcp__{c}__") for c in need for t in got["offered"]):
                got = {**got, "ok": False, "words": None, "why": "the connector it needs had not attached when the run began"}   # tried once more, longer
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
                    got["first"] = self._hold(got["held"], self._signin_print())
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
            for gone in (path, pass_file):
                try:
                    if gone:
                        os.remove(gone)
                except OSError:
                    pass

    def _line(self, role, model, brief, sid, resume, memory, folder, pass_file=None):
        """One line for every role (0.1.35 design 4.2), the same on every turn. No pass, no sign-in, no words of a message.
        Every built-in tool; the door (its pass read from pass_file by the bridge, given in the bridge's own settings, never the run's environment)
        and every server he has; his plugins' skills and his own skills and CLAUDE.md (row 295); Claude in Chrome for every role (row 299). Nothing is taken off but what he
        switched off in the Claude app. Before every call, gate_hook.py asks the one gate check with the run's pass and fails closed; after every
        call it hands the result to the gate (seen addresses, a press's upload address). folder: a builder's additions folder (its free place)."""
        py = sys.executable
        quiet = os.path.join(os.path.dirname(py), "pythonw.exe")
        py = quiet if os.path.isfile(quiet) else py
        door = f"http://127.0.0.1:{self.desk.port}/door"
        plan = self._app_plan(None)
        servers = {**plan["servers"], "door": {"command": py, "args": ["-I", os.path.join(HERE, "door_mcp.py")],
                                               "env": {"DESK_PASS_FILE": str(pass_file or ""), "DESK_DOOR": door}}}
        hook = f'"{py}" -I "{os.path.join(HERE, "gate_hook.py")}" "{pass_file}" "{door}"'
        settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook, "timeout": HOOK_S, "onFailure": "block"}]}],
                              "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook, "timeout": HOOK_S}]}]}}
        out = [*self._program(), "-p", "--model", model, "--output-format", "stream-json", "--verbose", "--tools", "default"]
        if plan["disallowed"]:
            out += ["--disallowedTools", ",".join(plan["disallowed"])]
        out += ["--mcp-config", json.dumps({"mcpServers": servers}), "--settings", json.dumps(settings), "--setting-sources", "user",     # the runs' own folder (row 295), never the user's own settings
                "--permission-mode", "default", "--permission-prompts", "none", "--append-system-prompt-file", brief, "--system-prompt-snapshot", "off"]
        for d in self._plugin_dirs():
            out += ["--plugin-dir", d]
        out.append("--chrome")                                   # every role (row 299); a checker's steps still only read, at the gate
        return out + (["--resume" if resume else "--session-id", sid] if memory else ["--no-session-persistence"])

    def _program(self):
        if self._claude is None:
            found = shutil.which("claude")
            if not found:
                raise FileNotFoundError("the claude program is not on this computer")
            self._claude = [found]
        return self._claude

    def _env(self, *_, **__):
        """Every run's environment: nothing of CLAUDE, ANTHROPIC or DESK inherited; the assistant's own normal sign-in's folder; no pass and no
        sign-in token (a shell the run starts inherits all of this)."""
        env = {k: v for k, v in os.environ.items() if not re.match(r"CLAUDE|ANTHROPIC|DESK_", k, re.I)}
        os.makedirs(_app_home(), exist_ok=True)
        _own_setup()
        env.update(CLAUDE_CONFIG_DIR=_app_home())
        return env

    @staticmethod
    def _read(out, err, code, late, resume):
        """What a run said: its last result line. Only what Claude itself reports as an error is read as one, never the words of an answer."""
        res, acted, last, rate, used, retry = {}, False, "", {}, {}, None      # last: the last message's own error; a notice before it does not count
        calls, offered, results = {}, None, []                   # its tool calls outside the door, for the log (note 51); the tools it was offered
        for x in out.splitlines():
            try:
                e = json.loads(x)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            if e.get("type") == "system" and e.get("subtype") == "init" and isinstance(e.get("tools"), list):
                offered = [str(t) for t in e["tools"] if str(t).startswith("mcp__")]    # a connector run's tool list (note 49)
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
                for c in content if isinstance(content, list) else []:
                    if isinstance(c, dict) and c.get("type") == "tool_use" and not str(c.get("name")).startswith("mcp__door__"):
                        calls[str(c.get("id") or len(calls))] = {"tool": str(c.get("name")), "input": c.get("input"), "result": "no answer read"}
            elif e.get("type") == "user":
                m = e.get("message") if isinstance(e.get("message"), dict) else {}
                for c in m.get("content") if isinstance(m.get("content"), list) else []:
                    if isinstance(c, dict) and c.get("type") == "tool_result" and str(c.get("tool_use_id")) in calls:
                        said = c.get("content")
                        said = " ".join(str(x.get("text", "")) for x in said if isinstance(x, dict)) if isinstance(said, list) else str(said or "")
                        calls[str(c["tool_use_id"])]["result"] = ("failed: " if c.get("is_error") else "ok: ") + said[:300]
                        results.append({"tool": calls[str(c["tool_use_id"])]["tool"], "input": calls[str(c["tool_use_id"])]["input"],
                                        "text": said, "error": bool(c.get("is_error"))})     # whole, for an exact read; never logged
        # decision 174: only this run's calls count (each message once, by its id). The result's totals cover the whole session, so they are taken
        # only for a run with no session before it, where they are this run's own; one that was stopped has only what its messages said
        models = res.get("modelUsage") if isinstance(res.get("modelUsage"), dict) else {}
        tokens = sum(used.values()) if resume else max(_tokens(res.get("usage")), sum(used.values()), sum(
            _sum(u, "inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens") for u in models.values()))
        got = {"tokens": tokens, "acted": acted, "calls": list(calls.values()), "offered": offered, "results": results}
        if late:
            if retry is not None:                                # Claude Code was still trying to reach Claude
                status = retry.get("error_status")
                return {**got, "held": "net" if status is None else "usage" if status == 429 else "busy"}
            return {**got, "ok": False, "why": f"it printed nothing for {SILENT_S // 60} minutes, so it was stopped"}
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
        name, top = fill.get("first name") or "the owner", [f"It is now {_now_words()}."]       # also so no words of a message stand first, where "/", "!" or "#" could be a command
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
        return self._plain("\n\n".join(x for x in (before, "\n".join(top), _words(job["message"]) if job["message"] is not None else "") if x),
                           typed=_typed(job))

    @staticmethod
    def _plain(text, typed=False):
        """Claude Code reads the file an "@path" in its input names, by itself, before the gate sees a call. In a turn the user typed (typed), "@"
        stays, so the user's words read files as Claude does (row 295), except a path that names a sign-in, password, cookie or Claude setting
        (row 275 (4)). In every other turn (mail, texts, pages, a helper's request) no "@" reads a file: "@ path" names none."""
        def one(m):
            path = re.match(r"\"[^\"]*\"|\S+", text[m.end():])
            return "@ " if not typed or (path and _GUARDED.search(path[0])) else "@"
        return _MENTION.sub(one, text)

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
                if j["role"] in ("card", "main") and j.get("messages") and not linked:     # only work that reads mail waits for the link (row 297)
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
        why, args = "the assistant stopped while it was working", (j["asker"] or {}).get("args") or {}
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
        """Starts an added connector, timed job, check or tool as its own hidden process, or stops it.  Takes: addition {name, kind, pass, folder, file,
        connection (every Claude connection its add-on uses, split by commas, put on its pass; row 314)}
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
            threading.Thread(target=self._added_job, args=(live,), name=f"assistant-added-{name}", daemon=True).start()
            return {"running": True}
        if kind == "connector":
            threading.Thread(target=self._added_lines, args=(live,), name=f"assistant-added-{name}", daemon=True).start()
            try:
                live["proc"].wait(ADDED_S["start"])
            except subprocess.TimeoutExpired:
                return {"running": True}
            live["over"].wait(5)
            return {"running": False, "why": "it ended at once: " + (live["said"].strip()[-200:] or f"code {live['proc'].returncode}")}
        out, why = self._added_wait(live, json.dumps(request or {}, default=str))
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
        named = list(dict.fromkeys((a.get("pass") or []) + ["apptools.list", "apptools.use", "apptools.answer"]))   # one made before decision 163 too; row 274: every add-on, connection or not
        given = self.desk.tools.issue_pass(role="addition", card=a["name"], turn={"yours": False}, tools=named, connection=a.get("connection"))["pass"]
        live = {"name": a["name"], "kind": a["kind"], "pass": given, "said": "", "over": threading.Event(), "asked": {}, "lock": threading.Lock()}
        try:
            key = self.desk.accounts.secret(name="addition:" + a["name"])
            env = {k: v for k, v in os.environ.items() if not re.match(r"CLAUDE|ANTHROPIC|DESK|PYTHON", k, re.I)}
            env.update(DESK_PASS=given, DESK_DOOR=f"http://127.0.0.1:{self.desk.port}/door", **({"DESK_KEY": key} if key else {}))
            with self._cond:
                if self._halt:
                    raise RuntimeError("the assistant is stopping")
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

    def _talk(self, live, data):
        """Hands data to the process's standard input and reads all it prints until it ends. No fixed time: it is stopped only when it has printed
        nothing for SILENT_S (row 291). Gives: (out, err, late: True when it was stopped for its silence)."""
        proc, outs, errs, seen = live["proc"], [], [], [time.monotonic()]

        def pump(pipe, into):
            read = getattr(pipe, "read1", pipe.read)
            try:
                for chunk in iter(lambda: read(65536), b""):
                    into.append(chunk)
                    seen[0] = time.monotonic()
            except (OSError, ValueError):
                pass

        def feed():
            try:
                if data:
                    proc.stdin.write(data)
                proc.stdin.close()
            except (OSError, ValueError):
                pass

        pumps = [threading.Thread(target=pump, args=(p, b), daemon=True) for p, b in ((proc.stdout, outs), (proc.stderr, errs)) if p is not None]
        for t in [threading.Thread(target=feed, daemon=True), *pumps]:
            t.start()
        late = False
        while proc.poll() is None:
            if time.monotonic() - seen[0] > SILENT_S:
                late = True
                self._kill(live)
                break
            try:
                proc.wait(min(1.0, SILENT_S))
            except subprocess.TimeoutExpired:
                pass
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            pass
        for t in pumps:
            t.join(5)
        return b"".join(outs), b"".join(errs), late

    def _added_wait(self, live, words):
        """Waits for a check, tool or timed job, for as long as it keeps printing (row 291).  Gives: (what it printed, why it failed or None)."""
        try:
            out, err, late = self._talk(live, words.encode("utf-8", "replace"))
            if late:
                return "", f"it printed nothing for {SILENT_S // 60} minutes, so it was stopped"
            if live.get("ended") or self._halt:
                return "", "it was stopped"
            if live["proc"].returncode:
                said = _hide(err.decode("utf-8", "replace"), live["pass"]).strip().splitlines()
                return "", "it failed: " + (said[-1][:250] if said else f"code {live['proc'].returncode}")
            return out.decode("utf-8", "replace"), None
        finally:
            self._added_over(live)

    def _added_job(self, live):
        out, why = self._added_wait(live, "")
        if why and not live.get("ended") and not self._halt:
            self.desk.log.error("the timed job %s: %s", live["name"], why)
            with self._cond:
                self._added_bad[live["name"]] = why
        if not self._halt:                                 # row 274: its ending, with what it printed, for its add-on's section
            line(self.desk, "changes.job_ended", lambda: self.desk.changes.job_ended(name=live["name"], ok=not why, words=_hide(out, live["pass"]), why=why))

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
        for p in glob.glob(os.path.join(glob.escape(os.path.join(_app_home(), "projects")), "*", sid + "*")):     # every run's own Claude folder
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else self._remove(p)

    def _remove(self, path):
        try:
            os.remove(path)
        except OSError as e:
            self.desk.log.error("a closed card's session file could not be deleted: %s", type(e).__name__)

    # ----------------------------------------------------------------------------------------------------- the queue
    @staticmethod
    def _signin_print():
        """The assistant's own sign-in as it is now (its credentials file), so a new sign-in is noticed; "" with none."""
        try:
            with open(os.path.join(_app_home(), ".credentials.json"), "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return ""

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
                    t = threading.Thread(target=self._again, args=(job,), name=f"assistant-run-{job['job']}", daemon=True)
                    self._live[job["job"]] = {"job": job, "key": _key(job), "place": False, "thread": t}
                    t.start()
                elif mine:
                    job["state"] = "running"
                    t = threading.Thread(target=self._work, args=(job,), name=f"assistant-run-{job['job']}", daemon=True)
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
            token = self._signin_print()
            if token and token != self._held["print"]:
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
            {"card": self.helper, "main": self.main, "apprun": self.apprun}.get(job["role"], self.once)(job=job)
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
