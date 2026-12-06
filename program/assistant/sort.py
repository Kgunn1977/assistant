"""Sorter (map part "sort"): what is hidden, what gets a card, what of your own sent mail is remembered.

Three tiers: the hide list, no AI; then, when you have raised a rule to level 2 or 3, one run reads what is left of that rule's channel and picks the clear
fits, which the safety gate carries out; everything else goes to a card. Your own messages are read by one quick run for promises and questions.
A message is taken only while its state is new (or held, or handed back by a closed card), so one given twice counts once. One whose card could not be
made is kept on this part's own list and tried again at every 15-minute look; so is an own message whose run failed.

Tables: sort_hide (the hide entries: {entry, sender, words or null, channel, why: hide|spam|junk, by_press, tag, added, message}), sort_hid (which entry
hid which message), sort_again (messages to take again: {message, own, tries, since, old_card, not_rule}), sort_junk (the first-day junk card: its senders, and
whether it is still waiting), sort_sends (messages a rule's send was tried for: never tried twice).

The junk card: the page presses `hide` with why "junk" for each ticked sender, then `junk_all`.
"""
import datetime as dt
import json
import re
import threading

from assistant import dbx
from assistant.index import line

SCHEMA = """
CREATE TABLE IF NOT EXISTS sort_hide (id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT NOT NULL, words TEXT, channel TEXT NOT NULL, why TEXT NOT NULL,
  by_press INTEGER NOT NULL, tag INTEGER NOT NULL DEFAULT 0, added TEXT NOT NULL, message INTEGER);
CREATE TABLE IF NOT EXISTS sort_sends (message INTEGER PRIMARY KEY, rule TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS sort_hide_sender ON sort_hide(sender);
CREATE TABLE IF NOT EXISTS sort_hid (message INTEGER PRIMARY KEY, entry INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sort_again (message INTEGER PRIMARY KEY, own INTEGER NOT NULL, tries INTEGER NOT NULL, since TEXT NOT NULL, old_card TEXT,
  not_rule INTEGER);
CREATE TABLE IF NOT EXISTS sort_junk (one INTEGER PRIMARY KEY CHECK (one=1), card TEXT, senders TEXT NOT NULL, state TEXT NOT NULL, again INTEGER NOT NULL,
  made TEXT NOT NULL)
"""
WHY = {"hide": "Hide these", "spam": "Mark as spam", "junk": "The junk card"}
RUN_MESSAGES, RUN_LETTERS, ONE_LETTERS = 25, 60_000, 6_000        # what one run reads at most
GIVE_UP_H = 24                                                    # an own message no run could read for this long gets a card that says so
JUNK_DAYS = 3
_ADDRESS = re.compile(r"[^\s<>\"',;:()]+@[^\s<>\"',;:()]+")
_RE_FWD = re.compile(r"^\s*(?:(?:re|fw|fwd|aw|wg|sv|antw)\s*(?:\[\d+\])?\s*:\s*)+", re.I)
_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_MONTH = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december", "jan", "feb", "mar",
          "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"}
_WEEKDAY = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
_CODE = re.compile(r"\b(?:code|passcode|pin|verification)\b", re.I)
# "a number of 4 to 8 digits", also one written with a dash or space in it (123-456); letters may stand before it (G-123456)
_DIGITS = re.compile(r"(?<!\d)(?:\d{4,8}|\d{3,4}[- ]\d{3,4})(?!\d)")
# D26: no subject about sign-in, password, security, fraud, bills, orders, deliveries, appointments or account notices
_SERIOUS = re.compile(
    r"\b(?:sign(?:ed)?[- ]?(?:in|on|up)|log(?:ged)?[- ]?(?:in|on)|passwords?|passcodes?|pin|verif\w*|confirm\w*|security|secure|fraud\w*|suspicious|unauthori[sz]ed|"
    r"alerts?|bills?|billing|invoices?|statements?|payments?|paid|pay|due|overdue|receipts?|refund\w*|charged?|charges|balance|renew\w*|expir\w*|tax(?:es)?|"
    r"orders?|ordered|purchase[ds]?|shipp\w*|shipment\w*|deliver\w*|packages?|tracking|out for|arriv\w*|pick[- ]?up|"
    r"appointments?|reservations?|bookings?|booked|itinerary|check[- ]?in|reminders?|scheduled?|accounts?|subscriptions?|memberships?|polic(?:y|ies)|"
    r"terms|notices?|important|action required|codes?)\b", re.I)


HIDING = ("hide", "spam")                # what a rule does that never tags or lets through a hide entry (note 27)


def _could_fit(rule, m):
    """Could this acting rule fit the message by its own senders and domains? A rule naming neither could fit any (note 27)."""
    c = rule.get("categories") or {}
    senders, domains = c.get("senders") or [], [str(d).lower().lstrip("@") for d in c.get("domains") or []]
    if not senders and not domains:
        return True
    key = sender_key(m.get("from_key"))
    host = key.rpartition("@")[2] if "@" in key else ""
    return key in {sender_key(s) for s in senders} or any(host and (host == d or host.endswith("." + d)) for d in domains)


def sender_key(sender):
    """A sender as hide entries hold it: the bare address in small letters; a text's number as its last 10 digits; else its words."""
    s = str(sender or "").strip()
    m = _ADDRESS.findall(s)
    if m:
        return m[-1].lower()                                      # the name before it may hold another address
    digits = re.sub(r"\D", "", s)
    return digits[-10:] if len(digits) >= 3 and not re.search(r"[^\W\d_]", s) else s.lower()


def _tokens(subject):
    return [t.lower().replace("’", "'") for t in _TOKEN.findall(_RE_FWD.sub("", str(subject or "")))]


def subject_words(subject):
    """The words a Subject entry would match: the subject without Re: and Fwd:, numbers and dates."""
    t, out = _tokens(subject), []
    for k, w in enumerate(t):
        near = (k and t[k - 1][0].isdigit()) or (k + 1 < len(t) and t[k + 1][0].isdigit())
        if not w[0].isdigit() and w not in _WEEKDAY and not (w in _MONTH and near):
            out.append(w)
    return " ".join(out)


def _has_words(words, subject):
    """His own edited words are never made wider: they must stand in the subject as it is, or in what is left without numbers and dates."""
    return any(f" {words} " in f" {s} " for s in (" ".join(_tokens(subject)), subject_words(subject)))


def _now():
    return dt.datetime.now()


def _day(words):
    """A date as the run wrote it, or None."""
    s = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", str(words or "").strip().strip("."))
    m = re.search(r"\d{4}-\d{2}-\d{2}", s)
    for text, form in ((m.group(0) if m else "", "%Y-%m-%d"), (s, "%B %d, %Y"), (s, "%b %d, %Y"), (s, "%m/%d/%Y"), (s, "%d %B %Y"),
                       (s, "%A, %B %d, %Y")):
        try:
            return dt.datetime.strptime(text, form).date()
        except ValueError:
            pass
    return None


class Sort:
    def __init__(self, desk):
        self.desk = desk
        self._db = dbx.open(desk.data_dir)
        self._db.ensure(SCHEMA)
        with self._db.write() as con:                  # a column added since the first version (note 35); an update may only add
            if "not_rule" not in {r["name"] for r in con.execute("PRAGMA table_info(sort_again)")}:
                con.execute("ALTER TABLE sort_again ADD COLUMN not_rule INTEGER")
        self._lock = threading.Lock()
        self._busy = set()             # messages another thread is placing now
        self._reading = set()          # own messages in a queued run; after a restart the runner gives the cut-off ones again

    # ------------------------------------------------------------------------------------------------------ new_mail
    def new_mail(self, ids=None, failed_own=False, held=False, old_card=None, not_rule=None):
        """Takes new messages through the tiers, newest first: hide list, then one card for what is left of each thread; your own go to the sent run.
        Takes: ids (store numbers), old_card (the closed card that hands them back); or failed_own (the 15-minute look: what could not be placed or
        read before, and the junk card's days); or held (your press on the junk card, or its Got it: all its held mail, once); not_rule (a rule's hide you
        undid, from gate.undo: straight to a card, past the hide list and the batch run; the rule's number is kept for the log alone).
        Gives: {"went": {message: "hidden", "card", "sent_run", "held" or "nothing"}}."""
        if held:
            return {"went": self._held()}
        if not failed_own:
            back = old_card is not None or not_rule is not None
            return {"went": self._place(ids, ("new", "sorted") if back else ("new",), old_card, not_rule)}
        went = self._junk_days()
        with self._db.read() as con:
            rows = [dict(r) for r in con.execute("SELECT * FROM sort_again ORDER BY message")]
        for own, card, rule in sorted({(r["own"], r["old_card"] or "", r["not_rule"] or "") for r in rows}):
            some = [r["message"] for r in rows if (r["own"], r["old_card"] or "", r["not_rule"] or "") == (own, card, rule)]
            went.update(self._place(some, ("new", "held", "sorted") if card or rule else ("new", "held"), card or None, rule or None))
        return {"went": went}

    def _rows(self, ids):
        ids, out = list(dict.fromkeys(int(i) for i in ids or [])), []
        for k in range(0, len(ids), 500):
            out += self.desk.store.get(ids=ids[k:k + 500])
        return out

    def _place(self, ids, states, old_card=None, not_rule=None):
        went = {int(i): "nothing" for i in ids or []}
        with self._lock:
            mine = [i for i in went if i not in self._busy and i not in self._reading]
            self._busy.update(mine)
        try:
            rows = self._rows(mine)
            left = [m for m in rows if m["state"] in states]
            self._forget([i for i in mine if i not in {m["id"] for m in left}])          # placed meanwhile, by a card or by you
            own, threads, junk = [], {}, self._junk()
            listed = set(junk["senders"]) if junk and junk["state"] == "waiting" else set()
            for m in sorted(left, key=lambda m: (m["date"], m["id"]), reverse=True):
                if m["direction"] == "out":                      # the sent run reads it first; one a rule gives a card of its own gets one (decision 156)
                    own.append(m["id"])
                    continue
                alone = (m["id"],) if self._separate(m) else ()      # a rule gives it a card of its own (decision 155)
                if not_rule is not None:                       # a rule's hide you undid: straight to its card
                    threads.setdefault((m["channel"], m["thread"] or m["message_id"]) + alone, []).append(m)
                elif line(self.desk, "sort.hide_check", lambda: self.hide_check(message=m), default={}).get("hide"):      # noqa: B023 - called at once
                    went[m["id"]] = "hidden"
                    self._forget([m["id"]])
                elif m["channel"] == "email" and sender_key(m["from_key"]) in listed and not self._check(m):
                    self.desk.store.mark(ids=[m["id"]], state="held")
                    went[m["id"]] = "held"
                    self._forget([m["id"]])
                else:
                    threads.setdefault((m["channel"], m["thread"] or m["message_id"]) + alone, []).append(m)
            rules = {} if old_card is not None or not_rule is not None or not threads else self._acting()      # what a closed card hands back goes to a card that names it
            by_rule = [m for (channel, *_), some in threads.items() if channel in rules and not any(self._check(m) for m in some)
                       and any(_could_fit(r, x) for r in rules[channel] for x in some) for m in some]       # only mail an acting rule could fit (note 27)
            for channel in {m["channel"] for m in by_rule}:
                got = self.batch(messages=[m["id"] for m in by_rule if m["channel"] == channel], rules=rules[channel])
                went.update({i: "batch_run" for i in got["reading"]})
            for some in threads.values():                        # a thread's newest message first
                some = [m for m in some if went[m["id"]] != "batch_run"]
                if some and self._card(some, old_card, not_rule=not_rule):
                    went.update({m["id"]: "card" for m in some})
            if own:
                try:
                    got = self.sent(messages=own, old_card=old_card)
                except Exception as e:  # noqa: BLE001 - the others are placed; these are taken again at the next look
                    self.desk.log.error("own messages %s not given to the sent run: %s: %s", own, type(e).__name__, e)
                    self._again(own, 1, old_card)
                else:
                    went.update({i: "sent_run" for i in got["reading"]})
        finally:
            with self._lock:
                self._busy.difference_update(mine)
        return went

    def _separate(self, m):
        """Does a rule in use give this message a card of its own (does separate_card)?"""
        return bool(line(self.desk, "cards.separate", lambda: self.desk.cards.separate(message=m), default=False))

    def _check(self, m):
        """Does an added sorting check say "make a card"? Asked only about mail that would else be held or given to a rule; it never hides."""
        got = line(self.desk, "changes.load", lambda: self.desk.changes.load(kind="check", message=m))
        return any(c.get("answer") for c in (got or {}).get("checks") or []) if isinstance(got, dict) else False

    def _acting(self):
        """{channel: its rules at level 2 or 3}; none when the rules cannot be read, and then everything gets a card."""
        out = {}
        for r in (line(self.desk, "rules.acting", lambda: self.desk.rules.acting()) or {}).get("rules") or []:
            out.setdefault(r.get("channel") or "email", []).append(r)
        return out

    def _card(self, some, old_card=None, not_rule=None, **own):
        """One card for these messages of one thread (newest first), marked sorted once it is made. False: they are taken again at the next look."""
        m, ids = some[0], [x["id"] for x in reversed(some)]
        names = ("mailbox", "message_id", "date") if m["channel"] == "email" else ("channel", "message_id", "thread")
        more = {**own, **({"old_card": old_card} if old_card is not None else {}), **({"messages": ids} if len(ids) > 1 else {})}
        got = line(self.desk, "cards.open", lambda: self.desk.cards.open(**{k: m[k] for k in names}, **more))
        if not (isinstance(got, dict) and got.get("card") is not None):
            self._again(ids, int(m["direction"] == "out"), old_card, not_rule)
            return False
        self._sorted(ids)
        self._forget(ids)                        # a card made counts whatever the state (review 11b M1)
        return True

    def _sorted(self, ids):
        """Marked sorted, except one its card has dealt with meanwhile."""
        ids = [m["id"] for m in self._rows(ids) if m["state"] in ("new", "held")]
        if ids:
            self.desk.store.mark(ids=ids, state="sorted")
        self._forget(ids)

    def _again(self, ids, own, old_card=None, not_rule=None):
        with self._db.write() as con:
            con.executemany("INSERT INTO sort_again(message, own, tries, since, old_card, not_rule) VALUES(?,?,1,?,?,?) "
                            "ON CONFLICT(message) DO UPDATE SET tries=tries+1",
                            [(i, own, _now().isoformat(timespec="seconds"), None if old_card is None else str(old_card),
                              None if not_rule is None else int(not_rule)) for i in ids])

    def _forget(self, ids):
        if ids:
            with self._db.write() as con:
                con.executemany("DELETE FROM sort_again WHERE message=?", [(i,) for i in ids])

    # ---------------------------------------------------------------------------------------------------------- sent
    def sent(self, messages=None, old_card=None, done=None):
        """Your own messages that are on no card: one quick run reads them for promises and questions. Mail whose every recipient is one of your own
        addresses (automatic forwards, mail to yourself) is left out with no run. A promise makes a card; a question makes a card that waits for the
        reply. Several in one message make one card that names them all (no sub-cards yet); it waits only when all of them are questions.
        Takes: messages (store numbers), old_card (they were handed back by it). Internal: done (the run's answer).
        Gives: {"queued": job or None, "reading": [in a run], "nothing": [left out]}; by done {"cards": {message: card}, "nothing": [..], "again": [..]}."""
        if done is not None:
            try:
                return self._read(messages, old_card, done)
            finally:
                with self._lock:
                    self._reading.difference_update(messages or [])
        with self._db.read() as con:
            before = {r["message"]: dict(r) for r in con.execute("SELECT * FROM sort_again WHERE own=1")}
        rows = [m for m in self._rows(messages) if m["direction"] == "out" and m["state"] in (("new", "sorted") if old_card is not None else ("new",))]
        mine = {a.lower() for b in (line(self.desk, "mailsvc.accounts", lambda: self.desk.mailsvc.accounts()) or {}).get("mailboxes") or []
                for a in [b["mailbox"], *(b.get("identities") or [])]}
        out = [m["id"] for m in rows if m["channel"] == "email" and m["to_keys"] and all(sender_key(t) in mine for t in m["to_keys"])]
        carded = [m["id"] for m in rows if m["id"] in out and self._separate(m) and self._card([m], old_card)]   # mail to yourself a rule gives a card of its own
        self._sorted([i for i in out if i not in carded])
        runs, letters = [], 0
        for m in rows:
            if m["id"] in out or m["id"] in self._reading:
                continue
            was = before.get(m["id"])
            if was and dt.datetime.fromisoformat(was["since"]) < _now() - dt.timedelta(hours=GIVE_UP_H):
                self._card([m], old_card, why="For a day the assistant could not read this message of yours for promises and questions. Look at it yourself.")
                continue
            words = str(m["body"] or "")
            one = {"id": m["id"], "sent": dt.datetime.fromisoformat(m["date"]).strftime("%A %Y-%m-%d %H:%M"), "to": m["to_keys"] or [m["subject"] or m["from_key"]],
                   "subject": m["subject"] if m["channel"] == "email" else None, "words": words[:ONE_LETTERS] + (" [cut here]" if len(words) > ONE_LETTERS else "")}
            size = len(one["words"])
            # one that failed before is read alone, so it cannot keep the others from being read
            if not runs or was or runs[-1][1] or len(runs[-1][0]) >= RUN_MESSAGES or letters + size > RUN_LETTERS:
                runs.append(([], bool(was)))
                letters = 0
            runs[-1][0].append(one)
            letters += size
        jobs, reading = [], []
        for some, _ in runs:
            ids = [x["id"] for x in some]
            with self._lock:
                self._reading.update(ids)
            args = {"messages": ids, **({"old_card": old_card} if old_card is not None else {})}
            got = line(self.desk, "runner.once", lambda: self.desk.runner.once(                          # noqa: B023 - called at once
                brief="sent", input={"write_dates_as": "YYYY-MM-DD", "messages": some}, messages=ids, asker={"call": "sort.sent", "args": args}))   # noqa: B023
            if isinstance(got, dict) and got.get("queued") is not None:
                jobs.append(got["queued"])
                reading += ids
                continue
            with self._lock:
                self._reading.difference_update(ids)
            self._again(ids, 1, old_card)
        return {"queued": jobs[0] if jobs else None, "reading": reading, "nothing": out}

    def _read(self, messages, old_card, done):
        """The sent run's answer, dealt with once: a message no longer new is left alone."""
        rows = [m for m in self._rows(messages) if m["state"] in (("new", "sorted") if old_card is not None else ("new",))]
        out = {"cards": {}, "nothing": [], "again": []}
        if not done.get("ok"):
            out["again"] = [m["id"] for m in rows]
            self._again(out["again"], 1, old_card)
            return out
        said = {}
        for r in done.get("rows") or []:
            n = re.fullmatch(r"\W*(\d+)\W*", r[0]) if r else None
            if n and len(r) > 1:
                said.setdefault(int(n.group(1)), []).append([r[1].strip().lower()] + [x.strip() for x in r[2:5]] + [""] * (5 - len(r)))
        for m in rows:
            lines = said.get(m["id"]) or []
            found = [x for x in lines if x[0] in ("promise", "question") and x[1]]
            if not found:
                if lines and all(x[0] == "none" for x in lines) and self._separate(m):      # no promise or question, but a rule gives it a card
                    if not self._card([m], old_card):
                        out["again"].append(m["id"])
                elif lines and all(x[0] == "none" for x in lines):
                    out["nothing"].append(m["id"])
                else:
                    out["again"].append(m["id"])                 # the run left it out, or wrote a line that cannot be read
                continue
            why, wait, dates, whose = [], all(x[0] == "question" for x in found), [], []
            for kind, what, who, date in (x[:4] for x in found):
                day = _day(date)
                why.append(("You promised: " if kind == "promise" else "You asked: ") + what + (f" ({who})" if who else "") + (f", by {day.isoformat()}" if day else ""))
                dates += [day] if day else []
                whose += [who] if who and who not in whose else []
            more = {"why": ". ".join(why) + "."}
            if wait:
                until = max(min(dates), _now().date()).isoformat() if dates else None
                more["wait"] = {"whose": " and ".join(whose) or ", ".join(m["to_keys"]) or m["subject"] or m["from_key"], "until": until}
            got = line(self.desk, "cards.open", lambda: self._open_own(m, old_card, more))                # noqa: B023 - called at once
            if isinstance(got, dict) and got.get("card") is not None:
                out["cards"][m["id"]] = got["card"]
            else:
                out["again"].append(m["id"])
        self._sorted(out["nothing"] + list(out["cards"]))
        self._again(out["again"], 1, old_card)
        return out

    def _open_own(self, m, old_card, more):
        names = ("mailbox", "message_id", "date") if m["channel"] == "email" else ("channel", "message_id", "thread")
        return self.desk.cards.open(**{k: m[k] for k in names}, **more, **({"old_card": old_card} if old_card is not None else {}))

    # ---------------------------------------------------------------------------------------------------- hide_check
    def hide_check(self, message):
        """The first tier, no AI: hides by sender and subject. An entry your own press made hides anyone; any other never hides a contact, your own
        domain, a priority sender or a security-code text, and hides nothing while the contacts cannot be checked.
        Mail caught by a tagged entry is hidden only when no rule in use fits it.
        Takes: message (the store's row). Gives: {"hide": entry} or {"pass": True, "tagged": entry or None}."""
        m, passed = message, {"pass": True, "tagged": None}
        key = sender_key(m.get("from_key"))
        if m.get("direction") == "out" or not key:
            return passed
        with self._db.read() as con:
            found = [dict(r) for r in con.execute("SELECT * FROM sort_hide WHERE sender=? ORDER BY by_press DESC, id", (key,))]
        found = [e for e in found if not e["words"] or _has_words(e["words"], m.get("subject"))]
        if found and not found[0]["by_press"]:
            code = m.get("channel") == "text" and _CODE.search(m.get("body") or "") and _DIGITS.search(m.get("body") or "")
            if code or self._protected(key) is not False:
                return passed
        if not found:
            return passed
        e = found[0]
        if e["tag"]:
            got = line(self.desk, "rules.find", lambda: self.desk.rules.find(
                sender=key, domain=key.rpartition("@")[2] if "@" in key else None, category=m.get("subject") or None, channel=m.get("channel") or "email"))
            fit = [r for r in (got.get("rules") or []) if (r.get("does") or {}).get("type") not in HIDING   # a rule for everything says nothing about this sender
                   and any((r.get("categories") or {}).values())] if isinstance(got, dict) else []
            if not isinstance(got, dict) or fit or got.get("ok") is False:      # a rule fits, or the rules cannot be read: ordinary mail
                return {"pass": True, "tagged": self._entry(e)}
        with self._db.write() as con:
            con.execute("INSERT OR REPLACE INTO sort_hid(message, entry) VALUES(?,?)", (m["id"], e["id"]))
        self.desk.store.mark(ids=[m["id"]], state="hidden", why=f"Entry {e['id']}: {WHY[e['why']]}, {e['sender']}" + (f", \"{e['words']}\"" if e["words"] else ""))
        return {"hide": self._entry(e)}

    def _protected(self, key):
        """True: a contact he made, your own domain or a priority sender; False: none of them (a contact the assistant added itself counts as
        none); None: it cannot be checked."""
        domains, first = self.desk.settings.get("email_domains") or [], self.desk.settings.get("priority_senders") or []
        host = key.rpartition("@")[2] if "@" in key else ""
        if key in {sender_key(p) for p in first} or any(host == d or host.endswith("." + d) for d in domains):
            return True
        got = line(self.desk, "contacts.known", lambda: self.desk.contacts.known(**({"address": key} if "@" in key else {"number": key})))
        if not isinstance(got, dict):
            return None
        return got.get("known") and not got.get("added")         # a contact the assistant added itself is no shield (note 47)

    # ------------------------------------------------------------------------------------------------- batch and apply
    def batch(self, messages=None, rules=None, done=None):
        """One run reads many messages of one channel against the rules that may act on it; only a clear fit is done, anything doubtful gets a card.
        Takes: messages (store numbers), rules (from rules.acting, all for that channel). Internal: done (the run's answer).
        Gives: {"queued": job or None, "reading": [in a run]}; by done {"chosen": {message: {"rule", "action"} or "helper"}}. A failed run's cards are
        opened by the runner."""
        if done is not None:
            try:
                return self._chosen(messages, rules or [], done)
            finally:
                with self._lock:
                    self._reading.difference_update(messages or [])
        rows = sorted((m for m in self._rows(messages) if m["state"] in ("new", "held")),
                      key=lambda m: (sender_key(m["from_key"]), subject_words(m["subject"]), m["date"]))             # repeats stand together
        about = [{k: r.get(k) for k in ("rule", "when", "do", "because", "unless", "does", "categories")} for r in rules or []]
        jobs, reading = [], []
        for k in range(0, len(rows), RUN_MESSAGES):
            some = rows[k:k + RUN_MESSAGES]
            ids = [m["id"] for m in some]
            with self._lock:
                self._reading.update(ids)
            one = [{"id": m["id"], "date": m["date"], "from": m["from_key"], "to": m["to_keys"], "subject": m["subject"],
                    "words": str(m["body"] or "")[:RUN_LETTERS // RUN_MESSAGES]} for m in some]
            got = line(self.desk, "runner.once", lambda: self.desk.runner.once(                          # noqa: B023 - called at once
                brief="sorting", input={"rules": about, "messages": one}, asker={"call": "sort.batch", "args": {"messages": ids, "rules": rules}},    # noqa: B023
                messages=[{n: m[n] for n in ("id", "mailbox", "message_id", "date", "channel", "thread")} for m in some]))                          # noqa: B023
            if isinstance(got, dict) and got.get("queued") is not None:
                jobs.append(got["queued"])
                reading += ids
            else:
                with self._lock:
                    self._reading.difference_update(ids)
        return {"queued": jobs[0] if jobs else None, "reading": reading}

    def _chosen(self, messages, rules, done):
        rows = [m for m in self._rows(messages) if m["state"] in ("new", "held")]
        if not done.get("ok"):                                   # the runner has opened their cards; one it could not open is taken again
            self._again([m["id"] for m in rows], 0)
            return {"chosen": {m["id"]: "helper" for m in rows}}
        by, said = {str(r["rule"]): r for r in rules}, {}
        for r in done.get("rows") or []:
            n = re.fullmatch(r"\W*(\d+)\W*", r[0]) if r else None
            if n:
                said.setdefault(int(n.group(1)), []).append(r[1:])
        chosen, threads = {}, {}
        for m in rows:
            got = said.get(m["id"]) or []
            rule = by.get(re.sub(r"^rule\s+", "", got[0][0].strip(), flags=re.I)) if len(got) == 1 and len(got[0]) > 1 else None
            # what is done is what the rule itself says, never the run's words; those must only name the same kind of action
            does = (rule or {}).get("does") or {}
            if does.get("type") and does["type"].replace("_", " ") in got[0][1].lower().replace("_", " "):
                action = dict(does)
                if does["type"] == "send" and not action.get("draft"):
                    action["draft"] = (rule.get("permission") or {}).get("draft")
                chosen[m["id"]] = {"rule": rule["rule"], "action": action}
            else:
                chosen[m["id"]] = "helper"
                threads.setdefault((m["thread"] or m["message_id"],) + ((m["id"],) if self._separate(m) else ()), []).append(m)
        for some in threads.values():
            self._card(sorted(some, key=lambda m: (m["date"], m["id"]), reverse=True))
        for m in rows:
            c = chosen[m["id"]]
            said = {"message": m["id"], "message_id": m["message_id"], "outcome": "card"}
            if c != "helper":
                said["rule"] = c["rule"]
                try:
                    got = self.apply(message=m["id"], rule=by[str(c["rule"])], action=c["action"])
                    kind = (c["action"] or {}).get("type")
                    said["outcome"] = ("card" if got.get("card") else "left alone") if got.get("done") is False else \
                        "not known" if got.get("done") is None else "hidden" if kind == "hide" else f"rule: {kind}"
                    if got.get("why"):
                        said["why"] = got["why"]
                except Exception as e:  # noqa: BLE001 - one message must not keep the others from being done
                    self.desk.log.error("message %s, rule %s: %s: %s", m["id"], c["rule"], type(e).__name__, e)
                    self._again([m["id"]], 0)
                    said["outcome"] = "tried again"
            self.desk.log.info("record %s %s", "sort", said)                  # one line per message (note 51)
        return {"chosen": chosen}

    def apply(self, message=None, rule=None, action=None):
        """Does what a rule says, through the safety gate. A send goes in the words saved with the rule, once for a message; one not known is noted as
        not known and makes no card. When the gate refuses, or the rule holds no words to send, the message gets a card.
        Takes: message (store number), rule (its number, or the whole rule), action {type, folder} or {type: "send", draft}.
        Gives: {"done": True, "line", "undo"}; {"done": None, "line"} (a send not known); {"done": False, "why", "card": bool}."""
        rows = self._rows([message])
        if not rows or rows[0]["state"] not in ("new", "held"):
            return {"done": False, "why": "This message is sorted already.", "card": False}
        m, action, rule = rows[0], action or {}, rule if isinstance(rule, dict) else {"rule": rule}
        n, by = rule["rule"], {"by": "rule", "rule": rule["rule"]}
        got, undo = {}, None
        if action.get("type") == "send":
            got = self._rule_send(m, n, action.get("draft"), by)
            ok, text = got.get("sent"), "Sent the rule's words, for: "
        elif m["channel"] != "email" or not action.get("type"):
            ok, text = False, ""
            got = {"why": "this rule's action does not fit this message"}
        else:
            got = line(self.desk, "gate.act", lambda: self.desk.gate.act(action={
                "type": action["type"], "items": [{**{k: m[k] for k in ("mailbox", "message_id", "date")}, **({"id": m["id"]} if action["type"] == "hide" else {})}],
                "folder": action.get("folder")}, authority=by)) or {}            # a hide names its store number too, for its undo (note 35)
            ok, undo, text = got.get("done") is True, got.get("undo"), (got.get("line") or action["type"].replace("_", " ")) + ": "
        if ok is False or not got:
            return {"done": False, "why": got.get("why") or "it was not done", "card": self._card([m])}
        text = ("Not known whether it was sent, for: " if ok is None else text) + (m["subject"] or m["from_key"] or "a message")
        self._sorted([m["id"]])
        if ok:
            line(self.desk, "rules.used", lambda: self.desk.rules.used(rule=n, card=None, message=m["id"], action=undo))
        line(self.desk, "main.note_done", lambda: self.desk.main.note_done(line={"rule": n, "level": rule.get("level"), "message": m["id"], "line": text,
                                                                                "undo": undo}))
        return {"done": True if ok else None, "line": text, "undo": undo}

    def _rule_send(self, m, rule, draft, by):
        if not isinstance(draft, dict) or not draft.get("body"):
            return {"sent": False, "why": "the rule holds no words to send"}
        if draft.get("kind") in ("reply", "reply_all", "forward"):
            draft = {**draft, "mailbox": m["mailbox"], "answers": {k: m[k] for k in ("mailbox", "message_id", "date")}}
        with self._db.write(durable=True) as con:                # before it goes, so a stop in between never sends twice
            if con.execute("INSERT OR IGNORE INTO sort_sends(message, rule, at) VALUES(?,?,?)", (m["id"], str(rule), _now().isoformat(timespec="seconds"))).rowcount == 0:
                return {"sent": False, "why": "a send for this message was tried before"}
        return line(self.desk, "gate.send", lambda: self.desk.gate.send(draft=draft, authority=by), default={"sent": None})

    # ---------------------------------------------------------------------------------------------------- junk_offer
    def junk_offer(self):
        """First run only, no AI: the senders of the past week's mail that look like mailing lists, on one card with a tick each. Their mail is held
        until the card is answered; nothing is hidden before your press. A sender is left out when anything about it cannot be checked.
        Takes: nothing. Gives: {"card": id or None, "senders": n, "held": n}; asked again, the card already made."""
        was = self._junk()
        rows = [m for m in self.desk.store.get(channel="email", direction="in", since=_now() - dt.timedelta(days=7)) if m["state"] in ("new", "held")]
        if was:
            if was["state"] == "waiting":                        # a stop in between: the rest is held now
                self._hold(rows, was["senders"])
            return {"card": was["card"], "senders": len(was["senders"]), "held": len(self.desk.store.get(state="held"))}
        by = {}
        for m in rows:
            by.setdefault(sender_key(m["from_key"]), []).append(m)
        boxes = [b["mailbox"] for b in (line(self.desk, "mailsvc.accounts", lambda: self.desk.mailsvc.accounts()) or {}).get("mailboxes") or []]
        ticks = []
        for key, some in by.items():
            if "@" in key and boxes and any(m["list_unsubscribe"] for m in some) and not any(_SERIOUS.search(m["subject"] or "") for m in some) \
                    and self._protected(key) is False and not self._wrote_to(key, boxes):
                name = _ADDRESS.sub("", str(some[-1]["from_key"])).strip(" <>\"'")
                ticks.append({"sender": key, "name": name or key, "n": len(some), "on": True})
        if not ticks:
            return {"card": None, "senders": 0, "held": 0}
        ticks.sort(key=lambda t: -t["n"])
        got = line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "junk", "key": "junk-offer", "title": f"{len(ticks)} senders look like mailing lists", "ticks": ticks,
            "text": "Untick any you want cards from, then press once. Mail from the ticked ones is then hidden here; it stays in your mailbox. "
                    "Until you answer, their mail waits. Got it hides nothing and sorts it as usual."}))
        if not (isinstance(got, dict) and got.get("card") is not None):
            return {"card": None, "senders": 0, "held": 0}
        senders = [t["sender"] for t in ticks]
        with self._db.write() as con:
            con.execute("INSERT INTO sort_junk(one, card, senders, state, again, made) VALUES(1,?,?,'waiting',0,?)",
                        (str(got["card"]), json.dumps(senders), _now().date().isoformat()))
        return {"card": got["card"], "senders": len(senders), "held": self._hold(rows, senders)}

    def _hold(self, rows, senders):
        ids = [m["id"] for m in rows if m["state"] == "new" and sender_key(m["from_key"]) in senders]
        return self.desk.store.mark(ids=ids, state="held")["saved"] if ids else 0

    def _wrote_to(self, key, boxes):
        """True also when it cannot be told."""
        for b in boxes:
            got = line(self.desk, "mailsvc.search", lambda: self.desk.mailsvc.search(mailbox=b, recipient=key))          # noqa: B023 - called at once
            if not isinstance(got, dict) or got.get("more") or any(x.get("sent") for x in got.get("messages") or []):
                return True
        return False

    def _junk(self):
        with self._db.read() as con:
            r = con.execute("SELECT * FROM sort_junk").fetchone()
        return {**dict(r), "senders": json.loads(r["senders"])} if r else None

    def _held(self, why="You answered the junk card."):
        """All held mail, once: what the hide list now hides is hidden, the rest gets its cards."""
        junk = self._junk()
        with self._db.write() as con:                            # first, so no new mail is held any more
            con.execute("UPDATE sort_junk SET state='done'")
        went = self._place([m["id"] for m in self.desk.store.get(state="held")], ("held",))
        if junk and junk["state"] == "waiting" and junk["card"]:
            self._close_untouched(junk)
            line(self.desk, "cards.close", lambda: self.desk.cards.close(card=junk["card"], reason="answered", evidence=why))
        return went

    def _close_untouched(self, junk):
        """Your press also closes the open cards of the senders you ticked on which you did nothing."""
        with self._db.read() as con:
            ticked = [r["sender"] for r in con.execute("SELECT sender FROM sort_hide WHERE why='junk' AND words IS NULL") if r["sender"] in junk["senders"]]
        got = line(self.desk, "cards.record", lambda: self.desk.cards.record(query={"senders": ticked})) if ticked else None
        for c in (got or {}).get("cards") or []:
            ids = [i for i in c.get("messages") or [] if isinstance(i, int)]
            theirs = ids and all(sender_key(m["from_key"]) in ticked for m in self._rows(ids))
            if theirs and c.get("status") == "open" and "log" in c and not any(x.get("who") == "you" for x in c["log"] or []):
                line(self.desk, "cards.close", lambda: self.desk.cards.close(card=c["card"], reason="hidden", evidence="You ticked its sender on the junk card."))   # noqa: B023

    def _junk_days(self):
        """The junk card at a 15-minute look: answered or closed, the held mail left is taken; on the second day you opened the page it is shown again;
        after the third its mail goes on with nothing hidden."""
        junk = self._junk()
        if not junk:
            return {}
        if junk["state"] == "done":
            return self._held() if self.desk.store.get(state="held", limit=1) else {}
        got = line(self.desk, "cards.record", lambda: self.desk.cards.record(card=junk["card"])) or {}
        card = got.get("card") if isinstance(got.get("card"), dict) else {}
        if card.get("status") == "closed":
            return self._held()
        days = {str(d)[:10] for d in got.get("opened_days") or card.get("opened_days") or []}
        today = _now().date().isoformat()
        if len({d for d in days if junk["made"] <= d < today}) >= JUNK_DAYS:
            return self._held("It was not answered on 3 days you opened the page: nothing on it is hidden.")
        if len(days) >= 2 and not junk["again"]:
            with self._db.write() as con:
                con.execute("UPDATE sort_junk SET again=1")
            line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"card": junk["card"], "show": "list"}))
        return {}

    # ------------------------------------------------------------------------------------------------------ add_hide
    def add_hide(self, sender=None, by="address", words=None, why="hide", message=None, card=None, by_press=False, remove=None, retag=False, list=False):  # noqa: A002
        """Adds or takes off a hide entry. The sender is filtered, not blocked: nothing happens in the mailbox.
        Takes: sender, by ("address", or "subject" with words: the subject, or the words you edited), why (hide, spam, junk), message (the store number
        it was pressed on), card, by_press (True only for your own Hide these or Mark as spam press; never counts with why "junk"); or remove (an
        entry's number, or the "why" of a hidden message; True with message: the entry that hid it); or list=True; or retag=True (a rule was made, changed or dropped).
        Gives: {"saved": entry number, "words", "entry"}; {"removed": entry number, "unhidden": n}; {"entries": [...newest first]}; {"retagged": entries whose tag changed};
        or {"saved": False, "why"} / {"removed": False, "why"}."""
        if list:
            with self._db.read() as con:
                return {"entries": [self._entry(r) for r in con.execute("SELECT * FROM sort_hide ORDER BY id DESC")]}
        if retag:
            return {"retagged": self._retag()}
        if remove is not None and remove is not False:
            return self._take_off(remove, message)
        key = sender_key(sender)
        if not key:
            return {"saved": False, "why": "The sender is missing."}
        if by not in ("address", "subject") or why not in WHY:
            return {"saved": False, "why": "Say by address or subject, and hide, spam or junk."}
        channel = "email" if "@" in key else "text"
        if by == "subject":
            if channel == "text":
                return {"saved": False, "why": "A text has no subject. Use the sender."}
            words = subject_words(words) if _RE_FWD.match(str(words or "")) else " ".join(_tokens(words))
            if not words:
                return {"saved": False, "why": "The words to match are missing."}
        else:
            words = None
        by_press = bool(by_press) and why != "junk"
        if not by_press:
            safe = self._protected(key)
            if safe is not False:
                return {"saved": False, "why": "This sender is a contact, your own domain or a priority sender." if safe else
                        "Your contacts cannot be checked now, so nothing was hidden."}
        tag = self._tag(key, channel, self._in_use())
        with self._db.write() as con:
            old = con.execute("SELECT * FROM sort_hide WHERE sender=? AND words IS ?", (key, words)).fetchone()
            if old:
                if by_press and not old["by_press"]:
                    con.execute("UPDATE sort_hide SET by_press=1, why=? WHERE id=?", (why, old["id"]))
                n = old["id"]
            else:
                n = con.execute("INSERT INTO sort_hide(sender, words, channel, why, by_press, tag, added, message) VALUES(?,?,?,?,?,?,?,?)",
                                (dbx.safe(key), dbx.safe(words), channel, why, int(by_press), int(tag), _now().isoformat(timespec="seconds"),
                                 message if isinstance(message, int) else None)).lastrowid
            e = self._entry(con.execute("SELECT * FROM sort_hide WHERE id=?", (n,)).fetchone())
        return {"saved": n, "words": words, "entry": e}

    def _take_off(self, remove, message):
        with self._db.read() as con:
            if remove is True:
                r = con.execute("SELECT entry FROM sort_hid WHERE message=?", (int(message or 0),)).fetchone()
                n = r["entry"] if r else None
            else:
                m = re.match(r"(?:Entry )?(\d+)", str(remove))
                n = int(m.group(1)) if m else None
            if n is None or not con.execute("SELECT 1 FROM sort_hide WHERE id=?", (n,)).fetchone():
                return {"removed": False, "why": "That hide entry is not there any more."}
        with self._db.write() as con:                            # off the list first: nothing new is hidden by it
            con.execute("DELETE FROM sort_hide WHERE id=?", (n,))
            hid = [r["message"] for r in con.execute("SELECT message FROM sort_hid WHERE entry=?", (n,))]
        saved = self.desk.store.mark(ids=hid, state="unhidden")["saved"] if hid else 0
        return {"removed": n, "unhidden": saved}

    def _in_use(self):
        """The rules in use; None when they cannot be read."""
        got = line(self.desk, "rules.find", lambda: self.desk.rules.find(book=True), default={"rules": []} if getattr(self.desk, "rules", None) is None else None)
        return [r for r in got["rules"] if r.get("state") == "in_use"] if isinstance(got, dict) and "rules" in got else None

    @staticmethod
    def _tag(key, channel, rules):
        """Could some rule override an entry for this sender? One too many only costs a look: hide_check asks for the rules that really fit."""
        if rules is None:
            return True
        host = key.rpartition("@")[2]
        for r in rules:
            if (r.get("does") or {}).get("type") in HIDING:          # a hide or spam rule never undoes a hide entry (note 27)
                continue
            c = r.get("categories") or {}
            if (r.get("channel") or "email") == channel and (
                    key in {sender_key(s) for s in c.get("senders") or []} or c.get("subjects") or
                    any(host == d.lower().lstrip("@") or host.endswith("." + d.lower().lstrip("@")) for d in c.get("domains") or [])):
                return True
        return False

    def _retag(self):
        rules, n = self._in_use(), 0
        with self._db.write() as con:
            for e in con.execute("SELECT id, sender, channel, tag FROM sort_hide").fetchall():
                tag = int(self._tag(e["sender"], e["channel"], rules))
                if tag != e["tag"]:
                    n += con.execute("UPDATE sort_hide SET tag=? WHERE id=?", (tag, e["id"])).rowcount
        return n

    @staticmethod
    def _entry(r):
        return {"entry": r["id"], "sender": r["sender"], "words": r["words"], "channel": r["channel"], "why": r["why"], "by_press": bool(r["by_press"]),
                "tag": bool(r["tag"]), "added": r["added"], "message": r["message"]}
