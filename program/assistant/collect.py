"""Collector (map part "collect"): brings mail in, with no AI. Every mailbox in Thunderbird through mailsvc.fetch_new; what the desk does not hold yet is
stored, indexed, and then handed to the cards or the sorter; changes made elsewhere are put right in the store and the index.

State kept here, in collect_state.json in the data folder: each mailbox's start (also saved once in the store, as the map says, and read back from there if
this file is lost) and the point fetch_new gave last time (with none, the next look goes back to the mailbox's start, 2 days at least and 14 at most), the
mailboxes with a problem card already open, and the mailboxes today's 30-day compare has not reached yet, or got no whole list of.
What is still to be handed to a card or the sorter is kept by the store with each message (hand_on), not here, so a stop never loses it.
"""
import datetime as dt
import hashlib
import json
import os
import threading
import time

from assistant.index import DAY, _bare, _ms, line

_ABSENT = object()
LAST_DATE = 32503680000000              # the year 3000: past it a date is not one the store can keep
START_CHANNEL = "addition:collect"      # the store record that holds a mailbox's start
WEEK_S = 7 * 86400


def _id_of(x):
    """A mail's id. One without a Message-ID gets one made from its sender, date and subject: the add-on's own number for it changes when
    Thunderbird restarts, and it would be taken for new mail again."""
    mid = _bare(x.get("message_id"))
    if mid or not (x.get("date") or x.get("subject") or x.get("from")):
        return mid or _bare(x.get("key"))
    return "none-" + hashlib.sha1(json.dumps([x.get("from"), x.get("date"), x.get("subject")], default=str).encode()).hexdigest()


def _thread_of(x):
    """A mail's thread: the first Message-ID of its reference lines, else its in-reply-to, else its own."""
    for key in ("references", "in_reply_to"):
        ids = [i.strip("<>") for i in str(x.get(key) or "").replace("<", " <").split() if i.strip("<>")]
        if ids:
            return ids[0]
    return _id_of(x)


def _addrs(v):
    return [v] if isinstance(v, str) and v else list(v or [])



def _path(f):
    return str(f.get("path") if isinstance(f, dict) else f)


def _in_inbox(x):
    """Is a copy of this email in the Inbox (by the add-on's role, or Thunderbird's own name for it)?"""
    for f in x.get("folders") or []:
        path, role = (f.get("path"), f.get("role")) if isinstance(f, dict) else (f, None)
        if str(role or "").lower() == "inbox" or str(path or "").strip("/").upper() == "INBOX":
            return True
    return False

class Collect:
    def __init__(self, desk, now=None):
        self.desk = desk
        self._now = now or time.time
        self._look = threading.Lock()          # one look at a time
        self._halt = threading.Event()         # the desk is stopping: a look ends after the mailbox it is at
        self._file = os.path.join(desk.data_dir, "collect_state.json")
        self._st = {"starts": {}, "points": {}, "down": [], "not_stored": [], "not_whole": {}, "month": {"day": None, "left": []}, "shown": {}, "newly": {}}
        self._shown = {}                       # mailbox -> the folder paths Thunderbird showed at this look
        try:
            with open(self._file, encoding="utf-8") as f:
                self._st.update(json.load(f))
        except (OSError, ValueError):
            pass

    # ------------------------------------------------------------------------------------------------ the looks
    def check_new(self):
        """The look every 15 minutes. Every mailbox: what is new, sent mail included, and changes made anywhere. New mail is stored and indexed;
        during first run (setup not finished) that is all, nothing is sorted. An own message whose Message-ID matches a hand-over is never added to a
        card or sorted here: a send still running is left to gate.send, one not known goes to gate.check_sent, one finished is only marked. Then a
        refresh is started (not waited for) and the address-book copy is brought up to date. Mail stored before a stop, or whose handing on failed,
        is handed on here too. One mailbox, or one email, that fails never stops the others.
        Takes: nothing. Gives: the store ids of the new messages (a list)."""
        if not self._look.acquire(blocking=False):
            self.desk.log.info("collect.check_new: a look is already running")
            return []
        try:
            self._looking(True)
            first = self._first_run()
            boxes = self._boxes()
            fresh, reached = [], []
            for mailbox in boxes:
                if self._halt.is_set():
                    break
                try:
                    start, shown, before = self._start_of(mailbox), self._shown.get(mailbox), self._st["shown"].get(mailbox)
                    if start is None or (shown is not None and shown != before):
                        got = self.add_mailbox(mailbox=mailbox, folders=shown)       # decision 172: the folders that count, for the index
                        start = got["start"]
                        if shown is not None and before is not None:              # the first record of a mailbox's folders is what it showed till now
                            seen = int(self._now() * 1000)                    # each folder new to it, with when it was first shown
                            self._st["newly"][mailbox] = {**{p: seen for p in set(shown) - set(before)}, **self._newly(mailbox)}   # the older list form made a dict first
                        if shown is not None and got.get("indexed"):              # kept only once the index has them, so a failure is handed again
                            self._st["shown"][mailbox] = shown
                    point = self._st["points"].get(mailbox)
                    got = line(self.desk, "mailsvc.fetch_new", lambda: self.desk.mailsvc.fetch_new(mailbox=mailbox, point=point, days=self._days(point, start),
                                                                                                    start=start), raises=True)
                    if got is None:
                        continue
                    ids, failed = self._take_in(mailbox, got.get("messages") or [], got.get("changes") or [], newly=self._newly(mailbox))
                except Exception as e:  # noqa: BLE001 - one mailbox that fails must not stop the others; its point stays, so nothing is passed over
                    self._unreachable(mailbox, e)
                    continue
                fresh += ids
                self._not_stored(mailbox, len(failed))
                point = got.get("point")
                if failed and isinstance(point, dict) and isinstance(point.get("snap"), dict):
                    point = dict(point, snap={k: v for k, v in point["snap"].items() if k not in failed})      # offered again at the next look
                self._st["points"][mailbox] = point               # only after it is stored and indexed
                self._reached(mailbox)
                reached.append(mailbox)
            self._not_whole()
            if reached:
                line(self.desk, "mailsvc.refresh", lambda: self.desk.mailsvc.refresh(mailboxes=reached))
            line(self.desk, "contacts.copy", lambda: self.desk.contacts.copy())
            self._save()
            self._route(fresh, first)
            if not first and not self._halt.is_set():          # people he interacts with become contacts; during first run nothing is judged yet
                line(self.desk, "contacts.fill", lambda: self.desk.contacts.fill())
            return fresh
        finally:
            self._looking(False)
            self._look.release()

    def check_month(self):
        """Once a day, in the background lane: a full compare of the last 30 days. Mail the looks missed is taken in (as in check_new); for mail
        already held, read, flag and folder are put right in the store and the index, and what the mailbox no longer has in a folder that counts
        (deleted or moved out elsewhere) leaves the index and is marked gone in the store. Mail dated before the mailbox's start is compared too, but
        never taken in. The saved points are left as they are. The same hand-over rules as check_new. With checking off it does nothing. A mailbox it
        could not reach is in not_reached: called again the same day, it does only those. So is one whose list did not come whole, or came empty while
        the desk holds mail of it: nothing of it is marked gone, and the next look makes a problem card that says so.
        Takes: nothing. Gives: {"checked": how many held messages were compared and put right, "missed": store ids of mail taken in,
        "not_reached": [mailboxes still to compare]}."""
        day = dt.date.fromtimestamp(self._now()).isoformat()
        left = self._st["month"]["left"] if self._st["month"]["day"] == day else []
        boxes = [m for m in sorted(self._st["starts"]) if not left or m in left]        # the desk's own mailboxes: the ones check_new has started
        if not line(self.desk, "settings.get", lambda: self.desk.settings.get("checking"), True):
            return {"checked": 0, "missed": [], "not_reached": boxes, "why": "checking is off"}
        if not self._look.acquire(blocking=False):
            self.desk.log.info("collect.check_month: a look is already running")
            return {"checked": 0, "missed": [], "not_reached": boxes, "why": "a look is running"}
        try:
            first = self._first_run()
            fresh, checked, missing = [], 0, []
            for mailbox in boxes:
                if self._halt.is_set():
                    missing.append(mailbox)
                    continue
                began = int(self._now() * 1000)
                try:
                    got = line(self.desk, "mailsvc.fetch_new", lambda: self.desk.mailsvc.fetch_new(mailbox=mailbox, point=None, days=30, start=None),
                               raises=True)
                    if got is None:
                        raise RuntimeError("no answer")
                    msgs = got.get("messages") or []
                    ids, _ = self._take_in(mailbox, msgs, [], start=self._st["starts"][mailbox])
                    if got.get("partial") or not self._gone(mailbox, msgs, began):
                        self.desk.log.warning("collect.check_month: no whole list of %s; nothing marked gone", mailbox)
                        self._st["not_whole"].setdefault(mailbox, False)          # the next look makes the problem card
                        missing.append(mailbox)
                        fresh += ids
                        continue
                    self._st["not_whole"].pop(mailbox, None)
                except Exception as e:  # noqa: BLE001 - the 15-minute look makes the problem card; here it is only logged
                    self.desk.log.error("collect.check_month: %s not compared: %s: %s", mailbox, type(e).__name__, e)
                    missing.append(mailbox)
                    continue
                fresh += ids
                checked += len(msgs) - len(ids)
            self._st["month"] = {"day": day, "left": missing}
            self._save()
            self._route(fresh, first)
            return {"checked": checked, "missed": fresh, "not_reached": missing}
        finally:
            self._look.release()

    def add_mailbox(self, mailbox, start=None, folders=None):
        """A mailbox new to the desk starts from now, so no backlog is sorted into cards; on the first run (setup not finished) it starts a week back,
        so the past week is sorted once. The search index then works back through its older mail. A mailbox already started keeps its start, read back
        from the store when the state file is lost. folders: the folder paths Thunderbird shows for it, handed to the index, which reads all of the
        mailbox's back mail again when one is new to it (decision 172); the look hands them on whenever they change.
        Takes: mailbox (address), start (ms; none = as above), folders (optional). Gives: {"mailbox", "start" (ms), "new": bool, "indexed": bool (the index took it)}."""
        mailbox = str(mailbox).lower()
        have = self._start_of(mailbox)
        if have is None:
            start = int(start if start is not None else (self._now() - (WEEK_S if self._first_run() else 0)) * 1000)
            got = line(self.desk, "store.save", lambda: self.desk.store.save(messages=[{
                "channel": START_CHANNEL, "mailbox": mailbox, "message_id": "start", "thread": "start:" + mailbox, "date": start, "direction": "out",
                "subject": "start point", "body": str(start), "state": "handled"}])) or {}
            kept = next(iter((got.get("held") or {}).values()), "")          # saved before: the store says which start
            if str(kept).isdigit():
                have = start = int(kept)
            self._st["starts"][mailbox] = start
            self._save()
        built = line(self.desk, "index.build", lambda: self.desk.index.build(mailboxes=[mailbox], **({"folders": {mailbox: list(folders)}} if folders is not None else {})))
        return {"indexed": built is not None, "mailbox": mailbox, "start": have if have is not None else start, "new": have is None}

    # ---------------------------------------------------------------------------------------------------- inside
    def _stop(self):
        """The desk stops: a look still running ends after the mailbox it is at (the server's stop)."""
        self._halt.set()

    def _looking(self, on):
        """Tells the index that a look begins or has ended, so its fill gives way while the look is asking the add-on too."""
        line(self.desk, "index.add", lambda: self.desk.index.add(changes={"type": "look", "on": on}))

    def _days(self, point, start):
        """How far back a look asks: 2 days; with no saved point (a first look) back to the mailbox's start, 14 days at most (the daily compare
        takes in what is older)."""
        return 2 if point else min(14, max(2, -(-(int(self._now() * 1000) - start) // DAY)))

    def _not_whole(self):
        """One problem card while a mailbox's 30-day list does not come whole."""
        for mailbox in [m for m, told in self._st["not_whole"].items() if not told]:
            if line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
                    "kind": "problem", "key": "mail-list-not-whole:" + mailbox, "title": "The daily compare of %s is not done" % mailbox,
                    "text": "Thunderbird gave no whole list of the last 30 days of mail in %s. Nothing was marked as gone. The assistant asks again." % mailbox}),
                    default=_ABSENT) is not _ABSENT:
                self._st["not_whole"][mailbox] = True

    def _gone(self, mailbox, msgs, began):
        """What the store and the index hold of the last 30 days and the mailbox no longer lists. The first and the last hour are left out: there a
        message may be just outside the list, or sent by the desk a moment ago and not in Sent yet. False when the list is empty and the desk holds
        mail there: then nothing is marked."""
        since, until = began - 30 * DAY + 3_600_000, began - 3_600_000
        line(self.desk, "index.add", lambda: self.desk.index.add(changes={"type": "here", "mailbox": mailbox, "since": since, "until": until, "items": msgs}),
             raises=True)
        got = line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=[{"message_id": _id_of(x)} for x in msgs], state="here", mailbox=mailbox,
                                                                         since=since, until=until), raises=True)
        return not (got or {}).get("held")

    def _first_run(self):
        return not line(self.desk, "settings.get", lambda: self.desk.settings.get("setup_finished"), "")

    def _boxes(self):
        got = line(self.desk, "mailsvc.accounts", lambda: self.desk.mailsvc.accounts()) or {}
        boxes = [b for b in got.get("mailboxes") or [] if b.get("mailbox")]
        self._shown = {str(b["mailbox"]).lower(): sorted({str(f.get("path") if isinstance(f, dict) else f) for f in b["folders"]
                                                          if f and not (isinstance(f, dict) and f.get("counts") is False)})   # only folders that count
                       for b in boxes if isinstance(b.get("folders"), list) and b["folders"]}
        return [str(b["mailbox"]).lower() for b in boxes]

    def _start_of(self, mailbox):
        return self._st["starts"].get(mailbox)

    def _hand_overs(self):
        """Message-ID -> the gate's record, for every hand-over of an email that is running, not known, or finished."""
        got = line(self.desk, "gate.drafts", lambda: self.desk.gate.drafts()) or {}
        out = {}
        for r in (got.get("handovers") or []) + (got.get("drafts") or []):
            mid = _bare(r.get("message_id"))
            if mid and (r.get("time") or r.get("state") in ("sending", "not_known")):
                out[mid] = r
        return out

    def _store_msg(self, mailbox, x, mid, state=None, filed=False):
        paths = [f.get("path") if isinstance(f, dict) else f for f in x.get("folders") or []]
        m = {"channel": "email", "mailbox": mailbox, "message_id": mid, "thread": _thread_of(x), "folder": paths[0] if paths else "",
             "hand_on": state is None, "date": x.get("date"), "direction": "out" if x.get("sent") else "in", "from_key": x.get("from"),
             "to_keys": _addrs(x.get("to")) + _addrs(x.get("cc")), "subject": x.get("subject"), "body": x.get("words") or "",
             "in_reply_to": x.get("in_reply_to"), "refs": x.get("references"), "list_unsubscribe": x.get("list_unsubscribe"),
             "list_unsubscribe_post": x.get("list_unsubscribe_post")}
        if state:
            m["state"] = state
        if filed:
            m["filed"] = True                                    # kept as filed: never stands in for a copy handed on elsewhere
        return m

    def _newly(self, mailbox):
        """The folders of a mailbox first shown in the last 30 days, with when (ms); older marks are dropped. A list kept by 0.1.32's first build
        (paths only) counts as shown now."""
        now, kept = int(self._now() * 1000), self._st["newly"].get(mailbox) or {}
        if isinstance(kept, list):
            kept = {p: now for p in kept}
        kept = {p: t for p, t in kept.items() if now - t < 30 * DAY}
        if kept:
            self._st["newly"][mailbox] = kept
        else:
            self._st["newly"].pop(mailbox, None)
        return kept

    def _take_in(self, mailbox, messages, changes, start=None, newly=None):
        """Stores and indexes what the desk does not hold, puts right what changed. Gives (the store ids of the new messages, an own message matched
        to a hand-over not among them; the keys of messages that could not be stored). With start (the 30-day compare) the held messages' read, flag
        and folder are put right from the messages themselves, and those dated before start are not taken into the store."""
        hand = self._hand_overs() if any(x.get("sent") for x in messages) else {}
        fresh, seen, failed, now, filed = [], set(), set(), int(self._now() * 1000), 0
        marks = {"read": [], "unread": [], "flagged": [], "unflagged": [], "back": []}
        folders = {}
        index_msgs = []
        for x in messages:
            mid = _id_of(x)
            if not mid or mid in seen:
                continue
            seen.add(mid)
            when = _ms(x.get("date"))
            if when is None or not 0 <= when < LAST_DATE:
                x = dict(x, date=now)                           # no date that can be read: it counts as come now, and is not lost
                when = now
            ident = {"mailbox": mailbox, "message_id": mid, "channel": "email"}
            h = hand.get(mid) if x.get("sent") else None
            if h is not None and h.get("state") == "sending":
                continue                                        # left to gate.send
            if h is not None and h.get("state") == "not_known":
                line(self.desk, "gate.check_sent", lambda: self.desk.gate.check_sent(message_id=mid, mailbox=mailbox))
            got = {}
            # decision 172: mail the daily compare finds that was never in the Inbox (filed by hand, a rule or the server, or in a folder Thunderbird
            # did not show before) is kept and searchable, never a card
            # and so is mail a look finds outside the Inbox in a folder Thunderbird showed for the first time, dated before it was first shown: it was
            # there already, and Thunderbird may fill the folder only looks later (newly: {path: when first shown}, kept for the 30-day span)
            before = any(when < (newly or {}).get(_path(f), 0) for f in x.get("folders") or [])
            away = (start is not None or before) and h is None and not x.get("sent") and bool(x.get("folders")) and not _in_inbox(x)
            if start is None or when >= start:
                got = line(self.desk, "store.save", lambda: self.desk.store.save(messages=[self._store_msg(
                    mailbox, x, mid, "sorted" if h is not None else "handled" if away else None, filed=away and h is None)]))
                if got is None:
                    failed.add(x.get("key"))                    # only this one; it is offered again
                    continue
            index_msgs.append(dict(x, mailbox=mailbox))
            if got.get("new"):
                if away:
                    filed += 1
                elif h is None:
                    fresh.append(got["new"][0])
                continue
            if h is not None:
                line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=[ident], state="sorted"))      # already finished: only marked
            if start is None:
                marks["back"].append(ident)                     # known and listed again: no longer gone
            else:
                marks["read" if x.get("read") else "unread"].append(ident)
                marks["flagged" if x.get("flagged") else "unflagged"].append(ident)
                paths = [f.get("path") if isinstance(f, dict) else f for f in x.get("folders") or []]
                if paths:
                    folders.setdefault(paths[0], []).append(ident)
        for ch in changes:
            key = _bare(ch.get("key"))
            ident = {"mailbox": mailbox, "message_id": key, "channel": "email"}
            if ch.get("gone"):
                marks.setdefault("gone", []).append(ident)
                index_msgs.append({"mailbox": mailbox, "message_id": key, "gone": True})
                continue
            upd = {"mailbox": mailbox, "message_id": key}
            if "read" in ch:
                marks["read" if ch["read"] else "unread"].append(ident)
                upd["read"] = bool(ch["read"])
            if "flagged" in ch:
                marks["flagged" if ch["flagged"] else "unflagged"].append(ident)
                upd["flagged"] = bool(ch["flagged"])
            if "folders" in ch:
                upd["folders"] = list(ch["folders"] or [])
                if ch["folders"]:
                    folders.setdefault(ch["folders"][0], []).append(ident)
            index_msgs.append(upd)
        for state, ids in marks.items():
            if ids:
                line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=ids, state=state))
        for path, ids in folders.items():
            line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=ids, state="folder", folder=path))
        if index_msgs:
            line(self.desk, "index.add", lambda: self.desk.index.add(messages=index_msgs), raises=True)
        if failed:
            self.desk.log.error("collect: %d emails of %s could not be stored; they are offered again", len(failed), mailbox)
        if filed:
            self.desk.log.info("collect: %d filed emails of %s taken in, kept with no card", filed, mailbox)
        return fresh, failed

    def _route(self, fresh, first):
        """What the store has to hand on (stored now, or left by a stop or a failure) goes to the card of its thread when it is open or waiting, else
        to the sorter; a message stays on the store's list until that worked. During first run nothing is handed on: the first run sorts it."""
        left = (line(self.desk, "store.save", lambda: self.desk.store.save(messages=[])) or {}).get("left") or []
        old = [m for m in left if m["id"] not in fresh]
        if old:                                                  # left by a stop: perhaps not indexed either
            line(self.desk, "index.add", lambda: self.desk.index.add(messages=[dict(m, if_missing=True, read=m["is_read"]) for m in old if not m["gone"]]))
        if self._halt.is_set():
            return
        rest = [] if first else [m["id"] for m in left]
        for m in left if not first else []:
            joined = line(self.desk, "cards.add_message", lambda: self.desk.cards.add_message(thread=m["thread"], message=m["id"]))
            if isinstance(joined, dict) and joined.get("added"):
                rest.remove(m["id"])
                line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=[m["id"]], state="handed"))
        if rest and line(self.desk, "sort.new_mail", lambda: self.desk.sort.new_mail(ids=rest), default=_ABSENT) is _ABSENT:
            return                                               # not built, or it failed: handed on at the next look
        done = [m["id"] for m in left] if first else rest
        if done:
            line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=done, state="handed"))

    def _not_stored(self, mailbox, n):
        """One problem card while some email of a mailbox cannot be stored."""
        if not n and mailbox in self._st["not_stored"]:
            self._st["not_stored"].remove(mailbox)
        if n and mailbox not in self._st["not_stored"] and line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
                "kind": "problem", "key": "mail-not-stored:" + mailbox, "title": "An email in %s could not be taken in" % mailbox,
                "text": "The assistant could not store %d of the new emails in %s. They are in Thunderbird. It tries again at every look." % (n, mailbox)}),
                default=_ABSENT) is not _ABSENT:
            self._st["not_stored"].append(mailbox)

    def _unreachable(self, mailbox, err):
        self.desk.log.error("collect: %s cannot be reached: %s: %s", mailbox, type(err).__name__, err)
        if mailbox in self._st["down"]:
            return
        why = str(err).strip()[:200] or "no answer"
        card = line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "problem", "key": "mailbox-unreachable:" + mailbox, "title": "Mail from %s cannot be reached" % mailbox,
            "text": "The assistant could not look at the mailbox %s: %s. It tries again at every look, and says nothing more until it works." % (mailbox, why)}),
            default=_ABSENT)
        if card is not _ABSENT:
            self._st["down"].append(mailbox)
            self._save()

    def _reached(self, mailbox):
        if mailbox in self._st["down"]:
            self._st["down"].remove(mailbox)

    def _save(self):
        tmp = self._file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._st, f)
        os.replace(tmp, self._file)
