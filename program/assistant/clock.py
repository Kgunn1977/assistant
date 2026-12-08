"""Engine (map part "clock"): starts the desk at Windows sign-in and keeps time. Nothing else runs on its own: a 15-minute tick on one timer thread
inside the server process, the first tick after midnight running the nightly work, and the arrival of a stored text.

State kept here, in clock_state.json in the data folder: the day the nightly work was last finished (and which of its steps are done today), the
problems already noted (each is noted once, and again only after it has gone away and come back), how many looks in a row found the add-on unlinked,
the Thunderbird version last seen and last tested, and the week of the last Card-button question.
Also there: texts the index could not take yet.
Marker file update_pending.json in the data folder: the update step writes it (any contents) before it restarts into a new version. The first start
that finds it writes "tried" into it and goes on; once the desk is up it is removed. A start that finds it already tried knows the last one did not
come up, and has the old version put back.
"""
import datetime as dt
import json
import os
import re
import threading
import time

from assistant.index import line

_FAILED = object()
INTERVAL = 900                      # seconds between ticks
FIRST_TICK = 5                      # seconds after start() before the first tick
RECONNECT_S = 600                   # after a start, how long Thunderbird's add-on and the text link have to link again before a card says they are not (row 261)
PENDING = "update_pending.json"
NIGHTLY_STEPS = ("summary", "new_day", "month")


def _when(v):
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).replace(tzinfo=None) if v else None
    except ValueError:
        return None


class Clock:
    def __init__(self, desk, now=None):
        self.desk = desk
        self._now = now or time.time
        self._file = os.path.join(desk.data_dir, "clock_state.json")
        self._st = {"nightly_done": None, "nightly_steps": {"date": None, "done": []}, "noted": [], "unlinked": 0, "texts_down": 0, "tb_seen": None, "tb_tested": None,
                    "to_index": []}
        self._save_lock = threading.Lock()      # the tick and an arriving text both save
        try:
            with open(self._file, encoding="utf-8") as f:
                self._st.update(json.load(f))
        except (OSError, ValueError):
            pass
        # row 261: a link is counted down only by looks since this start, and only after it has had RECONNECT_S to come back by itself
        self._st.update(unlinked=0, texts_down=0)
        self._since = self._now()
        self._busy = threading.Lock()           # one tick at a time
        self._halt = threading.Event()
        self._thread = None
        # where Thunderbird's program folder is looked for (its version is read from application.ini there)
        self.tb_dirs = [os.path.join(os.environ.get(k, ""), "Mozilla Thunderbird") for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(k)]

    # -------------------------------------------------------------------------------------------------------- start
    def start(self):
        """Starts the desk at Windows sign-in. If the last update did not start (its marker is still there, already tried), puts the old version back
        first; setup.restore starts that one as a new process, so this one ends. Then the one server, the 15-minute tick, the saved queue, the one-time
        move of timed jobs to scheduled tasks, the added connectors and the index's work back through older mail. A server that does not start: nothing else is started and the update's marker stays.
        Thunderbird starts on its own, before or after the desk: a missing add-on link makes a problem card only if it is still missing at the second
        look (see tick).
        Takes: sign-in to Windows. Gives: {"running": bool, "restored": bool, "why" when not running}."""
        marker = os.path.join(self.desk.data_dir, PENDING)
        if os.path.exists(marker):
            try:
                with open(marker, encoding="utf-8") as f:
                    mark = json.loads(f.read() or "{}")
            except (OSError, ValueError):
                mark = {}
            mark = mark if isinstance(mark, dict) else {}
            if mark.get("tried"):
                if line(self.desk, "setup.restore", lambda: self.desk.setup.restore(by="start"), default=_FAILED) is not _FAILED:
                    return {"running": False, "restored": True, "why": "the last update did not start: the old version is put back and started"}
            else:
                with open(marker, "w", encoding="utf-8") as f:
                    json.dump(dict(mark, tried=dt.datetime.fromtimestamp(self._now()).isoformat(timespec="seconds")), f)
        try:
            if line(self.desk, "web.start", lambda: self.desk.web.start(), default=_FAILED, raises=True) is _FAILED:
                return {"running": False, "restored": False, "why": "the page server is not built"}
        except Exception as e:  # noqa: BLE001
            self.desk.log.exception("the page server did not start: %s", e)
            return {"running": False, "restored": False, "why": "the page server did not start: %s: %s" % (type(e).__name__, e)}
        self._begin()
        line(self.desk, "runner.resume", lambda: self.desk.runner.resume())
        line(self.desk, "changes.to_tasks", lambda: self.desk.changes.to_tasks())       # once: timed jobs become scheduled tasks (row 237)
        line(self.desk, "changes.load", lambda: self.desk.changes.load(kind="connector"))
        line(self.desk, "index.build", lambda: self.desk.index.build())
        try:
            os.remove(marker)
        except OSError:
            pass
        return {"running": True, "restored": False}

    def _begin(self):
        if self._thread is None or not self._thread.is_alive():
            self._halt.clear()
            self._thread = threading.Thread(target=self._loop, name="assistant-clock", daemon=True)
            self._thread.start()

    def _loop(self):
        """The 15-minute tick; between ticks it also wakes at the next scheduled task's time, so a task runs at its time (row 235)."""
        wait, tick_at = FIRST_TICK, time.monotonic() + FIRST_TICK
        while not self._halt.wait(wait):
            soon = None
            try:
                if time.monotonic() >= tick_at - 0.5:
                    tick_at = time.monotonic() + INTERVAL
                    self.tick()
                else:
                    got = line(self.desk, "tasks.due", lambda: self.desk.tasks.due())
                    soon = got.get("next_s") if isinstance(got, dict) else None
            except Exception as e:  # noqa: BLE001 - the timer must outlive any one tick
                self.desk.log.exception("clock tick failed: %s", e)
            if soon is None:                                 # after a tick: when the next task is due
                got = line(self.desk, "tasks.due", lambda: self.desk.tasks.due())
                soon = got.get("next_s") if isinstance(got, dict) else None
            left = tick_at - time.monotonic()
            wait = max(1.0, min(left, soon + 1 if isinstance(soon, (int, float)) else left))

    def _stop(self):
        """Stops the timer thread (the server's stop, and tests)."""
        self._halt.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(5)

    # --------------------------------------------------------------------------------------------------------- tick
    def tick(self):
        """Every 15 minutes: timed additions; scheduled tasks whose time has come; if checking is on, whether the add-on is linked, and then the look for new mail; cards that are due; the
        text link; sends whose ending is not known; your own messages whose sorting failed; the nightly work at the first tick after midnight (and
        again when part of it failed); a problem card, once, for Thunderbird closed or the add-on not linked (second look in a row; with its version
        read from its program folder, and a note if that changed), or a text link down; the add-on's tests when a new Thunderbird version was seen.
        While setup has not finished no problem card is made. A tick that finds the last one still running does nothing.
        Takes: time. Gives: {"ran": [lines run], "problems": [keys noted now]}, or {"ran": [], "busy": True}."""
        if not self._busy.acquire(blocking=False):
            return {"ran": [], "busy": True}
        try:
            ran, problems, wanted, now = [], [], [], self._now()
            line(self.desk, "changes.load", lambda: self.desk.changes.load(kind="timed job"))
            ran.append("changes.load")
            line(self.desk, "tasks.due", lambda: self.desk.tasks.due())      # scheduled tasks whose time has come (row 235)
            ran.append("tasks.due")
            checking = line(self.desk, "settings.get", lambda: self.desk.settings.get("checking"), True)
            setup_done = bool(line(self.desk, "settings.get", lambda: self.desk.settings.get("setup_finished"), ""))
            version, new_version, was = self._thunderbird()
            if checking:
                link = line(self.desk, "mailsvc.listen", lambda: self.desk.mailsvc.listen())
                ran.append("mailsvc.listen")
                if isinstance(link, dict) and link.get("linked"):
                    self._st["unlinked"] = 0
                    self._recovered("addon")
                    line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(           # decision 47: its card closes itself
                        key="addon", reason="Thunderbird is linked again.", evidence="linked at the look of " + dt.datetime.fromtimestamp(now).isoformat(timespec="minutes")))
                    line(self.desk, "collect.check_new", lambda: self.desk.collect.check_new())
                    ran.append("collect.check_new")
                elif isinstance(link, dict):
                    self._st["unlinked"] += 1
                    if self._st["unlinked"] >= 2 and setup_done and self._settled(now):
                        said = "Thunderbird is closed, or its add-on is not linked, so no new mail is being looked at."
                        if version:
                            said += " Thunderbird version %s." % version
                        if was and version and was != version:
                            said += " Thunderbird may have updated itself (it was %s)." % was
                        wanted.append(("addon", "Thunderbird is not linked to the assistant", said))
            line(self.desk, "cards.wake", lambda: self.desk.cards.wake())
            ran.append("cards.wake")
            addon = link.get("version") if checking and isinstance(link, dict) and link.get("linked") else None
            line(self.desk, "setup.ready", lambda: self.desk.setup.ready(addon=addon))       # a newer version waiting: its card on top
            ran.append("setup.ready")
            line(self.desk, "notify.consider", lambda: self.desk.notify.consider())          # alerts held in quiet hours
            texts = line(self.desk, "texts.status", lambda: self.desk.texts.status())
            ran.append("texts.status")
            if isinstance(texts, dict):
                if texts.get("ok"):
                    self._st["texts_down"] = 0
                    self._recovered("texts")
                    since = texts.get("since")
                    line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(            # note 48: the card closes itself
                        key="texts:", reason="The text link works again.", evidence=f"connected since {since}" if since else "connected at the look of "
                        + dt.datetime.fromtimestamp(now).isoformat(timespec="minutes")))
                elif self._down() >= 2 and setup_done and self._settled(now) and line(self.desk, "settings.get", lambda: self.desk.settings.get("text_link_first_connected"), ""):     # a phone was linked
                    say = texts.get("say") or "The text link is not working."       # another trouble with the link is said too, each once (a count in the words aside)
                    wanted.append(("texts:" + re.sub(r"\d+", "", say), "The text link is down", say))
            line(self.desk, "gate.check_sent", lambda: self.desk.gate.check_sent())
            ran.append("gate.check_sent")
            if setup_done:
                line(self.desk, "sort.new_mail", lambda: self.desk.sort.new_mail(failed_own=True))
                ran.append("sort.new_mail")
            self._nightly_if_due(now, ran)
            problems = [key for key, title, text in wanted if self._problem(key, title, text)]
            if new_version:
                if line(self.desk, "setup.retest", lambda: self.desk.setup.retest(), default=_FAILED) is not _FAILED:
                    self._st["tb_tested"] = version
                ran.append("setup.retest")
            self._save()
            return {"ran": ran, "problems": problems}
        finally:
            self._busy.release()

    def check_now(self):
        """Your press on Check now in Settings: the 15-minute look runs at once, in the background.
        Gives: {"started": True}, or {"started": False, "why"} while a look is running."""
        if self._busy.locked():
            return {"started": False, "why": "A check is running now."}
        threading.Thread(target=self.tick, name="assistant-check-now", daemon=True).start()
        return {"started": True}

    def _nightly_if_due(self, now, ran):
        today = dt.date.fromtimestamp(now).isoformat()
        if self._st["nightly_done"] is None:
            self._st["nightly_done"] = today          # a first start: nothing to wrap up
        elif self._st["nightly_done"] != today:
            got = self.nightly(date=today)
            ran.append("clock.nightly")
            if not got["failed"]:
                self._st["nightly_done"] = today

    def _thunderbird(self):
        """(version now, True when it differs from the version last tested, version last seen before this one). Read from application.ini."""
        cur = None
        for d in self.tb_dirs:
            try:
                with open(os.path.join(d, "application.ini"), encoding="utf-8", errors="replace") as f:
                    m = re.search(r"^Version=(\S+)", f.read(), re.M)
            except OSError:
                continue
            if m:
                cur = m.group(1)
                break
        was = self._st["tb_seen"]
        if cur:
            self._st["tb_seen"] = cur
            if self._st["tb_tested"] is None:
                self._st["tb_tested"] = cur           # the first version seen is the one the setup tested
        return cur, bool(cur and cur != self._st["tb_tested"]), was

    def _problem(self, key, title, text):
        """A problem card, once: True when it was made now. The add-on's card is about an update, so it opens at the top (decision 102)."""
        if key in self._st["noted"]:
            return False
        card = line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={"kind": "problem", "key": key, "title": title, "text": text,
                                                                                            "top": key == "addon"}),
                    default=_FAILED)
        if card is _FAILED:
            return False                               # not made (not built, or it failed): tried again at the next tick
        self._st["noted"].append(key)
        return True

    def _settled(self, now):
        """Row 261: whether this start is long enough ago that a link not back yet is truly down (Thunderbird's add-on links again on its own,
        a few minutes after the assistant restarts)."""
        return now - self._since >= RECONNECT_S

    def _down(self):
        """One more look in a row that finds the text link not working (decision 46: a card only at the second). Gives: the count."""
        self._st["texts_down"] = (self._st.get("texts_down") or 0) + 1
        return self._st["texts_down"]

    def _recovered(self, key):
        self._st["noted"] = [k for k in self._st["noted"] if k.split(":")[0] != key]

    # ----------------------------------------------------------------------------------------------------- arrived
    def arrived(self, ids):
        """A text was just stored (the store calls this with the ids of the new ones): it goes in the index, and is sorted now. A text dated before
        setup finished, or before this desk's text link first connected, whichever is later, is stored and indexed only: never sorted, never added to
        a card. An outgoing text is the desk's own when its conversation and words match one handed to the link, no more than 2 minutes before the
        hand-over (the gate matches, once each): it goes on the card it was sent from and is marked sorted (the gate has already closed that card or
        set it waiting); one with no card is handled like any text of yours. A text whose conversation has a card open or waiting joins it; if that
        card is closed, or there is none, the text goes to the sorter. The store gives a text again when a stop or a failure came in between.
        Takes: ids (store ids of texts). Gives: {"indexed": n, "on_card": [ids], "sorted": [ids sent to the
        sorter], "kept_unsorted": [ids], "failed": [ids not handed on, to be given again]}."""
        ids = list(ids or [])
        out = {"indexed": 0, "on_card": [], "sorted": [], "kept_unsorted": [], "failed": []}
        if not ids:
            return out
        with self._save_lock:
            late = [i for i in self._st["to_index"] if i not in ids]
        got = line(self.desk, "store.get", lambda: self.desk.store.get(ids=ids + late), raises=True) or []
        every = [r for r in got if r.get("channel") == "text"]
        rows = [r for r in every if r["id"] in ids]
        if not line(self.desk, "settings.get", lambda: self.desk.settings.get("text_link_first_connected"), ""):
            line(self.desk, "texts.status", lambda: self.desk.texts.status())         # saves the first-connected time, before any text is sorted
        in_index = line(self.desk, "index.add", lambda: self.desk.index.add(messages=every), default=_FAILED) is not _FAILED
        out["indexed"] = len(rows) if in_index else 0
        if late or not in_index:
            with self._save_lock:
                self._st["to_index"] = [] if in_index else sorted(r["id"] for r in every)      # tried again with the next text
            self._save()
        setup = _when(line(self.desk, "settings.get", lambda: self.desk.settings.get("setup_finished"), ""))
        first = _when(line(self.desk, "settings.get", lambda: self.desk.settings.get("text_link_first_connected"), ""))
        cutoff = max(setup, first) if setup and first else None          # unknown: nothing is sorted yet
        rest = []
        for r in rows:
            if r.get("hand_on") is False:
                continue                                         # handed on before; its words came later: only the index wanted it
            when = _when(r.get("date"))
            if cutoff is None or when is None or when < cutoff:
                out["kept_unsorted"].append(r["id"])
                continue
            if r.get("direction") == "out":
                card = self._card_of(message_id=r.get("message_id"))           # matched before a stop: it matches once only
                if card is None:
                    match = line(self.desk, "gate.drafts", lambda: self.desk.gate.drafts(match={
                        "channel": "text", "conversation": r.get("thread"), "words": r.get("body"), "time": r.get("date"), "message_id": r.get("message_id"),
                        "number": r.get("from_key")}))
                    draft = (match or {}).get("match")
                    card = self._card_of(draft) if draft is not None else None
                if card:
                    if line(self.desk, "cards.add_message", lambda: self.desk.cards.add_message(card=card, message=r["id"]), default=_FAILED) is _FAILED:
                        out["failed"].append(r["id"])
                        continue
                    line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=[r["id"]], state="sorted"))
                    out["on_card"].append(r["id"])
                    continue
            joined = line(self.desk, "cards.add_message", lambda: self.desk.cards.add_message(thread=r.get("thread"), message=r["id"]))
            if isinstance(joined, dict) and joined.get("added"):
                out["on_card"].append(r["id"])
            else:
                rest.append(r["id"])
        if rest:
            ok = line(self.desk, "sort.new_mail", lambda: self.desk.sort.new_mail(ids=rest), default=_FAILED) is not _FAILED
            out["sorted" if ok else "failed"] += rest
        return out

    def _card_of(self, draft=None, message_id=None):
        """The card of a draft, or of the hand-over this copy was matched to."""
        got = line(self.desk, "gate.drafts", lambda: self.desk.gate.drafts()) or {}
        for r in (got.get("drafts") or []) + (got.get("handovers") or []):
            if r.get("card") and (r.get("matched_to") == message_id if draft is None else r.get("id") == draft) and (draft is not None or message_id):
                return r["card"]
        return None

    # --------------------------------------------------------------------------------------------------- nightly
    def nightly(self, date=None):
        """Once a day: the morning list of what rules did quietly, a fresh main session, and the 30-day compare of mail. A step that failed is done again at the next tick; steps already done today are not. The
        compare counts as done once every mailbox was compared; while checking is off it does not run, and it is taken up when checking is on again.
        Takes: date (YYYY-MM-DD; none = today). Gives: {"date", "done": [steps], "failed": [steps]}."""
        today = date or dt.date.fromtimestamp(self._now()).isoformat()
        memo = self._st["nightly_steps"]
        done = set(memo["done"]) if memo.get("date") == today else set()
        failed = []

        def step(name, qualified, call):
            if name in done:
                return
            if getattr(self.desk, qualified.split(".")[0], None) is None:
                self.desk.log.info("skipped %s: %s is not built yet", qualified, qualified.split(".")[0])      # a part that is not there cannot fail
                done.add(name)
                return
            got = line(self.desk, qualified, call, default=_FAILED)
            if got is _FAILED or (isinstance(got, dict) and got.get("not_reached")):      # the compare: a mailbox not compared yet
                failed.append(name)
            else:
                done.add(name)

        step("summary", "main.summary", lambda: self.desk.main.summary())
        step("new_day", "main.new_day", lambda: self.desk.main.new_day())             # with the daily session off it says fresh (decision 173)
        step("month", "collect.check_month", lambda: self.desk.collect.check_month())
        self._st["nightly_steps"] = {"date": today, "done": sorted(done)}
        self._save()
        return {"date": today, "done": sorted(done), "failed": failed}

    def _save(self):
        with self._save_lock:
            tmp = self._file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._st, f)
            os.replace(tmp, self._file)
