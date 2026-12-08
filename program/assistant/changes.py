"""Add-ons: the official ones that come with the program, which you only switch on or off, and your own additions, asked for in the chat and kept
apart from the program.

Files: <data>\\Mods\\<name>\\, one folder each, official ones too (the folder was <data>\\additions\\ before 12/6; moved once, at start). An official
add-on is named AS-<name>, is listed in assistant\\mods\\official.json, lies in the program as assistant\\mods\\AS-<name>\\ with its addon.json
({kind, says, pass, brief, every}), and is copied into Mods only by the update (tools\\install_assistant.py put_official). Your own never starts AS-.
<data>\\additions_saved\\<change>\\ and \\before-<version>\\ (the saved copies of your own).
Tables: changes_change (change = {change, card, words, title, says, kind, name, pass, brief, every, group (the first part's number: the parts of one
add-on share one card and one Approve, decision 181), state: proposed|approved|made|failed|undone, why}) and
changes_addition (addition = {name, kind, on, pass, brief, every, says, change, why_off, last, connection, official}).
The server never loads added code: a program addition runs through runner.addition, as its own process."""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import threading
import uuid

from assistant import dbx
from assistant.index import line

FILES = {"page": "page.html", "style": "style.css", "brief": "brief.md", "check": "main.py", "timed job": "main.py", "tool": "main.py", "connector": "main.py"}
CODE = ("check", "timed job", "tool", "connector")
BRIEFS = ("card", "card_edit", "card_check","main", "sorting", "sent", "rule_check", "style")
LIMIT = "It runs as your Windows user, so it is not walled off from the files on this computer."
_NAME = re.compile(r"^(?!(?:con|prn|aux|nul|com\d|lpt\d)$)[a-z][a-z0-9-]{0,39}$")      # a letter first: never a card's number
_CSS = re.compile(r"\\|@import|url\s*\(|src\s*\(|image-set\s*\(|//|</style", re.I)      # a backslash could hide any of the others
_DONE = re.compile(r"^\W*(NOT MADE|MADE)\W*$", re.M)
_MISSING = re.compile(r"^\W*MISSING:[ \t]*(.*)$", re.M)                  # the builder's line for a door op the plan needs and the assistant lacks
MAX = {"page": 5_000_000, "style": 2_000_000, "brief": 50_000}       # row 293: sane sizes, never a cut of real work
MODS, OLD = "Mods", "additions"
PROGRAM_MODS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mods")          # the official add-ons, as the program carries them
_OFFICIAL = re.compile(r"^AS-[A-Za-z0-9][A-Za-z0-9-]{0,39}$")


RENAMED = "~renamed.json"
ANSWERS_KEPT = 200                                       # an add-on's newest answers kept; older ones go
CONNECTION_PASS = ["apptools.list", "apptools.use", "apptools.answer"]
RAN_WORDS = 1_000_000                                    # what a timed part printed, kept for its section (row 293)


def _conns(given):
    """A part's connections: one name, or several split by commas (row 294)."""
    return [c.strip() for c in str(given or "").split(",") if c.strip()]


def _server_of(tool):
    """The server of a tool's full name (mcp__<server>__<tool>), or ""."""
    m = re.fullmatch(r"mcp__(.+?)__.+", str(tool or ""))
    return m[1] if m else ""


_DIRECT = re.compile(r"upload|attach|receipt|memo|edit|update|complete|clear|resolve|mark|submit|fill", re.I)


def no_direct(html, tools):
    """Row 305: a connector add-on's page that offers no direct act ({act}) while its connection has tools to fill in, upload to, or clear its
    items. tools: [{name, marks}]. Gives those tools' names (none: nothing missing)."""
    able = [t["name"] for t in tools or [] if t.get("marks") in ("changes", "acts") and _DIRECT.search(str(t.get("name", "")).split("__")[-1])]
    return [] if not able or re.search(r"\bact\s*:", str(html or "")) else able           # what any add-on with a connection gets by itself (decision 163)
NOT_BUILT = "Not built yet. Approve builds it. Talk here to change the plan first."
ASK_FIRST = "What would you like to do?"                 # the add-on card's top line, from its first moment (row 257)
NEW_ADDON = ASK_FIRST
NO_STORE = ("Row 272: this page reads its data (postMessage use) but keeps none in the assistant, so every switch to its section loads everything "
            "again. Keep what it reads with postMessage({keep: \"a key\", value}) after each answer, draw from window.addonKept (what it kept, there "
            "at once) before reading anything, then read fresh data in the background and update in place; never blank it or show a wait when kept "
            "data is there.")
NO_DIRECT = ("Row 305: this connector add-on shows items the user cannot work directly. For each item, wherever its connection has a tool for it, "
             "let the user fill in its fields, upload a file or photo to it (a file picker), and clear it or mark it done, each by posting "
             "{act: {tool, input, says}, ask} with that tool, listed in the page part's acts. Its connection's tools for this: ")


def no_store(html):
    """Row 272: a page that reads data (use) and never keeps it (keep, window.addonKept, or the kept last answer) is refused."""
    s = str(html or "")
    # a {do} job is often an act (upload, memo), not a read: never refused for keeping nothing
    return bool(re.search(r"\buse\s*:", s)) and not re.search(r"addonKept|\bkeep\s*:|\blast\s*:", s)


_TOOL_NAMED = re.compile(r"""["']?\btool["']?\s*[:=]\s*["']([A-Za-z0-9_.\-]+)["']""")


def missing_tools(text, have):
    """Row 273: the tools a built part names (tool: "x", in a door call or an exact read) that do not exist: neither the assistant's own door tools
    nor its connection's listed tools (have). Gives the missing names, in order, each once."""
    from assistant import tools as t                     # here, not at the top: tools reads this module
    known = set(t.OPS) | {"ask"} | set(have or ())
    return list(dict.fromkeys(n for n in _TOOL_NAMED.findall(str(text or "")) if n not in known))


def no_tool(missing, connection):
    """What the builder is told about a part that calls tools that do not exist (row 273)."""
    return (f"Row 273: this add-on calls {', '.join(missing)}, which {'is' if len(missing) == 1 else 'are'} not among the tools that exist "
            f"(the assistant's own door tools, and {connection or 'its connection'}'s tools listed above), so that button or action could never work. "
            "Use only tools that are listed, exactly as named; for what no listed tool can do, take the button or action out and say so.")


ASK_CHANGE = "What would you like to change?"           # the top line of the card Settings' Change opens on a built add-on (row 267)
AS_BUILT = "Built as shown. Say what to change; Approve then builds only the parts that change."
CANCEL_HOVER = "Closes this card and builds nothing. Anything of this add-on already made is taken off."
CHANGE_CANCEL_HOVER = "Closes this card and changes nothing. The add-on stays as it is built now."      # a Change card's Cancel (row 267)
WAYS_IN = ("connector", "timed job")                     # the parts that bring a channel's messages in: one per channel (row 256)
ONE_OF = ("page", "check", "style")                      # at most one part of each of these kinds in one add-on (row 256)
MOVED = "tasks_moved.json"                               # in the data folder: the one-time move of timed jobs to scheduled tasks is done (row 237)
_ASKS_ADDON = re.compile(r"\badd[- ]?ons?\b", re.I)       # words that asked for an add-on: what they made was made on purpose and stays (row 237)
CODE_CONNECTION_PASS = CONNECTION_PASS + ["act.bring_in", "act.own_card", "act.attach"]      # and its program: its messages in, its own cards, files on them


def _tail(words, most=3000):
    """The end of the builder's words, cut at a line's start, never inside a word."""
    words = str(words or "")
    if len(words) <= most:
        return words
    end = words[-most:]
    return (end.split("\n", 1)[-1] if "\n" in end else end.split(" ", 1)[-1]).strip()


def _cut(words, most):
    """The start of some words, cut at a space, never inside a word."""
    words = str(words or "")
    if len(words) <= most:
        return words
    return words[:most].rsplit(" ", 1)[0].rstrip() + " ..."


# The program's own names in words for the user (decision 205): code spans, file paths and names, line numbers, dotted and joined_up names, calls,
# connector tool names. checks\builder_words.py uses the same test.
_CODE = re.compile(r"`|\b[A-Za-z]:\\|\w[\\/][\w.-]+\.\w{1,4}\b|\b\w+\.(?:py|pyw|js|md|json|html|css|db|txt|bat|ps1)\b|\.\w+:\d+|\bline \d+"
                   r"|\b[a-z_]{2,}\.(?!(?:com|org|net|io|test|gov|edu|ca|us)\b)[a-z_]{2,}\b|\b[a-z]+_[a-z0-9_]+\b|\b\w+\(\)|\bmcp__\w+|\bapptools\b")
_PAREN = re.compile(r"\s*\(([^()]*)\)")


def code_words(text):
    """The first piece of the program's own names in some words, or None when they are plain."""
    m = _CODE.search(str(text or ""))
    return m.group(0) if m else None


def plain(text, none="It could not be made as approved, and nothing was changed."):
    """The builder's words as the user is shown them (decision 205): a bracket holding the program's own names goes, a code span of plain words
    keeps its words, and a sentence still naming the program's code goes; none when nothing plain is left."""
    out = []
    for row in str(text or "").splitlines():
        row = _PAREN.sub(lambda m: "" if code_words(m.group(1)) else m.group(0), row)
        row = re.sub(r"`([^`]*)`", lambda m: m.group(1) if not code_words(m.group(1)) else m.group(0), row)
        kept = [s for s in re.split(r"(?<=[.!?:])\s+", row) if not code_words(s)]
        row = " ".join(kept).rstrip()
        if row.strip() and re.sub(r"[\W_]", "", row):
            out.append(row)
        elif not row.strip() and out and out[-1]:
            out.append("")
    words = "\n".join(out).strip()
    return words if re.sub(r"[\W_]", "", words) else none


def free_name(taken, name):
    """A name for your add-on that no folder or record has in any letter case and that never starts AS-: as-ramp -> ramp-mine."""
    base = re.sub(r"[^a-z0-9-]", "-", re.sub(r"^(as-)+", "", name.lower())).strip("-") or "addon"
    base, taken = (base if base[0].isalpha() else "a" + base)[:30], {t.lower() for t in taken}
    return next(c for c in (f"{base}-mine" + (f"-{i}" if i > 1 else "") for i in range(1, 1000)) if c not in taken)


def official_names(folder=PROGRAM_MODS):
    """The full list of official add-on folder names the program carries (official.json); an unreadable or odd entry counts as none."""
    try:
        with open(os.path.join(folder, "official.json"), encoding="utf-8") as f:
            names = json.load(f)
    except (OSError, ValueError):
        return []
    return [n for n in names if isinstance(n, str) and _OFFICIAL.match(n)] if isinstance(names, list) else []


def _shown_name(name):
    """An add-on's name as the page shows it: its plan's title as written, or a folder name made readable (as-made-up-pay -> Made up pay)."""
    t = re.sub(r"^as-", "", str(name or "").strip(), flags=re.I)
    if re.fullmatch(r"[a-z0-9-]+", t):
        t = t.replace("-", " ")
    return t[:1].upper() + t[1:]


def _now():
    return dt.datetime.now().isoformat(timespec="microseconds")      # undo puts changes in order by it


class Changes:
    def __init__(self, desk):
        self.desk = desk
        self._lock = threading.RLock()
        self._passes = {}                                   # a page piece's pass, one for as long as the desk runs
        self._offers = {}                                   # row 306: an act a page offered, by its gate action: the page part it came from
        self._dir, self._saved = os.path.join(desk.data_dir, MODS), os.path.join(desk.data_dir, "additions_saved")
        self._official = official_names()
        self._db = dbx.open(desk.data_dir)
        self._db.ensure("CREATE TABLE IF NOT EXISTS changes_change(change INTEGER PRIMARY KEY, name TEXT, state TEXT, card TEXT, made TEXT, data TEXT)")
        self._db.ensure("CREATE TABLE IF NOT EXISTS changes_addition(name TEXT PRIMARY KEY, kind TEXT, data TEXT)")
        # an add-on's own questions to its Claude connection, and their answers: they come back to that add-on, never to the chat (decision 163)
        self._db.ensure("CREATE TABLE IF NOT EXISTS changes_answer(id INTEGER PRIMARY KEY AUTOINCREMENT, addition TEXT NOT NULL, ask TEXT NOT NULL, "
                        "token TEXT NOT NULL, state TEXT NOT NULL, ok INTEGER, words TEXT, at TEXT NOT NULL)")
        # an add-on card the Settings button opened (row 236): its key, and the group its build list became
        self._db.ensure("CREATE TABLE IF NOT EXISTS changes_talk(id INTEGER PRIMARY KEY AUTOINCREMENT, card TEXT, grp INTEGER, made TEXT NOT NULL)")
        # row 272: each add-on's own stored data, by its own key: it lasts across section switches, page reloads and restarts
        self._db.ensure("CREATE TABLE IF NOT EXISTS changes_keep(addon TEXT NOT NULL, key TEXT NOT NULL, value TEXT, at TEXT NOT NULL, PRIMARY KEY(addon, key))")
        self._db.ensure("CREATE TABLE IF NOT EXISTS changes_run(name TEXT PRIMARY KEY, state TEXT NOT NULL, started TEXT, ended TEXT, ok INTEGER, words TEXT, why TEXT)")
        with self._db.write() as con:                       # a run cut off by a stop never ends by itself (row 274)
            con.execute("UPDATE changes_run SET state='failed', ok=0, why='the assistant stopped while it ran' WHERE state='running'")
        with self._db.write() as con:                       # row 267: a card Settings' Change opened names the built add-on it changes
            if "addon" not in {r["name"] for r in con.execute("PRAGMA table_info(changes_talk)")}:
                con.execute("ALTER TABLE changes_talk ADD COLUMN addon TEXT")
        self._move_once()
        self._moved_aside()

    def _move_once(self):
        """The additions folder of before 12/6 becomes the Mods folder, once: renamed whole, or, when the update made Mods first for an official
        add-on, each of your folders moved into it (one already there is left, and so is the old folder then)."""
        old = os.path.join(self.desk.data_dir, OLD)
        if not os.path.isdir(old):
            return
        try:
            if not os.path.exists(self._dir):
                os.rename(old, self._dir)
                return
            for n in os.listdir(old):
                there = [e for e in os.listdir(self._dir) if e.lower() == n.lower()]
                if not there:
                    os.rename(os.path.join(old, n), os.path.join(self._dir, n))
                elif any(e in self._official or e.lower().startswith("as-") for e in there) and _NAME.match(n.lower()):
                    new = free_name(os.listdir(self._dir) + [a["name"] for a in self._additions()], n)     # an official one has that name: yours moves aside
                    os.rename(os.path.join(old, n), os.path.join(self._dir, new))
                    self._rename(n, new)
            os.rmdir(old)
        except OSError as e:
            self.desk.log.error("the additions folder was not all moved into Mods: %s", e)

    def _moved_aside(self):
        """Your add-ons the update moved aside for an official one (tools\\install_assistant.py, ~renamed.json): their records follow them, once."""
        note = os.path.join(self._dir, RENAMED)
        try:
            with open(note, encoding="utf-8") as f:
                moved = json.load(f)
        except (OSError, ValueError):
            return
        for m in moved if isinstance(moved, list) else []:
            if isinstance(m, dict) and isinstance(m.get("from"), str) and isinstance(m.get("to"), str) and _NAME.match(m["to"]):
                self._rename(m["from"], m["to"])
        try:
            os.remove(note)
        except OSError as e:
            self.desk.log.error("the note of add-ons moved aside was not removed: %s", e)

    def _rename(self, old, new):
        """One of your add-ons gets a new name, folder already moved: its record, its changes and their saved copies follow, so it goes on and Undo works."""
        with self._db.write() as con:
            r = con.execute("SELECT kind, data FROM changes_addition WHERE name=?", (old,)).fetchone()
            if r:
                con.execute("DELETE FROM changes_addition WHERE name=?", (old,))
                con.execute("INSERT OR REPLACE INTO changes_addition(name, kind, data) VALUES(?,?,?)", (new, r["kind"], dbx.safe(json.dumps({**json.loads(r["data"]), "name": new}))))
            for c in con.execute("SELECT change, data FROM changes_change WHERE name=?", (old,)).fetchall():
                con.execute("UPDATE changes_change SET name=?, data=? WHERE change=?", (new, dbx.safe(json.dumps({**json.loads(c["data"]), "name": new})), c["change"]))
        for where in (os.path.join(self._saved, s) for s in (os.listdir(self._saved) if os.path.isdir(self._saved) else [])):
            try:
                if os.path.isdir(os.path.join(where, old)):
                    os.rename(os.path.join(where, old), os.path.join(where, new))
                if os.path.isfile(os.path.join(where, old + ".json")):
                    with open(os.path.join(where, old + ".json"), encoding="utf-8") as f:
                        was = json.load(f)
                    with open(os.path.join(where, new + ".json"), "w", encoding="utf-8") as f:
                        json.dump({**was, "name": new} if isinstance(was, dict) else was, f)
                    os.remove(os.path.join(where, old + ".json"))
            except (OSError, ValueError) as e:
                self.desk.log.error("a saved copy of %s did not follow it to %s: %s", old, new, e)
        self.desk.log.warning("your add-on %s is now %s: an official add-on has that name", old, new)

    def _officials(self):
        """Each listed official add-on found in Mods gets its record once, switched off until you switch it on; its kind and words come from its addon.json."""
        known = {a["name"]: a for a in self._additions()}
        for n in self._official:
            try:
                with open(os.path.join(self._dir, n, "addon.json"), encoding="utf-8") as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            kind = str(m.get("kind") or "").replace("_", " ") if isinstance(m, dict) else ""
            if kind not in FILES:
                continue
            was = known.get(n) or {"on": False, "why_off": "", "last": "2000-01-01T00:00:00", "change": None}
            a = {**was, "name": n, "kind": kind, "says": str(m.get("says") or ""), "pass": [t for t in m.get("pass") or [] if isinstance(t, str)],
                 "brief": m.get("brief"), "every": m.get("every"), "connection": m.get("connection"), "official": True}
            if a != was:
                self._keep(n, a)

    def _switch(self, switch):
        """Your switch in Settings: an add-on on or off.  Takes: {name, on}.  Gives: {"on": bool} or {"ok": False, "why"}."""
        name, on = str((switch or {}).get("name") or ""), (switch or {}).get("on")
        if not isinstance(on, bool):
            return {"ok": False, "why": "on is true or false"}
        if (switch or {}).get("addon") is not None:          # row 255: one switch for the whole add-on, every part of it
            with self._lock:
                self._officials()
                mine = next((e for e in self._addons() if e["id"] == str(switch["addon"])), None)
            if mine is None:
                return {"ok": False, "why": "there is no such add-on"}
            for n in mine["parts"]:
                got = self._switch({"name": n, "on": on})
                if got.get("on") is not on:
                    return got
            return {"on": on}
        with self._lock:
            self._officials()
            a = next((a for a in self._additions() if a["name"] == name and (not a.get("official") or name in self._official)), None)
            if a is None:
                return {"ok": False, "why": f"there is no add-on {name}"}
            if name in self._building():
                return {"ok": False, "why": f"a change to {name} is being made; switch it when it is done"}
            if not on:
                self._stop_it(name, a["kind"])
            self._keep(name, {**a, "on": on, "why_off": "" if on else a.get("why_off") or ""})
        if on and a["kind"] == "connector":
            self.load(kind="connector")
        return {"on": on}

    # ------------------------------------------------------------------------------------------------------ records
    def _change(self, change):
        with self._db.read() as con:
            try:
                r = con.execute("SELECT * FROM changes_change WHERE change=?", (int(change),)).fetchone()
            except (TypeError, ValueError):
                return None
        return {**json.loads(r["data"]), "change": r["change"], "name": r["name"], "state": r["state"], "card": r["card"]} if r else None

    def _state(self, c, state, why=""):
        with self._db.write() as con:
            data = json.loads(con.execute("SELECT data FROM changes_change WHERE change=?", (c["change"],)).fetchone()["data"])
            data.update(why=why, **{state: _now()})
            con.execute("UPDATE changes_change SET state=?, data=? WHERE change=?", (state, dbx.safe(json.dumps(data)), c["change"]))
        c.update(state=state, why=why)

    def _additions(self):
        with self._db.read() as con:
            return [{**json.loads(r["data"]), "name": r["name"], "kind": r["kind"]} for r in con.execute("SELECT * FROM changes_addition ORDER BY name")]

    def _keep(self, name, a):
        """Writes one addition's record; None takes it off."""
        with self._db.write() as con:
            if a is None:
                con.execute("DELETE FROM changes_addition WHERE name=?", (name,))
            else:
                con.execute("INSERT OR REPLACE INTO changes_addition(name, kind, data) VALUES(?,?,?)", (name, a["kind"], dbx.safe(json.dumps(a))))

    def _off(self, a, why):
        why = str(why or "it failed")[:300]
        self.desk.log.error("the addition %s is switched off: %s", a["name"], why)
        self._keep(a["name"], {**a, "on": False, "why_off": why})
        return {"name": a["name"], "why": why}

    def _building(self):
        with self._db.read() as con:
            return {r["name"] for r in con.execute("SELECT name FROM changes_change WHERE state='approved'")}

    # -------------------------------------------------------------------------------------------------------- files
    @staticmethod
    def _list(folder):
        out = {}
        for at, _, names in os.walk(folder):
            for n in names:
                p = os.path.join(at, n)
                out[os.path.relpath(p, folder)] = os.path.getsize(p)
        return out

    def _copy(self, src, dst):
        """A copy, seen on disk before it counts."""
        shutil.rmtree(dst, ignore_errors=True)
        if os.path.isdir(src):
            shutil.copytree(src, dst)
        else:
            os.makedirs(dst)
        if self._list(dst) != (self._list(src) if os.path.isdir(src) else {}):
            raise OSError("the saved copy is not whole")

    def _save_copy(self, where, name):
        was = next((a for a in self._additions() if a["name"] == name), None)
        self._copy(os.path.join(self._dir, name), os.path.join(where, name))
        with open(os.path.join(where, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(was, f)

    def _put_back(self, where, name):
        """One addition as its saved copy holds it: its files and its record, or neither when there was none."""
        with open(os.path.join(where, name + ".json"), encoding="utf-8") as f:
            was = json.load(f)
        live, new, old = os.path.join(self._dir, name), os.path.join(self._dir, "~new"), os.path.join(self._dir, "~old")
        shutil.rmtree(old, ignore_errors=True)
        os.makedirs(self._dir, exist_ok=True)
        self._copy(os.path.join(where, name), new)
        if os.path.isdir(live):
            os.rename(live, old)                            # fails when a program of it still holds a file: then nothing is changed
        if was is None:
            shutil.rmtree(new)
        else:
            os.rename(new, live)
        shutil.rmtree(old, ignore_errors=True)
        self._keep(name, was)

    def _read(self, a):
        """A page, style sheet or brief addition's words, or a ValueError saying what is wrong with it."""
        with open(os.path.join(self._dir, a["name"], FILES[a["kind"]]), encoding="utf-8-sig") as f:
            words = f.read(MAX[a["kind"]] + 1)
        if not words.strip():
            raise ValueError("its file is empty")
        if len(words) > MAX[a["kind"]]:
            raise ValueError("its file is too long")
        if a["kind"] == "style" and _CSS.search(words):
            raise ValueError("a style sheet may hold no address, import or backslash")
        return words

    def _run(self, a, **more):
        mine = a.get("connection") or None                  # its one Claude connection: apptools for that one only (tools.apptools holds it there)
        return self.desk.runner.addition(addition={k: a.get(k) for k in ("name", "kind", "every")} | {
            "pass": [t for t in a.get("pass") or [] if not t.startswith("apptools.")] + ["apptools.list", "apptools.use"], "connection": mine,      # row 274: any job, with every tool, connection or not
            "folder": os.path.join(self._dir, a["name"]), "file": os.path.join(self._dir, a["name"], FILES[a["kind"]])}, **more)

    def _stop_it(self, name, kind):
        if kind in CODE:
            line(self.desk, "runner.addition", lambda: self._run({"name": name, "kind": kind}, start=False))
        given = self._passes.pop(name, None)
        if given:
            line(self.desk, "tools.issue_pass", lambda: self.desk.tools.issue_pass(end=given))

    # ------------------------------------------------------------------------------------------------------ propose
    def _parts(self, plan, card=False, built=None):
        """An add-on's plan, checked: (title, says, [part]) or a why. plan {title, says, parts [{says, kind, name, pass, replaces, brief, every,
        connection}]}; a plan with no parts is its own one part (as before decision 181). card: the plan comes from an add-on's card (revise), where
        a timed job is only the add-on's message channel (row 236). built: the add-on a Change card changes (row 267): a shape it has as built
        already is never refused there."""
        title, says = str(plan.get("title") or "").strip(), str(plan.get("says") or "").strip()
        if not title or not says:
            return "the plan needs a title and what it says"
        given = plan.get("parts") if plan.get("parts") is not None else [plan]
        if not isinstance(given, list) or not given or not all(isinstance(x, dict) for x in given):
            return "parts is a list of the add-on's parts, each with says, kind and name"
        have, out = None, []
        for x in given:
            p = {k: str(x.get(k) or "").strip() for k in ("says", "kind", "name", "replaces", "brief", "connection")}
            p["kind"], p["name"], p["says"] = p["kind"].replace("_", " "), p["name"] or p["replaces"], p["says"] or says
            tools, every = x.get("pass") or [], x.get("every")
            if p["kind"] not in FILES:
                return "the kind is one of: " + ", ".join(FILES)
            if p["name"].lower().startswith("as-"):
                return "a name starting AS- is kept for the official add-ons; pick another"
            if not _NAME.match(p["name"]):
                return "the name is small letters, digits and dashes"
            if any(o["name"] == p["name"] for o in out):
                return f"each part has a name of its own; {p['name']} is given twice"
            if not isinstance(tools, list):
                return 'pass is a list of door tools, like "mail.read"'
            # row 274: a tool that is no door op is never a reason to refuse a plan: every add-on reaches every tool Claude has through a job
            # (apptools use, no connector needed), so only door ops stay on its pass
            from assistant import tools as door_tools          # here, not at the top: tools reads this module
            ops = {f"{t}.{o}" for t, os_ in door_tools.OPS.items() for o in os_} | {"ask"}
            tools = [t for t in tools if isinstance(t, str) and t in ops]
            if isinstance(x.get("connection"), list):         # row 294: any connections the plan needs, each one you have hooked up to Claude
                p["connection"] = ", ".join(str(c).strip() for c in x["connection"] if str(c).strip())
            for one in _conns(p["connection"]):
                if have is None:
                    have = [c.get("name") for c in (self.desk.tools.apptools(request={"op": "list"}) or {}).get("connectors") or []]
                if one not in have:
                    return (f"you have no Claude connection named {one}. Connect it to Claude first (in the Claude app, under its connectors), "
                            "then ask again" + (f". The ones you have: {', '.join(have)}" if have else ""))
            # row 293: a program has every door op, under the gate like every run; a page reaches every tool through its jobs; a style or brief needs none
            tools = sorted(ops) if p["kind"] in CODE else []
            if p["kind"] == "brief" and not p["replaces"]:      # how things are done is a rule; only add-ons change the program (decision 155)
                return "added instruction lines are no longer made: what should be done a certain way is a rule; propose it as one"
            if p["kind"] == "brief" and p["brief"] not in BRIEFS:
                return "brief says which one the lines go in: " + ", ".join(BRIEFS)
            if p["kind"] == "timed job":                    # row 293: a timed part may do any work, as often as once a minute
                if isinstance(every, str) and every.isdigit():
                    every = int(every)
                if not (type(every) is int and 1 <= every <= 525_600 or isinstance(every, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", every)):
                    return 'every is a number of minutes (1 or more), or a time of day like "07:30"'
            was = next((a for a in self._additions() if a["name"] == p["name"]), None)
            if p["replaces"] and (was is None or p["replaces"] != p["name"]):
                return "replaces names the addition that is changed, and it keeps its name"
            if was and was["kind"] != p["kind"]:
                return f"{p['name']} is there already, as another kind ({was['kind']})"
            acts = x.get("acts") or []                     # row 306: a page's connector acts whose OK is the user's press on the page's own button
            if not isinstance(acts, list) or not all(isinstance(t, str) and _server_of(t) in _conns(p["connection"]) for t in acts):
                return "acts lists full tool names of the part's own connections, like mcp__<connection>__<tool>"
            out.append({**p, "acts": list(acts) if p["kind"] == "page" else [], "title": title, "plan_says": says, "pass": tools, "every": every if p["kind"] == "timed job" else None, "was": was is not None})
        if card:
            why = self._one_addon(title, out)
            if why and not (built and why == self._one_addon(built["title"], self._now_parts(built))):
                return why
        return title, says, out

    @staticmethod
    def _one_addon(title, parts):
        """Rows 255 and 256: an add-on is one thing to the user, one section on the page, built from the fewest parts. Gives why not, or ""."""
        if len(title.split()) > 3 or len(title) > 40:
            return ("the title is the add-on's name as the user would say it, one to three words (like Slack); what it does goes in says")
        pages = [p["name"] for p in parts if p["kind"] == "page"]
        if not pages:
            return ("an add-on is one section on the page: its plan has exactly one part of kind page, its own view. Its channel, its cards and any "
                    "work in the background are parts inside it, with no section of their own")
        if len(pages) > 1:
            return (f"an add-on is one section on the page, never more: {' and '.join(pages)} would each be a section. Make them one page part")
        ways = {}
        for p in parts:
            if p["kind"] in WAYS_IN:
                ways.setdefault(p["connection"], []).append(p["name"])
        for conn, names in ways.items():
            if len(names) > 1:
                return (f"one way in for a channel: {' and '.join(names)} would both bring {conn or 'its'} messages in. Keep one: a connector that "
                        "runs all the time, or a timed job, never both")
        for kind in ONE_OF[1:]:
            same = [p["name"] for p in parts if p["kind"] == kind]
            if len(same) > 1:
                return f"no two parts do the same job: {' and '.join(same)} are both a {kind}. Make them one part"
        return ""

    @staticmethod
    def _build_list(title, says, words, parts, state=None, top=ASK_FIRST):
        """The card's matter: what the add-on does, what you asked, its build list, one bullet a part (decision 181), and its State line (decision 204:
        not built yet, being built, built, or not made and why). top: its first line (row 267: a built add-on's Change card asks what to change)."""
        text = [top, says] + ([f"You asked: {str(words).strip()[:1500]}"] if str(words or "").strip() else []) + ["Build list:"]
        for p in parts:
            bits = [f"its {p['kind']}, {p['name']}, as built now; not built again" if p.get("kept") else
                    f"your add-on {p['name']} changes" if p["was"] else f"a new {p['kind']}, {p['name']}"]
            if p.get("state") == "made" and not p.get("kept"):
                bits.append("built already")
            if p["kind"] == "brief":
                bits.append(f"its lines are read after the assistant's own in the brief: {p['brief']}")
            if p["kind"] == "timed job":
                bits.append(f"it runs every {p['every']} minutes" if isinstance(p["every"], int) else f"it runs each day at {p['every']}")
            if p["kind"] == "page":
                bits.append("it shows in its own frame and can hand any job to your assistant; what sends, deletes or pays waits for your press")
            if p["connection"]:
                bits.append(f"it uses your Claude connection {p['connection']}")
            if p["kind"] in CODE:
                bits.append("it may use every tool your assistant has; what sends, deletes or pays waits for your press")
            text.append(f"- {p['says']} ({'; '.join(bits)})")
        if any(p["kind"] in CODE for p in parts):
            text.append(LIMIT)
        text.append("State: " + (state or NOT_BUILT))
        return "\n".join(text)

    def _insert(self, con, words, parts, group=None, card=None, by=None):
        """Each part as its own change, all of one group (the first one's number) and one card; by "addon button": talked over on the card the
        Settings button opened (row 236)."""
        ids = []
        for p in parts:
            data = {**{k: v for k, v in p.items() if k != "was"}, "words": str(words), "why": "", "proposed": _now(), "group": group,
                    **({"by": by} if by else {})}
            n = con.execute("INSERT INTO changes_change(name, state, card, made, data) VALUES(?,'proposed',?,?,?)",
                            (p["name"], card, _now(), dbx.safe(json.dumps(data)))).lastrowid
            if group is None:
                group = n
                con.execute("UPDATE changes_change SET data=? WHERE change=?", (dbx.safe(json.dumps({**data, "group": n})), n))
            ids.append(n)
        return group, ids

    def _group(self, c):
        """Every part proposed with this one, in order; one made before groups is its own (decision 181)."""
        if c.get("group") is None:
            return [c]
        with self._db.read() as con:
            rows = con.execute("SELECT change FROM changes_change WHERE json_extract(data,'$.group')=? ORDER BY change", (c["group"],)).fetchall()
        return [self._change(r["change"]) for r in rows] or [c]

    def begin(self):
        """Settings' Add an add-on button (row 236): opens a new add-on card, shown at once, where all talk about the add-on happens with that card's
        helper, never in the page chat. Its helper works out the add-on with the user and answers with its build list (act build_list, revise); one
        Approve then builds it.  Gives: {"card"} or {"ok": False, "why"}."""
        if getattr(self.desk, "cards", None) is None:
            return {"ok": False, "why": "cards are not built yet"}
        with self._db.write() as con:
            n = con.execute("INSERT INTO changes_talk(made) VALUES(?)", (_now(),)).lastrowid
        # row 257: drawn by the program from its first moment, never "being written" and never the standard buttons: the question, and Cancel
        card = self.desk.cards.open_note(content={"kind": "change", "key": f"change-talk-{n}", "title": "A new add-on", "listed": True, "as_is": True,
                                                  "text": NEW_ADDON, "buttons": [self._cancel(f"talk-{n}")]})["card"]
        with self._db.write() as con:
            con.execute("UPDATE changes_talk SET card=? WHERE id=?", (str(card), n))
        return {"card": str(card)}

    def addon_id(self, addon):
        """An add-on's id from its id or its title as the user says it (any case); None when there is none."""
        want = str(addon or "").strip()
        every = self._addons()
        mine = next((e for e in every if e["id"] == want), None) or next((e for e in every if e["title"].lower() == want.lower()), None)
        return mine["id"] if mine else None

    def addon_of(self, part):
        """The add-on a part belongs to, by its id (row 270: a rule its program offers is approved in its section); None when there is none."""
        return next((e["id"] for e in self._addons() if str(part) in e["parts"]), None)

    KEEP_MAX, KEEP_KEYS = 50_000_000, 10_000                  # one value's size as JSON, and keys an add-on may keep (row 272)

    def keep(self, part=None, op=None, key=None, value=None, addon=None, from_addon=None):
        """Row 272: an add-on's own stored data in the assistant, by its own key, shared by all its parts, lasting across section switches, page
        reloads and restarts.  Takes: part (the add-on part whose pass asks; or addon, its id), op put (value: anything JSON) or get (key; none:
        every key), from_addon (row 293: get only, another add-on's data by its id or title: read, never changed).  Gives: put {"kept": True,
        "key", "at"} or {"kept": False, "why"}; get {"key", "value", "at"} (value None when nothing is kept), or without key {"kept": {key: value}}."""
        aid = str(addon) if addon else self.addon_of(part) if part else None
        if not aid:
            return {"ok": False, "why": "this part belongs to no add-on"}
        if from_addon not in (None, ""):
            if op != "get":
                return {"kept": False, "refused": True, "why": "another add-on's data is only read, never changed"}
            aid = self.addon_id(from_addon)
            if not aid:
                return {"ok": False, "why": f"there is no add-on named {from_addon}"}
        if op == "get" and not key:
            with self._db.read() as con:
                return {"kept": {r["key"]: json.loads(r["value"]) for r in con.execute("SELECT key, value FROM changes_keep WHERE addon=? ORDER BY key", (aid,))}}
        key = str(key or "").strip()[:80]
        if not key:
            return {"ok": False, "why": "name the key"}
        if op == "get":
            with self._db.read() as con:
                r = con.execute("SELECT value, at FROM changes_keep WHERE addon=? AND key=?", (aid, key)).fetchone()
            return {"key": key, "value": json.loads(r["value"]) if r else None, "at": r["at"] if r else None}
        if op != "put":
            return {"ok": False, "why": "op is put or get"}
        try:
            text = json.dumps(value)
        except (TypeError, ValueError):
            return {"kept": False, "why": "the value is not plain data"}
        if len(text) > self.KEEP_MAX:
            return {"kept": False, "why": f"the value is over {self.KEEP_MAX // 1_000_000} MB; keep it in parts under several keys"}
        with self._db.write() as con:
            have = {r["key"] for r in con.execute("SELECT key FROM changes_keep WHERE addon=?", (aid,))}
            if key not in have and len(have) >= self.KEEP_KEYS:
                return {"kept": False, "why": f"an add-on keeps at most {self.KEEP_KEYS} keys; put more under one key"}
            at = _now()
            con.execute("INSERT OR REPLACE INTO changes_keep(addon, key, value, at) VALUES(?,?,?,?)", (aid, key, dbx.safe(text), at))
        return {"kept": True, "key": key, "at": at}

    def run(self, part=None, op=None, name=None):
        """Row 274: an add-on's section starts its own add-on's timed job now and follows it to its end.  Takes: part (the page part whose pass
        asks), op now (name: the timed job; none: the add-on's one timed job) or state (name, the same).  Gives: {"name", "state": running, done,
        failed or never, "started", "ended", "ok", "words" (what it printed), "why"}, or {"ok": False, "why"}; never another add-on's part."""
        mine = self.addon_of(part) if part else None
        if not mine:
            return {"ok": False, "why": "this part belongs to no add-on"}
        jobs = [a for a in self._additions() if a["kind"] == "timed job" and self.addon_of(a["name"]) == mine]
        if name:
            a = next((a for a in jobs if a["name"] == str(name)), None)
            if a is None:
                return {"ok": False, "refused": True, "why": f"{name} is not a timed part of this add-on"}
        elif len(jobs) == 1:
            a = jobs[0]
        else:
            return {"ok": False, "why": "this add-on has no timed part" if not jobs else "name which: " + ", ".join(j["name"] for j in jobs)}
        if op == "state":
            return self._ran(a["name"])
        if op != "now":
            return {"ok": False, "why": "op is now or state"}
        if not a["on"] or a["name"] in self._building():
            return {"ok": False, "why": f"{a['name']} is " + ("off: " + (a.get("why_off") or "switched off") if not a["on"] else "being built")}
        if self._ran(a["name"])["state"] == "running":
            return self._ran(a["name"])                          # one run at a time: the running one is followed
        self._job_started(a["name"])
        got = self._run(a, start=True) or {}
        if got.get("running") is False:                          # what was said was a run before this one's ending: this press starts it now
            got = self._run(a, start=True) or {}
        if got.get("not_built") or got.get("running") is False:
            self.job_ended(name=a["name"], ok=False, words="", why=got.get("why") or "it could not be started")
        else:
            self._keep(a["name"], {**a, "last": _now()})
        return self._ran(a["name"])

    def _job_started(self, name):
        with self._db.write() as con:
            con.execute("INSERT OR REPLACE INTO changes_run(name, state, started, ended, ok, words, why) VALUES(?,?,?,?,?,?,?)",
                        (name, "running", _now(), None, None, "", None))

    def job_ended(self, name=None, ok=None, words=None, why=None):
        """Row 274: a timed job's run ended (the runner tells it): kept for its add-on's section, which is told.  Gives: {"kept": True}."""
        with self._db.write() as con:
            had = con.execute("SELECT started FROM changes_run WHERE name=?", (str(name),)).fetchone()
            con.execute("INSERT OR REPLACE INTO changes_run(name, state, started, ended, ok, words, why) VALUES(?,?,?,?,?,?,?)",
                        (str(name), "done" if ok else "failed", had["started"] if had else None, _now(), 1 if ok else 0, dbx.safe(str(words or "")[-RAN_WORDS:]),
                         None if ok else str(why or "it failed")[:500]))
        line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"addon_run": str(name), "addon": str(self.addon_of(name) or "")}))
        return {"kept": True}

    def _ran(self, name):
        with self._db.read() as con:
            r = con.execute("SELECT * FROM changes_run WHERE name=?", (name,)).fetchone()
        if r is None:
            return {"name": name, "state": "never"}
        if r["state"] == "running" and r["started"] and dt.datetime.now() - dt.datetime.fromisoformat(r["started"]) > dt.timedelta(minutes=65):
            return {"name": name, "state": "failed", "started": r["started"], "ended": None, "ok": False, "words": "",     # past the runner's hour
                    "why": "it did not say it ended within an hour"}
        return {"name": name, "state": r["state"], "started": r["started"], "ended": r["ended"], "ok": None if r["ok"] is None else bool(r["ok"]),
                "words": r["words"] or "", "why": r["why"]}

    def edit(self, addon, where=None):
        """Change on an add-on of the user's own (row 267): opens that add-on's card with its plan as built now in the bullets and the
        top line "What would you like to change?", and Cancel; the card's helper changes the plan there as on a new add-on's card, and Approve, offered
        once the plan changes, builds only the parts that changed, kept as the same one add-on. When the add-on has a card open already, that card
        is opened instead of a second one. Row 268: the page shows it where Change was pressed. Row 269: asked for in words (act addon_change),
        where says where the user is ({"section": id}, {"under": card} or {"chat": True}) and the page is told to show it there.
        Takes: addon (its id, as Settings lists it, or its title; "new" with where: a new add-on's card, row 302), where.  Gives: {"card", "open" (it was open already)} or {"ok": False, "why"}."""
        if getattr(self.desk, "cards", None) is None:
            return {"ok": False, "why": "cards are not built yet"}
        new = str(addon or "").strip().lower() in ("", "new") and where is not None
        got = self.begin() if new else self._edit(addon)      # row 302: asked for in words, a new add-on's card opens right where the user is
        if where and got.get("card") is not None:                   # row 269: shown where the user is, never sent to Settings or Cards
            line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"card": str(got["card"]), "show": "place", "where": dict(where)}))
            got = {**got, "shown": "here"}
        return got

    def _edit(self, addon):
        with self._lock:
            aid = self.addon_id(addon)
            mine = next((e for e in self._addons() if e["id"] == aid), None) if aid else None
            if mine is None:
                return {"ok": False, "why": "there is no such add-on"}
            if mine["official"]:
                return {"ok": False, "why": "a ready-made add-on is switched on or off, not changed"}
            was = self._open_card(mine)
            if was is not None:
                return {"card": str(was), "open": True}
            with self._db.write() as con:
                n = con.execute("INSERT INTO changes_talk(made, addon) VALUES(?,?)", (_now(), mine["id"])).lastrowid
            card = self.desk.cards.open_note(content={"kind": "change", "key": f"change-talk-{n}", "title": mine["title"], "listed": True, "as_is": True,
                                                      "text": self._as_built_list(mine), "buttons": [self._cancel(f"talk-{n}", built=True)],
                                                      "helper_note": self._talk_note(mine)})["card"]
            with self._db.write() as con:
                con.execute("UPDATE changes_talk SET card=? WHERE id=?", (str(card), n))
        return {"card": str(card)}

    def _now_parts(self, mine):
        """The add-on's parts as built now, each its addition record."""
        have = {a["name"]: a for a in self._additions()}
        return [have[n] for n in mine["parts"] if n in have]

    def _as_built_list(self, mine):
        """The Change card's first words (row 267): the add-on's plan as built now, one bullet a part."""
        parts = [{**a, "was": False, "kept": True, "state": "made"} for a in self._now_parts(mine)]
        return self._build_list(mine["title"], mine["says"], "", parts, AS_BUILT, top=ASK_CHANGE)

    def _as_built_plan(self, mine):
        """The add-on's plan as built now, in the form act build_list takes, so its helper can repeat each part it does not change exactly."""
        def one(a):
            p = {"says": a.get("says") or "", "kind": a["kind"], "name": a["name"], "replaces": a["name"]}     # no pass: every program has every door tool (row 293)
            for k in ("brief", "every", "connection", "acts"):
                if a.get(k):
                    p[k] = a[k]
            return p
        return {"title": mine["title"], "says": mine["says"], "parts": [one(a) for a in self._now_parts(mine)]}

    def _open_card(self, mine):
        """The add-on's card that is open now, if there is one (row 267): one Settings' Change opened, or the card its parts were built on."""
        cards, groups = [], set()
        for a in self._now_parts(mine):
            c = self._change(a.get("change")) if a.get("change") is not None else None
            if c:
                groups.add(c.get("group") or c["change"])
        with self._db.read() as con:
            cards += [r["card"] for r in con.execute("SELECT card FROM changes_talk WHERE addon=? AND card IS NOT NULL", (mine["id"],))]
            for g in groups:
                cards += [r["card"] for r in con.execute("SELECT card FROM changes_change WHERE (json_extract(data,'$.group')=? OR change=?) AND card IS NOT NULL",
                                                         (g, g))]
            ids = sorted({int(c) for c in cards if str(c).isdigit()})
            if not ids:
                return None
            try:
                r = con.execute(f"SELECT id FROM cards WHERE status<>'closed' AND id IN ({','.join('?' * len(ids))}) ORDER BY id DESC LIMIT 1", ids).fetchone()
            except Exception:  # noqa: BLE001 - no cards table: no card is open
                return None
        return r["id"] if r else None

    def _talk_note(self, mine):
        """Row 267: for the helper of the card Settings' Change opens, the add-on it changes and its plan as built now; kept on the card, never shown."""
        return (f"This card changes the user's add-on {mine['title']}, which is built already: the user asked to change it. Its "
                "plan as built now, every part, is below. When the user says what to change, call act build_list with this whole plan changed only "
                "as the user's words say: repeat every part the words do not change exactly as given, with its name, since only a part that differs "
                "is built again; a changed part keeps its name and replaces. It stays this one add-on, under this title.\n"
                + json.dumps(self._as_built_plan(mine), indent=1))

    @staticmethod
    def _same(p, a):
        """A part of a changed plan that is as the built one is (row 267): nothing of it is built again."""
        def norm(k, x):                                     # a pass is no difference: every program has every door tool (row 293)
            return sorted(x or []) if k == "acts" else (x or None)
        return p["kind"] == a["kind"] and all(norm(k, p.get(k)) == norm(k, a.get(k)) for k in ("says", "connection", "every", "brief", "acts"))

    def propose(self, words, plan):
        """Turns what you asked into one card for the whole add-on: its build list, one bullet a part (a page, a timed job, anything else), and one
        Approve that builds them all (decision 181).  Takes: words (yours, from the turn's record), plan {title, says, parts [{says, kind (page, style,
        brief, check, timed job, tool, connector), name (small letters, digits, dashes), pass (the door tools its program may use), replaces (the
        addition it changes), brief (added lines, only changing ones made before: which brief), every (for a timed job: minutes, or a time of day like
        "07:30"), connection (the Claude connector it uses, the only one)}]}; with no parts the plan is its one part. A name starting AS- (any case)
        is refused: those are the official add-ons'.  Gives: {"change" (the group: its first part), "card"} or {"ok": False, "why"}."""
        def no(why):
            return {"ok": False, "why": why}
        if not str(words or "").strip():
            return no("a change is proposed only in a turn your own chat message started")
        if not isinstance(plan, dict):
            return no("the plan is an object: title, says, parts")
        got = self._parts(plan)
        if isinstance(got, str):
            return no(got)
        title, says, parts = got
        if getattr(self.desk, "cards", None) is None:
            return no("cards are not built yet")
        with self._db.write() as con:
            group, ids = self._insert(con, words, parts)
        try:
            card = self.desk.cards.open_note(content={"kind": "change", "key": f"change-{group}", "title": title, "text": self._build_list(title, says, words, parts),
                                                      "buttons": [{"button": "approve", "face": "Approve", "hover": "Every part on the build list is built now, after a copy of each is saved. "
                                                                   "You can remove it in Settings, under Add-ons.", "does": {"call": "changes.apply", "args": {"change": group}}}]})["card"]
        except Exception as e:  # noqa: BLE001
            for n in ids:
                self._state({"change": n}, "failed", "its card could not be made")
            return no(f"its card could not be made: {e}")
        with self._db.write() as con:
            con.executemany("UPDATE changes_change SET card=? WHERE change=?", [(str(card), n) for n in ids])
        return {"change": group, "card": card}

    def revise(self, card, plan, words):
        """Your words on an add-on's card change its build list: the whole new plan takes the place of the parts, while none is approved yet, and the
        card is written again from it (decision 181).  Takes: card, plan (as propose takes it), words (yours, from the turn's record).
        A failed add-on is talked over again the same way: its failed parts are replaced and Approve is offered again (decision 204).
        Gives: {"change" (the group), "card", "state", "approve", "says" (its true state, in plain words)} or {"ok": False, "why", "state"}."""
        def no(why, state=None):
            return {"ok": False, "why": why, **({"state": state} if state else {})}
        if not str(words or "").strip():
            return no("the build list changes only in a turn the user's own words on its card started")
        if not isinstance(plan, dict):
            return no("the plan is an object: title, says, parts")
        with self._lock:
            with self._db.read() as con:
                rows = [self._change(r["change"]) for r in con.execute("SELECT change FROM changes_change WHERE card=? ORDER BY change", (str(card),)).fetchall()]
                talk = con.execute("SELECT id, addon FROM changes_talk WHERE card=?", (str(card),)).fetchone()
            if not rows and talk is None:
                return no("this card proposes no add-on")
            building = any(r["state"] == "approved" for r in rows)
            changing = talk["addon"] if talk is not None else None          # a built add-on's Change card (row 267)
            if rows and not building and not any(r["state"] in ("proposed", "failed") for r in rows) and not (changing and all(r.get("kept") for r in rows)):
                return no("it is built already; to change it, call act addon_change with its name: its change card opens right here, under this card", "made")
            mine = next((e for e in self._addons() if e["id"] == changing), None) if changing else None
            if changing and mine is None:
                return no("the add-on is not there any more")
            got = self._parts(plan, card=True, built=mine)
            if isinstance(got, str):
                return no(got)
            title, says, parts = got
            if changing:                                    # every part built from a Change card is the same add-on's (row 267)
                parts = [{**p, "addon": changing} for p in parts]
            by = "addon button" if talk is not None or rows[0].get("by") else None
            if building:                                    # row 258: the user's words during a build are taken in, never dropped
                return self._take_in(card, rows, parts, str(words).strip(), by)
            if changing:
                return self._revise_built(card, talk, mine, parts, str(words).strip(), rows)
            if not rows:                                    # the first build list of the card the Settings button opened (row 236)
                with self._db.write() as con:
                    group, _ = self._insert(con, str(words).strip(), parts, card=str(card), by=by)
                    con.execute("UPDATE changes_talk SET grp=? WHERE id=?", (group, talk["id"]))
                self._show_card(group)
                return {"change": group, "card": str(card), "state": "proposed", "approve": True, "says": "The build list is made. Approve builds it."}
            failed = [r for r in rows if r["state"] == "failed"]
            group, said = rows[0].get("group") or rows[0]["change"], rows[0]["words"] + "\nThen, on its card: " + str(words).strip()
            with self._db.write() as con:
                con.execute("DELETE FROM changes_change WHERE card=? AND state IN ('proposed','failed')", (str(card),))
                self._insert(con, said, parts, group=group, card=str(card), by=by)
            self._show_card(group)
        was = ("It was not made last time: " + _cut(plain(failed[0].get("why")), 600).rstrip(".") + ". ") if failed else ""
        return {"change": group, "card": str(card), "state": "proposed", "approve": True,
                "says": was + "The build list is changed and Approve is offered again for the changed list." if failed else
                "The build list is changed. Approve builds it."}

    def _revise_built(self, card, talk, mine, parts, words, rows):
        """Row 267: the plan changed on a built add-on's Change card. Each part as built now is kept and never built again; only a part that differs
        or is new goes on the build list, marked as this same add-on's, so it stays one add-on. Gives revise's answer."""
        have = {a["name"]: a for a in self._now_parts(mine)}
        parts = [{**p, "kept": p["name"] in have and self._same(p, have[p["name"]])} for p in parts]
        group = (rows[0].get("group") or rows[0]["change"]) if rows else None
        with self._db.write() as con:
            con.execute("DELETE FROM changes_change WHERE card=? AND (state IN ('proposed','failed') OR json_extract(data,'$.kept'))", (str(card),))
            group, ids = self._insert(con, words, parts, group=group, card=str(card), by="addon button")
            for n, p in zip(ids, parts):
                if p["kept"]:
                    con.execute("UPDATE changes_change SET state='made' WHERE change=?", (n,))
            con.execute("UPDATE changes_talk SET grp=? WHERE id=?", (group, talk["id"]))
        self._show_card(group)
        if all(p["kept"] for p in parts):
            return {"change": group, "card": str(card), "state": "made", "approve": False,
                    "says": "Nothing on the plan differs from what is built. Say what to change."}
        return {"change": group, "card": str(card), "state": "proposed", "approve": True,
                "says": "The build list is changed. Approve builds only the parts that change: " + ", ".join(p["name"] for p in parts if not p["kept"]) + "."}

    _SAME = ("kind", "says", "connection", "every", "pass", "brief")

    def _take_in(self, card, rows, parts, words, by):
        """Row 258: the plan changed on the card while it is being built. Each part that is new or changed goes on the list as not built yet, kept to
        be built as soon as the parts being built now are done; the card shows the new plan at once and does not close while any of it is unbuilt.
        Gives revise's answer."""
        group = rows[0].get("group") or rows[0]["change"]
        now = {x["name"]: x for x in self._latest(rows)}
        changed = [p for p in parts if p["name"] not in now or any(p.get(k) != now[p["name"]].get(k) for k in self._SAME)]
        if changed:
            with self._db.write() as con:
                self._insert(con, rows[0]["words"] + "\nThen, on its card, while it was being built: " + words,
                             [{**p, "queued": True} for p in changed], group=group, card=str(card), by=by)
        self._show_card(group)
        return {"change": group, "card": str(card), "state": "building", "approve": False,
                "says": ("Taken in: " + ", ".join(p["name"] for p in changed) + " will be built as soon as the parts being built now are done.")
                if changed else "Nothing on the plan changed; the parts on it are being built now."}

    def _after_build(self, c):
        """Row 258: once no part of the add-on is being built, the parts the user asked for during the build are built, with no second Approve."""
        group = self._group(self._change(c["change"]) or c)
        if any(x["state"] == "approved" for x in group):
            return None
        queued = [x for x in self._latest(group) if x["state"] == "proposed" and x.get("queued")]
        if not queued:
            return None
        return self.apply(change=queued[0].get("group") or queued[0]["change"], queued=True)

    def _state_words(self, group):
        """The add-on's true state for its card: (words, Approve offered) (decision 204)."""
        states = {x["state"] for x in group}
        if "approved" in states:
            more = " What you asked while it was being built is built next." if any(x["state"] == "proposed" for x in group) else ""
            return "Being built now. What comes of it is said on this card." + more, False
        if all(x.get("kept") for x in group):               # a Change card whose plan differs in nothing from what is built (row 267)
            return AS_BUILT, False
        failed = [x for x in group if x["state"] == "failed"]
        if failed:
            why = " ".join(_cut(plain(x.get("why")), 1500) for x in failed)
            if any(x.get("refused") for x in failed):
                return f"Not made. {why} Talk here to change the build list; Approve comes back with the changed list.", False
            return f"Not made. {why} Approve tries again, or talk here to change the build list first.", True
        if "proposed" in states:
            return NOT_BUILT, True
        return "Built. You can remove it in Settings, under Add-ons.", False

    def _show_card(self, group):
        """Writes the add-on's card again from its parts as they stand: build list, State line, and Approve only when it is offered."""
        with self._db.read() as con:
            rows = con.execute("SELECT change FROM changes_change WHERE json_extract(data,'$.group')=? OR change=? ORDER BY change", (group, group)).fetchall()
        parts = [x for x in (self._change(r["change"]) for r in rows) if x["state"] != "undone" and (x.get("group") or x["change"]) == group]
        if not parts or not parts[0].get("card"):
            return
        first, have = parts[0], {a["name"] for a in self._additions()}
        with self._db.read() as con:                        # a card the Settings button opened keeps its own key (row 236)
            talk = con.execute("SELECT id, addon FROM changes_talk WHERE grp=?", (first.get("group") or first["change"],)).fetchone()
        parts = self._latest(parts)
        state, approve = self._state_words(parts)
        shown = [{**x, "was": x["name"] in have and x["state"] != "made"} for x in parts]
        g = first.get("group") or first["change"]
        last = max(parts, key=lambda x: x["change"])        # the newest words: a plan changed on the card shows what the user asked last
        # row 257: the program draws the card at once, every time the plan changes: the plan's bullets, Approve while it is offered, and Cancel
        line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "change", "key": f"change-talk-{talk['id']}" if talk else f"change-{g}", "title": first.get("title") or first["name"], "as_is": True,
            "listed": True, "text": self._build_list(last.get("title"), last.get("plan_says") or last.get("says"), last.get("words"), shown, state,
                                                     top=ASK_CHANGE if talk and talk["addon"] else ASK_FIRST),
            "buttons": ([{"button": "approve", "face": "Approve", "hover": "Builds the add-on on this card, after a copy of anything it changes is saved. You can remove it in "
                                                      "Settings, under Add-ons.",
                          "does": {"call": "changes.apply", "args": {"change": g}}}] if approve else []) + [self._cancel(g, built=bool(talk and talk["addon"]))]}))

    @staticmethod
    def _cancel(ref, built=False):
        """The add-on card's Cancel (row 257): closes the card and builds nothing; ref is its group, or talk-<n> before it has a plan. built: on a
        Change card, which leaves the add-on as built (row 267)."""
        return {"button": "cancel", "face": "Cancel", "hover": CHANGE_CANCEL_HOVER if built else CANCEL_HOVER, "does": {"call": "changes.undo", "args": {"cancel": str(ref)}}}

    @staticmethod
    def _latest(rows):
        """Each part once, as its newest row has it (a part changed on its card while being built has a newer row, row 258), in order."""
        out = {}
        for x in sorted(rows, key=lambda x: x["change"]):
            if x["state"] != "undone":
                out[x["name"]] = x
        return sorted(out.values(), key=lambda x: x["change"])

    # -------------------------------------------------------------------------------------------------------- apply
    def apply(self, change, done=None, check=None, queued=False):
        """After your Approve: every part on the card's build list not made yet (decision 181), each with a copy saved first, then a builder run that
        may write only in that addition's folder.  Takes: change (the group's number, or one part's).  Internal: done (one part's builder run's
        answer); queued (row 258: only the parts the user asked for while it was being built, once the build before them ended).  Gives: {"queued": job} (one part) or {"queued": [jobs]}; by done {"made": True} or {"made": False, "why"}; a second Approve: its state."""
        with self._lock:
            c = self._change(change)
            if c is None and str(change).strip().isdigit():  # a group whose first part was replaced on its card keeps its number (decision 181)
                with self._db.read() as con:                 # the group is kept as a number: the page's string is made one to match
                    r = con.execute("SELECT change FROM changes_change WHERE json_extract(data,'$.group')=? ORDER BY change LIMIT 1", (int(change),)).fetchone()
                c = self._change(r["change"]) if r else None
            if c is None:
                return {"made": False, "why": "there is no such change"}
            if done is not None and check == "layout":
                return self._layout_checked(c, done)
            if done is not None:
                return self._built(c, done)
            group = self._group(c) if change is not None and str(change) == str(c.get("group") or c["change"]) else [c]
            group = self._latest(group) if len(group) > 1 else group      # a part changed during its build: only its newest row (row 258)
            todo = [x for x in group if x["state"] == "proposed" or x["state"] == "failed" and not x.get("refused")]   # Approve again builds a part whose run broke (decision 204)
            if queued:                                       # after a build: only what the user asked for during it (row 258)
                todo = [x for x in todo if x["state"] == "proposed" and x.get("queued")]
            if not todo:
                return {"made": c["state"] == "made", "state": c["state"], "why": c.get("why") or f"it is {c['state']} already"}
            busy = [x["name"] for x in todo if x["name"] in self._building()]
            if busy:
                return {"made": False, "why": f"another change to {busy[0]} is being made; press Approve again when it is done"}
            for x in todo:
                folder, where = os.path.join(self._dir, x["name"]), os.path.join(self._saved, str(x["change"]))
                try:
                    os.makedirs(where, exist_ok=True)
                    self._save_copy(where, x["name"])
                    os.makedirs(folder, exist_ok=True)
                except OSError as e:
                    return {"made": False, "why": f"nothing was changed, because the copy could not be saved: {e}"}
            got = []
            for x in todo:
                self._mark(x, told=False, refused=False)
                self._state(x, "approved")
                # row 259: a build's Allows end with the build; this new build of the part may ask again
                line(self.desk, "gate.app_close", lambda x=x: self.desk.gate.app_close(owner=f"change-{x['change']}", reopen=True))
                self._stop_it(x["name"], x["kind"])
                try:
                    got.append(self._build(x))
                except Exception as e:  # noqa: BLE001
                    self.undo(change=x["change"])
                    self._show_card(x.get("group") or x["change"])
                    return {"made": False, "why": f"the builder could not be started: {e}"}
            # row 271: the card is drawn again at once from the approved plan (Being built, no Approve), so no reading brings Approve back
            self._show_card(todo[0].get("group") or todo[0]["change"])
            return got[0] if len(got) == 1 else {"queued": [g.get("queued") if isinstance(g, dict) else g for g in got]}

    def _build(self, c, faults=None):
        """The builder run for an approved change; faults: the layout check's, for its one fitting again."""
        folder = os.path.join(self._dir, c["name"])
        kept = {k: c.get(k) for k in ("title", "says", "kind", "name", "pass", "brief", "every", "connection") if k != "connection" or c.get(k)}
        more = ""
        if c.get("connection"):                                 # what its connection can do, so the add-on can reach all of it (decision 163)
            more = "\n\nIts connection's tools (reads: looked up freely; acts: only after the owner's Allow):\n" + self._tool_list(c["connection"])
            seen = self._samples(c["name"])
            if seen:                                            # what its reads really gave, so what reads them fits it (decision 168)
                more += ("\n\nWhat its connection really gave it lately, one answer each, each cut at 4,000 characters. Read these exactly as they "
                         "are; never guess at other forms:\n" + "\n\n".join(f"--- answer {i} ---\n{w}" for i, w in enumerate(seen, 1)))
        if faults:
            more += "\n\nThe page was built and judged. Fix each of these in it, change nothing else, and end with MADE:\n" + str(faults)[:6000]
        return self.desk.runner.once(brief="builder", input=f"The approved plan:\n{json.dumps(kept, indent=1)}\n\nIn the owner's words: {c['words']}\n\nFolder: {folder}\n"
                                     + self._how(c["kind"], bool(c.get("connection"))) + more,
                                     asker={"call": "changes.apply", "args": {"change": c["change"]}}, yours=True, card=c["card"], folder=folder)

    def _samples(self, name, most=6):
        """Up to most of the add-on's kept answers that came back whole, unlike each other (by their start), newest first."""
        with self._db.read() as con:
            rows = con.execute("SELECT words FROM changes_answer WHERE addition=? AND state='answered' AND ok=1 ORDER BY id DESC LIMIT 60",
                               (str(name),)).fetchall()
        out, starts = [], set()
        for r in rows:
            w = str(r["words"] or "")
            if w.strip() and w[:60] not in starts:
                starts.add(w[:60])
                out.append(w[:4000])
            if len(out) >= most:
                break
        return out

    def _tool_list(self, connection):
        """One line for each tool of that connection, as the connector list keeps them."""
        got = line(self.desk, "tools.apptools", lambda: self.desk.tools.apptools(request={"op": "list"}), default={}) or {}
        mine = next((x for x in got.get("connectors") or [] if x.get("name") == connection), None) or {}
        return "\n".join(f"- {t['name']} ({t['marks']})" for t in mine.get("tools") or []) or "- (none listed yet)"

    def _tool_names(self):
        """Row 273: the names of every connection's tools as the connector list has them (an add-on may use any connection, row 274), or None when
        it lists none (not known: nothing is refused)."""
        got = line(self.desk, "tools.apptools", lambda: self.desk.tools.apptools(request={"op": "list"}), default={}) or {}
        names = {str(t.get("name")) for x in got.get("connectors") or [] for t in x.get("tools") or [] if t.get("name")}
        return names or None

    def _sources(self, name):
        """Every text file the builder wrote for a part (row 273), joined, at most 2 MB."""
        out, folder = [], os.path.join(self._dir, name)
        for root, _, files in os.walk(folder):
            for f in sorted(files):
                if f.endswith((".py", ".html", ".js")):
                    try:
                        with open(os.path.join(root, f), encoding="utf-8", errors="replace") as fh:
                            out.append(fh.read(2_000_000))
                    except OSError:
                        pass
        return "\n".join(out)[:2_000_000]

    def _mark(self, c, **kv):
        with self._db.write() as con:
            data = json.loads(con.execute("SELECT data FROM changes_change WHERE change=?", (c["change"],)).fetchone()["data"])
            data.update(kv)
            con.execute("UPDATE changes_change SET data=? WHERE change=?", (dbx.safe(json.dumps(data)), c["change"]))
        c.update(kv)

    def _layout_checked(self, c, done):
        """The layout check's answer on a built page: a pass makes it; faults go back to the builder once, and what it makes then is kept."""
        if c["state"] != "approved":
            return {"made": c["state"] == "made", "why": c.get("why") or ""}
        said = str(done.get("words") or "").strip()
        if done.get("ok") and not re.sub(r"[^a-z ]", "", said.lower()).strip().startswith("pass") and not c.get("refit"):
            self._mark(c, refit=True, layout_faults=said[:6000])
            line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line="Its layout was judged and is being fitted again: " + _cut(said, 1500)))
            try:
                return self._build(c, faults=said)
            except Exception as e:  # noqa: BLE001 - kept as first built
                self.desk.log.warning("change %s: the layout could not be fitted again: %s", c["change"], e)
                return self._finish(c, c.get("built_words") or "", "its layout fell short and could not be fitted again: " + _cut(said, 1200))
        return self._finish(c, c.get("built_words") or "", None if done.get("ok") else "its layout could not be judged: " + _cut(done.get("why"), 300))

    @staticmethod
    def _how(kind, connection=False):
        page = ("One whole page piece, with its style and script inside the file and no outside addresses. It hands any job to the assistant "
                "(row 274): parent.postMessage({do: \"the job in plain words, and the exact form to answer in\", ask: \"an id of its own\"}, \"*\") runs "
                "it with every tool Claude has (connectors, files on this computer, websites) and answers as below, {queued} then {answer}; what "
                "sends, deletes or pays waits for the owner's Allow. A button that runs the add-on's own timed part now posts {run: \"now\"} and hears "
                "{ran: {state: running}}, then {ran: {state: done or failed, words}} when it ends." + (
            " It gets its connection's data itself: parent.postMessage({use: \"what to look up or do, in plain words, and the exact form to answer in, "
            "such as JSON with these fields\", ask: \"an id of its own\"}, \"*\"); it hears back window message events, first {queued: {ask}}, then "
            "{answer: {ask, state, ok, words, at}}, state answered, or allow when an action waits for the owner's Allow on a card (a second answer for the same ask comes once it is allowed and done), with words the connector's answer (when it asked for JSON, only that JSON: parse it, and show the "
            "words when they do not parse). postMessage({last: \"id\"}) gives the last answer kept for that id at once, so the page shows it while a "
            "fresh one comes. It keeps what it shows in the assistant's database (row 272): window.addonKept holds what it kept, by key, the moment "
            "it loads, so it draws from that first; after each fresh answer it posts postMessage({keep: \"a key\", value: any JSON}, \"*\") and hears "
            "{kept: {key, ok, why}}; postMessage({kept: \"a key\"}) reads one back. Its section stays alive when the owner switches away, so it never "
            "asks again just because it was shown again. "
            "A look-up takes up to a minute; show that it is coming. A link to the app itself opens in its own tab (target _blank, https only). Anything that acts (send, change, approve, pay) is asked the same "
            "way and waits for the owner's Allow on a card; say so where the button is. It also has a box where the owner can ask for anything else "
            "its connection can do, in plain words, and see the answer, so every tool listed below is within reach." if connection else ""))
        how = {"page": page,
               "style": "CSS only: no url(), no import, no address, no backslash, no // anywhere.", "brief": "Plain lines, under 8,000 characters."}.get(kind) or (
            "Python 3.12, standard library only. Its pass is in the environment as DESK_PASS, the door's address as DESK_DOOR, its own key, if the owner kept one, "
            "as DESK_KEY. The call is in door_mcp.py (_door), in the assistant's program folder " + os.path.dirname(os.path.abspath(__file__)) + ". It ends with an error when it fails."
            " It runs as the owner's own Windows user, so it reads the owner's files directly (a photo folder, a download) and works on this computer as "
            "it needs. At the door it has the ops its pass names; act, attach: {path (a file's full path), name, to_card (one of its own cards)} puts a "
            "file on that card, where the card's helper sees it and the card can show it. It never sends, deletes or pays itself: what does is asked of "
            "a task run (apptools, op use, a task in plain words) or offered on its card for the card's helper, and it waits for the owner's press."
            + {"check": " It is given {\"message\"} as JSON on standard input (from_key, to_keys, subject, body, date, channel) and prints make a card, or nothing. It may do any work it needs first, with every tool (row 293).",
               "tool": " It is given what the session asks as a JSON object on standard input and prints its answer as JSON.",
               "timed job": " It does its work once and ends; it may do any work, with every tool (row 293)." + (
                   " When its connection carries messages, it keeps them as mail and texts are kept: each run gets every message in and out since its last run "
                   "(the time it keeps in a small file beside main.py; with none yet, the last 30 days) by exact reads, never by a task in plain words: it names "
                   "one of the reading tools listed below and its exact input (a search or a channel read with a date filter, as many results a page as the "
                   "tool allows), parses the tool's own result itself, and follows the result's next-page cursor until the result says there are no more. It "
                   "takes each message's time from the message's own id or timestamp when the printed time is local. It brings each one in at the door with "
                   "act, bring_in: message {message_id (the app's own id), thread (its conversation or thread id), date, from_key (the sender's name and "
                   "address or handle), to_keys (a list), subject (the conversation's or channel's name), body (empty when the message has no text), "
                   "direction (in, or out for the owner's own)}. One already kept is known by its id and changes nothing. It counts what it parsed against "
                   "the count the result gives; a result it cannot parse is a failure that names the result's first 300 characters. What came in stays "
                   "in, and the time is written only up to where every page was got. One run makes as few reads as it can." if connection else ""),
               "connector": " It runs until it is stopped. It brings a message in at the door with act, bring_in: message {message_id, thread, date, from_key, body, direction "
                            "(in, or out for the owner's own)}. A send the owner approved comes as one JSON line on standard input, {\"send\": {id, to, body, files, "
                            "conversation}}; it answers with one JSON line on standard output, flushed: {\"answer\": that id, \"sent\": true or false, \"why\", "
                            "\"id\": the message's own id}. It sends nothing else."}[kind]
            + (" Its connection is reached at the door as apptools, op use, {connector: its name, task: what to do in plain words and the exact form to "
               "answer in, ask: an id of its own}, or for an exact read {connector, tool: one of its reading tools, input: that tool's exact input, ask}, "
               "whose words are the tool's own result text; it gives {queued, ask}, and apptools, op answer, {ask} gives {state: waiting or answered, ok, words}: "
               "ask again every few seconds until it is answered (state allow: it waits for the owner's Allow; keep asking). Anything that acts waits for the owner's Allow first, so its answer can take long." if connection else ""))
        return f"Write its one starting file there as {FILES[kind]}. {how}\nEnd with a line of its own: MADE, or NOT MADE."

    def _built(self, c, done):
        if c["state"] != "approved":
            if c["state"] in ("failed", "undone") and not c.get("told"):
                if done.get("ok"):                          # put back while its run was still writing: what it wrote since goes too
                    self._put_back(os.path.join(self._saved, str(c["change"])), c["name"])
                self._told(c, done.get("why"))
            return {"made": c["state"] == "made", "why": c.get("why") or ""}
        words, why = str(done.get("words") or ""), None
        a = {"name": c["name"], "kind": c["kind"]}                  # what reading its built file needs
        said = _DONE.findall(words)
        if not done.get("ok"):
            why = str(done.get("why") or "the run failed")
        elif not said or said[-1] != "MADE":
            why = _tail(_DONE.sub("", words).strip()) or "the builder did not say it was made"
            if said:                                                # the builder itself said NOT MADE: Approve waits for a changed list (decision 204)
                self._mark(c, refused=True)
        elif not os.path.isfile(os.path.join(self._dir, c["name"], FILES[c["kind"]])):
            why = "its file is not there"
        elif c["kind"] in MAX:
            try:
                self._read(a)
            except (OSError, ValueError) as e:
                why = str(e)
        if why:
            self.undo(change=c["change"])
            self._told(self._change(c["change"]), why)
            return {"made": False, "why": plain(why)}
        for what in dict.fromkeys(m.strip() for m in _MISSING.findall(words) if m.strip()):    # a piece the assistant lacks (0.1.35 design 4.7): a fault
            what = _cut(plain(what, none="a piece the assistant does not have yet"), 200)      # in the assistant, on a problem card; the rest is made
            line(self.desk, "cards.open_note", lambda what=what: self.desk.cards.open_note(content={
                "kind": "problem", "key": f"addon-missing-{c['name']}-{hashlib.sha256(what.encode()).hexdigest()[:10]}",
                "title": f"The assistant is missing something an add-on needs: {what}",
                "text": f"While building {c['name']}, the builder found the assistant has no way to do this yet: {what}. The rest of the add-on was "
                        "made without it."}))
        words = _MISSING.sub("", words)
        have = self._tool_names()
        if have is not None:                                        # row 273: every tool it calls exists, checked where the tool list is known
            gone = missing_tools(self._sources(c["name"]), have)
            if gone and not c.get("tools_refit"):
                self._mark(c, tools_refit=True)
                line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line="It calls a tool that does not exist (" + ", ".join(gone) + "), so it is being built again with only real tools."))
                try:
                    return self._build(c, faults=no_tool(gone, c.get("connection")))
                except Exception as e:  # noqa: BLE001 - not made, and said
                    self.desk.log.warning("change %s: could not be built again: %s", c["change"], e)
            if gone:
                why = (f"it calls {', '.join(gone)}, which {'is' if len(gone) == 1 else 'are'} not a tool "
                       f"{c.get('connection') or 'the assistant'} has, so that button or action could never work")
                self.undo(change=c["change"])
                self._told(self._change(c["change"]), why)
                return {"made": False, "why": why}
        if c["kind"] == "page":                                     # row 272: a page that reads its data must keep it and draw from it first
            try:
                bare = no_store(self._read(a))
            except (OSError, ValueError):
                bare = False
            if bare and not c.get("store_refit"):
                self._mark(c, store_refit=True)
                line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line="Its page reads its data each time it opens and keeps none, so it is being built again to keep it."))
                try:
                    return self._build(c, faults=NO_STORE)
                except Exception as e:  # noqa: BLE001 - not made, and said
                    bare = str(e)
            if bare:
                why = "its page reads its data every time it opens and keeps none in the assistant, so switching to it would load everything again"
                self.undo(change=c["change"])
                self._told(self._change(c["change"]), why)
                return {"made": False, "why": why}
        if c["kind"] == "page" and c.get("connection"):            # row 305: a connector add-on lets the user work each item directly
            listed = line(self.desk, "tools.apptools", lambda: self.desk.tools.apptools(request={"op": "list"}), default={}) or {}
            tools = [t for x in listed.get("connectors") or [] if x.get("name") in _conns(c["connection"]) for t in x.get("tools") or []]
            try:
                lack = no_direct(self._read(a), tools)
            except (OSError, ValueError):
                lack = []
            if lack and not c.get("direct_refit"):
                self._mark(c, direct_refit=True)
                line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line="Its page shows items you cannot fill in, upload to or clear from it, so it is being built again with those actions."))
                try:
                    return self._build(c, faults=NO_DIRECT + ", ".join(lack))
                except Exception as e:  # noqa: BLE001 - not made, and said
                    self.desk.log.warning("change %s: could not be built again: %s", c["change"], e)
            if lack:
                why = "its page shows items with no way to fill them in, upload to them or clear them, though its connection can"
                self.undo(change=c["change"])
                self._told(self._change(c["change"]), why)
                return {"made": False, "why": why}
        if c["kind"] == "page" and c.get("connection") and not c.get("refit") and not c.get("layout_asked"):     # judged before it is made (decision 163)
            self._mark(c, layout_asked=True, built_words=words[-6000:])
            try:
                html = self._read(a)
                parts = "\n".join(f"- {x['name']} ({x['kind']}): {x['says']}" for x in self._latest(self._group(c)))     # test 10 (row 256)
                return self.desk.runner.once(brief="addon_check", input=f"What the owner asked for: {c['words']}\n\nThe plan: {c['says']}\n\nThe add-on's parts:\n{parts}\n\nIts connection: "
                                             f"{c['connection']}, with these tools:\n{self._tool_list(c['connection'])}\n\nThe page:\n{html}",
                                             asker={"call": "changes.apply", "args": {"change": c["change"], "check": "layout"}}, yours=True, card=c["card"])
            except Exception as e:  # noqa: BLE001 - made as built, and said
                return self._finish(c, words, f"its layout could not be judged: {e}")
        return self._finish(c, words, None)

    def _finish(self, c, words, note):
        """The change is made: its record kept, its card told and closed, a connector started."""
        was = next((x for x in self._additions() if x["name"] == c["name"]), None) or {}
        a = {"name": c["name"], "kind": c["kind"], "on": True, "pass": c["pass"], "brief": c["brief"], "every": c["every"], "says": c["says"],
             "change": c["change"], "why_off": "", "connection": c.get("connection") or None, "acts": list(c.get("acts") or []),
             # row 255: the add-on it is part of, kept with it: one entry in Settings, one section, one Remove
             # row 267: a part a Change adds is the same add-on's
             "addon": was.get("addon") or c.get("addon") or str(c.get("group") or c["change"]), "addon_title": was.get("addon_title") or c.get("title") or c["name"],
             "addon_says": was.get("addon_says") or c.get("plan_says") or c["says"],
             "last": "2000-01-01T00:00:00" if c["kind"] == "timed job" and isinstance(c["every"], int) else _now()}   # one on an interval runs at the next look; a daily one at its time
        self._keep(c["name"], a)
        self._state(c, "made")
        self._build_over(c)
        group = self._group(c)
        line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line=("Made. " if len(group) == 1 else f"Made: {c['name']} ({c['kind']}). ")
                                                                   + _tail(plain(_DONE.sub("", words).strip(), none="")) + (f" ({plain(note, none='')})" if note else "")))
        if all(x["state"] == "made" for x in self._latest(group)):      # the card closes once every part on it is made, also any asked for during the build (rows 181, 258)
            self._show_card(c.get("group") or c["change"])              # its last words say Built
            line(self.desk, "cards.close", lambda: self.desk.cards.close(card=c["card"], reason="made", evidence="your Approve, and every part was made"))
        else:
            self._after_build(c)
            self._show_card(c.get("group") or c["change"])
        if c["kind"] == "connector":
            self.load(kind="connector")
        return {"made": True}

    def _build_over(self, c):
        """Row 259: a part's build has ended (made or not): every Allow its runs raised closes with one line, and nothing new is raised for it."""
        owner = f"change-{c['change']}"
        why = "Its build has ended, so this is no longer needed."
        line(self.desk, "gate.app_close", lambda: self.desk.gate.app_close(owner=owner, why=why))
        line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(key=f"{owner}:", reason=why, evidence="the build ended"))

    def _told(self, c, why):
        """A part was not made: why, in plain words (decision 205; the builder's own words go to the log), on its card, and the card written again with
        its true state once no part of it is still being built (decision 204)."""
        if why and code_words(why):
            self.desk.log.info("change %s was not made; the builder's own words: %s", c["change"], _cut(why, 3000))
        why = _cut(plain(why), 3000) if why else ""
        with self._db.write() as con:
            data = json.loads(con.execute("SELECT data FROM changes_change WHERE change=?", (c["change"],)).fetchone()["data"])
            data.update(told=True, why=why)
            con.execute("UPDATE changes_change SET data=? WHERE change=?", (dbx.safe(json.dumps(data)), c["change"]))
        self._build_over(c)
        if why:
            line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line="Not made: " + why))
        if not any(x["state"] == "approved" for x in self._group(self._change(c["change"]))):
            self._after_build(c)
            self._show_card(c.get("group") or c["change"])

    # --------------------------------------------------------------------------------------------------------- undo
    def undo(self, change=None, fitted_before=None, at=None, addon=None, cancel=None):
        """Puts back the copy saved before a change, and stops that addition's process.  Takes: change; or fitted_before (a version, from setup.restore)
        and at (that install's time): all your additions as they were fitted before that install; one made since is left; or addon (row 260: the
        user's Remove in Settings takes the whole add-on off, every part of it); or cancel (row 257: the add-on card's Cancel, its group or
        talk-<n>: the card closes and nothing is built).  Gives: {"undone": True} or {"undone": False, "why"}."""
        with self._lock:
            if fitted_before is not None:
                return self._undo_all(fitted_before, at)
            if addon is not None:
                return self._remove(str(addon))
            if cancel is not None:
                return self._cancel_card(str(cancel))
            c = self._change(change)
            if c is None:
                return {"undone": False, "why": "there is no such change"}
            if c["state"] in ("failed", "undone"):
                return {"undone": True}
            if c["state"] == "proposed":
                return {"undone": False, "why": "it was never made"}
            if c.get("kept"):                               # a part a Change card left as built: no copy was saved for it (row 267)
                return {"undone": False, "why": "that part was left as it was built, so nothing of it was changed"}
            with self._db.read() as con:
                later = con.execute("SELECT 1 FROM changes_change WHERE name=? AND change<>? AND state IN ('approved','made') AND change IN "
                                    "(SELECT change FROM changes_change WHERE json_extract(data,'$.approved') > ?)",
                                    (c["name"], c["change"], c.get("approved") or "")).fetchone()
            if later and c["state"] == "made":
                return {"undone": False, "why": f"a later change to {c['name']} was made; remove that one first"}
            self._stop_it(c["name"], c["kind"])
            try:
                self._put_back(os.path.join(self._saved, str(c["change"])), c["name"])
            except OSError as e:
                return {"undone": False, "why": f"its saved copy could not be put back: {e}"}
            pressed = c["state"] == "made"                  # only your press undoes a made one; one still being made is a run that failed
            self._state(c, "undone" if pressed else "failed", "" if pressed else "it could not be made")
            line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line="Removed. It is as it was before." if pressed else
                                                                       "It was not made. The copy saved before it is back."))
            if pressed:
                self._close_owned(c)
                line(self.desk, "cards.close", lambda: self.desk.cards.close(card=c["card"], reason="removed", evidence="your press on Remove"))
            if c["kind"] == "connector":
                self.load(kind="connector")                 # the one before it, if there was one
            return {"undone": True}

    def _close_owned(self, c, said="your press on Remove"):
        """Row 251: what belongs to an undone change closes with it, with one plain line: its waiting Allows are dropped (and none is kept for it
        afterwards), and every card raised for it closes."""
        why = f"{c.get('title') or c['name']} was removed, so this is no longer needed."
        for owner in dict.fromkeys(f"change-{x}" for x in (c["change"], c.get("group") or c["change"])):
            line(self.desk, "gate.app_close", lambda owner=owner: self.desk.gate.app_close(owner=owner, cards=[c["card"]] if c.get("card") else [], why=why))
            line(self.desk, "cards.close_note", lambda owner=owner: self.desk.cards.close_note(key=f"{owner}:", reason=why, evidence=said))

    def _addons(self, have=None):
        """Row 255: each add-on as the user knows it, one entry for all its parts: {id, title, says, on, why_off, official, parts, page, kinds,
        connection}, official ones first. A part made before 0.1.38 is placed by its change's group, so an add-on built in parts collapses too."""
        out = {}
        for a in have if have is not None else self._additions():
            if a["kind"] == "brief":                        # added instruction lines are no add-on (decision 153)
                continue
            aid, title, says = a.get("addon"), a.get("addon_title"), a.get("addon_says")
            if a.get("official"):
                aid, title = a["name"], a["name"]
            elif not aid:
                c = self._change(a.get("change")) if a.get("change") is not None else None
                aid = str((c.get("group") or c["change"]) if c else a["name"])
                title, says = (c or {}).get("title") or title, (c or {}).get("plan_says") or says
            e = out.setdefault(str(aid), {"id": str(aid), "title": "", "says": "", "on": True, "why_off": "", "official": bool(a.get("official")),
                                          "parts": [], "page": None, "kinds": [], "connection": None})
            e["title"] = e["title"] or _shown_name(title or a["name"])
            e["says"] = e["says"] or str(says or a.get("says") or "")
            e["on"] = e["on"] and bool(a.get("on"))
            e["why_off"] = e["why_off"] or ("" if a.get("on") else str(a.get("why_off") or ""))
            e["parts"].append(a["name"])
            e["kinds"].append(a["kind"])
            e["connection"] = e["connection"] or a.get("connection") or None
            if a["kind"] == "page" and e["page"] is None:   # its one section (row 255): the first page part
                e["page"], e["page_on"] = a["name"], bool(a.get("on"))
        for e in out.values():                              # its section stands while its page is on; a background part switched off by a fault
            if "page_on" in e:                              # shows as the why, never takes the section away
                e["on"] = e.pop("page_on")
        return sorted(out.values(), key=lambda e: (not e["official"], e["title"].lower()))

    def _remove(self, addon):
        """Row 260: the user's Remove takes the whole add-on off: every part stopped, its folder and record gone (a copy kept in additions_saved),
        each of its changes marked removed, what it raised closed, and its card closed.  Gives: {"undone": True, "removed": [names]} or why not."""
        mine = next((e for e in self._addons() if e["id"] == addon), None)
        if mine is None:
            return {"undone": False, "why": "there is no such add-on"}
        if mine["official"]:
            return {"undone": False, "why": "a ready-made add-on is switched off, not removed"}
        have = {a["name"]: a for a in self._additions()}
        if any(n in self._building() for n in mine["parts"]):
            return {"undone": False, "why": f"{mine['title']} is being built now; remove it when that is done"}
        where = os.path.join(self._saved, "removed-" + re.sub(r"[^A-Za-z0-9-]", "-", addon)[:40] + "-" + re.sub(r"[^0-9]", "", _now())[:14])
        try:
            os.makedirs(where, exist_ok=True)
            for n in mine["parts"]:
                self._save_copy(where, n)
        except OSError as e:
            return {"undone": False, "why": f"nothing was removed, because a copy could not be kept first: {e}"}
        cards = []
        for n in mine["parts"]:
            a = have[n]
            self._stop_it(n, a["kind"])
            shutil.rmtree(os.path.join(self._dir, n), ignore_errors=True)
            self._keep(n, None)
            c = self._change(a.get("change")) if a.get("change") is not None else None
            for x in self._group(c) if c else []:
                if x["state"] != "undone":
                    self._state(x, "undone", "removed")
                    self._close_owned(x)
                if x.get("card"):
                    cards.append(x["card"])
            if a["kind"] == "connector":
                self.load(kind="connector")
        with self._db.read() as con:                        # its Change cards close too, and what they planned is never built (row 267)
            talks = [dict(r) for r in con.execute("SELECT card, grp FROM changes_talk WHERE addon=? AND card IS NOT NULL", (addon,))]
        for t in talks:
            for x in self._group(self._change(t["grp"]) or {"change": t["grp"], "group": t["grp"]}) if t["grp"] is not None else []:
                if x.get("state") not in (None, "undone"):
                    self._state(x, "undone", "removed")
            cards.append(t["card"])
        for card in dict.fromkeys(cards):
            line(self.desk, "cards.close", lambda card=card: self.desk.cards.close(card=card, reason="removed", evidence="your press on Remove"))
        with self._db.write() as con:                       # its stored data goes with it (row 272)
            con.execute("DELETE FROM changes_keep WHERE addon=?", (addon,))
            con.execute(f"DELETE FROM changes_run WHERE name IN ({','.join('?' * len(mine['parts']))})", [str(n) for n in mine["parts"]])
        self.desk.log.warning("record %s %s", "removed", {"add-on": mine["title"], "parts": mine["parts"], "copy": where})
        return {"undone": True, "removed": mine["parts"]}

    def _cancel_card(self, ref):
        """Row 257: the add-on card's Cancel: nothing on it is built (a part being built is stopped and put back, a part made is taken off) and the
        card closes.  Gives: {"undone": True}."""
        with self._db.read() as con:
            if ref.startswith("talk-"):
                t = con.execute("SELECT card, grp FROM changes_talk WHERE id=?", (int(ref[5:]) if ref[5:].isdigit() else -1,)).fetchone()
                card, group = (t["card"], t["grp"]) if t else (None, None)
            else:
                group, card = int(ref) if ref.isdigit() else -1, None
            rows = [self._change(r["change"]) for r in con.execute(
                "SELECT change FROM changes_change WHERE json_extract(data,'$.group')=? OR change=? ORDER BY change", (group, group)).fetchall()] if group is not None else []
        rows = [x for x in rows if (x.get("group") or x["change"]) == group]
        card = card or next((x["card"] for x in rows if x.get("card")), None)
        for x in reversed(rows):
            if x.get("kept"):                               # a part a Change card left as built (row 267): it stays as it is
                continue
            running = x["state"] == "approved"              # its run puts back what it writes after this, when it ends (_built)
            if x["state"] in ("approved", "made"):
                self._stop_it(x["name"], x["kind"])
                try:
                    self._put_back(os.path.join(self._saved, str(x["change"])), x["name"])
                except OSError as e:
                    self.desk.log.error("cancel: %s could not be put back: %s", x["name"], e)
            if x["state"] != "undone":
                self._state(x, "undone", "cancelled")
                if not running:
                    self._mark(x, told=True)
            self._close_owned(x, said="your press on Cancel")
        if card is not None:
            line(self.desk, "cards.close", lambda: self.desk.cards.close(card=card, reason="cancelled", evidence="your press on Cancel"))
        return {"undone": True}

    def _set(self, version, at=None):
        """The saved set of one install: before-<version>-<at> (note 24), or before-<version> for an install that gave no time."""
        name = re.sub(r"[^A-Za-z0-9.]", "-", str(version)).strip(".")[:40] + ("-" + re.sub(r"[^A-Za-z0-9]", "-", str(at))[:40] if at else "")
        return os.path.join(self._saved, "before-" + name)

    def _undo_all(self, version, at=None):
        where, bad = self._set(version, at), []
        if not os.path.isfile(os.path.join(where, "whole.txt")):
            return {"undone": False, "why": "no copy of your additions was saved before that version"}
        for n in sorted(f[:-5] for f in os.listdir(where) if f.endswith(".json") and not f.lower().startswith("as-")):     # never an official one
            a = next((a for a in self._additions() if a["name"] == n), None)
            if a:
                self._stop_it(n, a["kind"])
            try:
                self._put_back(where, n)
            except OSError as e:
                bad.append(f"{n}: {e}")
        return {"undone": not bad, "why": "; ".join(bad)}

    # --------------------------------------------------------------------------------------------------------- load
    # ---------------------------------------------------------------------------------------------- answers
    def app_asked(self, addition, ask, token):
        """An add-on asks its connection (tools.apptools, op use): kept waiting under the add-on's own ask id before the run is queued, so no answer
        comes before it; token is this ask's own, so a slower earlier run under the same id never overwrites it.  Gives: {"ask": id}."""
        with self._db.write() as con:
            con.execute("DELETE FROM changes_answer WHERE addition=? AND ask=?", (str(addition), str(ask)))
            con.execute("INSERT INTO changes_answer(addition, ask, token, state, at) VALUES(?,?,?,'waiting',?)", (str(addition), str(ask), str(token), _now()))
            con.execute("DELETE FROM changes_answer WHERE addition=? AND id NOT IN (SELECT id FROM changes_answer WHERE addition=? ORDER BY id DESC LIMIT ?)",
                        (str(addition), str(addition), ANSWERS_KEPT))
        return {"ask": str(ask)}

    def act_offer(self, part=None, tool=None, input=None, says=None, ask=None):  # noqa: A002 - the tool's own word
        """Row 305: a connector add-on's section (or its view on a card) offers one act of its connection with the user's own input (a field filled,
        a file picked, an item cleared). It is kept by the gate as a waiting action, exactly as given, and the page draws the button whose press
        is the user's OK outside the frame (row 306). Only a tool the page part's plan lists in acts, of one of its own connections.
        Takes: part (the page part, by name), tool (its full name), input (an object), says (one plain line), ask (the frame's own id).
        Gives: {"action", "face", "says", "ask"} or {"ok": False, "refused": True, "why"}."""
        a = next((x for x in self._additions() if x["name"] == str(part or "") and x["kind"] == "page" and x.get("on")), None)
        if a is None:
            return {"ok": False, "refused": True, "why": "that add-on's page is not there, or is switched off"}
        tool, server = str(tool or ""), _server_of(tool)
        if tool not in (a.get("acts") or []):
            return {"ok": False, "refused": True, "why": "its plan does not list that act, so it is asked in plain words instead ({do})"}
        if server not in _conns(a.get("connection")):
            return {"ok": False, "refused": True, "why": "that tool is not one of its own connections'"}
        if not isinstance(input, dict):
            return {"ok": False, "refused": True, "why": "input is the tool's input, as an object"}
        ask, token = str(ask or "")[:80] or uuid.uuid4().hex[:16], uuid.uuid4().hex
        self.app_asked(addition=a["name"], ask=ask, token=token)
        says = _cut(str(says or "").strip(), 300) or f"Do this in {a.get('addon_title') or a['name']}"
        asker = {"call": "changes.app_answer", "args": {"addition": a["name"], "ask": ask, "token": token}}
        got = line(self.desk, "gate.app_wait", lambda: self.desk.gate.app_wait(tool=tool, input=input, connector=server, asker=asker, card=None, text=says,
                                                                                 kind="act", role="page", owner=f"change-{a['change']}",
                                                                                 files=os.path.join(self._dir, a["name"], "files")), default={}) or {}   # row 310
        if got.get("action") is None:
            self.app_answer(**asker["args"], done={"ok": False, "why": got.get("why") or "it could not be offered"})
            return {"ok": False, "why": got.get("why") or "it could not be offered"}
        with self._lock:
            self._offers[str(got["action"])] = a["name"]
        return {"action": got["action"], "face": "OK, do it", "says": says, "ask": ask}

    def act_press(self, part=None, action=None, press=None):
        """Row 306: the user's press on the button the page drew outside an add-on's frame: it is the OK for exactly the act that frame offered,
        once, as an Allow on a card is. A frame cannot make it: only the page's own press reaches here.  Takes: part, action, press {id}.
        Gives: the runner's answer ({"queued"}), or {"ok": False, "why"}."""
        if not (press or {}).get("id"):
            return {"ok": False, "refused": True, "why": "it needs your press"}
        with self._lock:
            mine = self._offers.get(str(action)) == str(part or "")
            if mine:
                self._offers.pop(str(action), None)
        if not mine:
            return {"ok": False, "refused": True, "why": "that act was not offered by this add-on, or was done already"}
        return line(self.desk, "runner.apprun", lambda: self.desk.runner.apprun(action=action, press=press), default={"ok": False, "why": "it could not be run"})

    def app_answer(self, addition=None, ask=None, token=None, done=None):
        """The runner's asker for an add-on's connector run: its answer is kept for that add-on's ask. One that waits for the owner's Allow is
        kept as state allow, and its Allow run's ending answers the same ask later.  Gives: {"kept": bool}."""
        done = done if isinstance(done, dict) else {}
        state = "allow" if done.get("allow") else "answered"
        if done.get("ok") and len(str(done.get("words") or "")) > 200_000:      # never a cut answer that reads as whole
            done = {"ok": False, "why": f"the answer was too long ({len(str(done['words']))} characters); ask for less at once"}
        with self._db.write() as con:
            n = con.execute("UPDATE changes_answer SET state=?, ok=?, words=?, at=? WHERE addition=? AND ask=? AND token=?",
                            (state, int(bool(done.get("ok"))), dbx.safe(str(done.get("words") if done.get("ok") else done.get("why") or "it failed")[:200_000]),
                             _now(), str(addition), str(ask), str(token))).rowcount
        return {"kept": bool(n)}

    def answer(self, addition, ask):
        """One of the add-on's own asks.  Gives: {"state": waiting, allow (waits for the owner's Allow) or answered, "ok", "words"} or {"state": None}."""
        with self._db.read() as con:
            r = con.execute("SELECT * FROM changes_answer WHERE addition=? AND ask=?", (str(addition), str(ask))).fetchone()
        if r is None:
            return {"state": None}
        return {"state": r["state"], "ok": None if r["ok"] is None else bool(r["ok"]), "words": r["words"], "at": r["at"]}

    def to_tasks(self):
        """Once, at the first start after the update (row 237, changed 12/7): the move never removes anything the user may have built on purpose.
        Only a standalone timed job (no other part, such as a page, in its add-on; not a message channel, whose pass brings messages in) whose own
        record shows the page chat proposed it from the user's words, words that never ask for an add-on (the Settings button before 0.1.36 put
        "I want to add an add-on." in the chat), becomes a scheduled task with the same timing and its plain description as what it does; then it
        goes, after a copy is kept in additions_saved\\moved-to-tasks. One that ran more often than once a day arrives switched off, since each run
        of a task is an AI run. Everything else stays as it was. One whose task could not be made stays, and is said in the log. One card names what
        moved, where its copy is, and any that arrived switched off with how to turn it on.  Gives: {"moved": [names]}, or {"moved": [], "done_before": True}."""
        marker = os.path.join(self.desk.data_dir, MOVED)
        if os.path.exists(marker):
            return {"moved": [], "done_before": True}
        moved, said, where = [], [], os.path.join(self._saved, "moved-to-tasks")
        with self._lock:
            have = {a["name"]: a for a in self._additions()}
            for a in list(have.values()):
                if a["kind"] != "timed job" or a.get("official") or "act.bring_in" in (a.get("pass") or []):
                    continue
                c = self._change(a["change"]) if a.get("change") is not None else None
                words = str((c or {}).get("words") or "").strip()
                if c is None or c.get("by") or not words or _ASKS_ADDON.search(words) or \
                        any(x["name"] != a["name"] and x["name"] in have for x in self._group(c)):
                    continue
                try:
                    os.makedirs(where, exist_ok=True)
                    self._save_copy(where, a["name"])
                except OSError as e:
                    self.desk.log.error("the timed job %s was not moved to a scheduled task: its copy could not be kept: %s", a["name"], e)
                    continue
                every = a.get("every")
                when = {"every": int(every)} if isinstance(every, int) or str(every).isdigit() else {"time": str(every)}
                on = "every" not in when or when["every"] >= 24 * 60          # a move never raises cost on its own
                title = c.get("title") or a["name"]
                prompt = str(a.get("says") or c.get("plan_says") or "").strip() or a["name"].replace("-", " ")
                got = line(self.desk, "tasks.make", lambda: self.desk.tasks.make(task={"name": a["name"], "title": title, "prompt": prompt, "when": when, "on": on},
                                                                                by="moved"), default={})
                if not (isinstance(got, dict) and got.get("made")):
                    self.desk.log.error("the timed job %s was not moved to a scheduled task: %s", a["name"], (got or {}).get("why") if isinstance(got, dict) else got)
                    continue
                self._stop_it(a["name"], a["kind"])
                shutil.rmtree(os.path.join(self._dir, a["name"]), ignore_errors=True)
                self._keep(a["name"], None)
                have.pop(a["name"], None)
                if c.get("state") != "undone":
                    self._state(c, "undone", "moved to a scheduled task")
                moved.append(a["name"])
                said.append(f"Your timed job \"{title}\" is now a scheduled task with the same timing, in Settings, Scheduled tasks. A copy of the old add-on is "
                            f"kept in {os.path.join(where, a['name'])}." + ("" if on else f" It ran every {when['every']} minutes, and each run of a scheduled task "
                                                                                 "is an AI run, so it starts switched off; to have it run, tick On beside it there."))
                self.desk.log.warning("record %s %s", "moved", {"timed job": a["name"], "to scheduled task": got["made"], "on": on, "copy": where})
        if said:
            line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
                "kind": "summary", "key": "moved-to-tasks", "top": True, "as_is": True, "text": "\n".join(said),
                "title": "Timed jobs moved to scheduled tasks" if len(said) > 1 else "A timed job moved to scheduled tasks"}))
        with open(marker, "w", encoding="utf-8") as f:
            json.dump({"at": _now(), "moved": moved}, f)
        return {"moved": moved}

    def load(self, kind=None, brief=None, message=None, page=False, added_tool=None, request=None, who=None, switch=None):
        """The one plug-in place: your additions of that kind. One that fails is switched off and named ("off": [{name, why}]); with none it answers at once.
        Takes and gives: kind "connector" or "timed job" -> {"started": [names]}; kind "brief", brief -> {"lines": [text]}; kind "check", message ->
        {"checks": [{name, answer: "make a card" or None}]}; kind "tool" -> {"tools": [{name, says}]}; page=True -> {"pieces": [{name, html, pass}],
        "style": css, "list": [{name, kind, says, on, why_off, change, official, connection}]} (official ones first; every one has its switch);
        added_tool, request, who -> that tool's own answer; switch {name, on} (your switch in Settings) -> {"on": bool}."""
        if switch is not None:
            return self._switch(switch)
        if added_tool is not None:
            return self._tool(str(added_tool), request, who or {})
        key = "page" if page else {"connector": "started", "timed job": "started", "brief": "lines", "check": "checks", "tool": "tools"}.get(kind)
        out = {"pieces": [], "style": "", "list": [], "addons": []} if page else {key: []} if key else {}
        if kind == "timed job":                             # the engine's look: a connector that ended by itself is started again
            self.load(kind="connector")
        try:
            if self._official:
                self._officials()
            found = [a for a in self._additions() if not a.get("official") or a["name"] in self._official]      # one no longer listed is not run
            if not found or not key:
                return out
            busy, off = self._building(), []
            if page:
                out["list"] = sorted(({k: a.get(k) for k in ("name", "kind", "says", "on", "why_off", "change", "connection")} | {"official": bool(a.get("official"))}
                                      for a in found), key=lambda a: (not a["official"], a["name"].lower()))
                out["addons"] = self._addons(found)          # row 255: what Settings lists and the sections show, one per add-on
            for a in found:
                if not a["on"] or a["name"] in busy or a["kind"] not in (("page", "style") if page else (kind,)) or kind == "brief" and a["brief"] != brief:
                    continue
                try:
                    why = self._one(a, out, message)
                except Exception as e:  # noqa: BLE001 - that one is switched off, the others go on
                    why = f"{type(e).__name__}: {e}"
                if why:
                    off.append(self._off(a, why))
            if off:
                out["off"] = off
        except Exception as e:  # noqa: BLE001 - the page, the sorter and the engine go on without additions
            self.desk.log.error("additions could not be read: %s: %s", type(e).__name__, e)
        return out

    def _one(self, a, out, message):
        """Adds what this one gives to the answer.  Gives: why it must be switched off, or None."""
        kind = a["kind"]
        if kind == "style":
            out["style"] += self._read(a) + "\n"
        elif kind == "brief":
            out["lines"].append(self._read(a))
        elif kind == "page":
            html = self._read(a)
            if a["name"] not in self._passes:               # it asks the main session and its connections, puts files on its cards; never presses
                from assistant import tools as door_tools      # row 292: every door op, under the gate; never a fixed short list
                self._passes[a["name"]] = self.desk.tools.issue_pass(role="page", card=a["name"], connection=(_conns(a.get("connection")) or [None])[0],
                                                                     tools=sorted({f"{t}.{o}" for t, os_ in door_tools.OPS.items() for o in os_} | {"ask"}))["pass"]
            kept = self.keep(part=a["name"], op="get").get("kept") or {}           # row 272: its stored data, there before anything is read again
            out["pieces"].append({"name": a["name"], "html": html, "pass": self._passes[a["name"]], "connection": a.get("connection") or None, "kept": kept,
                                  "acts": list(a.get("acts") or [])})
        elif kind == "tool":
            out["tools"].append({"name": a["name"], "says": a.get("says") or ""})
        elif kind != "timed job" or self._due(a):
            fresh = kind == "timed job" and self._ran(a["name"])["state"] != "running"
            if fresh:                                       # row 274: marked before it starts, so a quick end is never lost
                self._job_started(a["name"])
            got = self._run(a, start=True, **({"request": {"message": message}} if kind == "check" else {})) or {}
            if fresh and (got.get("ok") is False or got.get("running") is False):
                self.job_ended(name=a["name"], ok=False, words="", why=got.get("why") or "it could not be started")
            if got.get("not_built"):
                return None
            if got.get("ok") is False or got.get("running") is False:
                return got.get("why") or "it could not be started"
            if kind == "check":
                yes = str(got.get("answer") or "").strip().strip('."\'').lower() == "make a card"       # it never hides
                out["checks"].append({"name": a["name"], "answer": "make a card" if yes else None})
            else:
                out["started"].append(a["name"])
                if kind == "timed job":
                    self._keep(a["name"], {**a, "last": _now()})
        return None

    @staticmethod
    def _due(a):
        now, last = dt.datetime.now(), dt.datetime.fromisoformat(a["last"])
        if isinstance(a["every"], int):
            return now - last >= dt.timedelta(minutes=a["every"], seconds=-60)      # the engine's look is never to the second
        at = now.replace(hour=int(a["every"][:2]), minute=int(a["every"][3:]), second=0, microsecond=0)
        return last < (at if now >= at else at - dt.timedelta(days=1))

    def _tool(self, name, request, who):
        a = next((a for a in self._additions() if a["name"] == name and a["kind"] == "tool"), None)
        if a is None or not a["on"] or name in self._building():
            return {"ok": False, "why": f"there is no added tool {name}" + (f": it is off, {a['why_off']}" if a and not a["on"] else "")}
        may = self.desk.gate.allowed(role=who.get("role"), tool="added." + name)
        if not may.get("allowed"):
            return {"ok": False, "refused": True, "why": may.get("why")}
        try:
            asked = {k: v for k, v in (request or {}).items() if k not in ("who", "name", "card")}        # never the turn's own record
            got = self._run(a, start=True, request=asked["input"] if isinstance(asked.get("input"), dict) else asked) or {}
            why = None if got.get("not_built") or got.get("ok") is not False else got.get("why") or "it failed"
        except Exception as e:  # noqa: BLE001
            got, why = {}, f"{type(e).__name__}: {e}"
        if why:
            self._off(a, why)
            return {"ok": False, "why": f"the added tool {name} failed and is switched off: {why}"}
        return got

    # ------------------------------------------------------------------------------------------------------ reapply
    def reapply(self, version, at=None, done=None):
        """After an update: a copy of all your additions is saved, then a builder run fits them to the new version.  Takes: version, at (the install time
        in installed.json: each install of one version saves its own set, note 24). Internal: done.
        Gives: {"queued": job}; with no additions, or by done: {"fitted": [names], "did_not": [{name, why}]}."""
        with self._lock:
            where, all_ = self._set(version, at), [a for a in self._additions() if not a.get("official")]     # the update itself brings the official ones
            if done is None:
                if self._building():
                    return {"ok": False, "why": "a change is being made; wait until it is done"}
                if not os.path.isfile(os.path.join(where, "whole.txt")):        # asked again: the first copy is the one before the update
                    os.makedirs(where, exist_ok=True)
                    for a in all_:
                        self._save_copy(where, a["name"])
                    with open(os.path.join(where, "whole.txt"), "w", encoding="utf-8") as f:
                        f.write(_now())
                if not all_:
                    return {"fitted": [], "did_not": []}
                plan = [{k: a.get(k) for k in ("name", "kind", "says", "pass", "brief", "every")} | {"file": FILES[a["kind"]]} for a in all_]
                return self.desk.runner.once(brief="builder", input=f"The assistant is now version {version}. Fit these additions to it. Each is in its own folder, by its name, in "
                                             f"{self._dir}. Change only what the new version needs.\n{json.dumps(plan, indent=1)}\n\nEnd with one line for each, and nothing after: "
                                             "FITTED <name> (also when nothing had to change), or NOT <name>: why.",
                                             asker={"call": "changes.reapply", "args": {"version": version, **({"at": at} if at else {})}}, yours=False, folder=self._dir)
            words = str(done.get("words") or "") if done.get("ok") else ""
            fitted, did_not = [], []
            for a in [a for a in all_ if os.path.isfile(os.path.join(where, a["name"] + ".json"))]:
                n = re.escape(a["name"])
                no, why = re.search(rf"^\W*NOT {n}\b(?!-)\W*(.*)$", words, re.M), None
                if no:
                    why = no.group(1) or "the builder did not say why"
                elif not re.search(rf"^\W*FITTED {n}(?![\w-])", words, re.M):
                    why = str(done.get("why") or "the builder did not say it fits")
                elif a["kind"] in MAX:
                    try:
                        self._read(a)
                    except (OSError, ValueError) as e:
                        why = str(e)
                elif not os.path.isfile(os.path.join(self._dir, a["name"], FILES[a["kind"]])):
                    why = "its file is gone"
                if why is None:
                    fitted.append(a["name"])
                    continue
                did_not.append({"name": a["name"], "why": why})
                try:
                    self._put_back(where, a["name"])        # as it was, never half fitted
                except OSError as e:
                    did_not[-1]["why"] += f" (and its copy could not be put back: {e})"
            if did_not:
                line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
                    "kind": "problem", "key": f"additions-{version}", "title": "Some of your additions did not fit the new version",
                    "text": "\n".join(f"{d['name']}: {d['why']}" for d in did_not) + "\nThey were left as they were.", "top": True,
                    "views": [{"kind": "updates"}]}))    # about an update (decision 102); its fitting view (decision 190)
            return {"fitted": fitted, "did_not": did_not}
