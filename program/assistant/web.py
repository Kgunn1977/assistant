"""Page server (map part "web"): the desk's one server. Serves the page with a password, holds the tool door and the
add-on's link, and turns presses into calls.

Loopback only (127.0.0.1); the https address from Tailscale Funnel reaches it from outside. The tool door (/door) and the
add-on's link (/addon/...) refuse any request that came in on the public name or through a forwarder.

Routes: GET / (sign-in page, or the page once signed in), GET /page/<file>, POST /sign_in, POST /sign_out, GET /data,
POST /press, GET /refresh (server-sent events), POST /door, any /addon/...
"""
import base64
import datetime as dt
import hashlib
import hmac
import http.server
import json
import mimetypes
import os
import queue
import re
import secrets
import socket
import sys
import threading
import time
import urllib.parse
import uuid

from assistant import dbx

mimetypes.add_type("application/manifest+json", ".webmanifest")    # the page installs as an app on an Android phone
mimetypes.add_type("font/woff2", ".woff2")                          # the looks' typefaces, served from this computer
PAGE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page")
COOKIE = "desk_session"
TRIES = 5
LOCK_MINUTES = 15
MAX_BODY = 10 * 1024 * 1024
MAX_FILES = 36 * 1024 * 1024         # a request that may carry attached files: the add-on's own send allows 36,000,000 characters, and a 25 MB file is 33.4
NOT_MAIL = ("drafts", "junk", "trash")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
FORWARD_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "forwarded", "x-real-ip",
                   "tailscale-funnel-request", "tailscale-user-login", "tailscale-headers-info")
# The arguments the page may give for each kind of data and each press; anything else in a request is refused, so no internal
# argument of a part can be set from the page. For parts not built yet: the map's names, widened here when the part is built.
_MSG = {"mailbox", "message_id", "date"}
DATA_ARGS = {
    "additions": set(), "chat": {"before", "n"}, "cards": {"card", "page"}, "mailboxes": set(), "attachment": _MSG | {"part", "name"},
    "hide_list": set(), "setup": set(), "push_key": set(), "versions": set(),
    "folder": {"mailbox", "folder", "date_from", "date_to", "page"},
    "special_folder": {"mailbox", "folder", "sender", "recipient", "subject", "date_from", "date_to", "message_id", "cap", "after_key"},
    "hidden": {"day"}, "addition_message": {"channel", "mailbox", "message_id", "thread"}, "drafts": set(),
    "texts": {"conversation"}, "texts file": {"text", "file"}, "texts status": set(), "open_email": _MSG,
    "search": {"words", "who", "sender", "recipient", "subject", "date_from", "date_to", "mailbox", "message_id", "thread",
               "channel", "page"},
    "rules": {"book"}, "calendars": set(), "events": {"date_from", "date_to", "calendars"},
    "contacts": {"name"}, "contact_books": set(), "setting": {"name"}, "formats": set(), "interface_pass": {"card"}, "card_file": {"card", "name"},
    "tasks": set(), "task_runs": {"name"}}
PRESS_ARGS = {
    "restore": set(), "notifications": {"address"}, "chat": {"words", "card", "view", "addon"}, "reserved_allow": {"request"},
    "standard": {"card", "button", "sub_card", "choice"}, "card_button": {"card", "button", "sub_card"}, "retry": {"card"},
    "say": {"card", "words", "sub_card"}, "open_card": _MSG | {"channel", "thread"}, "reopen": {"card", "words"},
    "sub_open": {"card", "sub_card"}, "send": {"draft"}, "send_text": {"conversation", "to", "body"}, "act": {"action", "yes"}, "checked_not_sent": {"draft"},
    "junk_all": set(), "draft": {"draft"}, "style": set(), "undo": {"entry"}, "rule_confirm": {"rule", "answer", "text", "categories", "card"},
    "rule_level": {"rule", "level", "permission"}, "rule_wrong": {"rule", "action"}, "rule_edit": {"rule", "change"},
    "change_approve": {"change"}, "change_undo": {"change"}, "addon_switch": {"name", "addon", "on"}, "addon_remove": {"addon"}, "addon_new": set(), "addon_change": {"addon"},
    "addon_offer": {"part", "tool", "input", "says", "ask"}, "addon_act": {"part", "action"},
    "task_change": {"name", "task"}, "task_delete": {"name"}, "task_run": {"name"}, "hide": {"sender", "by", "words", "why", "message", "remove", "rule"},
    "setting": {"name", "value"}, "keep_key": {"name", "key"}, "format_remove": {"name"}, "interface_use": {"card", "version", "hand", "input"}, "interface_act": {"card", "version", "tool", "input", "says"}, "rule_check": {"rule"}, "update": set(), "check_now": set(), "new_session": set(), "clear_notes": set(), "retest": set(),
    "pair_phone": {"request"}, "setup": {"step", "given"}, "password": {"old", "new"}}
# what a thing inside an argument may hold, where the page gives a whole thing
INSIDE = {
    ("draft", "draft"): {"id", "drop", "kind", "mailbox", "to", "cc", "bcc", "subject", "body", "files", "answers", "conversation", "answer",
                         "event", "calendar", "action"},
    ("send", "draft"): {"id", "fingerprint"},
    ("act", "action"): {"type", "items", "folder", "event", "event_id", "base", "before", "calendar", "occurrence", "ics", "contact"},
    ("standard", "choice"): {"by", "words", "until", "whose", "event", "calendar"},
    ("task_change", "task"): {"title", "prompt", "description", "when", "on"}}
AT_HOME = {"pair_phone": "Link your phone", "setup": "Setup"}        # only on the computer the desk runs on
# row 263: the same press (its kind and every argument) while it is being done, or within AGAIN_S after it was done, is done once; a refused press
# may be pressed again at once. A card's own interface hands back each use, so its repeats are its own.
AGAIN_S = 5
AGAIN_OK = {"interface_use", "interface_act", "addon_offer"}
REPEAT = {"ok": True, "repeat": True, "why": "That was pressed already, so it is done once."}
NOT_DONE = ("ok", "done", "sent", "saved", "drafted", "deleted", "removed", "closed", "undone", "allowed", "changed", "received", "kept")
PASSWORD_LEAST = 8
KEEP_NAMES = re.compile(r"^addition:[a-z0-9_.-]{1,60}$")


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _extra(allowed, args):
    """Why a request's arguments are refused, or "" when each is one the page may give."""
    if not isinstance(args, dict):
        return "arguments come by name"
    extra = sorted(str(k) for k in args if k not in allowed)
    return "the page may not give: " + ", ".join(extra) if extra else ""


def _inside(kind, args):
    """The same, one level down."""
    for (k, name), allowed in INSIDE.items():
        if k != kind or args.get(name) is None:
            continue
        for one in args[name] if isinstance(args[name], list) else [args[name]]:
            why = _extra(allowed, one)
            if not why and kind == "draft":
                why = next((w for w in (_extra({"name", "type", "base64"}, f) for f in one.get("files") or []) if w), "")
            if why:
                return why
    return ""


def _not_built(part):
    return {"ok": False, "not_built": part, "why": f"{part} is not built yet"}


class _Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = False          # on Windows reuse would let a second server share the port
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):      # a page or the add-on going away between requests is ordinary
            super().handle_error(request, client_address)


class Web:
    def __init__(self, desk):
        self.desk = desk
        self._db = dbx.open(desk.data_dir)
        self._db.ensure("CREATE TABLE IF NOT EXISTS web_sessions (hash TEXT PRIMARY KEY, made TEXT NOT NULL);"
                        "CREATE TABLE IF NOT EXISTS web_lock (k TEXT PRIMARY KEY, v TEXT)")
        self._server = None
        self._thread = None
        self._routes = {}
        self._clients = []
        self._banner, self._asked = None, {}         # the banner that holds now; lists that wait for one press, by their yes
        self._first = threading.Lock()
        self._clients_lock = threading.Lock()
        self._lock = threading.Lock()
        self._ipasses = {}                           # card -> (version, pass) of its own interface's reading pass (decision 183)
        self._pressing, self._pressed = set(), {}    # row 263: presses being done, and those just done (when), by what was pressed

    def _data_table(self):
        """What the page shows: which part -> (part that answers, call)."""
        d = self.desk
        return {
            "additions": ("changes", lambda a: d.changes.load(page=True, **a)),
            "chat": ("main", lambda a: d.main.history(**a)),
            "cards": ("cards", lambda a: d.cards.record(**a)),
            "mailboxes": ("mailsvc", lambda a: d.mailsvc.accounts()),
            "attachment": ("mailsvc", lambda a: d.mailsvc.attachment(**a)),
            "folder": ("index", lambda a: d.index.list(**a)),
            "special_folder": ("mailsvc", lambda a: d.mailsvc.search(**a)),    # Drafts, Junk and Trash
            "hidden": ("store", lambda a: d.store.hidden(**a)),
            "hide_list": ("sort", lambda a: d.sort.add_hide(list=True)),
            "setup": ("setup", lambda a: d.setup.first_run()),                 # the step it is at now
            "addition_message": ("store", lambda a: d.store.get(**a)),
            "drafts": ("gate", lambda a: d.gate.drafts()),
            "texts": ("texts", lambda a: d.texts.list(conversation=a.get("conversation"))),
            "texts file": ("texts", lambda a: d.texts.file(text=a.get("text"), file=a.get("file"))),   # a picture in a text
            "texts status": ("texts", lambda a: d.texts.status()),             # is the phone linked, and what is wrong if not
            "open_email": ("mailsvc", self._open_email),
            "search": ("index", lambda a: d.index.search(**a)),
            "rules": ("rules", lambda a: d.rules.find(book=True)),             # the Rule book, and nothing else
            "push_key": ("accounts", lambda a: {"key": d.accounts.secret(name="push public key")}),
            "calendars": ("cal", lambda a: d.cal.calendars()),
            "events": ("cal", lambda a: d.cal.events(**a)),
            "contacts": ("contacts", lambda a: d.contacts.lookup(**a)),
            "contact_books": ("contacts", lambda a: d.contacts.books()),        # where people added by themselves may go (note 47)
            "setting": ("settings", lambda a: d.settings.get(name=a.get("name"))),
            "versions": ("setup", lambda a: d.setup.versions()),                # Settings, Updates: the version and the change log
            "formats": ("cards", lambda a: d.cards.formats()),                   # Settings, Cards: the format library (decision 183)
            "tasks": ("tasks", lambda a: d.tasks.list()),                        # Settings, Scheduled tasks (row 235)
            "task_runs": ("tasks", lambda a: d.tasks.runs(name=a.get("name"))),
            "interface_pass": ("tools", self._interface_pass),                   # a card's own interface reads through the door with it
            "card_file": ("cards", self._card_file),                             # a file on a card itself (0.1.35 design 4.5)
        }

    def _press_table(self):
        """Every press and typed line: kind -> (part that answers, call(args, press))."""
        d = self.desk
        return {
            "restore": ("setup", lambda a, p: d.setup.restore(by="press")),
            "notifications": ("notify", lambda a, p: d.notify.subscribe(**a)),
            "chat": ("main", lambda a, p: d.main.chat(words=a.get("words"), message_id=p["message_id"],
                                                      card=a.get("card"), view=a.get("view"), addon=a.get("addon"))),     # decision 250: what is open; row 269: the add-on section open
            "reserved_allow": ("main", lambda a, p: d.main.reserved(allow=True, press=p, **a)),
            "standard": ("cards", lambda a, p: d.cards.standard(press=p, **a)),
            "card_button": ("cards", lambda a, p: d.cards.press(press=p, **a)),
            "retry": ("cards", lambda a, p: d.cards.retry(**a)),
            "say": ("cards", lambda a, p: d.cards.say(**a)),
            "open_card": ("cards", lambda a, p: d.cards.open(yours=True, **a)),
            "reopen": ("cards", lambda a, p: d.cards.reopen(**a)),
            "sub_open": ("cards", lambda a, p: d.cards.sub_open(**a)),
            "send": ("gate", lambda a, p: d.gate.approve_send(draft=a.get("draft"), press=p)),
            "send_text": ("gate", self._send_text),
            "act": ("gate", lambda a, p: d.gate.act(action=a.get("action"), authority={"by": "press", "press": {
                "id": p["id"], "type": (a.get("action") or {}).get("type"),
                "items": (a.get("action") or {}).get("items"), "yes": a.get("yes")}})),
            "checked_not_sent": ("gate", lambda a, p: d.gate.check_sent(draft=a.get("draft"), owner_checked=True,
                                                                        press=p)),
            "junk_all": ("sort", lambda a, p: d.sort.new_mail(held=True)),
            "draft": ("gate", lambda a, p: d.gate.draft(draft={**(a.get("draft") or {}), "source": "page"})),
            "style": ("setup", lambda a, p: d.setup.style()),
            "undo": ("gate", lambda a, p: d.gate.undo(entry=a.get("entry"))),
            "rule_confirm": ("rules", lambda a, p: d.rules.confirm(**a)),
            "rule_level": ("rules", lambda a, p: d.rules.set_level(**a)),
            "rule_wrong": ("rules", lambda a, p: d.rules.wrong(**a)),
            "rule_edit": ("rules", lambda a, p: d.rules.edit(**a)),
            "change_approve": ("changes", lambda a, p: d.changes.apply(**a)),
            "change_undo": ("changes", lambda a, p: d.changes.undo(**a)),
            "addon_switch": ("changes", lambda a, p: d.changes.load(switch={"name": a.get("name"), "on": a.get("on"),
                                                                             **({"addon": a["addon"]} if a.get("addon") is not None else {})})),
            "addon_remove": ("changes", lambda a, p: d.changes.undo(addon=str(a.get("addon") or ""))),      # Settings' Remove: the whole add-on (row 260)
            # rows 316, 318: the only two ways into building mode, each the user's own press on its button in Settings
            "addon_new": ("changes", lambda a, p: d.changes.begin()),            # Settings' Add an add-on: a new add-on's section, building
            "addon_change": ("changes", lambda a, p: d.changes.edit(addon=str(a.get("addon") or ""))),    # Settings' Change: its section, building
            # rows 305 and 306: an act an add-on's frame offers, drawn by the page outside the frame; the user's press there is its OK, once
            "addon_offer": ("changes", lambda a, p: d.changes.act_offer(part=a.get("part"), tool=a.get("tool"), input=a.get("input"), says=a.get("says"), ask=a.get("ask"))),
            "addon_act": ("changes", lambda a, p: d.changes.act_press(part=a.get("part"), action=a.get("action"), press=p)),
            "task_change": ("tasks", lambda a, p: d.tasks.change(name=a.get("name"), task=a.get("task"))),
            "task_delete": ("tasks", lambda a, p: d.tasks.delete(name=a.get("name"))),
            "task_run": ("tasks", lambda a, p: d.tasks.run_now(name=a.get("name"))),
            # your own press; the junk card's ticks and Take back never count as one
            "hide": ("sort", self._hide),
            "setting": ("settings", lambda a, p: d.settings.set(name=a.get("name"), value=a.get("value"), by="page")),
            "keep_key": ("accounts", self._keep_key),
            "rule_check": ("rules", lambda a, p: d.rules.check(**a)),
            "update": ("setup", lambda a, p: d.setup.update()),
            "check_now": ("clock", lambda a, p: d.clock.check_now()),
            "new_session": ("main", lambda a, p: d.main.new_day(now=True)),      # decision 173: Start a new chat session, in Settings
            "clear_notes": ("main", lambda a, p: d.main.notes(notes="")),         # decision 178: Clear notes, in Settings, after its confirm
            "retest": ("setup", lambda a, p: d.setup.retest(send=True, press=p)),
            "pair_phone": ("texts", lambda a, p: d.texts.pair(**a)),
            "setup": ("setup", lambda a, p: d.setup.first_run(step=a.get("step"), given=a.get("given"))),
            "password": ("accounts", self._new_password),
            "format_remove": ("cards", lambda a, p: d.cards.formats(remove=a.get("name"))),
            # a card's own interface handed back what the user did in it: its card is the one the page drew it on (decision 187)
            "interface_use": ("cards", lambda a, p: d.cards.interface_used(**a)),
            "interface_act": ("cards", lambda a, p: d.cards.interface_act(**a)),      # row 307: kept as an Allow on the card
        }

    def _has(self, part):
        return getattr(self.desk, part, None) is not None

    # -------------------------------------------------------------------------------------------------- start
    def start(self, port=None):
        """Starts the server: the page, the tool door, the add-on's link and the text link.  Takes: port (default
        the desk's).  Gives: {"running": True, "port": port}."""
        port = int(port or self.desk.port)
        self._server = _Server(("127.0.0.1", port), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, name="desk web", daemon=True)
        self._thread.start()
        said = {}
        routes = {}
        if self._has("mailsvc"):                    # the add-on's link: its paths, then its state
            routes.update({p: ("raw", self._told(h)) for p, h in self.desk.mailsvc.routes().items()})
            said["addon_link"] = self.desk.mailsvc.listen()
        if self._has("texts"):                      # the text link: its paths, then its helper
            routes.update({p: ("json", h) for p, h in self.desk.texts.routes().items()})
            if getattr(self.desk, "links", True):
                said["text_link"] = self.desk.texts.start(url=f"http://127.0.0.1:{port}")
        self._routes = routes
        self.refresh(change={"ready": True})
        self.desk.log.info("page server on 127.0.0.1:%s %s", port, said)
        return {"running": True, "port": port}

    def _told(self, handler):
        """One of the add-on link's paths, passed through as it is. When a request through it leaves the link up that was down (a hello after a
        restart of the assistant or of Thunderbird, or polls again after a gap), the open page is told {"mail_link": True}, so what it could not
        read without mail, such as the Today panel, reads again (decision 170)."""
        def linked():
            try:
                return bool((self.desk.mailsvc.listen() or {}).get("linked"))
            except Exception:  # noqa: BLE001 - not knowing counts as down
                return False

        def told(req):
            was = linked()
            out = handler(req)
            if not was and linked():
                self.refresh(change={"mail_link": True})
            return out
        return told

    def _stop(self):
        with self._clients_lock:
            for q in self._clients:
                q.put(None)
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # ------------------------------------------------------------------------------------------------ sign_in
    def sign_in(self, password, sign_out_everywhere=False):
        """Password, sign out everywhere, locks after wrong tries.  Takes: password, sign_out_everywhere.
        Gives: {"session": token} or {"session": None, "why"}."""
        now = dt.datetime.now()
        with self._lock:
            until = self._lock_get("locked_until")
            if until and dt.datetime.fromisoformat(until) > now:
                return {"session": None, "why": f"locked after {TRIES} wrong tries until {until[11:16]}"}
            if not self._has("accounts"):
                return {"session": None, "why": "secrets are not built yet"}
            kept = self.desk.accounts.secret(name="page password")
            if not kept:
                return {"session": None, "why": "no page password is set yet"}
            if not isinstance(password, str) or not hmac.compare_digest(password.encode(), kept.encode()):
                tries = int(self._lock_get("tries") or 0) + 1
                if tries >= TRIES:
                    self._lock_set("locked_until", (now + dt.timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds"))
                    tries = 0
                    self.desk.log.warning("sign-in locked after %s wrong tries", TRIES)
                self._lock_set("tries", str(tries))
                return {"session": None, "why": "wrong password"}
            self._lock_set("tries", "0")
            token = secrets.token_urlsafe(32)
            with self._db.write() as con:
                if sign_out_everywhere:
                    con.execute("DELETE FROM web_sessions")
                con.execute("INSERT INTO web_sessions(hash, made) VALUES(?,?)", (_hash(token), now.isoformat()))
        return {"session": token}

    def _lock_get(self, k):
        with self._db.read() as con:
            r = con.execute("SELECT v FROM web_lock WHERE k=?", (k,)).fetchone()
        return r["v"] if r else None

    def _lock_set(self, k, v):
        with self._db.write() as con:
            con.execute("INSERT INTO web_lock(k, v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

    def _signed_in(self, token):
        if not token:
            return False
        with self._db.read() as con:
            return con.execute("SELECT 1 FROM web_sessions WHERE hash=?", (_hash(token),)).fetchone() is not None

    def _sign_out(self, token, everywhere):
        with self._db.write() as con:
            if everywhere:
                con.execute("DELETE FROM web_sessions")
            else:
                con.execute("DELETE FROM web_sessions WHERE hash=?", (_hash(token),))

    # --------------------------------------------------------------------------------------------------- data
    def data(self, part, args=None):
        """What the page shows.  Takes: part (one of the keys of the data table), args.  Gives: data, or
        {"ok": False, "not_built": part}."""
        entry = self._data_table().get(part)
        if entry is None:
            return {"ok": False, "why": f"no such data: {part}"}
        why = _extra(DATA_ARGS.get(part, set()), args or {})
        if why:
            return {"ok": False, "refused": True, "why": why}
        target, call = entry
        if not self._has(target):
            return _not_built(target)
        try:
            return call(dict(args or {}))
        except Exception as e:  # noqa: BLE001 - a part failed (mail not linked, ...): the page gets plain words
            self.desk.log.warning("data %s failed: %s: %s", part, type(e).__name__, e)
            return {"ok": False, "why": str(e) or type(e).__name__}

    def _card_file(self, a):
        """A file in one card's own folder, as an attachment is given ({name, type, size, base64}); nothing outside that folder, by its real path."""
        card, name = str(a.get("card") or ""), str(a.get("name") or "")
        if not re.fullmatch(r"\d{1,12}", card) or not name or name != os.path.basename(name):
            return {"ok": False, "why": "no such file on that card"}
        folder = os.path.realpath(os.path.join(self.desk.data_dir, "cards", card))
        path = os.path.realpath(os.path.join(folder, name))
        if os.path.dirname(path) != folder or not os.path.isfile(path):
            return {"ok": False, "why": "no such file on that card"}
        if os.path.getsize(path) > MAX_FILES:
            return {"ok": False, "why": "that file is too large to show here"}
        with open(path, "rb") as f:
            data = f.read()
        return {"name": name, "type": mimetypes.guess_type(name)[0] or "application/octet-stream", "size": len(data),
                "base64": base64.b64encode(data).decode("ascii")}

    def _interface_pass(self, a):
        """Decision 183: the pass a card's own interface reads through the door with: role interface (reading only), for that card, while it shows an
        interface. One per card and version; the one before it ends. Gives: {"pass"} or {"ok": False, "why"}."""
        got = self.desk.cards.record(card=a.get("card"), role="main") if self._has("cards") else None
        c = (got or {}).get("card") if isinstance(got, dict) else None
        if not c or c.get("status") == "closed" or not c.get("interface"):
            return {"ok": False, "why": "This card shows no interface of its own now."}
        key = (str(c["card"]), c["interface"].get("version"))
        with self._lock:
            have = self._ipasses.get(key[0])
        if have and have[0] == key[1]:
            return {"pass": have[1]}
        token = self.desk.tools.issue_pass(role="interface", card=key[0])["pass"]
        with self._lock:
            old, self._ipasses[key[0]] = self._ipasses.get(key[0]), (key[1], token)
        if old:
            self.desk.tools.issue_pass(end=old[1])
        return {"pass": token}

    def _open_email(self, a):
        item = {"mailbox": a.get("mailbox"), "message_id": a.get("message_id"), "date": a.get("date")}
        pictures = bool(self.desk.settings.get(name="load_email_pictures")) if self._has("settings") else False
        mail = self.desk.mailsvc.read(mailbox=item["mailbox"], message_id=item["message_id"], date=item["date"],
                                      pictures=pictures) or {}
        if self._has("index"):              # its flags and folders as Thunderbird has them now (A13); no date: only a held message is changed
            now = {"mailbox": item["mailbox"], "message_id": item["message_id"]}
            now.update({k: bool(mail[k]) for k in ("read", "flagged") if mail.get(k) is not None})
            if mail.get("folders"):         # only the folders that count as mail; none left means it is out of the lists
                now["folders"] = [f for f in mail["folders"] if f.get("counts", f.get("role") not in NOT_MAIL)]
            try:
                self.desk.index.add(messages=[now])
            except Exception as e:  # noqa: BLE001 - the email still opens
                self.desk.log.error("index not put right for an opened email: %s: %s", type(e).__name__, e)
        if self._has("settings"):
            if self.desk.settings.get(name="mark_read_when_opened") and not mail.get("read") and self._has("gate"):
                self.desk.gate.act(action={"type": "mark_read", "items": [item]},
                                   authority={"by": "press", "press": {"id": "open:" + uuid.uuid4().hex,
                                                                       "type": "mark_read", "items": [item]}})
        return mail

    # -------------------------------------------------------------------------------------------------- press
    def press(self, what):
        """Receives every press and typed line, from a signed-in page only, never from an addition's frame.
        Takes: what {kind, args, press_id}.  Gives: result, or {"ok": False, "not_built": part}."""
        kind = (what or {}).get("kind")
        if getattr(self.desk, "stopping", False):
            return {"ok": False, "why": "The assistant is stopping. Press again once it is back."}
        entry = self._press_table().get(kind)
        if entry is None:
            return {"ok": False, "why": f"no such press: {kind}"}
        why = _extra(PRESS_ARGS.get(kind, set()), what.get("args") or {}) or _inside(kind, what.get("args") or {})
        if why:
            return {"ok": False, "refused": True, "why": why}
        target, call = entry
        if not self._has(target):
            return _not_built(target)
        p = {"id": str(what.get("press_id") or uuid.uuid4().hex), "second": what.get("second_press_id")}
        if kind == "chat":
            p["message_id"] = "chat:" + uuid.uuid4().hex     # the server's record of your message
        key = None if kind in AGAIN_OK else kind + ":" + json.dumps(what.get("args") or {}, sort_keys=True, default=str)
        with self._lock:
            now = time.monotonic()
            self._pressed = {k: t for k, t in self._pressed.items() if t > now - AGAIN_S}
            if key is not None and (key in self._pressing or key in self._pressed):
                return dict(REPEAT)                              # a double click, or the same button in another tab: nothing more is done
            if key is not None:
                self._pressing.add(key)
        r = None
        try:
            with dbx.page_turn():
                r = call(dict(what.get("args") or {}), p)
            if kind == "act" and isinstance(r, dict) and r.get("done"):
                self._asked.pop((what.get("args") or {}).get("yes"), None)
            return r
        except Exception as e:  # noqa: BLE001
            self.desk.log.warning("press %s failed: %s: %s", kind, type(e).__name__, e)
            return {"ok": False, "why": str(e) or type(e).__name__}
        finally:
            if key is not None:
                with self._lock:
                    self._pressing.discard(key)
                    refused = not isinstance(r, dict) or bool(r.get("refused")) or any(r.get(k) is False for k in NOT_DONE)
                    if not refused:
                        self._pressed[key] = time.monotonic()

    def _send_text(self, a, p):
        """One press sends a text: made, then handed to the gate's Send with that press and the words as typed; a
        refused send drops the made text at once, so a text never waits as a draft (note 39)."""
        made = self.desk.gate.draft(draft={"kind": "text", "conversation": a.get("conversation"), "to": a.get("to"),
                                           "body": a.get("body"), "source": "page"})
        if not made.get("drafted"):
            return {"sent": False, "why": made.get("why") or "the text could not be made", **(
                {"offer": made["offer"]} if made.get("offer") else {})}
        r = self.desk.gate.approve_send(draft={"id": made["drafted"], "fingerprint": made.get("fingerprint")}, press=p,
                                        typed={k: a.get(k) for k in ("conversation", "to", "body")})
        if not (isinstance(r, dict) and r.get("sent")):
            self.desk.gate.draft(draft={"id": made["drafted"], "drop": True, "source": "page"})
        return r

    def _hide(self, a, p):
        """A hide press, or its Take back. Take back with rule also deletes the rule that Hide these press made, once its entry is off (decision 110)."""
        a = dict(a)
        rule = a.pop("rule", None)
        if "remove" not in a:
            return self.desk.sort.add_hide(**a, **({} if a.get("why") == "junk" else {"by_press": True}))
        got = self.desk.sort.add_hide(**a) or {}
        if rule is not None and got.get("removed") not in (None, False) and getattr(self.desk, "rules", None) is not None:
            try:
                self.desk.rules.edit(rule=rule, change={"delete": True})
            except Exception as e:  # noqa: BLE001 - the entry is off; the rule stays, and the log says so
                self.desk.log.warning("Take back: rule %s not deleted: %s: %s", rule, type(e).__name__, e)
        return got

    def _keep_key(self, a, p):
        name = a.get("name")
        if not isinstance(name, str) or not KEEP_NAMES.match(name):
            return {"kept": False, "why": "only a key for an addition can be kept from the page"}
        if not isinstance(a.get("key"), str) or not a["key"].strip():
            return {"kept": False, "why": "no key"}
        return self.desk.accounts.secret(name=name, keep=a["key"].strip())

    def _new_password(self, a, p):
        """Change password, from a signed-in page; the old one is asked again and counts as a try."""
        r = self.sign_in(password=a.get("old"))
        if not r.get("session"):
            return {"saved": False, "why": r.get("why")}
        self._sign_out(r["session"], False)                  # only the check was wanted
        return self._keep_password(a.get("new"))

    def _keep_password(self, password):
        if not isinstance(password, str) or len(password) < PASSWORD_LEAST:
            return {"saved": False, "why": f"The password needs at least {PASSWORD_LEAST} letters or numbers."}
        self.desk.accounts.secret(name="page password", keep=password)
        return {"saved": True}

    def _first_password(self, password):
        """The first password of all, chosen on this computer. Once there is one, only Change password changes it."""
        with self._first:
            if not self._has("accounts") or self.desk.accounts.secret(name="page password"):
                return {"session": None, "why": "There is a password already."}
            if self._has("setup"):                           # its step is then done too
                r = self.desk.setup.first_run(step="password", given={"password": password, "again": password}) or {}
                why = (r.get("card") or {}).get("why") or "It was not kept."
                if not self.desk.accounts.secret(name="page password"):
                    return {"session": None, "why": why}
            else:
                r = self._keep_password(password)
                if not r["saved"]:
                    return {"session": None, "why": r["why"]}
        return self.sign_in(password=password)

    # ------------------------------------------------------------------------------------------------ refresh
    def refresh(self, change):
        """Pushes a change to the open page without moving what you are reading.  Takes: change (a dict).
        Gives: {"sent_to": how many open pages}."""
        msg = json.dumps(change, default=str)
        with self._clients_lock:
            if "banner" in change:                           # what still holds is told again to a page opened later
                self._banner = msg if change["banner"] else None
            if change.get("needs_press"):
                self._asked[change["needs_press"].get("needs_press")] = msg
            for q in self._clients:
                q.put(msg)
            return {"sent_to": len(self._clients)}

    @staticmethod
    def _page_id():
        """What the page's files are now (names, sizes, times): a tab whose first answer differs from a later one reloads (row 253)."""
        folder, h = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page"), hashlib.sha256()
        for at, _, names in sorted(os.walk(folder)):
            for n in sorted(names):
                try:
                    s = os.stat(os.path.join(at, n))
                except OSError:
                    continue
                h.update(f"{os.path.relpath(os.path.join(at, n), folder)}|{s.st_size}|{s.st_mtime_ns}\n".encode())
        return h.hexdigest()[:16]

    # ------------------------------------------------------------------------------------------------ handler
    def _handler(self):
        web = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "assistant"
            sys_version = ""

            def log_message(self, fmt, *args):         # never to a console
                web.desk.log.debug("http " + fmt, *args)

            # -- helpers
            def _send(self, code, body=b"", ctype="application/json", headers=None):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body, default=str).encode()
                elif isinstance(body, str):
                    body = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                self.send_header("Cross-Origin-Opener-Policy", "same-origin")    # a tab an add-on's link opens can never reach this one (decision 164)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _json(self, result):
                """Any result of data or press (a dict, list, word, number, true, false or nothing), always as JSON."""
                text = json.dumps(result, default=str)
                del result                              # a large file is let go before its next copy is made
                return self._send(200, text.encode())

            def _welcome(self, r):
                if not r.get("session"):
                    return self._send(401, {"ok": False, "why": r.get("why")})
                cookie = f"{COOKIE}={r['session']}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000"
                if self._forwarded():
                    cookie += "; Secure"
                return self._send(200, {"ok": True}, headers={"Set-Cookie": cookie})

            def _body(self, most=MAX_BODY):
                n = int(self.headers.get("Content-Length") or 0)
                if n > most:
                    self.close_connection = True        # the rest of the body is not read, so nothing after it can be a request
                    raise ValueError("too big")
                raw = self.rfile.read(n) if n else b""
                return json.loads(raw or b"{}")

            def _token(self):
                for part in (self.headers.get("Cookie") or "").split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == COOKIE:
                        return v
                return None

            def _forwarded(self):
                return any(self.headers.get(h) for h in FORWARD_HEADERS)

            def _local_only(self):
                host = (self.headers.get("Host") or "").strip().lower()
                if host.startswith("["):
                    name = host[1:host.find("]")] if "]" in host else host
                else:
                    name = host.rsplit(":", 1)[0] if ":" in host else host
                return (self.client_address[0] in ("127.0.0.1", "::1") and name in LOOPBACK_HOSTS
                        and not self._forwarded())

            def _same_page(self):
                if self.headers.get("X-Desk-Page") != "1":
                    return False
                origin = self.headers.get("Origin")
                if origin is None:
                    return True
                return urllib.parse.urlparse(origin).netloc.lower() == (self.headers.get("Host") or "").lower()

            def _file(self, name, headers=None):
                path = os.path.normpath(os.path.join(PAGE_DIR, name))
                if not path.startswith(PAGE_DIR + os.sep) or not os.path.isfile(path):
                    return self._send(404, {"ok": False, "why": "not found"})
                with open(path, "rb") as f:
                    data = f.read()
                ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith("javascript"):
                    ctype += "; charset=utf-8"
                # the looks' typefaces may be read by an add-on's page, whose frame has another origin (fonts ask for this); nothing else may
                self._send(200, data, ctype, headers=headers or ({"Access-Control-Allow-Origin": "*"} if name.replace("\\", "/").startswith("fonts/") and ctype == "font/woff2" else None))

            # -- routes
            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

            def do_PUT(self):
                self._route("PUT")

            def do_DELETE(self):
                self._route("DELETE")

            def do_OPTIONS(self):
                self._route("OPTIONS")

            def _route(self, method):
                try:
                    u = urllib.parse.urlparse(self.path)
                    path = u.path
                    if path == "/door" or path.startswith(("/addon", "/textlink")):
                        if not self._local_only():
                            web.desk.log.warning("refused %s %s from outside", method, path)
                            return self._send(403, {"ok": False, "refused": True,
                                                    "why": "only from this computer"})
                        if path == "/door":
                            return self._door(method)
                        return self._link(method, path)
                    if method == "GET" and path == "/":
                        # a frame on the page (an add-on's page, an email, a file) may never go to an outside address, even by its own script
                        return self._file("index.html" if web._signed_in(self._token()) else
                                          "signin.html" if not web._has("accounts") or web.desk.accounts.secret(name="page password") else "first.html",
                                          headers={"Content-Security-Policy": "frame-src 'self' blob:"})
                    if method == "GET" and path == "/sw.js":
                        return self._file("sw.js")
                    if method == "POST" and path == "/first_password":
                        if not self._same_page() or not self._local_only():
                            return self._send(403, {"ok": False, "why": "The first password is chosen on the computer your assistant runs on."})
                        return self._welcome(web._first_password(self._body().get("password")))
                    if method == "GET" and path.startswith("/page/"):
                        return self._file(path[len("/page/"):])
                    if method == "POST" and path == "/sign_in":
                        if not self._same_page():
                            return self._send(403, {"ok": False, "why": "not from the assistant's page"})
                        b = self._body()
                        return self._welcome(web.sign_in(password=b.get("password"), sign_out_everywhere=bool(b.get("everywhere"))))
                    token = self._token()
                    if not web._signed_in(token):
                        return self._send(401, {"ok": False, "why": "sign in first"})
                    if method == "POST" and path == "/sign_out":
                        if not self._same_page():
                            return self._send(403, {"ok": False, "why": "not from the assistant's page"})
                        web._sign_out(token, bool(self._body().get("everywhere")))
                        return self._send(200, {"ok": True},
                                          headers={"Set-Cookie": f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
                    if method == "GET" and path == "/data":
                        q = urllib.parse.parse_qs(u.query)
                        args = json.loads((q.get("args") or ["{}"])[0])
                        return self._json(web.data(part=(q.get("part") or [""])[0], args=args))
                    if method == "POST" and path == "/press":
                        if not self._same_page():
                            return self._send(403, {"ok": False, "refused": True, "why": "not from the assistant's page"})
                        what = self._body(MAX_FILES)
                        if isinstance(what, dict) and what.get("kind") in AT_HOME and not self._local_only():
                            return self._send(403, {"ok": False, "refused": True,
                                                    "why": AT_HOME[what["kind"]] + " works only on the computer your assistant runs on."})
                        return self._json(web.press(what=what))
                    if method == "GET" and path == "/refresh":
                        return self._events()
                    return self._send(404, {"ok": False, "why": "not found"})
                except (ValueError, KeyError, TypeError) as e:
                    return self._send(400, {"ok": False, "why": f"bad request ({type(e).__name__})"})
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return None
                except Exception as e:  # noqa: BLE001 - the server keeps running; the log says what failed
                    web.desk.log.exception("request %s %s failed", method, self.path)
                    try:
                        return self._send(500, {"ok": False, "why": f"{type(e).__name__}"})
                    except OSError:
                        return None

            def _door(self, method):
                if method != "POST":
                    return self._send(405, {"ok": False})
                if not web._has("tools"):
                    return self._send(503, _not_built("tools"))
                r = web.desk.tools.serve(request=self._body(MAX_FILES), token=self.headers.get("X-Desk-Pass"))
                if not isinstance(r, dict):                      # a part that answers with a list (the text conversations)
                    r = {"ok": True, "result": r}
                return self._send(403 if r.get("refused") else 200, r)

            def _link(self, method, path):
                route = web._routes.get(path)
                if route is None:
                    return self._send(404, {"ok": False, "why": "not found"})
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_FILES:
                    self.close_connection = True
                    return self._send(413, {"ok": False})
                kind, handler = route
                # the body is never named here: the handler takes it out of its request, so a large answer is not held by the server too
                if kind == "json":                  # the text link: token and parsed JSON in, a dict out
                    if method != "POST":
                        self.close_connection = True
                        return self._send(405, {"ok": False})
                    return self._send(200, handler({"token": self.headers.get("X-Desk-Token"),
                                                    "body": json.loads((self.rfile.read(n) if n else b"") or b"{}")}))
                r = handler({"method": method, "path": path, "headers": dict(self.headers.items()),
                             "body": self.rfile.read(n) if n else b""}) or {}
                data = r.get("body") or b""
                self.send_response(int(r.get("status") or 200))
                heads = {str(k): str(v) for k, v in (r.get("headers") or {}).items()}
                heads.setdefault("Content-Length", str(len(data)))
                for k, v in heads.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)
                return None

            def _events(self):
                q = queue.Queue()
                with web._clients_lock:
                    for m in [json.dumps({"page": web._page_id()}), web._banner or '{"banner": ""}', *web._asked.values()]:
                        q.put(m)
                    web._clients.append(q)
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15)
                        except queue.Empty:
                            msg = ""
                        if msg is None:
                            break
                        self.wfile.write((f"data: {msg}\n\n" if msg else ": ping\n\n").encode())
                        self.wfile.flush()
                except (OSError, socket.error):
                    pass
                finally:
                    with web._clients_lock:
                        if q in web._clients:
                            web._clients.remove(q)

        return Handler
