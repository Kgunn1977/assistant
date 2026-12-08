"""Scheduled tasks (map part "tasks"): the assistant's own, working as Claude's scheduled tasks do (0.1.36, Decisions log row 235).

A task has a name (small letters, digits and dashes, like Claude's task id), a title, what to do (a prompt in the user's words) and when: a time of
day, on some days of the week or every day ({"time": "09:00", "days": ["mon", "wed"]}), an interval of minutes ({"every": 60}), or one time
({"once": "2026-12-10T15:00"}). The same is taken in plain words: "09:00", "daily 09:00", "mon,wed 07:30", "weekdays 07:30", "every 2 hours",
"once 2026-12-10 15:00".

The assistant's own clock (clock.tick, and the clock's wait, which wakes at the next task's time) starts each due run. A run is a card's helper turn:
a card is made for it (cards.open_note, kind task) and its helper does what the task says with every tool and the normal gate, so a send, a delete, a
payment or an irreversible outside change waits on that card for the user's press. The helper writes the card with what came of it, or closes it when
there is nothing to show. A run that was due while the assistant was off runs once at its next look, as Claude's do on the app's next launch.
Tables: tasks_task (name, data {title, prompt, description, when, on, next, last, made, by}) and tasks_run (id, task, at, by, card, state, why).
"""
import datetime as dt
import json
import re
import threading

from assistant import dbx
from assistant.index import line

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_WORDS = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun",
             "tues": "tue", "weds": "wed", "thur": "thu", "thurs": "thu"}
LEAST = 1                      # minutes: the shortest interval (row 296)
LOOK_AGAIN = 1                 # minutes: a run due while the last is open looks again this often, and runs once the last has ended (row 296)
_NAME = re.compile(r"^[a-z][a-z0-9-]{0,59}$")
_TIME = r"([01]?\d|2[0-3]):([0-5]\d)"
RUNS_KEPT = 50                 # a task's newest runs kept; older ones go
RETRY = 15                     # minutes: a run whose card could not be made is tried again at the next tick
FAILS_SAID = 3                 # failed starts in a row before the user gets a card saying the task could not run
WAITING = "the run before is still open (its card is being written or waits for you), so this one waits and runs once it has ended"
RUN = ("Your scheduled task \"{title}\" is due. What it says to do, in the user's own words:\n\n{prompt}\n\n"
       "Do it now, with every tool you have. Then write this card with what came of it. When nothing came of it worth showing, "
       "close this card with that as the reason.")


def _iso(t):
    return t.isoformat(timespec="seconds") if t else None


def _when_of(v):
    """A task's when, checked: the stored form, or a str saying what is wrong."""
    if isinstance(v, str):
        w = re.sub(r"\s+", " ", v.strip().lower())
        if m := re.fullmatch(r"(?:every day |daily |each day )?(?:at )?" + _TIME, w):
            return {"time": f"{int(m[1]):02d}:{m[2]}"}
        if w == "every hour":
            return {"every": 60}
        if m := re.fullmatch(r"every (\d+) (minute|minutes|min|mins|hour|hours)", w):
            return _when_of({"every": int(m[1]) * (60 if m[2].startswith("hour") else 1)})
        if m := re.fullmatch(r"once,? (?:at |on )?(\d{4}-\d\d-\d\d)(?:[ t]| at )" + _TIME, w):
            return _when_of({"once": f"{m[1]}T{int(m[2]):02d}:{m[3]}"})
        if m := re.fullmatch(r"(?:on |every )?([a-z, ]+?) (?:at )?" + _TIME, w):
            words = m[1].strip()
            days = list(DAYS[:5]) if words in ("weekdays", "each weekday") else list(DAYS[5:]) if words == "weekends" else \
                [DAY_WORDS.get(d.strip(), d.strip()[:3]) for d in re.split(r"[, ]+| and ", words) if d.strip() and d.strip() != "and"]
            return _when_of({"time": f"{int(m[2]):02d}:{m[3]}", "days": days})
        return ('say when as a time of day ("09:00"), days and a time ("mon,wed 07:30", "weekdays 07:30"), an interval ("every 60 minutes"), '
                'or one time ("once 2026-12-10 15:00")')
    if not isinstance(v, dict):
        return "when is a time of day, days and a time, an interval, or one time"
    if "every" in v:
        n = v["every"]
        if isinstance(n, str) and n.isdigit():
            n = int(n)
        if type(n) is not int or n < LEAST or n > 525_600:
            return f"an interval is a whole number of minutes, {LEAST} or more"
        return {"every": n}
    if "once" in v:
        try:
            t = dt.datetime.fromisoformat(str(v["once"]).replace(" ", "T")).replace(tzinfo=None, second=0, microsecond=0)
        except ValueError:
            return "one time is a date and time, like 2026-12-10T15:00"
        return {"once": t.isoformat(timespec="minutes")}
    m = re.fullmatch(_TIME, str(v.get("time") or ""))
    if not m:
        return "a time of day is written like 09:00"
    days = [DAY_WORDS.get(str(d).lower(), str(d).lower()[:3]) for d in v.get("days") or []]
    if any(d not in DAYS for d in days):
        return "days are mon, tue, wed, thu, fri, sat, sun"
    days = [d for d in DAYS if d in days]
    return {"time": f"{int(m[1]):02d}:{m[2]}", **({"days": days} if days and len(days) < 7 else {})}


def says(when):
    """A task's when in plain words, for the page and the card that made it; the page's When field gives these words back, so each is read again."""
    if "every" in when:
        n = when["every"]
        return f"Every {n // 60} hours" if n % 60 == 0 and n > 60 else "Every hour" if n == 60 else f"Every {n} minutes"
    if "once" in when:
        return "Once, on " + when["once"].replace("T", " at ")
    days = when.get("days")
    on = "Each weekday" if days == list(DAYS[:5]) else ("On " + ", ".join(d.title() for d in days)) if days else "Each day"
    return f"{on} at {when['time']}"


def _next(when, after):
    """The first time the task is due after the moment given; None for a one-time task whose time has passed."""
    if "every" in when:
        return after + dt.timedelta(minutes=when["every"])
    if "once" in when:
        t = dt.datetime.fromisoformat(when["once"])
        return t if t > after else None
    h, m = map(int, when["time"].split(":"))
    t = after.replace(hour=h, minute=m, second=0, microsecond=0)
    for _ in range(9):
        if t > after and (not when.get("days") or DAYS[t.weekday()] in when["days"]):
            return t
        t += dt.timedelta(days=1)
    return None


def _slug(words):
    s = re.sub(r"[^a-z0-9]+", "-", str(words or "").lower()).strip("-")[:60].strip("-")
    return s if s and s[0].isalpha() else ("task-" + s).strip("-")[:60]


class Tasks:
    def __init__(self, desk, now=None):
        self.desk = desk
        self._now = now or dt.datetime.now
        self._lock = threading.RLock()
        self._db = dbx.open(desk.data_dir)
        self._db.ensure("CREATE TABLE IF NOT EXISTS tasks_task(name TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self._db.ensure("CREATE TABLE IF NOT EXISTS tasks_run(id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL, at TEXT NOT NULL, by TEXT, "
                        "card TEXT, state TEXT NOT NULL, why TEXT)")

    # ------------------------------------------------------------------------------------------------------ records
    def _all(self):
        with self._db.read() as con:
            return [{**json.loads(r["data"]), "name": r["name"]} for r in con.execute("SELECT * FROM tasks_task ORDER BY name")]

    def _get(self, name):
        return next((t for t in self._all() if t["name"] == str(name or "")), None)

    def _put(self, t):
        with self._db.write() as con:
            con.execute("INSERT OR REPLACE INTO tasks_task(name, data) VALUES(?,?)",
                        (t["name"], dbx.safe(json.dumps({k: v for k, v in t.items() if k != "name"}))))

    @staticmethod
    def _shown(t):
        return {k: t.get(k) for k in ("name", "title", "prompt", "description", "when", "on", "next", "last", "made", "by")} | {"says": says(t["when"])}

    # --------------------------------------------------------------------------------------------------------- make
    def make(self, task=None, by=None):
        """Makes a scheduled task, as Claude's create_scheduled_task does.  Takes: task {name (small letters, digits, dashes; made from the title when
        left out), title, prompt (what to do, in the user's words, whole: each run starts with nothing else), description (one line), when, on (false:
        made switched off, with no next run)}, by (who
        made it: the door's {role, card, turn}, "page" or "moved").  Making one needs no Allow: it can be deleted. It is listed on the card or the chat
        reply that made it.  Gives: {"made": name, "title", "says", "next"} or {"ok": False, "why"}."""
        x = task if isinstance(task, dict) else {}
        prompt, title = str(x.get("prompt") or "").strip(), str(x.get("title") or "").strip()
        name = str(x.get("name") or "").strip() or _slug(title or prompt[:40])
        if not prompt:
            return {"ok": False, "why": "say what the task does, in prompt"}
        if not _NAME.match(name):
            return {"ok": False, "why": "the name is small letters, digits and dashes, starting with a letter"}
        when = _when_of(x.get("when"))
        if isinstance(when, str):
            return {"ok": False, "why": when}
        now = self._now()
        nxt = _next(when, now)
        if nxt is None:
            return {"ok": False, "why": "that one time has passed already"}
        who, on = by if isinstance(by, dict) else {}, x.get("on") is not False
        with self._lock:
            if self._get(name):
                return {"ok": False, "why": f"there is a task named {name} already; change it, or pick another name"}
            t = {"name": name, "title": title or name.replace("-", " ").capitalize(), "prompt": prompt[:20_000],
                 "description": str(x.get("description") or "").strip()[:300], "when": when, "on": on, "next": _iso(nxt) if on else None, "last": None,
                 "made": _iso(now), "by": who.get("role") or str(by or "")}
            self._put(t)
        said = f"Made the scheduled task \"{t['title']}\": {says(when)}. It can be changed or deleted in Settings, Scheduled tasks."
        self.desk.log.info("record %s %s", "task", {"made": name, "when": when, "by": t["by"]})
        if who.get("role") == "card" and who.get("card"):
            line(self.desk, "cards.note", lambda: self.desk.cards.note(card=str(who["card"]), line=said))
        elif who.get("role") == "main":
            line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"line": said, "undo": None}))
        return {"made": name, "title": t["title"], "says": says(when), "next": t["next"]}

    def list(self):  # noqa: A003 - the map's word
        """Every task, as Claude's list_scheduled_tasks gives them.  Gives: {"tasks": [{name, title, prompt, description, when, says, on, next, last,
        made, by}]}."""
        return {"tasks": [self._shown(t) for t in self._all()]}

    def change(self, name=None, task=None):
        """Changes a task, only what is given, as Claude's update_scheduled_task does.  Takes: name, task {title, prompt, description, when, on}.
        A new when, or switching it on, sets its next run from now; one switched off has none.  Gives: {"changed": name, "says", "next"} or {"ok": False, "why"}."""
        x = task if isinstance(task, dict) else {}
        with self._lock:
            t = self._get(name)
            if t is None:
                return {"ok": False, "why": f"there is no task named {name}"}
            now, again = self._now(), False
            for k in ("title", "prompt", "description"):
                if x.get(k) is not None:
                    v = str(x[k]).strip()
                    if k in ("title", "prompt") and not v:
                        return {"ok": False, "why": f"the {k} cannot be empty"}
                    t[k] = v
            if x.get("when") is not None:
                when = _when_of(x["when"])
                if isinstance(when, str):
                    return {"ok": False, "why": when}
                t["when"], again = when, True
            if x.get("on") is not None:
                if not isinstance(x["on"], bool):
                    return {"ok": False, "why": "on is true or false"}
                again = again or (x["on"] and not t["on"])
                t["on"] = x["on"]
            if again:
                nxt = _next(t["when"], now)
                if nxt is None and t["on"]:
                    return {"ok": False, "why": "that one time has passed already"}
                t["next"] = _iso(nxt)
            if not t["on"]:                                 # a task switched off has no next run (changed 12/7)
                t["next"] = None
            self._put(t)
        return {"changed": t["name"], "says": says(t["when"]), "next": t["next"]}

    def delete(self, name=None):
        """Deletes a task, as Claude's delete_scheduled_task does: it runs no more. A run's card stays.  Takes: name.  Gives: {"deleted": name} or
        {"ok": False, "why"}."""
        with self._lock, self._db.write() as con:
            gone = con.execute("DELETE FROM tasks_task WHERE name=?", (str(name or ""),)).rowcount
        if not gone:
            return {"ok": False, "why": f"there is no task named {name}"}
        self.desk.log.info("record %s %s", "task", {"deleted": name})
        return {"deleted": str(name)}

    def run_now(self, name=None):
        """Runs a task once, now, as Claude's run_scheduled_task and the Run now button do; also a task switched off. While its last run is still
        open it waits and runs once that one has ended (row 296).  Takes: name.
        Gives: {"started": name, "card"}, {"waits": name, "why"} or {"ok": False, "why"}."""
        t = self._get(name)
        if t is None:
            return {"ok": False, "why": f"there is no task named {name}"}
        if self._open(t):
            with self._lock:
                t.update(asked=True, retry=_iso(self._now() + dt.timedelta(minutes=LOOK_AGAIN)))
                self._put(t)
            self._note(t, "you", "waiting", WAITING)
            return {"waits": t["name"], "why": WAITING}
        return self._run(t, "you")

    def runs(self, name=None, n=10):
        """A task's past runs, newest first, as Claude's list_task_runs gives them.  Takes: name, n (how many, at most 50).
        Gives: {"runs": [{run, at, by (clock or you), card, state (started, failed, waiting: the run before was still open, so it waited), why, card_state (its card: open, waiting, closed)}]}."""
        try:
            n = max(1, min(int(n or 10), 50))
        except (TypeError, ValueError):
            n = 10
        with self._db.read() as con:
            rows = [dict(r) for r in con.execute("SELECT * FROM tasks_run WHERE task=? ORDER BY id DESC LIMIT ?", (str(name or ""), n))]
        out = []
        for r in rows:
            rec = line(self.desk, "cards.record", lambda: self.desk.cards.record(card=r["card"]), default={}) if r["card"] else {}
            c = (rec or {}).get("card") if isinstance(rec, dict) else None
            out.append({"run": r["id"], "at": r["at"], "by": r["by"], "card": r["card"], "state": r["state"], "why": r["why"],
                        "card_state": (c or {}).get("status") if isinstance(c, dict) else None, "title": (c or {}).get("title") if isinstance(c, dict) else None})
        return {"runs": out}

    # ---------------------------------------------------------------------------------------------------------- due
    def due(self):
        """The assistant's own clock asks: every task switched on whose time has come starts one run now; a run missed while the assistant was off
        runs once. A one-time task is switched off after its run. A run counts as done only once its card exists: one whose card could not be made
        stays due and is tried again at the next tick, and after FAILS_SAID failures in a row the user gets a card saying it could not run and why.
        A task never has two runs open at once: one due while its last run's card is still being written or waits, waits, noted once in its past
        runs, and runs as soon as that one has ended (row 296); so does a Run now pressed meanwhile.  Gives: {"started": [names], "next_s": seconds
        to the next task's time, or None}."""
        started, now = [], self._now()
        with self._lock:
            for t in self._all():
                at = dt.datetime.fromisoformat(t["next"]) if t.get("on") and t.get("next") else None
                timed = at is not None and at <= now
                if not (timed or t.get("asked")) or t.get("retry") and dt.datetime.fromisoformat(t["retry"]) > now:
                    continue
                if self._open(t):
                    if not t.get("held") and not t.get("asked"):
                        self._note(t, "clock", "waiting", WAITING)
                    t.update(held=True, retry=_iso(now + dt.timedelta(minutes=LOOK_AGAIN)))
                    self._put(t)
                    continue
                got = self._run(t, "you" if t.get("asked") and not timed else "clock")
                if got.get("card") is None:
                    t.update(fails=int(t.get("fails") or 0) + 1, retry=_iso(now + dt.timedelta(minutes=RETRY)))
                    self._put(t)
                    if t["fails"] == FAILS_SAID:
                        self._said_failed(t, got.get("why"))
                    continue
                if timed:
                    nxt = _next(t["when"], now)
                    t.update(next=_iso(nxt), last=_iso(now), on=nxt is not None)
                t.update(fails=0, retry=None, held=False, asked=False)
                self._put(t)
                started.append(t["name"])
        soon = [max(dt.datetime.fromisoformat(t["next"]) if t.get("on") and t.get("next") else now, dt.datetime.fromisoformat(t.get("retry") or now.isoformat()))
                for t in self._all() if t.get("on") and t.get("next") or t.get("asked")]
        return {"started": started, "next_s": max(0.0, (min(soon) - self._now()).total_seconds()) if soon else None}

    def _open(self, t):
        """Whether the task's last run is still open: its card is being written, or waits (on the user, or on an Allow)."""
        with self._db.read() as con:
            r = con.execute("SELECT card FROM tasks_run WHERE task=? AND card IS NOT NULL ORDER BY id DESC LIMIT 1", (t["name"],)).fetchone()
        if r is None:
            return False
        rec = line(self.desk, "cards.record", lambda: self.desk.cards.record(card=r["card"]), default={})
        c = (rec or {}).get("card") if isinstance(rec, dict) else None
        if not isinstance(c, dict) or c.get("status") in (None, "closed"):
            return False
        return c.get("status") == "waiting" or bool(c.get("working")) or not c.get("what") and not c.get("failed") or \
            any(str(b.get("button") or "").startswith("allow-") for b in c.get("buttons") or [] if isinstance(b, dict))

    def _note(self, t, by, state, why=None):
        """One run in the task's past runs; its newest RUNS_KEPT are kept.  Gives: the run's number."""
        with self._db.write() as con:
            n = con.execute("INSERT INTO tasks_run(task, at, by, state, why) VALUES(?,?,?,?,?)", (t["name"], _iso(self._now()), by, state, why)).lastrowid
            con.execute("DELETE FROM tasks_run WHERE task=? AND id NOT IN (SELECT id FROM tasks_run WHERE task=? ORDER BY id DESC LIMIT ?)",
                        (t["name"], t["name"], RUNS_KEPT))
        return n

    def _said_failed(self, t, why):
        """The card that tells the user a task could not run, and why, in the program's own words."""
        try:
            self.desk.cards.open_note(content={"kind": "problem", "key": f"task-failed-{t['name']}", "as_is": True, "title": f"The scheduled task \"{t['title']}\" could not run",
                                               "text": f"It could not run {FAILS_SAID} times in a row: {why or 'its card could not be made'}. "
                                                       f"It is tried again every {RETRY} minutes until it runs; it can be changed, run now or deleted in Settings, "
                                                       "Scheduled tasks."})
        except Exception as e:  # noqa: BLE001 - said in the log instead
            self.desk.log.error("the scheduled task %s could not run, and its card saying so could not be made: %s: %s", t["name"], type(e).__name__, e)

    def _run(self, t, by):
        """One run: its card is made, and the card's helper does the task."""
        n = self._note(t, by, "started")
        try:
            card = str(self.desk.cards.open_note(content={"kind": "task", "key": f"task-{t['name']}-{n}", "title": t["title"], "task": t["name"],
                                                          "text": RUN.format(title=t["title"], prompt=t["prompt"])})["card"])
        except Exception as e:  # noqa: BLE001 - the run is kept as failed, with why
            why = f"its card could not be made: {type(e).__name__}: {e}"[:300]
            self.desk.log.error("the scheduled task %s did not start: %s", t["name"], why)
            with self._db.write() as con:
                con.execute("UPDATE tasks_run SET state='failed', why=? WHERE id=?", (why, n))
            return {"ok": False, "why": why}
        with self._db.write() as con:
            con.execute("UPDATE tasks_run SET card=? WHERE id=?", (card, n))
        self.desk.log.info("record %s %s", "task", {"ran": t["name"], "by": by, "card": card})
        return {"started": t["name"], "card": card}
