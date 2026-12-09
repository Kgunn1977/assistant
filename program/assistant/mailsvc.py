"""Mail add-on (map part `mailsvc`): the desk's side of the link to its own Thunderbird add-on.

The add-on (New desk\\addon, desk-ops.js) keeps two standing requests open to the desk's one server, one for the page lane and one for the background
lane; the desk answers them with the requests it wants done, and the add-on posts each answer on its own, in any order. Every request carries the link's
token. In the add-on, at most 3 page and 2 background requests run at once per mailbox, and a page request never waits behind a background one; a cancel
travels on the page lane (P21). The protocol is link_server.py's Link from TB test kit 4, made permanent.

Mounting (for assistant\\web.py): `Mailsvc.routes()` returns {path: handler}. Each handler takes one request as a dict
    {"method": "POST" or "OPTIONS", "path": str, "headers": {name: value, any case}, "body": bytes}
and returns {"status": int, "headers": {name: value}, "body": bytes}. A poll handler holds its request open up to 25 seconds, so the server must answer
requests on threads (ThreadingHTTPServer). The handlers themselves refuse anything whose Host is not 127.0.0.1:<port>, anything sent by a web page
(an Origin that is not moz-extension://) and anything without the link's token; web.py must also refuse these paths on the public name.

Mailboxes are named by their address (the first identity of the Thunderbird account), lower case. A message is named by mailbox, Message-ID (without
angle brackets) and date in milliseconds.
"""
import hmac
import json
import re
import threading
import time
from concurrent.futures import Future, TimeoutError as FutTimeout

from assistant.gate import is_gate_key

PREFIX = "/addon"
DOOR_PORT = 48792            # the add-on's read-only door; written into the add-on's config by tools\make_addon.py
HOLD_S = 25                  # a standing request is held this long
LINKED_S = 60                # no poll for this long: the add-on is not linked
PICKUP_S = 30                # a send the add-on has not taken by then is withdrawn
ENDINGS = ("sent", "not sent", "not known")


READ_OPS = {"accounts", "fetch_new", "fetch_range", "search", "read", "attachment", "cal_calendars", "cal_events",
            "contacts_all", "contacts_search", "version", "ping", "refresh"}     # any other op sends or changes


class MailError(RuntimeError):
    """The add-on is not linked, did not answer in time, or answered with an error. The text says which, in plain words."""


class MailNotLinked(MailError):
    """Nothing was handed over: the add-on is not linked."""


class MailNoAnswer(MailError):
    """The request was handed over and no answer came (time ran out, or the add-on restarted)."""


class _Gone(Exception):
    pass


def _not_taken(why):
    """The answer of a request the add-on never took: nothing was sent, saved or removed."""
    return {"ending": "not sent", "saved": False, "removed": False, "not_taken": True, "why": why}


def _reaches_people(op, args):
    """Does this calendar change reach other people (guests, or an invite's organizer)? Then it is a send: the sending switch stops it."""
    if op != "cal_change":
        return False
    return bool(args.get("action") == "answer" or args.get("guests_ok") or args.get("keep_guests") or (args.get("event") or {}).get("guests")
                or re.search(r"^ATTENDEE[;:]", str(args.get("text") or ""), re.M | re.I))      # an undo that puts an event with guests back


def _refuse_not_gate(what):
    raise PermissionError(f"only the safety gate may {what}")


class _Link:
    """link_server.py Link: the two lanes' out-queues, the requests waiting for an answer, cancel. Plus: a request not yet taken can be withdrawn,
    taking and withdrawing are one locked step, and a new hello (the add-on restarted) ends what the old one had taken."""

    def __init__(self, sending_on=None):
        self.c = threading.Condition()
        self.out = {"page": [], "bg": []}
        self.pending = {}
        self.seq = 0
        self.seen = 0.0
        self.hello = None
        self.unknown_answers = 0
        self.hold = HOLD_S
        self.sending_on = sending_on or (lambda: True)   # read again at the hand-over itself

    def submit(self, op, lane, a, args, kind=""):
        fut = Future()
        fut.taken = threading.Event()
        with self.c:
            self.seq += 1
            i = self.seq
            fut.rid, fut.kind = i, kind
            self.pending[i] = (fut, time.perf_counter(), lane, a)
            self.out[lane].append({"id": i, "op": op, "lane": lane, "a": a, "args": args})
            self.c.notify_all()
        return fut

    def take(self, lane):
        end = time.time() + self.hold
        with self.c:
            self.seen = time.time()
            while not self.out[lane] and time.time() < end:
                self.c.wait(max(0.0, end - time.time()))
            got, self.out[lane] = self.out[lane], []
            if any(self.pending.get(r.get("id"), (None,))[0] is not None and self.pending[r["id"]][0].kind == "send"
                   for r in got):
                # the hand-over of a send: the sending switch is read again here, in the same locked step as the
                # taking, so a switch turned off a moment ago withdraws it instead
                try:
                    on = self.sending_on() is not False
                except Exception:  # noqa: BLE001 - not knowing the switch, nothing is sent
                    on = False
                if not on:
                    keep = []
                    for r in got:
                        p = self.pending.get(r.get("id"))
                        if p is not None and p[0].kind == "send":
                            self.pending.pop(r["id"], None)
                            if not p[0].done():
                                p[0].set_result(({"id": r["id"], "ok": True, "value": _not_taken("withdrawn: sending was turned off")}, 0.0))
                        else:
                            keep.append(r)
                    got = keep
            for r in got:
                p = self.pending.get(r.get("id"))
                if p:
                    p[0].taken.set()
            self.seen = time.time()
            return got

    def answer(self, ans):
        with self.c:
            p = self.pending.pop(ans.get("id"), None)
            if not p:
                self.unknown_answers += 1
        if p and not p[0].done():
            p[0].set_result((ans, (time.perf_counter() - p[1]) * 1000))

    def cancel(self, rid):
        with self.c:
            self.pending.pop(rid, None)
            self.out["page"].insert(0, {"op": "cancel", "target": rid, "id": 0})
            self.c.notify_all()

    def withdraw(self, rid, why):
        """Takes back a request the add-on has not taken. True when it was still waiting (it then ends as not sent and is never delivered)."""
        with self.c:
            for lane in self.out:
                for k, r in enumerate(self.out[lane]):
                    if r.get("id") == rid:
                        del self.out[lane][k]
                        p = self.pending.pop(rid, None)
                        if p and not p[0].done():
                            p[0].set_result(({"id": rid, "ok": True, "value": _not_taken(why)}, 0.0))
                        return True
        return False

    def withdraw_kind(self, kind, why):
        with self.c:
            ids = [r["id"] for lane in self.out for r in self.out[lane] if r.get("id") in self.pending and self.pending[r["id"]][0].kind == kind]
        return sum(1 for i in ids if self.withdraw(i, why))

    def new_hello(self, info):
        """The add-on (re)started: what it had taken and not answered is lost with its old run; what it never took stays queued."""
        with self.c:
            self.hello = dict(info, at=time.time())
            self.seen = time.time()
            lost = [(k, p) for k, p in self.pending.items() if p[0].taken.is_set()]
            for k, _ in lost:
                self.pending.pop(k, None)
            self.c.notify_all()
        for _, p in lost:
            if not p[0].done():
                p[0].set_exception(_Gone("the add-on restarted before it answered"))

    def linked(self):
        return bool(self.hello) and time.time() - self.seen < LINKED_S


class Mailsvc:
    """The only way the desk reaches mail, calendars and contacts: requests over the link to its own Thunderbird add-on."""

    TIMEOUTS = {"accounts": 45, "fetch_new": 300, "refresh": 900, "fetch_range": 900, "search": 90, "read": 90, "attachment": 150, "change": 900,
                "cal_calendars": 45, "cal_events": 150, "cal_change": 200, "contacts_all": 150, "contacts_search": 45, "contacts_write": 60, "save_draft": 120, "version": 30}

    def __init__(self, desk):
        self.desk = desk
        self._link = _Link(sending_on=self._sending_on)
        self._tok, self._tok_at = None, 0.0

    def _sending_on(self):
        """The sending switch, read at the hand-over of a send (the link's take)."""
        if getattr(self.desk, "settings", None) is None:
            return True
        return self.desk.settings.get("sending_on")

    # ------------------------------------------------------------------ the link
    def routes(self):
        """The link's endpoints for the page server to mount: {path: handler(request_dict) -> response_dict}. See the module text for the shapes.
        Paths: /addon/hello, /addon/poll-page, /addon/poll-bg, /addon/answer, /addon/bye."""
        return {PREFIX + p: self._endpoint(p) for p in ("/hello", "/poll-page", "/poll-bg", "/answer", "/bye")}

    def listen(self, op=None, args=None, lane="page", mailbox=None, timeout=None, withdraw_sends=False, _key=None):
        """The add-on's link.
        listen()                         -> {"linked": bool, "version": str or None, "build_guard": bool or None, "seconds_since_seen": float or None}
        listen(withdraw_sends=True)      -> {"withdrawn": n}: every send request the add-on has not taken ends as not sent (sending turned off).
        listen(op=..., args={...}, lane="page" or "bg", mailbox=address) -> the add-on's answer (a dict). For the calendar and contacts parts, whose
        requests travel this same link. An op that sends or changes (cal_change, contacts_write, change, send_raw) needs the safety gate's
        own key (_key); without it PermissionError. Raises MailError when the add-on is not linked, does not answer in time, or answers with an
        error. A calendar change that reaches other people (guests, an invite answer) is a send: withdrawn when sending is turned off or it is not
        taken in time, the switch read again at the hand-over; it then answers {"saved": False, "removed": False, "not_taken": True, "why"}."""
        if withdraw_sends:
            return {"withdrawn": self._link.withdraw_kind("send", "withdrawn: sending was turned off")}
        if op is None:
            h = self._link.hello or {}
            return {"linked": self._link.linked(), "version": h.get("version"), "build_guard": h.get("build_guard"),
                    "seconds_since_seen": round(time.time() - self._link.seen, 1) if self._link.seen else None}
        if op not in READ_OPS and not is_gate_key(self.desk, _key):
            _refuse_not_gate("send or change through the add-on (%s)" % op)
        if op == "send_raw":
            raise MailError("a send goes through send_raw")
        return self._call(op, args or {}, lane, mailbox, timeout, kind="send" if _reaches_people(op, args or {}) else "")

    def door(self):
        """The door itself lives in the add-on (read-only, 127.0.0.1 only, its own token, at most 2 requests at once, gives way to the page: P33).
        Gives back how the Claude app's connector reaches it: {"address", "token_secret", "paths": {path: what it answers}}."""
        return {"address": "http://127.0.0.1:%d" % DOOR_PORT, "token_secret": "door token", "header": "X-Desk-Token", "method": "GET",
                "paths": {"/hello": "the add-on's version and mailboxes",
                          "/list?box=&since=ms&cap=": "mail in the folders that count, dated after since, newest first",
                          "/folder?box=&role=drafts|junk|trash&days=&cap=": "Drafts, Junk or Trash by date",
                          "/open?box=&mid=&date=": "one message, made safe to show, with its attachment list and calendar part",
                          "/attachment?box=&mid=&date=&part=": "one attached file, base64"}}

    # ------------------------------------------------------------------ mail
    def accounts(self):
        """The mailboxes Thunderbird holds and their folders. Result: {"mailboxes": [{"mailbox", "account_id", "name", "kind" (google, microsoft, other),
        "identities": [addresses], "folders": [{"path", "name", "role" (inbox, sent, drafts, junk, trash, archive or other), "counts" (counts as mail, P15)}]}]}"""
        return self._call("accounts", {}, "page", None)

    def fetch_new(self, mailbox, point=None, days=2, start=None):
        """Everything new since the saved point in the folders that count, each Message-ID once, and the read, flag and folder changes made anywhere,
        found by comparing the last `days` days with the point's snapshot (P19); gone messages too. The new point's date moves only as far as every
        counted folder's last finished refresh (P27).
        point: the "point" this function gave back last time, or None for a first look (then everything of the last `days` days, or since start).
        start: the mailbox's start in ms; older messages are left out.
        Result: {"messages": [{"key", "message_id", "date", "subject", "from", "to", "cc", "bcc", "size", "read", "flagged", "sent" (From is one of his
        addresses), "folders": [{"path", "role"}], "words", "in_reply_to", "references", "list_unsubscribe", "list_unsubscribe_post"}],
        "changes": [{"key", "gone"?, "folders"?, "read"?, "flagged"?}], "point": {...to save...}, "listed", "folders_waiting_for_refresh"}
        A big look comes in parts (the add-on says "more"), put together here. When a later part fails, what came is given with the point of its
        last part, and the next look takes the rest; "partial": True then says the list is not whole."""
        out = None
        while True:
            try:
                v = self._call("fetch_new", {"point": point, "days": days, "start": start}, "bg", mailbox)
            except MailError:
                if out is None:
                    raise
                return dict(out, partial=True)
            if out is not None:
                v["messages"] = out["messages"] + (v.get("messages") or [])
                v["changes"] = out["changes"] + (v.get("changes") or [])
            if not isinstance(v, dict) or not v.pop("more", False):
                return v
            out, point = v, v.get("point")

    def refresh(self, mailboxes):
        """Has Thunderbird ask the server again about every folder that counts, in the background lane; nothing waits for it (0.6 to 66 s a mailbox, P19).
        Result: {"started": [mailboxes]}; mailboxes not linked are in "not_started"."""
        if not self._link.linked():
            return {"started": [], "not_started": list(mailboxes), "why": "The mail add-on is not linked."}
        for m in mailboxes:
            self._link.submit("refresh", "bg", str(m).lower(), {}, kind="refresh")
        return {"started": [str(m).lower() for m in mailboxes], "not_started": []}

    def fetch_range(self, mailboxes, from_ms, to_ms):
        """Mail between two dates (from inclusive, to exclusive) in the folders that count, with each message's words, flags, reply lines and
        unsubscribe lines, for the search index. All mailboxes at once, in the background lane.
        Result: {"messages": [message as in fetch_new, plus "mailbox", "words", "on_this_computer"]}, "errors": {mailbox: why}}"""
        futs = {m: self._link.submit("fetch_range", "bg", str(m).lower(), {"from": from_ms, "to": to_ms}) for m in mailboxes} if self._link.linked() else {}
        out, errors = [], {}
        if not futs:
            return {"messages": [], "errors": {m: "The mail add-on is not linked." for m in mailboxes}}
        for m, f in futs.items():
            try:
                v = self._wait(f, self.TIMEOUTS["fetch_range"])
                while True:
                    for x in v.get("messages", []):
                        x["mailbox"] = str(m).lower()
                        out.append(x)
                    if not v.get("next"):           # a big span comes in parts: "next" says where the rest starts
                        break
                    v = self._call("fetch_range", {"from": from_ms, "to": to_ms, "skip": v["next"]}, "bg", m)
            except MailError as e:
                errors[m] = str(e)
        return {"messages": out, "errors": errors}

    def search(self, mailbox, sender=None, recipient=None, subject=None, date_from=None, date_to=None, message_id=None, folder=None, cap=500, after_key=None):
        """Thunderbird's own search in one mailbox, in any folder (Trash, Junk and Drafts included; by recipient: P28). folder: a role (inbox, sent,
        drafts, junk, trash, archive) or a folder path; none means the whole mailbox. "Did he write to X, or was this sent?" is asked of the whole
        mailbox, with his address as sender (or by the "sent" of what comes): mail he sent may lie in a folder that does not have the sent role. Result: {"messages": [message as in fetch_new, without reply
        lines], "more": bool}. after_key (with date_to, a folder listed page by page): the key of the last message shown, so mail of that same date
        after it comes next and none is skipped."""
        args = {"sender": sender, "recipient": recipient, "subject": subject, "from": date_from, "to": date_to, "message_id": message_id, "folder": folder, "cap": cap,
                "after": after_key}
        return self._call("search", {k: v for k, v in args.items() if v is not None}, "page", mailbox)

    def read(self, mailbox, message_id, date, pictures=False):
        """One whole email, made safe to show (no scripts, frames, forms or handlers; pictures from the web held back unless pictures=True).
        Found by mailbox, Message-ID and date, so a moved message is still found.
        Result: {"message_id", "date", "subject", "from", "to", "cc", "reply_to", "folders", "read", "flagged", "text", "html" (safe), "remote_pictures",
        "attachments": [{"part", "name", "type", "size"}], "encrypted", "part_types", "calendar": {"text", "from"} or None, "in_reply_to",
        "references", "list_unsubscribe", "list_unsubscribe_post"}"""
        return self._call("read", {"message_id": _bare(message_id), "date": date, "pictures": bool(pictures)}, "page", mailbox)

    def attachment(self, mailbox, message_id, date, part=None, name=None):
        """One attached file, by its part name (from read's list) or its file name. Result: {"name", "type", "size", "base64"} (at most 25 MB)."""
        return self._call("attachment", {"message_id": _bare(message_id), "date": date, "part": part, "name": name}, "page", mailbox)

    def send_raw(self, mime, mailbox, to, cc=(), bcc=(), subject="", message_id="", pickup_s=30, answer_s=200, _key=None):
        """Sends a complete email from the chosen mailbox, with no window, and Thunderbird keeps a copy in Sent (P16). Only the safety gate calls it.
        mime: the whole message as built by the desk: 7-bit ASCII, CRLF line ends, non-ASCII header words RFC 2047 encoded, bodies base64 or
        quoted-printable, no Bcc header. to, cc, bcc, subject, message_id ("<...>"): exactly what the gate approved; the add-on reads the finished message
        and refuses it unless From is the chosen mailbox and its To, Cc, Subject and Message-ID are exactly these (bcc goes only to the sender).
        A request the add-on has not taken within pickup_s is withdrawn, never delivered later; the sending switch is read again at the moment the
        add-on takes it. Only the safety gate calls it: without the gate's own key (_key) it is refused as not sent.
        Result: {"ending": "sent" | "not sent" | "not known", "why": plain words, ...details}. Never raises; never retried."""
        if not is_gate_key(self.desk, _key):
            return {"ending": "not sent", "why": "refused: only the safety gate sends"}
        approved ={"from": str(mailbox).lower(), "to": [str(a).lower() for a in to], "cc": [str(a).lower() for a in cc], "bcc": [str(a).lower() for a in bcc],
                    "subject": subject, "message_id": message_id}
        if not self._link.linked():
            return {"ending": "not sent", "why": "The mail add-on is not linked, so nothing was handed over."}
        args = dict(approved, mime=mime, not_after=int((time.time() + pickup_s) * 1000))
        fut = self._link.submit("send_raw", "page", approved["from"], args, kind="send")
        self._picked_up(fut, pickup_s)
        try:
            ans, _ms = fut.result(answer_s)
        except FutTimeout:
            self._link.cancel(fut.rid)
            return {"ending": "not known", "why": "No answer came from the add-on within %d seconds; look in Sent before sending again." % answer_s}
        except _Gone as e:
            return {"ending": "not known", "why": "The add-on stopped after it took the email (%s); look in Sent before sending again." % e}
        if not ans.get("ok"):
            return {"ending": "not sent", "why": "The add-on refused the request: %s" % str(ans.get("error"))[:200]}
        v = ans.get("value") or {}
        if v.get("ending") not in ENDINGS:
            return {"ending": "not known", "why": "The add-on's answer had no ending."}
        return v

    def change(self, mailbox, items, change, folder=None, batch=None, _key=None):
        """Marks read or unread, flags or unflags, archives, moves to a folder, puts in the trash, takes back, or deletes for good; one message or many.
        items: [{"message_id", "date", "folder"? (where it is now, for a take back)}]; change: read, unread, flag, unflag, archive, move, trash,
        take_back, delete; folder: the target for move and take_back (a role or a path). Batches of 25 (moves) or 50 (marks); then it checks where
        each one ended (about a minute at most) and asks again only for the missing ones (P24). On Google, move and take back copy, and the leftover
        goes only once the copy is seen (P10).
        Result: {"results": [{"message_id", "date", "ok", "error", "before", "after", "undo": {"change", "folder"} or None}], "asked_again", ...}
        Only the safety gate calls it (its own key, _key); otherwise PermissionError."""
        if not is_gate_key(self.desk, _key):
            _refuse_not_gate("change mail")
        its =[dict(i, message_id=_bare(i.get("message_id"))) for i in items]
        return self._call("change", {"items": its, "change": change, "folder": folder, "batch": batch}, "page", mailbox)

    # ------------------------------------------------------------------ private
    def _token(self):
        if not self._tok or time.time() - self._tok_at > 60:
            self._tok, self._tok_at = self.desk.accounts.secret("link token"), time.time()
        return self._tok or ""

    def _call(self, op, args, lane, mailbox, timeout=None, kind=""):
        if not self._link.linked():
            raise MailNotLinked("The mail add-on is not linked (Thunderbird closed, or the add-on not running).")
        if kind == "send":
            args = dict(args, not_after=int((time.time() + PICKUP_S) * 1000))
        fut = self._link.submit(op, lane, str(mailbox).lower() if mailbox else None, args, kind=kind)
        if kind == "send":
            self._picked_up(fut, PICKUP_S)
        return self._wait(fut, timeout or self.TIMEOUTS.get(op, 60))

    def _picked_up(self, fut, seconds):
        """Waits until the add-on has taken a send; one it has not taken in time is withdrawn."""
        end = time.time() + seconds
        while not fut.taken.wait(0.05) and not fut.done() and time.time() < end:
            pass
        if not fut.taken.is_set() and not fut.done():
            self._link.withdraw(fut.rid, "withdrawn: the add-on did not take it within %d seconds" % seconds)

    def _wait(self, fut, timeout):
        try:
            ans, _ms = fut.result(timeout)
        except FutTimeout:
            # one the add-on never took is taken back, so it is not delivered after its time (a cancel alone would come before it and be ignored)
            if self._link.withdraw(fut.rid, "withdrawn: its time ran out"):
                raise MailNotLinked("The mail add-on did not take the request within %d seconds; nothing was handed over." % timeout) from None
            self._link.cancel(fut.rid)
            raise MailNoAnswer("The mail add-on did not answer within %d seconds." % timeout) from None
        except _Gone as e:
            raise MailNoAnswer("The mail add-on stopped before it answered (%s)." % e) from None
        if not ans.get("ok"):
            raise MailError("The mail add-on could not do it: %s" % str(ans.get("error"))[:200])
        return ans.get("value")

    def _endpoint(self, p):
        def handler(req):
            hd = {str(k).lower(): str(v) for k, v in (req.get("headers") or {}).items()}
            origin = hd.get("origin")
            if not re.fullmatch(r"127\.0\.0\.1:\d{1,5}", hd.get("host", "")) or (origin is not None and not origin.startswith("moz-extension://")):
                return _reply(403, {"error": "refused"}, None)
            method = str(req.get("method", "")).upper()
            if method == "OPTIONS":
                return {"status": 204, "headers": {"Access-Control-Allow-Origin": origin or "null", "Access-Control-Allow-Methods": "POST",
                                                   "Access-Control-Allow-Headers": "Content-Type, X-Desk-Token", "Access-Control-Max-Age": "86400",
                                                   "Content-Length": "0"}, "body": b""}
            if method != "POST":
                return _reply(405, {"error": "method"}, origin)
            tok = self._token()
            if len(tok) < 32 or not hmac.compare_digest(hd.get("x-desk-token", "").encode(), tok.encode()):
                return _reply(403, {"error": "refused"}, origin)
            try:
                text = (req.pop("body", None) or b"{}").decode("utf-8") or "{}"     # taken out of the request, so a large answer's bytes are let go at once
                d = json.loads(text)
                del text
            except (ValueError, UnicodeDecodeError):
                return _reply(400, {"error": "body"}, origin)
            if p == "/hello":
                self._link.new_hello({"version": str(d.get("version", ""))[:20], "build_guard": bool(d.get("build_guard")), "run_id": str(d.get("run_id", ""))[:40]})
                if d.get("folders") is not None:                  # what the add-on did to Microsoft mailboxes' folder setting (decision 171): keys and hosts only
                    self.desk.log.info("mail add-on %s folders: %s", str(d.get("version", ""))[:20], json.dumps(d["folders"])[:2000])
                return _reply(200, {"ok": True}, origin)
            if not self._link.hello:
                return _reply(409, {"error": "say hello first"}, origin)
            if p in ("/poll-page", "/poll-bg"):
                return _reply(200, {"reqs": self._link.take("page" if p == "/poll-page" else "bg")}, origin)
            if p == "/answer":
                self._link.answer(d)
            elif p == "/bye":
                self._link.seen = 0.0
            return _reply(200, {"ok": True}, origin)
        return handler


def _reply(status, obj, origin):
    b = json.dumps(obj).encode()
    h = {"Content-Type": "application/json", "Content-Length": str(len(b)), "Cache-Control": "no-store"}
    if origin and origin.startswith("moz-extension://"):
        h["Access-Control-Allow-Origin"] = origin
        h["Vary"] = "Origin"
    return {"status": status, "headers": h, "body": b}


def _bare(mid):
    return str(mid or "").strip().strip("<>")
