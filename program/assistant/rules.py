"""Rules (map part "rules"): one list, up and down counts, a level on each (1 suggests, 2 acts and tells, 3 acts quietly).

A rule: {rule (number), channel ("email", "text", "addition:<name>"), when, do, because, unless, categories {senders, domains, subjects [{name, words}]},
does {type, folder; for a send also what, to, subject, words} or None, name (his own short name for it, "" until given), state (proposed, in_use, off
(switched off by him: kept, never used), refused), level, permission, up, down, events,
yes_row, good, offered, offer_card, uses, check, change, question, asked_on, drop_kept, rev, place ({"addon": id}: row 270; {"chat": True}: row 319;
or None)}.
does.type: mark_read, mark_unread, flag, unflag, move, trash, send, event_add, contact_add, unsubscribe, hide, spam, remind, wait, draft, close.
permission: {"kind": "trash"} or {"kind": "send", "what" (email, reply, reply_all, forward, text, event), "to" [addresses, or a text's conversation],
"subject", "words" (the exact words), "event" (what = event)}.

How a check goes. propose or edit calls check, which marks the rule as waiting; one check runs at a time. The run's answer comes back to propose or edit
with done=, which calls check for the verdict, sees to it, and then lets the next one start. rule["check"] = {for, state (waiting, running, answered,
done, failed), at, job, verdict, with, why, seen {rule: rev}, pressed}.

The question of a rule, as cards.write(card=, content=, rule=) and cards.open_note(content=) get it and the Rule book shows it: {kind "question", key,
title, text, rule, question (new, clash, same, level), with [rules], buttons [{face, does: {call, args}}]}. A call is rules.confirm or rules.set_level.
"""
import contextlib
import datetime as dt
import functools
import inspect
import json
import re
import threading

from assistant import dbx
from assistant.index import line

SCHEMA = ("CREATE TABLE IF NOT EXISTS rules (id INTEGER PRIMARY KEY AUTOINCREMENT, doc TEXT NOT NULL);"
          "CREATE TABLE IF NOT EXISTS rules_once (name TEXT PRIMARY KEY)")                    # the one-time fixes done on this data
PRESS_FIX = "card presses in use (decision 105)"
SEND_FIX = "bare sends filled, repeats counted once (decision 108)"
RETIRED_GONE = "retired rules deleted (decision 159)"
HIDE_PRESS = ("you pressed Hide these, Email address", "you pressed Hide these, Subject",       # cards.py's words on a rule whose press made a hide entry
              "you pressed Hide these, This number", "you pressed Hide these, This sender")    # a text card's and an add-on message card's (decision 194)
YES_IN_A_ROW, GOOD_ONES = 5, 10
MAY_ACT = {"mark_read", "mark_unread", "flag", "unflag", "move", "archive", "trash", "send", "hide"}       # what a rule can do by itself here; the rest it suggests
NEEDS = {"send", "trash"}                                                                # these need their own permission as well
BUTTON_DOES = {"got": "close", "hide": "hide", "spam": "spam", "unsub": "unsubscribe", "remind": "remind", "wait": "wait", "draft": "draft",
               "cal": "event_add"}
SAYS = {"mark_read": "marks it read", "mark_unread": "marks it unread", "flag": "flags it", "unflag": "takes the flag off", "trash": "puts it in the trash",
        "send": "sends a message", "event_add": "adds it to your calendar", "contact_add": "adds a contact", "unsubscribe": "suggests Unsubscribe",
        "hide": "suggests Hide these", "spam": "suggests Mark as spam", "remind": "suggests a reminder", "wait": "suggests waiting for a reply",
        "draft": "suggests a draft", "close": "suggests Got it", "separate_card": "gives each message it fits a card of its own"}
GONE = {"ok": False, "why": "That rule is no longer there."}
_ADDRESS = re.compile(r"[^\s<>\"',;:()]+@[^\s<>\"',;:()]+")


def _id(v):
    try:
        return int(v.get("rule") if isinstance(v, dict) else v)
    except (TypeError, ValueError):
        return 0


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _short(v):
    """A result in short for a record line: plain values as they are, lists and dicts by their size."""
    if not isinstance(v, dict):
        return v
    return {k: (len(x) if isinstance(x, (list, dict)) else x) for k, x in v.items()}


def _edit_words(a):
    """What rules.edit did, in words for its record line."""
    if a.get("done") is not None:
        return "checked"
    change = a.get("change") if isinstance(a.get("change"), dict) else {}
    return next((w for k, w in (("delete", "deleted"), ("on", "switched"), ("name", "named"), ("keep", "kept"), ("drop_check", "check dropped"))
                 if change.get(k) or (k in ("on", "name") and k in change and not change.get("text"))), "edited")


def _recorded(what):
    """Each call also writes its record rule line to the log (note 51): rule, what happened, card or action, level.
    what is the words, or a function of the call's arguments and result giving them (None: no line)."""
    def wrap(fn):
        sig = inspect.signature(fn)

        @functools.wraps(fn)
        def call(self, *a, **k):
            out = fn(self, *a, **k)
            got = sig.bind_partial(self, *a, **k).arguments
            said = what(got, out) if callable(what) else what
            if said:
                rule = got.get("rule")
                if rule is None and isinstance(out, dict):
                    rule = out.get("rule")
                self.desk.log.info("record %s %s", "rule", {
                    "rule": rule, "what": said,
                    **{n: got[n] for n in ("card", "message", "action", "entry", "level") if got.get(n) is not None},
                    "result": _short(out)})
            return out
        return call
    return wrap


def _who(sender):
    """A sender in one form: the bare address in small letters, or a number's last 10 digits."""
    s = str(sender or "").strip()
    m = _ADDRESS.findall(s)
    if m:
        return m[-1].lower()
    digits = re.sub(r"\D", "", s)
    return digits[-10:] if len(digits) >= 3 and not re.search(r"[^\W\d_]", s) else s.lower()


def _domain(v):
    return str(v or "").strip().lower().rpartition("@")[2].strip(".<> ")


def _plain(v):
    return " ".join(re.findall(r"\w+", str(v or "").casefold()))


def _list(v):
    return [x for x in (v if isinstance(v, (list, tuple)) else [v]) if x]


def _categories(c, channel=None):
    """What a helper or the page gave, in the one shape; and its channel."""
    c = c if isinstance(c, dict) else {}
    subjects = []
    for s in _list(c.get("subjects")):
        s = s if isinstance(s, dict) else {"name": s, "words": [s]}
        words = [str(w).strip() for w in _list(s.get("words")) if _plain(w)]
        if words:
            subjects.append({"name": str(s.get("name") or words[0]).strip(), "words": words})
    out = {"senders": [w for w in map(_who, _list(c.get("senders"))) if w], "domains": [d for d in map(_domain, _list(c.get("domains"))) if d],
           "subjects": subjects}
    return out, str(c.get("channel") or channel or "email")


def _does(v):
    if isinstance(v, str):
        v = {"type": v}
    if not isinstance(v, dict) or not v.get("type"):
        return None
    kind = str(v["type"]).strip().lower().replace(" ", "_")
    if kind == "send" and "to" in v:                         # a send keeps what, to, subject and words, so it can act (decision 108)
        v = {**v, "to": _list(v["to"])}
    return {**v, "type": kind} if kind in SAYS or kind in ("move", "archive") else None        # any other is no action: the rule's own words say it


def _text(t):
    """The four words and what it does, from what was given; only what was given."""
    t = {"do": t} if isinstance(t, str) else t if isinstance(t, dict) else {}
    out = {k: str(t[k] or "").strip() for k in ("when", "do", "because", "unless", "name") if k in t}
    if "name" in out:
        out["name"] = out["name"][:80]
    if "does" in t:
        out["does"] = _does(t["does"])
    return out


def _title(r):
    """A new rule given no name is titled by what it is about: its first subject category, sender or domain, the line the Rule book showed above it
    (decision 180); "" when it names none."""
    c = r.get("categories") or {}
    return str(next(iter([s["name"] for s in c.get("subjects") or []] + list(c.get("senders") or []) + list(c.get("domains") or [])), ""))[:80]


def _bad(r):
    """Why these words cannot be a rule, or ""."""
    if not r["when"] or not r["do"]:
        return "A rule needs its when and its do."
    if (r["does"] or {}).get("type") == "move" and not r["does"].get("folder"):
        return "A rule that moves mail names the folder."
    if (r["does"] or {}).get("type") == "send" and _bad_permission(r["does"], {**r["does"], "kind": "send"}):     # decision 108
        return ("A rule that sends gives in does what it sends (reply, reply_all, forward, email, text or event), to whom, and its exact words: "
                + _bad_permission(r["does"], {**r["does"], "kind": "send"}))
    if not any(r["categories"].values()) and (r["does"] or {}).get("type") in MAY_ACT:          # a rule for everything only guides; it never acts (decision 155)
        return "A rule that acts says which sender, domain or subject words it is for, so the program can find it."
    return ""


def _fits(r, sender, domain, category, channel):
    """Each thing the rule names is compared with what was given; what was not given is not compared, but something must match."""
    c = r["categories"]
    if channel and r["channel"] != channel:
        return False
    if not any(c.values()):                                  # a rule for everything on its channel
        return True
    matched = False
    if (c["senders"] or c["domains"]) and (sender or domain):
        if not (sender and sender in c["senders"]) and not any(domain == d or domain.endswith("." + d) for d in c["domains"]):
            return False
        matched = True
    if c["subjects"] and category:
        subject = f" {category} "
        if not any(_plain(s["name"]) == category or any(f" {_plain(w)} " in subject for w in s["words"]) for s in c["subjects"]):
            return False
        matched = True
    return matched


def _press_level(r):
    """The level a rule his press on a card made goes in use at: This kind's at 2 where it can act (D57), any other at 1 (decision 105)."""
    return 2 if r.get("kind_press") and (r["does"] or {}).get("type") in MAY_ACT else 1


def _says(r):
    """The rule in plain words, in full."""
    d = r["does"]
    out = [f"When {r['when']}: {r['do']}"] + [f"{k.capitalize()}: {r[k]}" for k in ("because", "unless") if r[k]]
    if d:
        out.append("What it does: " + (f"moves it to {d.get('folder')}" if d["type"] == "move" else SAYS.get(d["type"], d["type"].replace("_", " "))))
    c = r["categories"]
    out.append("For: " + ", ".join(c["senders"] + c["domains"] + [f"subject \"{s['name']}\" ({', '.join(s['words'])})" for s in c["subjects"]]))
    return "\n".join(out)


class Rules:
    def __init__(self, desk):
        self.desk = desk
        self._db = dbx.open(desk.data_dir)
        self._db.ensure(SCHEMA)
        self._lock = threading.RLock()            # never held while another part is called
        self._unasked = self._press_rules_in_use()
        self._fill_bare_sends()
        self._retired_gone()

    def _retired_gone(self):
        """Once, on the first start of this version: every retired rule is deleted outright; a rule is in use, off, waiting or refused, never kept
        retired (decision 159)."""
        with self._lock, self._db.write() as con:
            if con.execute("SELECT 1 FROM rules_once WHERE name=?", (RETIRED_GONE,)).fetchone():
                return
            con.execute("INSERT INTO rules_once(name) VALUES(?)", (RETIRED_GONE,))
            gone = [x["id"] for x in con.execute("SELECT * FROM rules").fetchall() if json.loads(x["doc"]).get("state") == "retired"]
            for n in gone:
                con.execute("DELETE FROM rules WHERE id=?", (n,))
        for n in gone:
            self.desk.log.info("rule %s: retired, deleted outright (decision 159)", n)

    def _fill_bare_sends(self):
        """Once, on the first start of this version: a send rule saved with only its type is filled from its own words, when they hold the exact
        words in quotation marks and it is for one sender: a reply of those words to that sender (decision 108). Any other stays as it is."""
        done = []
        with self._lock, self._db.write() as con:
            if con.execute("SELECT 1 FROM rules_once WHERE name=?", (SEND_FIX,)).fetchone():
                return
            con.execute("INSERT INTO rules_once(name) VALUES(?)", (SEND_FIX,))
            for x in con.execute("SELECT * FROM rules").fetchall():
                r = {**json.loads(x["doc"]), "rule": x["id"]}
                d = r.get("does") or {}
                if d.get("type") != "send" or d.get("words") or d.get("to") or d.get("event"):
                    continue
                said = " ".join(str(r.get(k) or "") for k in ("when", "do", "because", "unless"))
                words = re.findall(r"'([^']+)'|\"([^\"]+)\"|“([^”]+)”|‘([^’]+)’", said)
                words = list(dict.fromkeys("".join(w).strip() for w in words if "".join(w).strip()))   # the same words quoted twice are one
                to = {_who(s) for s in r["categories"]["senders"]} or {a.lower().strip(".") for a in _ADDRESS.findall(said)}
                if len(words) != 1 or len(to) != 1:
                    continue
                r["does"] = {"type": "send", "what": "reply", "to": sorted(to), "words": words[0]}
                r["rev"] += 1
                con.execute("UPDATE rules SET doc=? WHERE id=?", (dbx.safe(json.dumps(r)), r["rule"]))
                done.append(r["rule"])
        for n in done:
            self.desk.log.info("rule %s: its send filled from its own words, a reply to its one sender (decision 108)", n)

    def _press_rules_in_use(self):
        """Once, on the first start of this version: each rule his own press on a card made that still waits for his yes on it is put in use
        (decision 105). Gives what each looked like before, so the first find closes its question cards (other parts are not ready yet)."""
        done = []
        with self._lock, self._db.write() as con:
            if con.execute("SELECT 1 FROM rules_once WHERE name=?", (PRESS_FIX,)).fetchone():
                return done
            con.execute("INSERT INTO rules_once(name) VALUES(?)", (PRESS_FIX,))
            for x in con.execute("SELECT * FROM rules").fetchall():
                r = {**json.loads(x["doc"]), "rule": x["id"]}
                c = r.get("check") or {}
                pressed = r.get("kind_press") or r.get("by_press") or (c.get("for") == "propose" and c.get("pressed"))
                if r["state"] != "proposed" or not pressed or (r["question"] or {}).get("question", "new") != "new":
                    continue
                done.append({"rule": r["rule"], "asked_on": list(r["asked_on"]), "card": r.get("card")})
                r.update(state="in_use", level=_press_level(r), question=None, asked_on=[], rev=r["rev"] + 1)
                con.execute("UPDATE rules SET doc=? WHERE id=?", (dbx.safe(json.dumps(r)), r["rule"]))
        for w in done:
            self.desk.log.info("rule %s: made by his press on a card, put in use once (decision 105)", w["rule"])
        return done

    def _questions_left(self):
        """The question cards of the rules the one-time fix put in use close, once."""
        done, self._unasked = self._unasked, []
        for w in done:
            self._close_questions(w, "In use: your press on the card was your yes")
            self._on_open_cards(w["rule"])
        if done:
            line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))

    # ----------------------------------------------------------------------------------------------------- records
    def _all(self):
        with self._db.read() as con:
            return [{**json.loads(x["doc"]), "rule": x["id"]} for x in con.execute("SELECT * FROM rules ORDER BY id")]

    def _one(self, rule):
        with self._db.read() as con:
            x = con.execute("SELECT * FROM rules WHERE id=?", (_id(rule),)).fetchone()
        return {**json.loads(x["doc"]), "rule": x["id"]} if x else None

    @contextlib.contextmanager
    def _change(self, rule):
        """One rule, saved at the end; None when it is gone."""
        with self._lock:
            r = self._one(rule)
            yield r
            if r is not None:
                with self._db.write() as con:
                    con.execute("UPDATE rules SET doc=? WHERE id=?", (dbx.safe(json.dumps(r)), r["rule"]))

    def _hide_entry(self, r, on):
        """A hide rule's own hide entry (the one its Hide these press made: its sender, and its subject words if any) is put back when the rule is
        switched on, and taken off when it is switched off or deleted, unless another hide rule in use is for the same entry (decision 159)."""
        own = lambda x: (x.get("does") or {}).get("type") == "hide" and str(x.get("because") or "") in HIDE_PRESS     # a This kind rule has no entry
        if not r or not own(r) or getattr(self.desk, "sort", None) is None:
            return
        c = r.get("categories") or {}
        sender = (c.get("senders") or [None])[0]
        words = ((c.get("subjects") or [{}])[0].get("words") or [None])[0]
        if not sender:
            return
        same = lambda x: (x.get("categories") or {}).get("senders", [None])[:1] == [sender] and \
            (((x.get("categories") or {}).get("subjects") or [{}])[0].get("words") or [None])[0] == words
        if on:
            line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(sender=sender, by="subject" if words else "address", words=words, why="hide",
                                                                             by_press=True))
            return
        if any(x["rule"] != r["rule"] and x["state"] == "in_use" and own(x) and same(x) for x in self._all()):
            return
        from assistant.sort import sender_key
        got = line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(list=True)) or {}
        for e in got.get("entries") or []:
            if e.get("sender") == sender_key(sender) and (e.get("words") or None) == (words or None):
                line(self.desk, "sort.add_hide", lambda n=e["entry"]: self.desk.sort.add_hide(remove=n))

    def _delete(self, rule):
        with self._lock, self._db.write() as con:
            con.execute("DELETE FROM rules WHERE id=?", (_id(rule),))

    @staticmethod
    def _recount(r):
        """The counts toward the next level start over."""
        r["yes_row"] = r["good"] = 0
        r["offered"] = None
        for u in r["uses"]:
            u["counted"] = True

    def _show(self, r):
        p = r["permission"]
        if p and p["kind"] == "send":                 # the sorter sends this draft as it is; it is always made from the permission itself
            to = _list(p["to"])
            talk = to[0] if p["what"] == "text" and str(to[0]).startswith("gl:") else None
            p = {**p, "draft": {"kind": p["what"], "to": [] if talk else to, "conversation": talk, "subject": p.get("subject") or None,
                                "body": p.get("words"), "event": p.get("event")}}
            p["draft"] = {k: v for k, v in p["draft"].items() if v is not None}
        return {**{k: r[k] for k in ("rule", "channel", "when", "do", "because", "unless", "does", "categories", "level", "up", "down", "state")}, "name": r.get("name") or "",
                "permission": p, "strength": r["up"] - r["down"]}

    # -------------------------------------------------------------------------------------------------------- find
    def find(self, sender=None, domain=None, category=None, channel=None, book=False):
        """The rules in use that fit an item; or the Rule book.  Takes: sender, domain, category (a category's name or the item's own subject line),
        channel (none: told from the sender); what is not given is not compared. Or book=True: every rule, with its check, any changed wording, the
        question still open on it, the offered level, and ask_drop (level 1, more downs than ups, not asked yet).
        Gives: {"rules": [{rule, channel, when, do, because, unless, does, categories, level, permission, up, down, strength, state}]}."""
        if self._unasked:
            self._questions_left()
        if book:
            out = []
            for r in self._all():
                check = {k: r["check"][k] for k in ("for", "state", "why")} if r["check"] else None
                out.append({**self._show(r), "check": check, "change": r["change"], "question": r["question"], "offered": r["offered"],
                        "card": r.get("card"), "kind_press": bool(r.get("kind_press")), "place": r.get("place"),
                            "events": r["events"], "uses": r["uses"],
                            "ask_drop": r["state"] == "in_use" and r["level"] == 1 and r["down"] > r["up"] and not r["drop_kept"]})
            return {"rules": out}
        sender, domain, category = _who(sender), _domain(domain or (sender if "@" in str(sender or "") else "")), _plain(category)
        if not channel and (sender or domain):
            channel = "email" if "@" in sender or domain else "text" if sender.isdigit() else None
        return {"rules": [self._show(r) for r in self._all() if r["state"] == "in_use" and _fits(r, sender, domain, category, channel)]}

    def acting(self):
        """Rules you have raised to 2 or 3, for the batch tier.  Takes: nothing.  Gives: {"rules": [rule as in find]}."""
        return {"rules": [self._show(r) for r in self._all() if r["state"] == "in_use" and r["level"] > 1 and (r["does"] or {}).get("type") != "separate_card"]}

    # ----------------------------------------------------------------------------------------------------- propose
    @_recorded(lambda a, out: "proposed" if a.get("done") is None else "checked")
    def propose(self, text=None, categories=None, card=None, by_press=False, rule=None, done=None, kind_press=False, place=None):
        """A helper's new rule: saved as proposed, then checked as its own job, then shown on its card for your yes. One made by your own press on a
        card is in use at once and its check asks you nothing more (decision 105).
        Takes: text {when, do, because, unless, does {type, folder; for a send also what, to, subject, words, all needed: decision 108}}, categories {channel, senders, domains, subjects [{name, words}]}, card,
        by_press (your own Make a rule press asked: in use at level 1, said on its card), kind_press (your Hide these, This kind press: in use at level 2;
        it never writes on its proposing card; a clash or a failed check comes on a card of its own at the top; note 27, decision 104), place
        ({"addon": id}: made by an add-on's own part; row 270: its Approve and Cancel are drawn in that add-on's section, and no card is made for it;
        {"chat": True}: made by the chat, row 319: written out and approved in the chat, and no card is made for it).
        Gives: {"received": True, "rule": n} / {"received": False, "why"}.
        Internal: rule and done (the check's answer): {"waiting_for_you": rule}, or rules.resolve's answer."""
        if done is not None:
            return self._checked(rule, done)
        c, channel = _categories(categories)
        r = {"when": "", "do": "", "because": "", "unless": "", "does": None, "name": "", **_text(text), "categories": c, "channel": channel}
        why = _bad(r)
        if why:
            return {"received": False, "why": why}
        r["name"] = r["name"] or _title(r)                       # every new rule has a short title (decision 180)
        mine = bool(kind_press or by_press)
        r.update(state="in_use" if mine else "proposed", permission=None, up=0, down=0, events=[], yes_row=0, good=0, offered=None, offer_card=None, uses=[],
                 change=None, question=None, asked_on=[], drop_kept=False, rev=1, card=card, kind_press=bool(kind_press), by_press=bool(by_press),
                 check={"for": "propose", "state": "waiting", "at": _now(), "job": None, "why": "", "pressed": bool(by_press)},
                 place={"addon": str(place["addon"])} if isinstance(place, dict) and place.get("addon") else
                 {"chat": True} if isinstance(place, dict) and place.get("chat") is True else None)
        r["level"] = _press_level(r) if mine else 1
        with self._lock, self._db.write() as con:
            rule = con.execute("INSERT INTO rules(doc) VALUES(?)", (dbx.safe(json.dumps(r)),)).lastrowid
        if mine:                                                 # your press on the card was your yes (decision 105)
            line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
            if by_press and card is not None:
                line(self.desk, "cards.note", lambda: self.desk.cards.note(card=card, line=f"The rule is in use, at level {r['level']}:\n" + _says(r)))
            self._on_open_cards(rule)
        self.check(rule=rule)
        return {"received": True, "rule": rule}

    def _on_open_cards(self, rule):
        """A rule just put in use, or raised, goes over every open card it fits (not a waiting or closed one, nor the card it was made on), each card
        once per rule: at level 2 or 3 it acts on the card's message as sorting acts on a new one by that rule (a hide hides, a move moves, a send sends
        the rule's words under its permission, through the gate), and the card closes, as sorting would make none; a level 2 act is told in the
        morning note. At level 1, or where the act does not fit the card (a text, no message) or the gate refuses, its suggestion goes on the card
        (decision 109)."""
        r = self._one(rule)
        if r is None or r["state"] != "in_use":
            return
        got = line(self.desk, "cards.record", lambda: self.desk.cards.record(role="rules"), default={}) or {}
        n, kind = r["rule"], (r["does"] or {}).get("type")
        if kind == "separate_card" or not any(r["categories"].values()):  # how new cards are made, or a rule for everything: open cards stay as they are
            return
        done = dict(r.get("applied") or {}) if isinstance(r.get("applied"), dict) else {}     # card: "acted" or "suggested"
        acts = r["level"] > 1 and kind in MAY_ACT
        for c in got.get("cards") or []:
            sender, about = str(c.get("hide_from") or ""), c.get("about") or {}
            was = done.get(str(c.get("card")))
            if c.get("status") != "open" or not sender or was == "acted" or (was and not acts) or str(c.get("card")) == str(r.get("card")):
                continue
            channel = about.get("channel") or ("email" if "@" in sender else "text")
            if not _fits(r, _who(sender), _domain(sender if "@" in sender else ""), _plain(c.get("hide_subject")), channel):
                continue
            said = self._act_on_card(r, c, about, channel) if acts else None
            if said:
                done[str(c["card"])] = "acted"
                line(self.desk, "cards.close", lambda: self.desk.cards.close(card=c["card"], reason=f"Rule {n}: {said}",      # noqa: B023 - at once
                                                                              evidence=f"rule {n}, in use at level {r['level']}"))
            elif not was:
                line(self.desk, "cards.note", lambda: self.desk.cards.note(card=c["card"], line=f"Rule {n} fits this card. It suggests: {r['do']}"))  # noqa: B023
                done[str(c["card"])] = "suggested"
        with self._change(n) as x:
            if x:
                x["applied"] = done

    def _act_on_card(self, r, c, about, channel):
        """The rule's act on an open card's message, as sorting does it; the words for the card's close, or None when it was not done."""
        n, d, by = r["rule"], r["does"] or {}, {"by": "rule", "rule": r["rule"]}
        item = {k: about.get(k) for k in ("mailbox", "message_id", "date")}
        if d["type"] == "hide":
            return "hid it"
        if not item["message_id"]:
            return None
        if d["type"] == "send":
            draft = dict((self._show(r)["permission"] or {}).get("draft") or {})
            if not draft.get("body"):
                return None
            if draft.get("kind") in ("reply", "reply_all", "forward"):
                draft.update(mailbox=item["mailbox"], answers=item)
            got = line(self.desk, "gate.send", lambda: self.desk.gate.send(draft=draft, authority=by), default={}) or {}
            ok, text = got.get("sent") is True, "sent the rule's words"
        else:
            if channel != "email":
                return None
            got = line(self.desk, "gate.act", lambda: self.desk.gate.act(action={"type": d["type"], "items": [item], "folder": d.get("folder")}, authority=by),
                       default={}) or {}
            ok, text = got.get("done") is True, got.get("line") or d["type"].replace("_", " ")
        if not ok:
            return None
        if r["level"] == 2:                                      # level 2 acts and tells, as sorting does
            line(self.desk, "main.note_done", lambda: self.desk.main.note_done(line={"rule": n, "level": 2, "card": c["card"], "line": f"{text}, for: "
                                                                                    + str(c.get("title") or c.get("hide_subject") or "a card"), "undo": got.get("undo")}))
        return text

    def _checked(self, rule, done):
        """A check's answer, for a proposed rule; then the next check starts."""
        got = self.check(rule=rule, done=done)
        out = got
        if got.get("verdict"):
            if got["verdict"] != "new":
                got = self.resolve(rule=rule, verdict=got)
                out = got
            if got.get("new") or got.get("verdict") == "new":
                out = self._ask(rule)
            if not out.get("checking"):
                self._settled(rule)
        after = self._next()
        if after:
            self.check(rule=after)
        return out

    def _ask(self, rule, again=False):
        """The proposed rule on its card, with yes and no; on a card of its own when that one has closed. again: its changed words passed their
        check, so it is asked again on its own card, at the top (decision 182)."""
        with self._change(rule) as r:
            if r is not None and r["state"] == "in_use":         # made by your press on a card: its passing check asks nothing (decision 105)
                return {"in_use": rule}
            if r is None or r["state"] != "proposed":
                return dict(GONE)
            placed = r.get("place")
            r["question"] = self._question(r, "new", [], "A new rule, for your yes", _says(r),
                                           [("Approve", "yes"), ("Cancel", "no")] if placed else [("Yes, use it", "yes"), ("No", "no")])
            card, q = r.get("card"), r["question"]
            if r.get("kind_press") or again:                     # never on its proposing card: a card of its own, at the top (note 27)
                card, q = None, {**q, "top": True}
        if placed:                                               # row 270: asked in its add-on's section, on no card
            self._here(placed)
            return {"waiting_for_you": rule}
        on = None
        if card is not None:
            now = line(self.desk, "cards.record", lambda: self.desk.cards.record(card=card), default={}, raises=True) or {}
            if (now.get("card") or {}).get("status") != "closed":
                got = line(self.desk, "cards.write", lambda: self.desk.cards.write(card=card, content=q, rule=rule), default={}, raises=True) or {}
                on = {"card": card, "own_card": False} if got.get("received", got.get("ok")) else None
        if on is None:
            got = line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content=q), default={}, raises=True) or {}
            on = {"card": got["card"], "own_card": True} if got.get("card") is not None else None
        self._asked(rule, on)
        return {"waiting_for_you": rule}

    def _here(self, place):
        """Rows 270, 319: the add-on section or the chat a rule is asked in is drawn again (its Approve and Cancel, a clash, or a failed check's Try
        again)."""
        line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"rules": True, "addon": str((place or {}).get("addon") or "")}))

    @staticmethod
    def _question(r, kind, others, title, text, buttons):
        return {"kind": "question", "key": f"rule-{r['rule']}", "title": title, "text": text, "rule": r["rule"], "question": kind, "with": others,
                "buttons": [{"face": f, "does": {"call": "rules.confirm", "args": {"rule": r["rule"], "answer": a}}} for f, a in buttons]}

    def _asked(self, rule, on):
        if on:
            with self._change(rule) as r:
                if r and on not in r["asked_on"]:
                    r["asked_on"].append(on)

    # ------------------------------------------------------------------------------------------------------- check
    def _next(self):
        """The rule whose check is next, or None; None too while one is running or its answer is being seen to."""
        rows = [r for r in self._all() if r["check"]]
        if any(r["check"]["state"] in ("running", "answered") for r in rows):
            return None
        rows = sorted((r for r in rows if r["check"]["state"] == "waiting"), key=lambda r: (r["check"]["at"], r["rule"]))
        return rows[0]["rule"] if rows else None

    def check(self, rule=None, done=None):
        """Duplicate, clash or new: one check at a time, each against every rule of its channel in use or waiting for you.
        Takes: rule (its number). Also Try again, and the check cut off by a stop.  Gives: {"queued": job} (None while another check is before it) /
        {"ok": False, "why"}.  Internal: done (the run's answer): {"verdict": "duplicate", "clash" or "new", "with": [rules], "why"}, or
        {"ok": False, "why"} for a failed one and {"already": state} for one seen to before."""
        if done is not None:
            return self._verdict(rule, done)
        with self._change(rule) as r:
            if r is None:
                return dict(GONE)
            if not r["check"] or r["check"]["state"] == "done":
                return {"ok": False, "why": "That rule has no check waiting."}
            r["check"].update(state="waiting", job=None, why="")
        with self._lock:
            first = self._next()
            if first is None:
                return {"queued": None}
            with self._change(first) as r:
                new, pressed = {**r, **(r["change"] or {})}, r["check"].get("pressed") or r["check"]["for"] == "edit"
                others = [o for o in self._all() if o["rule"] != first and o["channel"] == new["channel"] and (
                    o["state"] == "in_use" or (o["state"] == "refused" and not pressed) or
                    (o["state"] == "proposed" and (o["check"] or {}).get("state") == "done"))]
                r["check"].update(state="running", job=None, seen={str(o["rule"]): o["rev"] for o in others})
                who = r["check"]["for"]
        plain = ("rule", "channel", "when", "do", "because", "unless", "does", "categories")
        got = line(self.desk, "runner.once", lambda: self.desk.runner.once(
            brief="rule_check", asker={"call": f"rules.{who}", "args": {"rule": first}}, yours=bool(pressed), input={
                "the new or changed rule": {k: new[k] for k in plain},
                "all the others": [{**{k: o[k] for k in plain}, "state": o["state"].replace("_", " ")} for o in others]})) or {}
        job = got.get("queued")
        with self._change(first) as r:
            if r and r["check"] and r["check"]["state"] == "running" and r["check"]["job"] is None:
                r["check"].update({"job": job} if job is not None else {"state": "failed", "why": "The check could not be started."})
        if job is None:                                          # that rule fails, with its Try again card; the next waiting one goes on (review 11b L4)
            self._failed_card(first, "The check could not be started.")
            after = self._next()
            if after is not None and after != first:
                self.check(rule=after)
            return {"ok": False, "why": "The check could not be started."}
        return {"queued": job if first == _id(rule) else None}

    def _verdict(self, rule, done):
        got = self._answer_of(rule, done)
        if got.pop("unread", None):                              # the run itself went well, so the runner makes no note of it
            self._failed_card(_id(rule), got["why"])
        return got

    def _failed_card(self, rule, why):
        """A failed check's card, rule-check-<n> with Try again, at the top of the list (decision 55); for a rule asked in an add-on's section, its Try
        again is there instead (row 270)."""
        one = self._one(rule) or {}
        if one.get("place") and one.get("state") == "proposed":
            self._here(one["place"])
            return
        line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "problem", "key": f"rule-check-{rule}", "title": "A rule could not be checked", "text": why, "rule": rule, "top": True,
            "buttons": [{"face": "Try again", "does": {"call": "rules.check", "args": {"rule": rule}}}]}))

    def _answer_of(self, rule, done):
        with self._change(rule) as r:
            c = r and r["check"]
            if not c:
                return dict(GONE)
            if c["state"] == "answered" and c["job"] == done.get("job") and done.get("ok"):
                return {k: c[k] for k in ("verdict", "with", "why")}                  # handed on again: what came after it had failed
            if c["state"] not in ("running", "answered") or c["job"] not in (None, done.get("job")):
                return {"already": c["state"]}
            c["job"] = done.get("job")
            if not done.get("ok"):
                c.update(state="failed", why=done.get("why") or "The check failed.")
                return {"ok": False, "why": c["why"]}
            rows = done.get("rows") or [[f.strip() for f in x.split(" | ", 2)] for x in str(done.get("words") or "").splitlines() if x.strip()]
            row = next((x for x in rows if x and x[0].lower().strip(" .") in ("duplicate", "clash", "new")), None)
            named = [int(n) for n in re.findall(r"\d+", row[1])] if row and len(row) > 1 else []
            named = [n for n in named if str(n) in c["seen"]]
            if row is None or (row[0].lower().strip(" .") != "new" and not named):
                c.update(state="failed", why="The check's answer could not be read. Try again.")
                return {"ok": False, "why": c["why"], "unread": True}
            c.update(state="answered", verdict=row[0].lower().strip(" .") if named else "new", why=row[2] if len(row) > 2 else "", **{"with": named})
            return {k: c[k] for k in ("verdict", "with", "why")}

    def _settled(self, rule):
        with self._change(rule) as r:
            if r and r["check"] and r["check"]["state"] == "answered":
                r["check"]["state"] = "done"

    # ----------------------------------------------------------------------------------------------------- resolve
    def resolve(self, rule=None, verdict=None):
        """What a duplicate or a clash leads to.  Takes: rule, verdict (what rules.check answered).  Gives: {"joined": rule}, {"dropped": True} (a
        duplicate of one you refused), {"checking": True} (a rule it names has changed since: checked again), {"card": question card}, or {"new": True}."""
        r = self._one(rule)
        if r is None:
            return dict(GONE)
        others = [self._one(n) for n in verdict.get("with") or []]
        if any(o is None or o["rev"] != r["check"]["seen"].get(str(o["rule"])) for o in others):
            self.check(rule=r["rule"])
            return {"checking": True}
        what, edit = verdict.get("verdict"), r["check"]["for"] == "edit"
        if what == "clash":
            others = [o for o in others if o["state"] != "refused"]
        if what == "new" or not others:
            return {"new": True}
        if what == "duplicate" and not edit:
            return self._join(r, others[0])
        new = {**r, **(r["change"] or {})}
        text = "\n\n".join(([verdict["why"]] if verdict.get("why") else []) + ["The new one:\n" + _says(new)] +
                           [f"The old one (rule {o['rule']}):\n" + _says(o) for o in others])
        with self._change(rule) as r:
            q = r["question"] = self._question(r, "clash" if what == "clash" else "same", [o["rule"] for o in others],
                                               "Two rules clash" if what == "clash" else "Your change makes two rules the same", text,
                                               [("Keep the new one", "keep_new"), ("Keep the old one", "keep_old"), ("Change it", "change")])
            card, mine = r.get("card"), not r.get("kind_press") and (r["state"] == "proposed" or (r.get("by_press") and not edit))
            placed = r.get("place") if r["state"] == "proposed" else None
        if placed:                                               # row 270: the clash is answered in the add-on's section, on no card
            self._here(placed)
            return {"card": None, "here": placed}
        if mine and card is not None:                            # a helper's rule whose proposing card is open: the clash goes there (note 31)
            now = line(self.desk, "cards.record", lambda: self.desk.cards.record(card=card), default={}, raises=True) or {}
            if (now.get("card") or {}).get("status") not in (None, "closed"):
                got = line(self.desk, "cards.write", lambda: self.desk.cards.write(card=card, content=q, rule=rule), default={}, raises=True) or {}
                if got.get("received", got.get("ok")):
                    self._asked(rule, {"card": card, "own_card": False})
                    return {"card": card}
        got = line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={**q, "top": bool((self._one(rule) or {}).get("kind_press"))}),
                   default={}, raises=True) or {}
        self._asked(rule, {"card": got["card"], "own_card": True} if got.get("card") is not None else None)
        return {"card": got.get("card")}

    def _join(self, r, other):
        """A duplicate ends here: its counts go to the rule that was there, whose words, level and permission stay."""
        if other["state"] != "refused":
            with self._change(other["rule"]) as o:
                o["up"] += r["up"]
                o["down"] += r["down"]
                o["events"] += r["events"]
        self._delete(r["rule"])
        if other["state"] == "refused":
            said = f"No new rule: it is the same as rule {other['rule']}, which you refused."
        else:
            said = f"No new rule: rule {other['rule']} already does this" + (" and waits for your yes." if other["state"] == "proposed" else ".")
        if r.get("card") is not None:
            line(self.desk, "cards.note", lambda: self.desk.cards.note(card=r["card"], line=said))
        if other["state"] == "refused":
            return {"dropped": True}
        if other["state"] == "in_use":
            line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
        return {"joined": other["rule"]}

    # ----------------------------------------------------------------------------------------------------- confirm
    @_recorded(lambda a, out: f"confirmed: {a.get('answer')}")
    def confirm(self, rule=None, answer=None, text=None, categories=None, card=None):
        """Your answer on a proposed rule or a clash.  Takes: rule, answer (yes, no; on a clash keep_new, keep_old; change, with text and categories as in
        rules.propose, only what changes), card (the one the button is on).  Gives: {"state": in_use, off, proposed, refused or deleted, "rule"}, for change
        also {"queued": job}; or {"ok": False, "why"}. Pressed again it answers the state as it is."""
        rule, now = _id(rule), self._one(rule)
        if now is None:
            self._close_questions({"rule": rule, "asked_on": [{"card": card, "own_card": True}] if card is not None else []}, "That rule is no longer there")
            return dict(GONE)
        q, edit = now["question"], now["change"] is not None
        if not q:
            if now["state"] == "proposed":
                failed = (now["check"] or {}).get("state") == "failed"
                return {"ok": False, "why": "Its check failed. Press Try again first." if failed else "It is still being checked against your other rules."}
            return {"state": now["state"], "rule": rule}
        if answer == "change":
            got = self.edit(rule=rule, change={**({"text": text} if text else {}), **({"categories": categories} if categories else {})})
            if "queued" not in got:
                return got
            self._close_questions(now, "Being changed", card)
            return {"state": now["state"], "rule": rule, "queued": got["queued"]}
        clash = q["question"] != "new"
        if answer not in (("keep_new", "keep_old", "no") if clash else ("yes", "no")):
            return {"ok": False, "why": "Keep the new one, keep the old one, or change it." if clash else "Answer yes or no."}
        ended = []
        with self._change(rule) as r:
            if not r or not r["question"]:
                return {"state": r["state"], "rule": rule} if r else dict(GONE)        # the same press came twice
            r["question"], r["asked_on"], r["rev"] = None, [], r["rev"] + 1
            raise_it = answer in ("yes", "keep_new") and r["state"] == "proposed" and r.get("kind_press") and not edit
            if answer in ("yes", "keep_new"):
                if edit:
                    self._take_change(r)
                r["state"] = "off" if r["state"] == "off" else "in_use"
            elif edit:
                r["change"] = None
                if r["state"] == "proposed":
                    r["state"] = "refused"
            else:
                r["state"] = "deleted" if r["state"] in ("in_use", "off") else "refused"      # a press's rule already in use, on a clash (decision 105):
            state = r["state"]                                                               # deleted outright, never kept retired (decision 159)
        if state == "deleted":
            self._delete(rule)
            self._hide_entry(now, on=False)
            line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
        if answer == "keep_new":
            for n in q["with"]:
                with self._change(n) as o:
                    if o and o["state"] in ("in_use", "off", "proposed"):
                        ended.append(dict(o))
                        o.update(state="deleted" if o["state"] in ("in_use", "off") else "refused", question=None, asked_on=[], change=None, check=None, rev=o["rev"] + 1)
            for o in ended:
                if o["state"] in ("in_use", "off"):
                    self._delete(o["rule"])
                    self._hide_entry(o, on=False)
            if any(o["state"] in ("in_use", "off") for o in ended) and state != "in_use":
                line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
        if raise_it:                                             # This kind, by his own press: in use at level 2 (D57)
            self.set_level(rule=rule, level=2)
        if state == "in_use":
            line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
            if not raise_it:                                     # set_level has gone over the open cards (decision 109)
                self._on_open_cards(rule)
        self._close_questions(now, {"yes": "Your yes: the rule is in use", "keep_new": "You kept the new rule", "keep_old": "You kept the old rule",
                                    "no": "You said no to the rule"}[answer], card)
        for o in ended:
            self._close_questions(o, "You kept another rule in its place")
        if now.get("place"):                                     # row 270: its Approve and Cancel leave the add-on's section at once
            self._here(now["place"])
        return {"state": state, "rule": rule}

    def _close_questions(self, r, why, card=None):
        """Every question card asking about this rule closes; on a card about a message only the question goes."""
        on = list(r["asked_on"])
        if card is not None and str(card) not in {str(a["card"]) for a in on}:
            on.append({"card": card, "own_card": str(card) != str(r.get("card"))})
        for a in on:
            if a["own_card"]:
                line(self.desk, "cards.close", lambda: self.desk.cards.close(card=a["card"], reason=why, evidence="your press"))      # noqa: B023 - at once
            else:
                line(self.desk, "cards.note", lambda: self.desk.cards.note(card=a["card"], line=why + ".", rule=r["rule"]))           # noqa: B023
        # also the rule's own card wherever it was made (a closed card's question moved there), by its exact key (loop 5 L1)
        line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(key=f"rule-{r['rule']}", reason=why, evidence="your answer on this rule"))

    # ------------------------------------------------------------------------------------------- used, answered, vote
    @_recorded("used")
    def used(self, rule=None, card=None, message=None, action=None):
        """Records which rules a card or an action leaned on, once each.  Takes: rule, card; or message and action (its log entry).
        Gives: {"noted": True} / {"noted": False, "why"}."""
        with self._change(rule) as r:
            if r is None or r["state"] != "in_use":
                return {"noted": False, "why": "That rule is not in use."}
            if not any((u["card"], u["message"], u["action"]) == (card, message, action) for u in r["uses"]):
                r["uses"].append({"card": card, "message": message, "action": action, "time": _now(), "level": r["level"], "wrong": False, "counted": False})
        return {"noted": True}

    def answered(self, card=None, button=None, press=None):
        """Your press moves the rules its button names; a standard button only moves up a rule the card used whose action it does.
        Takes: card, button (as saved on the card, with follows and against; or a standard one's name), press {id}.
        Gives: {"moved": [{rule, strength}]}."""
        b = button if isinstance(button, dict) else {"kind": "standard", "name": button}
        follows, against = {_id(n) for n in b.get("follows") or []}, {_id(n) for n in b.get("against") or []}
        if b.get("kind") == "standard":
            does = BUTTON_DOES.get(b.get("name"))
            follows = {r["rule"] for r in self._all() if does and (r["does"] or {}).get("type") == does and (
                r["rule"] in follows or any(u["card"] is not None and str(u["card"]) == str(card) for u in r["uses"]))}
            against = set()
        moved = []
        for n in sorted((follows | against) - {0}):
            got = self.vote(rule=n, up=n not in against, why=f"You pressed {b.get('face') or b.get('name') or 'a button'}", card=card, press=press,
                            source="press")
            if got.get("saved"):
                moved.append({"rule": n, "strength": got["up"] - got["down"]})
                if n not in against:
                    self.earned(rule=n)
        return {"moved": moved}

    def vote(self, rule=None, up=None, why=None, card=None, press=None, source="helper"):
        """Moves a rule up or down; down at level 2 or 3 also steps it back one level. Never raises a level.
        Takes: rule, up (True or False), why, card, press {id} (one press counts once for a rule), source (press, helper or wrong).
        Gives: {"saved": True, "level", "up", "down"} / {"saved": False, "why"}."""
        pid = press.get("id") if isinstance(press, dict) else press
        with self._change(rule) as r:
            if r is None or r["state"] != "in_use":
                return {"saved": False, "why": "That rule is not in use."}
            if pid is not None and any(e["press"] == pid for e in r["events"]):
                return {"saved": False, "why": "That press has counted already."}
            r["events"].append({"time": _now(), "up": bool(up), "why": why, "card": card, "press": pid, "from": source})
            if up:
                r["up"] += 1
                if source == "press":
                    r["yes_row" if r["level"] == 1 else "good"] += 1
            else:
                r["down"] += 1
                r["level"] = max(1, r["level"] - 1)
                self._recount(r)
            return {"saved": True, "level": r["level"], "up": r["up"], "down": r["down"]}

    # ------------------------------------------------------------------------------------------------------ levels
    @_recorded(lambda a, out: "offered a level" if (out or {}).get("offered") else None)
    def earned(self, rule=None):
        """Has this rule earned the next level? If so you are asked, on a card. Level 1: 5 of your yeses in a row. Level 2: 10 good ones, your presses and
        its actions of before today not called wrong (the morning summary has listed those).
        Takes: rule.  Gives: {"offered": level, "card"} / {"offered": None}."""
        today = dt.date.today().isoformat()
        with self._change(rule) as r:
            if r is None or r["state"] != "in_use" or r["offered"] or r["level"] > 2 or (r["does"] or {}).get("type") not in MAY_ACT:
                return {"offered": None}
            if r["level"] == 2:
                for u in r["uses"]:
                    if u["message"] is not None and u["level"] == 2 and not u["wrong"] and not u["counted"] and u["time"] < today:
                        u["counted"] = True
                        r["good"] += 1
            if (r["yes_row"] < YES_IN_A_ROW) if r["level"] == 1 else (r["good"] < GOOD_ONES):
                return {"offered": None}
            level = r["offered"] = r["level"] + 1
            r = dict(r)
        does, text = r["does"], _says(r)
        permission = r["permission"] or ({"kind": "trash"} if does["type"] == "trash" else None)
        if does["type"] == "send" and not permission:
            permission = {"kind": "send", **{k: does.get(k) for k in ("what", "to", "subject", "words", "event")}}
        asks = does["type"] in NEEDS
        buttons = []
        if asks and _bad_permission(does, permission):
            text += "\nBefore it can send by itself it needs to whom and the exact words."
        else:
            if does["type"] == "send":
                text += f"\nIt would send ({permission['what']}) to {', '.join(_list(permission['to']))}, in exactly these words:\n" + \
                        (f"Subject: {permission['subject']}\n" if permission.get("subject") else "") + str(permission.get("words") or permission.get("event"))
            buttons.append({"face": "Yes", "does": {"call": "rules.set_level", "args": {
                "rule": r["rule"], "level": level, **({"permission": permission} if asks else {})}}})
        buttons.append({"face": "No", "does": {"call": "rules.set_level", "args": {"rule": r["rule"], "level": level - 1}}})
        got = line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "question", "key": f"rule-level-{r['rule']}", "title": "Let it act and tell you?" if level == 2 else "Let it act quietly?",
            "text": text, "rule": r["rule"], "question": "level", "with": [], "buttons": buttons}), default={}) or {}
        with self._change(rule) as r:
            if r:
                r["offer_card"] = got.get("card")
                if got.get("card") is None:
                    r["offered"] = None                       # asked again at the next one
        return {"offered": level if got.get("card") is not None else None, "card": got.get("card")}

    @_recorded("level set")
    def set_level(self, rule=None, level=None, permission=None):
        """Your press on a level; your no to an offer comes with the level it has, and its counts start over.
        Takes: rule, level (1 to 3), permission (as at the top of this file; none keeps the one it has, {} takes it away).
        Gives: {"saved": True, "level", "permission"} / {"saved": False, "why"}."""
        level = _id(level)
        with self._change(rule) as r:
            if r is None or r["state"] != "in_use":
                return {"saved": False, "why": "That rule is not in use."}
            kind = (r["does"] or {}).get("type")
            if level not in (1, 2, 3):
                return {"saved": False, "why": "A level is 1, 2 or 3."}
            if level > 1 and kind not in MAY_ACT:
                return {"saved": False, "why": {"unsubscribe": "An unsubscribe rule only suggests."}.get(
                    kind, "What this rule does is only ever suggested, so it stays at level 1.")}
            new = r["permission"] if permission is None else permission or None
            if new and (new is not r["permission"] or level > 1):
                why = _bad_permission(r["does"], new)
                if why:
                    return {"saved": False, "why": why}
            if level > 1 and kind in NEEDS and not new:
                return {"saved": False, "why": "It needs your permission to " + ("send: to whom, and the exact words." if kind == "send" else "trash.")}
            raised = level > r["level"]
            r["level"], r["permission"] = level, new
            self._recount(r)
            card, r["offer_card"] = r["offer_card"], None
        if card is not None:
            line(self.desk, "cards.close", lambda: self.desk.cards.close(card=card, reason=f"The rule is at level {level}", evidence="your press"))
        if raised:                                               # raised: it goes over the open cards again (decision 109)
            self._on_open_cards(rule)
        line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"rules": True}))
        return {"saved": True, "level": level, "permission": new}

    @_recorded("marked wrong")
    def wrong(self, rule=None, entry=None, action=None):
        """You called an action wrong: back to level 1, also when it cannot be undone.  Takes: rule, entry (the action's log entry; "action" is the same).
        Gives: {"level": 1, "undone": True, False or None (nothing to undo), "why"}."""
        entry = action if entry is None else entry
        with self._change(rule) as r:
            mine = [u for u in r["uses"] if entry is not None and str(u["action"]) == str(entry)] if r else []
            again = bool(mine) and all(u["wrong"] for u in mine)
            for u in mine:
                u["wrong"] = True
        if not again:
            self.vote(rule=rule, up=False, why="You called what it did wrong", source="wrong")
            with self._change(rule) as r:
                if r:
                    r["level"] = 1
                    self._recount(r)
        if entry is None:
            return {"level": 1, "undone": None, "why": "There is nothing to undo for it."}
        try:
            got = line(self.desk, "gate.undo", lambda: self.desk.gate.undo(entry=entry), default={"undone": False, "why": "It could not be undone."},
                       raises=True) or {}
        except Exception as e:  # noqa: BLE001 - the level has dropped all the same
            got = {"undone": False, "why": f"It could not be undone: {e}"}
        return {"level": 1, "undone": bool(got.get("undone")), "why": got.get("why") or ""}

    # -------------------------------------------------------------------------------------------------------- edit
    @_recorded(lambda a, out: _edit_words(a))
    def edit(self, rule=None, change=None, done=None):
        """Your edits and deletions from the Rule book, and your wording for change it.  Takes: rule, change: {"text", "categories"} (as in rules.propose;
        only what changes), {"delete": True} (gone from the system outright), {"name": words} (its name only, no check), {"on": True or False} (switched on
        or off; an off rule is kept but never used), {"keep": True} (a marked rule stays, not asked again), or
        {"drop_check": True} (the card of its failed check was closed).  Gives: {"queued": job}, {"deleted": True}, {"named": name}, {"state": in_use or off}, {"kept": True}, {"dropped": True or
        False}, or {"ok": False, "why"}.  Internal: done (the check's answer): {"saved": True} or rules.resolve's answer."""
        if done is not None:
            return self._edited(rule, done)
        change = change if isinstance(change, dict) else {}
        if change.get("delete"):
            r = self._one(rule)
            self._delete(rule)
            if r and r["state"] in ("in_use", "off"):
                self._hide_entry(r, on=False)
                line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
            return {"deleted": True}
        if "name" in change and not (change.get("text") or change.get("categories")):
            with self._change(rule) as r:
                if r is None:
                    return dict(GONE)
                r["name"], r["rev"] = _text({"name": change["name"]})["name"], r["rev"] + 1
                if r["change"]:
                    r["change"]["name"] = r["name"]
                return {"named": r["name"]}
        if "on" in change:
            with self._change(rule) as r:
                if r is None:
                    return dict(GONE)
                if r["state"] not in ("in_use", "off"):
                    return {"ok": False, "why": "Only a rule in use can be switched on or off."}
                was, r["state"], r["rev"] = r["state"], ("in_use" if change["on"] else "off"), r["rev"] + 1
                state, now = r["state"], dict(r)
            if state != was:
                self._hide_entry(now, on=state == "in_use")              # its own hide entry goes off and comes back with it
            line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
            if state == "in_use":
                self._on_open_cards(rule)
            return {"state": state}
        with self._change(rule) as r:
            if r is None:
                return dict(GONE)
            if change.get("keep"):
                r["drop_kept"] = True
                return {"kept": True}
            if change.get("drop_check"):
                if (r["check"] or {}).get("state") != "failed":
                    return {"dropped": False}
                gone = r["check"]["for"] == "propose" or r["state"] == "proposed"
                r["check"] = r["change"] = None
            else:
                gone = None
                if r["state"] == "refused":
                    return {"ok": False, "why": "You refused this rule. Make a rule on a card asks for it again."}
                if not (change.get("text") or change.get("categories")):
                    return {"ok": False, "why": "Say what it should be changed to."}
                base = {**r, **(r["change"] or {})}
                new = {**{k: base[k] for k in ("when", "do", "because", "unless", "does", "categories", "channel")}, "name": base.get("name") or "",
                       **_text(change.get("text")), **({"name": _text({"name": change["name"]})["name"]} if "name" in change else {})}
                if isinstance(change.get("categories"), dict):
                    c, channel = _categories({**new["categories"], **change["categories"]}, new["channel"])
                    new.update(categories=c, channel=channel)
                why = _bad(new)
                if why:
                    return {"ok": False, "why": why}
                r["change"], r["question"] = new, None
                r["kind_press"] = False                          # reworded: its words go in use at level 1 (D57, row 25)
                r["check"] = {"for": "edit", "state": "waiting", "at": _now(), "job": None, "why": "", "pressed": True}
        if gone is not None:
            if gone:
                self._delete(rule)
            return {"dropped": True}
        return self.check(rule=rule)

    @staticmethod
    def _take_change(r):
        """The new wording comes into use: level 1, no permission to send or trash, its counts over (D57). A rule waiting for your yes keeps
        waiting (decision 182)."""
        r.update(r["change"])
        r.update(change=None, level=1, permission=None, state=r["state"] if r["state"] in ("off", "proposed") else "in_use")
        Rules._recount(r)

    def _edited(self, rule, done):
        got = self.check(rule=rule, done=done)
        out = got
        if got.get("verdict"):
            if got["verdict"] != "new":
                got = self.resolve(rule=rule, verdict=got)
                out = got
            if got.get("new") or got.get("verdict") == "new":
                with self._change(rule) as r:
                    waits = bool(r) and r["state"] == "proposed"
                    if r and r["change"]:
                        self._take_change(r)
                        r["rev"] += 1
                if waits:                                        # new words on a rule waiting for your yes: asked again, never in use without it (decision 182)
                    self._ask(rule, again=True)
                else:
                    line(self.desk, "sort.add_hide", lambda: self.desk.sort.add_hide(retag=True))
                    self._on_open_cards(rule)                    # its new words go over the open cards (decision 109)
                out = {"saved": True}
            if not out.get("checking"):
                self._settled(rule)
        after = self._next()
        if after:
            self.check(rule=after)
        return out

    # ----------------------------------------------------------------------------------------------------- permits
    def permits(self, rule=None, action=None):
        """Does this rule's level and permission cover this exact action? No whenever it cannot tell.
        Takes: rule, action {type, items [{mailbox, message_id, date}], folder}; or for a send {type: "send", kind, to, cc, bcc, guests, conversation,
        subject, words, event, files, answers (the email it answers)}.  Gives: {"permits": True or False, "why"}."""
        try:
            why = self._refuses(self._one(rule), action or {})
        except Exception as e:  # noqa: BLE001 - when it cannot tell, no
            self.desk.log.error("rules.permits failed: %s: %s", type(e).__name__, e)
            why = "it could not be checked"
        return {"permits": not why, "why": why}

    def _refuses(self, r, a):
        kind = a.get("type")
        if r is None or r["state"] != "in_use":
            return "the rule is not in use"
        if kind == "unsubscribe":                                # a rule may archive: it can be undone (row 304)
            return "no rule may unsubscribe"
        if r["level"] < 2:
            return "the rule is at level 1: it only suggests"
        if kind not in MAY_ACT or (r["does"] or {}).get("type") != kind:
            return "that is not what the rule does"
        if kind == "send":
            return self._refuses_send(r, a)
        if kind == "move" and (not a.get("folder") or a["folder"] != r["does"].get("folder")):
            return "the rule names another folder"
        if kind == "trash" and (r["permission"] or {}).get("kind") != "trash":
            return "the rule has no permission to trash"
        return self._not_for(r, a.get("items"))

    def _not_for(self, r, items):
        """Why one of these messages does not fit the rule's categories, or ""."""
        if not items:
            return "no message is named"
        for i in items:
            got = self.desk.store.get(mailbox=i["mailbox"], message_id=i["message_id"])
            if not got:
                return "the message is not in the assistant's store"
            for m in got:
                who, subject, c = _who(m["from_key"]), _plain(m["subject"]), r["categories"]
                if (c["senders"] or c["domains"]) and not who or c["subjects"] and not subject or \
                        not _fits(r, who, _domain(who) if "@" in who else "", subject, m["channel"]):
                    return "the message does not fit the rule"
        return ""

    def _refuses_send(self, r, a):
        p, what = r["permission"] or {}, a.get("kind")
        if p.get("kind") != "send" or what != p.get("what") or _bad_permission(r["does"], p):
            return "the rule has no permission to send this"
        to = {_who(x) for x in [*_list(a.get("to")), *_list(a.get("cc")), *_list(a.get("bcc")), *_list(a.get("guests"))]}
        if a.get("conversation"):
            to = {str(a["conversation"]).lower()}
        if not to or not to <= {_who(x) for x in _list(p["to"])}:
            return "it would reach someone the rule's permission does not name"
        if a.get("files"):
            return "the rule's permission names no files"
        if what == "event":
            mine, its = ({k: v for k, v in (e or {}).items() if k != "id" and v} for e in (p.get("event"), a.get("event")))
            return "" if mine and mine == its else "the event is not the one saved with the rule"
        if str(a.get("words") or "").strip() != p["words"].strip():
            return "its words are not the ones saved with the rule"
        answers = what in ("reply", "reply_all", "forward")
        if (a.get("subject") or "") != (p.get("subject") or "") and (p.get("subject") or not answers):
            return "its subject is not the one saved with the rule"
        return self._not_for(r, [a["answers"]] if a.get("answers") else None) if answers else ""


def _bad_permission(does, p):
    """Why this permission does not do for what the rule does, or ""."""
    kind = (does or {}).get("type")
    if not isinstance(p, dict) or kind not in NEEDS or p.get("kind") != kind:
        return "That permission is not for what this rule does."
    if kind == "send":
        if p.get("what") not in ("email", "reply", "reply_all", "forward", "text", "event"):
            return "Say what it may send: an email, a reply, a forward, a text or an event."
        if not _list(p.get("to")):
            return "Say to whom it may send."
        if not (p.get("event") if p["what"] == "event" else str(p.get("words") or "").strip()):
            return "The exact words it will send are missing."
    return ""
