"""Safety gate (map part "gate"): the only way anything leaves, changes or is thrown away.

Owns the Draft and Action log records (tables drafts and action_log) and its own one-use yeses. Builds every email itself
(7-bit MIME, CRLF), so what goes is exactly the draft that was shown.

Only the gate may send or change: it holds a private key object, made when it is made, and hands it (as _key=) to
mailsvc.send_raw, mailsvc.change, mailsvc.listen for any op that sends or changes, texts.send_raw, cal.change and
contacts.change; each of those refuses a call without that same object (is_gate_key below).

Authority, as other parts pass it (plain dicts):
  {"by": "press", "press": {"id": <one-use press id>, "type": <action type>, "items": [...], "yes": <gate yes id, when the
      gate showed a list>}}                                   your press on the page (web.press makes it)
  {"by": "words", "role": "main", "message_id": ...}         your own chat message, from the server's record of the turn
                                                             (tools.serve takes it from the pass, never from the model;
                                                             the pass, and so this authority, dies when the turn ends)
  {"by": "helper", "role": "card" | "addition", "card": ...}  a card's helper in its card's turn
  {"by": "rule", "rule": <rule id>}                          a rule; rules.permits must agree
  {"by": "program", "part": "contacts.fill"}                 contacts that fill in by themselves: contact_add, and
                                                             contact_remove of a contact it added (note 47)
  {"by": "press" | "app", "yes": <gate yes id>}              for gate.send only: a yes the gate itself made
                                                             (approve_send, unsubscribe, app_mark), used once
A press's items are compared with the action's exactly, and an empty or missing list never matches; what is then done is
done to those items: the contact's id, the event's id (for an add: the event's own new id, or the UID of its ics; for a new
contact: any name for it).
Mail items are {"mailbox", "message_id", "date" (ms)}. Draft states: waiting, not_sent (failed, with why; Send is back),
not_known (handed over, ending not known; Send off), sent, dropped. A send still running shows as "sending".

Build guard: while build_guard.json says true, in the data folder or at the build root (a file the finished desk does not
ship), a one-click unsubscribe posts only to an example.test host and no text is sent.
"""
import base64
import datetime as dt
import email.policy
import email.utils
import hashlib
import html
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import urllib.parse
import urllib.request
import uuid
from email.message import EmailMessage

from assistant import dbx

BUILD_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_FILE = "build_guard.json"
SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, mailbox TEXT, content TEXT NOT NULL, fingerprint TEXT NOT NULL,
  state TEXT NOT NULL, message_id TEXT, handed_at TEXT, card TEXT, sub_card TEXT, then_do TEXT, wait_until TEXT,
  wait_for TEXT, source TEXT, why TEXT, matched_to TEXT, created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS drafts_state ON drafts(state);
CREATE TABLE IF NOT EXISTS action_log (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, what TEXT NOT NULL, items TEXT, by TEXT, detail TEXT, undo TEXT,
  card TEXT, undone_at TEXT);
CREATE INDEX IF NOT EXISTS action_log_at ON action_log(at);
CREATE TABLE IF NOT EXISTS gate_yes (id TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, made_at TEXT NOT NULL,
  used_at TEXT, by TEXT);
CREATE TABLE IF NOT EXISTS gate_press (id TEXT PRIMARY KEY, used_at TEXT NOT NULL, what TEXT);
CREATE TABLE IF NOT EXISTS gate_capped (id INTEGER PRIMARY KEY, at TEXT NOT NULL, what TEXT);
CREATE TABLE IF NOT EXISTS gate_marks (id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL, session TEXT, mode TEXT,
  made_at TEXT NOT NULL, used_at TEXT);
CREATE TABLE IF NOT EXISTS app_actions (id INTEGER PRIMARY KEY, tool TEXT NOT NULL, input TEXT NOT NULL, connector TEXT,
  asker TEXT, card TEXT, text TEXT NOT NULL, state TEXT NOT NULL, press TEXT, made TEXT NOT NULL, updated TEXT NOT NULL)
"""
APP_TEXT_MOST = 20_000                   # an Allow's text is shown whole up to this many letters (note 49)

# ---- who may use which tool (ROLES in build.py; gate.allowed's map text) -------------------------------------------
LOOK = {"look.cards", "look.rules", "look.past_card", "look.texts", "look.text_file", "look.text_link", "look.formats"}
MAIL_READ = {"mail.find", "mail.search", "mail.read", "mail.attachment", "mail.accounts", "mail.calendars",
             "mail.events", "mail.contacts"}
NO_YES = {"mark_read", "mark_unread", "flag", "unflag", "move", "take_back", "event_add", "event_change",
          "event_remove", "contact_add", "contact_change"}
MAIL_CHANGE = {"mail." + t for t in NO_YES} | {"mail.contact_remove", "mail.draft"}
ACT = {"act.write", "act.close", "act.sub_close", "act.wait", "act.draft", "act.propose", "act.vote", "act.rule_used"}
CARD_TOOLS = LOOK | MAIL_READ | MAIL_CHANGE | ACT | {"ask"}
# main writes or parks a card only by asking that card; it closes one only at your own chat message (main.close_card, decision 155)
MAIN_TOOLS = (CARD_TOOLS - {"ask", "act.write", "act.close", "act.sub_close", "act.wait"}) | {
    "look.hide_list",                    # the hide list: the main session only (note 28)
    "mail.archive", "mail.trash", "mail.delete_forever", "main.reserved", "main.ask_card", "main.propose_change",
    "main.open_card", "main.close_card"}
APP_TOOLS = {"apptools.list", "apptools.use"}      # his Claude app's tools: card helpers and the main session only (note 49)
ROLE_TOOLS = {
    "card": CARD_TOOLS | APP_TOOLS | {"act.build_list"},     # an add-on's card only: changes.revise refuses any other card (decision 181)
    "sorting": set(),                    # nothing but its answer
    "main": MAIN_TOOLS | APP_TOOLS,
    "apprun": {"apptools.check"},        # a connector run's hook: is this call allowed? Nothing else
    "builder": set(),                    # writes only in its additions folder (run line), never sends: no door tools
    # further narrowed to what its pass names; apptools only for the one Claude connection its record names (tools.apptools holds it to that one)
    "addition": (CARD_TOOLS - {"look.text_link"}) | {"act.bring_in", "act.own_card"} | APP_TOOLS | {"apptools.answer"},
    "page": {"ask"} | APP_TOOLS | {"apptools.answer"},     # a page piece asks, and with a connection uses it and reads its own answers (decision 163)
    "app": {"app.mark", "app.send"},     # the Claude app connector
    # a card's own interface (decision 183): it reads, and nothing else; its input goes back to the card's helper through the page (decision 187)
    "interface": (LOOK - {"look.text_file", "look.text_link", "look.formats"}) | (MAIL_READ - {"mail.attachment"}),
}

TYPES = NO_YES | {"archive", "trash", "delete_forever", "contact_remove", "hide"}   # hide: a rule's, or your press; never in NO_YES (note 35)
MAIL_TYPES = {"mark_read", "mark_unread", "flag", "unflag", "move", "take_back", "archive", "trash", "delete_forever"}
EVENT_TYPES = {"event_add", "event_change", "event_remove"}
CONTACT_TYPES = {"contact_add", "contact_change", "contact_remove"}
CHANGE = {"mark_read": "read", "mark_unread": "unread", "flag": "flag", "unflag": "unflag", "move": "move",
          "take_back": "take_back", "archive": "archive", "trash": "trash", "delete_forever": "delete"}
INVERSE = {"mark_read": "unread", "mark_unread": "read", "flag": "unflag", "unflag": "flag"}
# where a move lands, by a folder's role or by any whole part of its path (any case, any prefix); junk counts as trash
LANDS = {"archive": "archive", "archives": "archive", "all mail": "archive",
         "trash": "trash", "deleted items": "trash", "deleted messages": "trash", "deleted": "trash", "bin": "trash",
         "junk": "trash", "spam": "trash", "junk email": "trash", "junk e-mail": "trash", "bulk mail": "trash"}
ROLES = ("inbox", "sent", "drafts", "junk", "trash", "archive")
STORE_STATE = {"mark_read": "read", "mark_unread": "unread", "flag": "flagged", "unflag": "unflagged",
               "archive": "archived", "take_back": "unarchived"}
STORE_BACK = {"mark_read": "unread", "mark_unread": "read", "flag": "unflagged", "unflag": "flagged",
              "archive": "unarchived"}
EMAIL_KINDS = {"email", "reply", "reply_all", "forward", "invite_answer", "unsubscribe"}
KINDS = EMAIL_KINDS | {"text", "addition", "event"}
CHANNEL = {"text": "text", "addition": "addition", "event": "event"}       # every other kind is "email"
SENDABLE = ("waiting", "not_sent")
SHOWN = ("waiting", "not_sent", "not_known")           # the draft states drafts() gives the page; one still being sent shows as "sending"
ENDING = {"sent": True, "not sent": False}
MATCH_WINDOW = dt.timedelta(minutes=2)
MARK_LIFE = dt.timedelta(minutes=10)
ASK_MODES = ("default", "auto")            # the modes in which the app was seen to ask (P25); any other, or none, is no mark
ADDRESS = re.compile(r"[!-~]+")              # plain ASCII with no space
BAD_IN_ADDRESS = re.compile(r"[\s<>\",;:()]")     # what the add-on's own check refuses
LINK = re.compile(r"https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]]")
ASK_TOP = {"archive": "archive works only in the top chat; tell the owner: ask in the top chat",
           "trash": "trash works only in the top chat; tell the owner: ask in the top chat",
           "delete_forever": "delete for good works only in the top chat; tell the owner: ask in the top chat"}
DAY_MS = 86400000


def _now():
    return dt.datetime.now()


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1


def _iso(t=None):
    return (t or _now()).isoformat(sep=" ", timespec="seconds")


def fingerprint(obj):
    """The same content gives the same print: sha256 of the canonical JSON."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def is_gate_key(desk, key):
    """True only for the gate's own private key object: the check every part that sends or changes makes."""
    g = getattr(desk, "gate", None)
    return key is not None and g is not None and key is getattr(g, "_key", None)


def build_guard(data_dir):
    """True while a build_guard.json saying true is in the data folder or at the build root."""
    for d in (data_dir, BUILD_ROOT):
        try:
            with open(os.path.join(d, GUARD_FILE), encoding="utf-8") as f:
                if json.load(f).get("build_guard") is True:
                    return True
        except (OSError, ValueError, AttributeError):
            continue
    return False


def _whole_letters(v):
    """The same content with each half character (an emoji cut in two) replaced by the mark that will go, so what is shown is what is sent."""
    if isinstance(v, str):
        return v if v.isascii() else dbx.safe(v)
    if isinstance(v, dict):
        return {k: _whole_letters(x) for k, x in v.items()}
    return [_whole_letters(x) for x in v] if isinstance(v, (list, tuple)) else v


def _reach(vcard):
    """The email addresses and phone numbers on a contact's card, in its order."""
    lines = re.split(r"\r?\n", re.sub(r"\r?\n[ \t]", "", str(vcard or "")))      # not splitlines(): a card's line ends only there
    got = [m.group(1).strip() for x in lines if (m := re.match(r"(?:[\w-]+\.)?(?:EMAIL|TEL)(?:;(?:\"[^\"]*\"|[^\":])*)?:(.+)$", x, re.I))]
    return list(dict.fromkeys(re.sub(r"^(tel|mailto):", "", x, flags=re.I) for x in got if x))


def _items_key(items):
    return sorted(json.dumps(i, sort_keys=True) for i in items or [])


def _list(v):
    if not v:
        return []
    return [v] if isinstance(v, str) else [str(a) for a in v]


def _bare_addrs(v):
    """Address lines -> one lower-case bare address per item ("Kim Example <kim@x>, lee@x" gives two)."""
    return [a.lower() for _, a in email.utils.getaddresses(_list(v)) if "@" in a]


def _bare_id(mid):
    return str(mid or "").strip().strip("<>")


def _channel(kind):
    return CHANNEL.get(kind, "email")


def _ids(v):
    """The Message-IDs in a header's words, folded or not, each "<...>" and plain ASCII."""
    return [x for x in re.findall(r"<[^<>\s]+>", re.sub(r"\r?\n[ \t]+", " ", str(v or ""))) if x.isascii() and len(x) < 900]


def _same_number(a, b):
    """The same phone number, with or without its country or area code (7 digits at least)."""
    a, b = re.sub(r"\D", "", str(a or ""))[-10:], re.sub(r"\D", "", str(b or ""))[-10:]
    return min(len(a), len(b)) >= 7 and (a.endswith(b) or b.endswith(a))


def _guests(v):
    """An event's guests (addresses, or {"email": ...}) -> one bare lower-case address each; ValueError for one that is not."""
    out = []
    for g in [v] if isinstance(v, (str, dict)) else v or []:
        g = str((g.get("email") if isinstance(g, dict) else g) or "")
        got = _bare_addrs(re.sub(r"^\s*mailto:", "", g, flags=re.I))
        if not got or not all(_good_address(a) for a in got):
            raise ValueError(f"not an email address among the guests: {g[:120]}")
        out += got
    return list(dict.fromkeys(out))


def _good_address(a):
    return bool(ADDRESS.fullmatch(a)) and not BAD_IN_ADDRESS.search(a) and a.count("@") == 1 and all(a.split("@"))


def _one_line(s):
    """Header words as one line: the subject shown is the one that goes."""
    return re.sub(r"[\r\n\x00-\x08\x0b-\x1f\x7f]+", " ", str(s or ""))


def _formatted(words):
    """The formatted part of an email: the same words, quoted lines in a quote, links live. Nothing else is added."""
    def line(s):
        out, at = [], 0
        for m in LINK.finditer(s):
            u = html.escape(m.group(0))
            out += [html.escape(s[at:m.start()]), f'<a href="{u}">{u}</a>']
            at = m.end()
        return re.sub(r"  ", "&nbsp; ", "".join(out) + html.escape(s[at:]))
    out, depth = [], 0
    for s in str(words or "").replace("\r\n", "\n").split("\n"):
        q = re.match(r"(?:> ?)*", s).group(0)
        n = q.count(">")
        step = "</blockquote>" * (depth - n) + '<blockquote type="cite" style="margin:0 0 0 .8ex;border-left:1px solid #ccc;padding-left:1ex">' * (n - depth)
        out.append(step + line(s[len(q):]) + "<br>")
        depth = n
    return "<html><body>" + "\n".join(out) + "</blockquote>" * depth + "</body></html>"


def _fold(name, items, sep):
    """A header of addresses or ids by hand, one item a line when it is long: the mail library would code or cut a long one."""
    lines, now = [], name + ":"
    for k, x in enumerate(items):
        x += sep if k < len(items) - 1 else ""
        if len(now) + 1 + len(x) > 76 and not now.endswith(":"):
            lines.append(now)
            now = ""
        now += " " + x
    return "\r\n".join(lines + [now]) + "\r\n"


def _subject(s):
    """The subject header by hand, so it reads back letter for letter: the mail library loses or doubles spaces between coded and plain words, and reads
    a =?...?= that is in the words themselves. Plain words are folded before a space; anything else goes whole in coded words."""
    s = s.strip(" \t")
    words =re.findall(r"\s*\S+", s)
    if re.fullmatch(r"[\t -~]*", s) and "=?" not in s and all(len(w) < 900 for w in words):
        lines = ["Subject:" + (" " if s else "")]
        for k, w in enumerate(words):
            if k and len(lines[-1]) + len(w) > 76:
                lines.append("")
            lines[-1] += w
        return "\r\n".join(lines) + "\r\n"
    parts = [""]
    for ch in s:                                     # a letter is never cut in two
        if len((parts[-1] + ch).encode()) > 42:
            parts.append("")
        parts[-1] += ch
    return "Subject: " + "\r\n ".join("=?utf-8?B?" + base64.b64encode(p.encode()).decode() + "?=" for p in parts) + "\r\n"


def _card_lines(vcard):
    """A contact's card as a set of its lines, without what the address book itself writes; the same rule as the add-on's cardLines (assistant-ops.js)."""
    out = set()
    for x in re.split(r"\r?\n", re.sub(r"\r?\n[ \t]", "", str(vcard or ""))):
        m = re.match(r"(?:[\w-]+\.)?([\w-]+)((?:;(?:\"[^\"]*\"|[^\":])*)?):(.*)$", x, re.S | re.A)
        if m and m.group(1).upper() not in ("BEGIN", "END", "VERSION", "PRODID", "REV", "UID"):
            out.add((m.group(1).upper(), ";".join(sorted(m.group(2).upper().replace('"', "").split(";"))), m.group(3).strip()))
    return out


CARD_WORDS = {"EMAIL": "email address", "TEL": "phone number", "FN": "name", "N": "name", "NOTE": "note", "ADR": "address", "ORG": "company", "TITLE": "job title",
              "BDAY": "birthday", "URL": "web page", "PHOTO": "picture"}


def _card_changes(left, now):
    """What is different between two cards, in plain words."""
    return ", ".join(sorted({CARD_WORDS.get(n, n.lower()) for n, _, _ in _card_lines(left) ^ _card_lines(now)})) or "something"


def _app_json(v):
    """A waiting action's input or asker, kept as JSON text, given back as it was kept."""
    try:
        return json.loads(v) if isinstance(v, str) else v
    except ValueError:
        return v


class Gate:
    def __init__(self, desk):
        self.desk = desk
        self._key = object()                 # the gate's own: handed only to the calls that send or change
        self._db = dbx.open(desk.data_dir)
        self._db.ensure(SCHEMA)
        self._running = set()
        self._run_lock = threading.Lock()

    def _has(self, part):
        return getattr(self.desk, part, None) is not None

    # ------------------------------------------------------------------------------------------------- allowed
    def allowed(self, role, tool, named=None):
        """What each role may use.  Takes: role (card, sorting, main, builder, addition, page, app, apprun), tool (e.g.
        "mail.read", "act.write", "ask"), named (an addition's pass: the tools it names).
        Gives: {"allowed": True/False, "why": ...}."""
        tools = ROLE_TOOLS.get(role)
        if tools is None:
            return {"allowed": False, "why": f"no such role: {role}"}
        if role in ("addition", "page"):
            ok = tool in set(named or []) and tool in tools
            return {"allowed": ok, "why": "" if ok else "an addition may use only what its pass names, never more than a card"}
        if tool.startswith("added."):
            ok = role in ("card", "main")       # then judged by changes.load for that role
            return {"allowed": ok, "why": "" if ok else f"{role} may not use added tools"}
        if tool in tools:
            return {"allowed": True, "why": ""}
        why = ASK_TOP.get(tool.removeprefix("mail.")) if role == "card" else ""
        if role == "main" and tool in ("act.write", "act.close", "act.sub_close", "act.wait"):
            why = "the main session writes, closes or parks a card only by asking that card (main.ask_card)"
        return {"allowed": False, "why": why or f"{role} may not use {tool}"}

    # --------------------------------------------------------------------------------------------------- draft
    def draft(self, draft):
        """Builds the complete message and holds it exactly as it would go, shown with a Send button; also your edits
        to a waiting draft, and Drop.
        Takes: draft {kind (email, reply, reply_all, forward, text, invite_answer, event, addition), mailbox, to, cc,
        bcc, subject, body, files [{name, type, base64}], answers {mailbox, message_id, date} (the email it answers or
        forwards), answer (accept/maybe/decline), event {..., guests; or action "edit"/"remove" with id and base, for an
        event that has guests}, calendar, conversation and to (a text's), card, sub_card, then ("close"/"wait"),
        wait_until, wait_for, source (who asks: page, card, addition, main, app)};
        or {id, source, card, ...edits} / {id, source, card, drop: True}.
        Gives: {"drafted": id, "fingerprint": ...}, or {"drafted": False, "why"/"offer"}: whatever fails, a reason is given."""
        try:
            return self._drafted(_whole_letters(draft))
        except Exception as e:  # noqa: BLE001 - never without a reason
            self.desk.log.error("draft: %s: %s", type(e).__name__, e)
            return {"drafted": False, "why": f"the draft could not be made ({str(e)[:160] or type(e).__name__})"}

    def _drafted(self, draft):
        if draft.get("id") is not None:
            return self._edit(draft)
        if self._has("settings") and self.desk.settings.get("sending_on") is False:
            return {"drafted": False, "offer": "sending_on", "why": "sending is off; turn it on to make drafts"}
        kind = draft.get("kind") or "email"
        if kind not in KINDS or kind == "unsubscribe":
            return {"drafted": False, "why": f"no such draft kind: {kind}"}
        c = {k: draft.get(k) for k in ("to", "cc", "bcc", "subject", "body", "files", "answer", "event", "calendar",
                                       "conversation", "answers")}
        mailbox = (draft.get("mailbox") or "").lower() or None
        card, sub = draft.get("card"), draft.get("sub_card")
        try:
            self._addresses(kind, c)
            c["files"] = self._files(c["files"], [])
            c["body"] = c["body"] or ""
            if kind in ("reply", "reply_all", "forward", "invite_answer"):
                why = self._answering(kind, c, mailbox)
                if why:
                    return {"drafted": False, "why": why}
                mailbox = mailbox or (c["answers"].get("mailbox") or "").lower()
                self._addresses(kind, c)                 # what the answered email gave, held to the same
            if kind == "event" and not c.get("calendar") and self._has("settings"):
                c["calendar"] = self.desk.settings.get("new_event_calendar")      # where a new event goes unless named
            c = _whole_letters(c)                        # what the answered email brought in too
            why = self._whole(kind, c, mailbox)
            if why:
                return {"drafted": False, "why": why}
            if card and not sub and self._has("cards"):      # last, so a refused draft opens no sub-card
                sub = (self.desk.cards.sub_open(card=card, draft=True) or {}).get("sub_card")  # None: no sub-cards
        except Exception as e:  # noqa: BLE001 - mail not linked, or a part failed: no draft, say why
            return {"drafted": False, "why": str(e) or type(e).__name__}
        now = _iso()
        with self._db.write() as con:
            did = con.execute(
                "INSERT INTO drafts(kind, mailbox, content, fingerprint, state, card, sub_card, then_do, wait_until, "
                "wait_for, source, created, updated) VALUES(?,?,?,?, 'waiting', ?,?,?,?,?,?,?,?)",
                (kind, mailbox, json.dumps(c), self._print(kind, mailbox, c), card, sub, draft.get("then"),
                 draft.get("wait_until"), draft.get("wait_for"), draft.get("source") or ("card" if card else "page"),
                 now, now)).lastrowid
        shown = self._shown(did)
        if self._has("web"):
            self.desk.web.refresh(change={"draft": shown})
        return {"drafted": did, "fingerprint": shown["fingerprint"], "sub_card": sub}

    @staticmethod
    def _addresses(kind, c):
        """Email recipients as one bare lower-case address per item; a text's "to" is its number, kept as given."""
        for k in ("to", "cc", "bcc"):
            if kind not in EMAIL_KINDS:
                c[k] = _list(c.get(k))
                continue
            pairs = email.utils.getaddresses([x for x in _list(c.get(k)) if x.strip()])
            bad = [n or a for n, a in pairs if not _good_address(a)]
            if bad:
                raise ValueError(f"not an email address in {k.capitalize()}: {', '.join(bad)[:120]}")
            c[k] = list(dict.fromkeys(a.lower() for _, a in pairs))
        if kind in EMAIL_KINDS:                          # each person once: the add-on refuses one named twice
            c["cc"] = [a for a in c["cc"] if a not in c["to"]]
            c["bcc"] = [a for a in c["bcc"] if a not in c["to"] + c["cc"]]
            c["subject"] = _one_line(c.get("subject"))
        c["subject"] = c.get("subject") or ""
        if isinstance(c.get("event"), dict) and "guests" in c["event"]:
            c["event"] = dict(c["event"], guests=_guests(c["event"]["guests"]))

    @staticmethod
    def _whole(kind, c, mailbox):
        """Is there enough to send it, as it stands? The same question for a draft, an edit and a send with no draft.
        Gives: why not, or ""."""
        if kind in EMAIL_KINDS:
            if not (c["to"] or c["cc"] or c["bcc"]):
                return "no recipient"
            if not mailbox:
                return "which mailbox it goes from"
        elif kind == "text" and not (c.get("conversation") or c["to"]):
            return "no conversation"
        elif kind == "event":
            ev = c.get("event") if isinstance(c.get("event"), dict) else {}
            if not (ev.get("guests") or ev.get("action") in ("edit", "remove")):
                return "an event with no guests needs no draft; it is saved through the gate's act"
            if not c.get("calendar"):
                return "which calendar it goes on"
        return ""

    def _files(self, files, had):
        """The draft's files, each with its contents now, so what is shown is what goes: given as base64, kept from the
        draft before the edit (the page gets only names), or read from a card's own files; no other file on the computer."""
        cards = os.path.realpath(os.path.join(self.desk.data_dir, "cards")) + os.sep
        left, out = list(had), []
        for f in files or []:
            if f.get("base64") is not None:
                out.append({k: f.get(k) for k in ("name", "type", "base64")})
            elif f.get("path"):
                path = os.path.realpath(str(f["path"]))
                if not os.path.isfile(path):                     # a whole old path: found by its part, cards\<card>\<file>, under the data folder (note 24)
                    parts = re.split(r"[\\/]", str(f["path"]))
                    at = max((i for i, p in enumerate(parts) if p.lower() == "cards"), default=None)
                    if at is not None and len(parts) - at == 3:
                        path = os.path.realpath(os.path.join(cards, *parts[at + 1:]))
                if not path.startswith(cards) or not os.path.isfile(path):
                    raise ValueError("a file can be attached only from its card's own files")
                with open(path, "rb") as fh:
                    out.append({"name": f.get("name") or os.path.basename(path), "type": f.get("type"),
                                "base64": base64.b64encode(fh.read()).decode("ascii")})
            else:
                kept = next((x for x in left if x.get("name") == f.get("name")), None)
                if kept is None:
                    raise ValueError(f"the file {f.get('name') or ''} has no contents")
                left.remove(kept)
                out.append(kept)
        return out

    def _own_addresses(self):
        """Every address of every mailbox Thunderbird holds (the owner's own), lower case."""
        out = set()
        for b in (self.desk.mailsvc.accounts() or {}).get("mailboxes") or []:
            out |= {str(a).lower() for a in [b.get("mailbox")] + list(b.get("identities") or []) if a}
        return out

    def _mailbox(self, mailbox):
        """That mailbox as the add-on gives it (kind: google, microsoft or other; identities: its own addresses), or {}."""
        for b in (self.desk.mailsvc.accounts() or {}).get("mailboxes") or []:
            if str(b.get("mailbox") or "").lower() == str(mailbox or "").lower():
                return b
        return {}

    def _answering(self, kind, c, mailbox):
        """Fills a reply, forward or invite answer from the email it answers. Gives: why not, or ""."""
        ref = dict(c.get("answers") or {})
        ref["mailbox"] = (ref.get("mailbox") or mailbox or "").lower()
        c["answers"] = ref
        if not (ref["mailbox"] and ref.get("message_id") and ref.get("date") is not None):
            return "which email it answers (mailbox, Message-ID and date)"
        if not self._has("mailsvc"):
            return "mail is not built yet"
        orig = self.desk.mailsvc.read(mailbox=ref["mailbox"], message_id=ref["message_id"], date=ref["date"]) or {}
        mid = "<" + _bare_id(orig.get("message_id") or ref["message_id"]) + ">"
        c["in_reply_to"] = mid
        c["references"] = " ".join(dict.fromkeys(_ids(orig.get("references")) + [mid]))
        subj = _one_line(orig.get("subject"))
        pre = "Fwd: " if kind == "forward" else "Re: "
        if not c["subject"]:
            c["subject"] = subj if subj.lower().startswith(pre.lower().strip()) else pre + subj
        if kind in ("reply", "reply_all") and not c["to"]:
            own = self._own_addresses() | {ref["mailbox"]}
            to = [a for a in _bare_addrs(orig.get("reply_to") or orig.get("from")) if a not in own]
            if not to:                                   # answering your own message: it goes to whom you wrote
                to = [a for a in _bare_addrs(orig.get("to")) if a not in own]
            c["to"] = list(dict.fromkeys(to))
            if kind == "reply_all":
                c["cc"] = list(dict.fromkeys(a for a in _bare_addrs(orig.get("to")) + _bare_addrs(orig.get("cc"))
                                             if a not in own and a not in c["to"]))
        if kind in ("reply", "reply_all", "forward"):
            when = orig.get("date")
            if isinstance(when, (int, float)):
                when = dt.datetime.fromtimestamp(when / 1000).strftime("%a %d %b %Y %H:%M")
            quote = "\n".join("> " + line for line in str(orig.get("text") or "").splitlines())
            c["body"] = (c["body"] + "\n\n" if c["body"] else "") + f"On {when}, {orig.get('from', '')} wrote:\n{quote}"
        if kind == "forward":
            for a in orig.get("attachments") or []:
                f = self.desk.mailsvc.attachment(mailbox=ref["mailbox"], message_id=ref["message_id"], date=ref["date"],
                                                 part=a.get("part")) or {}
                if f.get("base64") is not None:
                    c["files"].append({"name": f.get("name") or a.get("name"), "type": f.get("type"),
                                       "base64": f["base64"]})
        if kind == "invite_answer":
            if c["answer"] not in ("accept", "maybe", "decline"):
                return "an invite answer is accept, maybe or decline"
            if not self._has("cal"):
                return "the calendar is not built yet"
            me = self.desk.settings.get("first_name") if self._has("settings") else ""
            box = self._mailbox(ref["mailbox"])
            built = self.desk.cal.invite_reply(mailbox=ref["mailbox"], message_id=ref["message_id"], date=ref["date"],
                                               answer=c["answer"], my_name=me or "", identities=list(box.get("identities") or [])) or {}
            if not built.get("ok"):
                return built.get("why") or "the invite could not be read"
            if (built.get("me") or ref["mailbox"]) != ref["mailbox"]:
                c["send_as"] = built["me"]               # the invite names another of this mailbox's own addresses: it goes from that one
            c["to"] = c["to"] or _bare_addrs(built.get("to"))
            c["subject"] = _one_line(built.get("subject")) or c["subject"]
            c["body"] = c["body"] or built.get("subject") or ""
            c["calendar_part"] = built.get("calendar_part")
            c["ics_file"] = built.get("file")
            c["invite_uid"] = built.get("uid")
            # the Google calendar answer only for a Google mailbox, and only when the invite is on that mailbox's own
            # calendar; a Microsoft mailbox gets the email reply only
            found = self._on_calendar(built, ref["mailbox"]) if box.get("kind") == "google" else None
            c["on_google_calendar"] = bool(found)
            if found:
                c["calendar_event"] = found
                c["note"] = "Your answer will also be set on your own Google calendar."
        return ""

    def _on_calendar(self, built, mailbox):
        """Is this invite on that Google mailbox's own calendar? Gives: {calendar, id, etag} or None."""
        m = re.search(r"DTSTART[^:\r\n]*:(\d{8})", (built.get("calendar_part") or {}).get("text") or "")
        if not m or not built.get("uid"):
            return None
        day = dt.datetime.strptime(m.group(1), "%Y%m%d")
        got = self.desk.cal.events(date_from=int((day - dt.timedelta(days=1)).timestamp() * 1000),
                                   date_to=int((day + dt.timedelta(days=2)).timestamp() * 1000)) or {}
        for e in got.get("events") or []:
            if e.get("id") == built["uid"] and e.get("calendar") and \
                    str(e.get("calendar_owner") or "").lower() == str(mailbox).lower():
                return {"calendar": e["calendar"], "id": e["id"], "etag": e.get("etag")}
        return None

    def _edit(self, draft):
        """Your edits or Drop on a waiting draft: the page (you) any draft; a card's helper only its own card's; the
        main session and the Claude app only their own."""
        row = self._row(draft["id"])
        if row is None:
            return {"drafted": False, "why": "no such draft"}
        src = draft.get("source")
        if src == "page":
            mine = True
        elif src in ("card", "addition"):
            mine = row["card"] is not None and draft.get("card") is not None and str(row["card"]) == str(draft["card"])
        elif src in ("main", "app"):
            mine = row["source"] == src and row["card"] is None
        else:
            mine = False
        if not mine:
            return {"drafted": False, "why": "that draft is not yours to change"}
        if row["state"] not in SENDABLE or row["id"] in self._running:
            return {"drafted": False, "why": f"this draft is {row['state']} and cannot be changed"}
        taken = {"drafted": False, "why": "this draft was just sent or changed; look again"}
        still = f" WHERE id=? AND fingerprint=? AND state IN {SENDABLE}"     # a send that took it meanwhile wins
        if draft.get("drop"):
            with self._db.write() as con:
                if not con.execute("UPDATE drafts SET state='dropped', why=NULL, updated=?" + still,
                                   (_iso(), row["id"], row["fingerprint"])).rowcount:
                    return taken
            out = {"dropped": row["id"]}
        elif src == "app":                       # the door gives a kept Claude app draft the card made for it
            with self._db.write() as con:
                if not con.execute("UPDATE drafts SET card=?, then_do='close', updated=?" + still,
                                   (str(draft.get("card")), _iso(), row["id"], row["fingerprint"])).rowcount:
                    return taken
            out = {"drafted": row["id"], "fingerprint": row["fingerprint"]}
        else:
            c = json.loads(row["content"])
            had = c.get("files") or []
            if isinstance(draft.get("event"), dict):       # the event it is about stays the same one
                draft = dict(draft, event={**{k: v for k, v in (c.get("event") or {}).items()
                                              if k in ("id", "action", "base", "occurrence")}, **draft["event"]})
            for k in ("to", "cc", "bcc", "subject", "body", "files", "event", "calendar"):
                if k in draft:
                    c[k] = draft[k]
            try:
                if "files" in draft:
                    c["files"] = self._files(draft["files"], had)
                self._addresses(row["kind"], c)
            except ValueError as e:
                return {"drafted": False, "why": str(e)}
            mailbox = (draft.get("mailbox") or row["mailbox"] or "").lower() or None
            if c.get("send_as") and mailbox != row["mailbox"]:
                return {"drafted": False, "why": "this answer goes from the address the invite names; it cannot go from another mailbox"}
            why = self._whole(row["kind"], c, mailbox)
            if why:
                return {"drafted": False, "why": why}
            fp = self._print(row["kind"], mailbox, c)
            with self._db.write() as con:
                if not con.execute("UPDATE drafts SET content=?, mailbox=?, fingerprint=?, updated=?" + still,
                                   (json.dumps(c), mailbox, fp, _iso(), row["id"], row["fingerprint"])).rowcount:
                    return taken
            out = {"drafted": row["id"], "fingerprint": fp}
        if self._has("web"):
            self.desk.web.refresh(change={"draft": self._shown(row["id"])})
        return out

    @staticmethod
    def _print(kind, mailbox, c):
        return fingerprint({"kind": kind, "mailbox": mailbox, **{k: c.get(k) for k in (
            "to", "cc", "bcc", "subject", "body", "files", "answer", "event", "calendar", "conversation", "send_as")}})

    # ------------------------------------------------------------------------------------------- approve_send
    def approve_send(self, draft, press, typed=None):
        """Your Send button: what was on your screen must match what goes; a second yes for several; each yes works
        once, for that one item.  Takes: draft {id, fingerprint (what the page showed)}, or a list of them; press
        {id (one-use), second (a second press id, needed for several)}; typed {conversation, to, body} (a one-press
        text: the words and recipient as typed on your screen, compared with the draft; any difference is refused).
        Gives: the send's result, {"results": [...]}, or {"sent": False, "why"}."""
        items = draft if isinstance(draft, list) else [draft]
        press = press or {}
        if not items or not press.get("id"):
            return {"sent": False, "why": "no press"}
        if typed is not None:
            row = self._row((items[0] or {}).get("id")) if len(items) == 1 else None
            c = json.loads(row["content"]) if row is not None and row["kind"] == "text" else None
            t = _whole_letters({"conversation": typed.get("conversation") or None, "to": _list(typed.get("to")),
                                "body": typed.get("body") or ""})
            if c is None or (c.get("conversation") or None, _list(c.get("to")), c.get("body") or "") != \
                    (t["conversation"], t["to"], t["body"]):
                return {"sent": False, "why": "what you typed is not what would go; nothing was sent"}
        ids = [press["id"]]
        if len(items) > 1:
            if not press.get("second") or press["second"] == press["id"]:
                return {"sent": False, "why": "several at once need a second yes"}
            ids.append(press["second"])
        rows = []
        for it in items:
            row = self._row((it or {}).get("id"))
            if row is None:
                return {"sent": False, "why": f"no such draft: {(it or {}).get('id')}"}
            if row["state"] not in SENDABLE or row["id"] in self._running:
                return {"sent": False, "why": f"draft {row['id']} is {row['state']}", "draft": row["id"]}
            if it.get("fingerprint") != row["fingerprint"]:
                return {"sent": False, "why": "what was on your screen is not what would go; look again", "draft": row["id"]}
            rows.append(row)
        if not self._use_presses(ids, f"send {[r['id'] for r in rows]}"):
            return {"sent": False, "why": "that press was already used"}
        results = []
        for row in rows:
            yes = self._make_yes("send", f"{row['id']}:{row['fingerprint']}", "press:" + press["id"])
            results.append(self.send(draft=row["id"], authority={"by": "press", "yes": yes}))
        return {"results": results} if len(results) > 1 else results[0]

    # -------------------------------------------------------------------------------------------------- drafts
    def drafts(self, match=None):
        """The drafts waiting, not sent or not known, and every hand-over; with match, a copy that came back (a text
        or an addition's message, dated no more than 2 minutes before the hand-over) is matched to its hand-over once.
        Takes: match {channel ("text" or "addition"), conversation, words, time, message_id (the copy's own id), number
        (a text's: the other person's, as the store holds it in from_key; without it a text sent to a number, with no
        conversation, is not matched)} or nothing.
        Gives: {"drafts": [shown drafts], "handovers": [{"id", "kind", "message_id", "card", "sub_card", "channel",
        "conversation", "words", "time" (of the hand-over), "state", "matched_to"}]} or {"match": draft id or None}."""
        if match:
            return {"match": self._match(match)}
        with self._db.read() as con:
            rows = con.execute("SELECT * FROM drafts WHERE state IN (%s) OR handed_at IS NOT NULL ORDER BY id" % ",".join("?" * len(SHOWN)),
                               SHOWN).fetchall()
        drafts, hand = [], []
        for r in rows:
            d = self._shown_row(r)
            if r["state"] in SHOWN:
                drafts.append(d)
            if r["handed_at"]:
                conv = d.get("conversation") or ((d.get("to") or [None])[0] if r["kind"] == "text" else None)
                hand.append({"id": r["id"], "kind": r["kind"], "message_id": r["message_id"], "card": r["card"],
                             "sub_card": r["sub_card"], "channel": _channel(r["kind"]), "conversation": conv,
                             "words": d["body"], "time": r["handed_at"], "state": d["state"],
                             "matched_to": r["matched_to"]})
        return {"drafts": drafts, "handovers": hand}

    def _match(self, m):
        words = (m.get("words") or "").strip()
        when = dt.datetime.fromisoformat(str(m.get("time")).replace("Z", "+00:00")).replace(tzinfo=None)
        want = "text" if m.get("channel") == "text" else "addition"
        with self._db.write() as con:
            for r in con.execute("SELECT * FROM drafts WHERE handed_at IS NOT NULL AND matched_to IS NULL AND kind=? "
                                 "ORDER BY handed_at", (want,)).fetchall():
                c = json.loads(r["content"])
                handed = dt.datetime.fromisoformat(r["handed_at"])
                if self._same_place(c, m.get("conversation"), [m.get("number")] + _list(m.get("to"))) and \
                        (c.get("body") or "").strip() == words and when >= handed - MATCH_WINDOW:
                    con.execute("UPDATE drafts SET matched_to=? WHERE id=?", (str(m.get("message_id") or "?"), r["id"]))
                    return r["id"]
        return None

    @staticmethod
    def _same_place(c, conversation, numbers):
        """Did the draft go where that copy is? By the conversation; a draft that had only a number, by the number too
        (the link makes or finds the conversation itself, so its copy comes back under an id the draft never had)."""
        to = (c.get("to") or [None])[0]
        if c.get("conversation") or to is None:
            return bool(c.get("conversation")) and c["conversation"] == conversation
        return to == conversation or any(n and _same_number(to, n) for n in numbers)

    # ------------------------------------------------------------------------------------------------ app_mark
    def app_mark(self, mark=None, email=None):
        """Keeps the hook's one-time mark, and checks a Claude app send against it: same fingerprint, used once, and a
        mode in which the app is known to ask (default, auto); no mode, or any other, gives no mark.  Takes: mark {session, mode, email (the exact input) or fingerprint}, or
        email (the send).  Gives: {"kept": True} / {"kept": False, "why"}; or {"good": True, "yes": id} / {"good": False, "why"}."""
        if mark is not None:
            mode = str(mark.get("mode") or "").lower()
            if mode not in ASK_MODES:
                return {"kept": False, "why": "it is not known that the app asks you first in this permission mode"}
            if not (mark.get("fingerprint") or mark.get("email")):
                return {"kept": False, "why": "a mark names its exact email"}
            fp = mark.get("fingerprint") or fingerprint(mark.get("email"))
            with self._db.write() as con:
                con.execute("INSERT INTO gate_marks(fingerprint, session, mode, made_at) VALUES(?,?,?,?)",
                            (fp, mark.get("session"), mode, _iso()))
            return {"kept": True}
        fp = fingerprint(email)
        with self._db.write() as con:
            r = con.execute(f"SELECT id FROM gate_marks WHERE fingerprint=? AND used_at IS NULL AND made_at>=? "
                            f"AND mode IN {ASK_MODES} ORDER BY id LIMIT 1", (fp, _iso(_now() - MARK_LIFE))).fetchone()
            if r is None:
                return {"good": False, "why": "no matching one-time mark: the app did not ask you first"}
            con.execute("UPDATE gate_marks SET used_at=? WHERE id=?", (_iso(), r["id"]))
        return {"good": True, "yes": self._make_yes("send", "app:" + fp, "app")}

    # ---------------------------------------------------------------------------------------------- check_sent
    def check_sent(self, message_id=None, mailbox=None, draft=None, owner_checked=False, press=None, withdrawn=False):
        """For a send whose ending is not known: an email from you by its Message-ID, wherever in that mailbox it lies (a draft is not
        sent), a text by the same words outgoing
        in that conversation, dated no more than 2 minutes before the hand-over and not matched to another, an event
        with guests by its own id on its calendar. Found means sent, once per hand-over. Never sends again. With
        owner_checked and your press: 'I checked: it was not sent. Let me send again.' With withdrawn: the texts part
        says the link never took that text before a restart (it then is not sent).
        Takes: message_id + mailbox, or draft (id), or nothing (every one not known); owner_checked, press {id};
        withdrawn (with message_id: the text's hand-over).
        Gives: {"found": [ids], "not_found_yet": [ids], "running": [ids]}, for your press {"send_again": id}, for a
        withdrawn text {"withdrawn": id or None}."""
        if withdrawn:
            return self._withdrawn_text(message_id)
        if owner_checked:
            row = self._row(draft)
            if row is None or row["state"] != "not_known":
                return {"send_again": False, "why": "only a send whose ending is not known"}
            if row["id"] in self._running:
                return {"send_again": False, "why": "it is still sending"}
            if not press or not self._use_presses([press.get("id")], f"checked not sent {row['id']}"):
                return {"send_again": False, "why": "needs your press, once"}
            self._set(row["id"], state="not_sent", why="you checked: it was not sent")
            if self._has("web"):
                self.desk.web.refresh(change={"draft": self._shown(row["id"])})
            self.log(entry={"what": "checked_not_sent", "items": [row["id"]], "by": "press:" + press["id"]})
            return {"send_again": row["id"]}
        with self._db.read() as con:
            if draft is not None:
                rows = con.execute("SELECT * FROM drafts WHERE id=? AND state='not_known'", (int(draft),)).fetchall()
            elif message_id:
                rows = [r for r in con.execute("SELECT * FROM drafts WHERE state='not_known'").fetchall()
                        if _bare_id(r["message_id"]) == _bare_id(message_id)
                        and (not mailbox or (r["mailbox"] or "") == mailbox.lower())]
            else:
                rows = con.execute("SELECT * FROM drafts WHERE state='not_known'").fetchall()
        out = {"found": [], "not_found_yet": [], "running": []}
        for r in rows:
            if r["id"] in self._running:
                out["running"].append(r["id"])
                continue
            c = json.loads(r["content"])
            found, differs = None, ""
            try:
                if r["kind"] in EMAIL_KINDS and self._has("mailsvc"):
                    # the whole mailbox: sent mail is known by its From, as what is sent may lie in a folder Thunderbird does not mark as Sent
                    res = self.desk.mailsvc.search(mailbox=r["mailbox"], message_id=_bare_id(r["message_id"])) or {}
                    found = next((m for m in res.get("messages") or [] if m.get("sent") is not False and not (
                        m.get("folders") and all(f.get("role") == "drafts" for f in m["folders"]))), None)
                elif r["kind"] == "text" and self._has("store"):
                    handed = dt.datetime.fromisoformat(r["handed_at"])
                    taken = self._matched_ids(but=r["id"])
                    for m in self.desk.store.get(channel="text", direction="out", since=handed - MATCH_WINDOW) or []:
                        if (m.get("body") or "").strip() == (c.get("body") or "").strip() and \
                                self._same_place(c, m.get("thread"), [m.get("from_key")] + _list(m.get("to_keys"))) and \
                                str(m.get("message_id")) not in taken:
                            found = m
                            break
                elif r["kind"] == "event" and self._has("cal"):
                    found, differs = self._event_landed(c)
            except Exception as e:  # noqa: BLE001 - the look failed: not found yet, looked again next time
                self.desk.log.warning("check_sent %s: %s", r["id"], e)
            if differs:                      # it is on the calendar, but not as approved: not sent, and said plainly
                self._not_as_shown(r, c, found, differs)
                if self._has("web"):
                    self.desk.web.refresh(change={"draft": self._shown(r["id"]), "check": differs})
                self.log(entry={"what": "send_found", "items": [r["id"]], "by": "check", "card": r["card"],
                                "detail": {"ending": "not sent", "why": differs}})
                out["not_as_shown"] = out.get("not_as_shown", []) + [r["id"]]
                continue
            if not found:
                out["not_found_yet"].append(r["id"])
                if self._has("web"):
                    self.desk.web.refresh(change={"draft": self._shown(r["id"]), "check": "not found yet"})
                continue
            with self._db.write() as con:   # once per hand-over
                n = con.execute("UPDATE drafts SET state='sent', matched_to=?, updated=? WHERE id=? AND state='not_known'",
                                (str(found.get("message_id") or found.get("id") or r["message_id"]), _iso(),
                                 r["id"])).rowcount
            if not n:
                continue
            said = self._set_answer(r, c) if r["kind"] == "invite_answer" else ""
            if r["kind"] == "text":
                if r["card"] and self._has("store") and found.get("id") is not None:
                    self.desk.store.mark(ids=[found["id"]], state="sorted")
                self._after_send(r, c, save=False)
            else:
                self._after_send(r, c, save=r["kind"] != "event", said=said)
            out["found"].append(r["id"])
            if self._has("web"):
                self.desk.web.refresh(change={"draft": self._shown(r["id"]), "check": "found: sent" + (". " + said if said else "")})
            self.log(entry={"what": "send_found", "items": [r["id"]], "by": "check", "card": r["card"],
                            "detail": {"message_id": r["message_id"], "calendar": said or None}})
        return out

    def _matched_ids(self, but=None):
        """The copies already matched to a hand-over, other than this draft's own."""
        with self._db.read() as con:
            return {r[0] for r in con.execute("SELECT matched_to FROM drafts WHERE matched_to IS NOT NULL AND id IS NOT ?", (but,))}

    def _set_answer(self, row, c):
        """Your own answer on the Google calendar, once the email reply is known to have gone. The link reads the sending
        switch again as the add-on takes it. Gives: "" when it is set (or none was to be), or what to tell you."""
        if not c.get("on_google_calendar") or c.get("calendar_set") or not self._has("cal"):
            return ""
        ev = c.get("calendar_event") or {}
        try:
            r = self.desk.cal.change(action="answer", calendar=ev.get("calendar"), event_id=ev.get("id"), base=ev.get("etag"),
                                     answer=c.get("answer"), me=c.get("send_as") or row["mailbox"], _key=self._key) or {}
            why = "" if r.get("saved") else r.get("why") or (
                "the event changed on Google since the draft was made" if r.get("changed_on_server") else
                "the event is no longer on that calendar" if r.get("gone") else r.get("found_by") or "the calendar did not save it")
        except Exception as e:  # noqa: BLE001 - the email went; what the calendar said is told to you
            why = str(e)[:200] or type(e).__name__
        if why:
            self.desk.log.error("own answer on the calendar, draft %s: %s", row["id"], why)
            return (f"Your email answer ({c.get('answer')}) went, but your answer was not confirmed on your own Google calendar: "
                    f"{why}. Look at the event there.")
        c["calendar_set"] = True
        with self._db.write() as con:
            con.execute("UPDATE drafts SET content=? WHERE id=?", (json.dumps(c), row["id"]))
        return ""

    @staticmethod
    def _guests_differ(ev, server):
        """The saved event's guests against the ones approved (the organizer, you, counts for neither), and its title, place
        and times (an event already there under this id, from an earlier Send, may be the older version). Gives: "" or the
        event's real state, in plain words."""
        # a series is answered by one of its dates, whose times may be another's
        fields = ("title", "location") + (() if ev.get("all_day") or (server or {}).get("repeats") else ("start", "end"))
        other = [k for k in fields if ev.get(k) is not None and (server or {}).get(k) is not None
                 and str(ev[k]).strip() != str(server[k]).strip()]
        if other:
            return f"The event is on the calendar, but not as you approved it: its {', '.join(other)} there differs."
        if "guests" not in ev:
            return ""                             # the change left the guests alone
        try:
            org = set(_guests((server or {}).get("organizer") or []))
            there = (server or {}).get("guests")           # the add-on's own list of them; a calendar look gives attendees
            got = set(_guests((server or {}).get("attendees") if there is None else there)) - org
        except ValueError:
            org, got = set(), set()
        want = set(_guests(ev["guests"])) - org
        if got == want:
            return ""
        return (f"The event is on the calendar, but not as you approved it. Its guests there: {', '.join(sorted(got)) or 'none'}. "
                f"You approved: {', '.join(sorted(want)) or 'none'}.")

    def _not_as_shown(self, row, c, server, why):
        """An event saved without the approved guests is not sent. Its draft stays, now as a change to that event, so your
        next Send puts the guests right and never makes a second one."""
        ev = dict(c.get("event") or {})
        if (server or {}).get("etag") and ev.get("id"):
            ev.update(action="edit", base=server["etag"])
            c["event"] = ev
        with self._db.write() as con:
            con.execute("UPDATE drafts SET state='not_sent', why=?, content=?, fingerprint=?, updated=? WHERE id=?",
                        (why, json.dumps(c), self._print(row["kind"], row["mailbox"], c), _iso(), row["id"]))
        if row["card"] and self._has("cards"):
            self.desk.cards.note(card=row["card"], sub_card=row["sub_card"], line="Not sent. " + why, draft=row["id"])

    def _event_landed(self, c):
        """An event with guests whose save had no answer: is it on its calendar now, as the draft wanted?
        Gives: (the event or None, how it differs from what was approved, or "")."""
        ev = c.get("event") or {}
        if ev.get("start") is None or not ev.get("id"):
            return None, ""                       # no dates to look between: not found yet; your check decides
        start, end = int(ev["start"]), int(ev.get("end") or ev["start"])
        got = self.desk.cal.events(date_from=start - DAY_MS, date_to=end + DAY_MS,
                                   calendars=[c.get("calendar")] if c.get("calendar") else None) or {}
        here = [e for e in got.get("events") or [] if e.get("id") == ev["id"]]
        action = ev.get("action") or "add"
        if action == "remove":
            return ({"id": ev["id"]} if not here and not got.get("errors") else None), ""
        if ev.get("occurrence") is not None:          # the one date that was changed, among the dates of its series
            here = [e for e in here if e.get("recurrence_id") in (None, ev["occurrence"])] or here
        if action == "edit" and not (here and here[0].get("etag") and here[0].get("etag") != ev.get("base")):
            return None, ""
        return (here[0], self._guests_differ(ev, here[0])) if here else (None, "")

    def _withdrawn_text(self, message_id):
        """The texts part says a text from before a restart was never taken by the link: it is not sent."""
        with self._db.write() as con:
            r = con.execute("SELECT id FROM drafts WHERE kind='text' AND state='not_known' AND message_id=?",
                            (str(message_id or ""),)).fetchone()
            if r is None:
                return {"withdrawn": None}
            con.execute("UPDATE drafts SET state='not_sent', why=?, updated=? WHERE id=?",
                        ("the assistant restarted before the text link took it, so it was not sent", _iso(), r["id"]))
        self.log(entry={"what": "withdrawn_at_start", "items": [r["id"]], "by": "texts",
                        "detail": {"message_id": message_id}})
        if self._has("web"):
            self.desk.web.refresh(change={"draft": self._shown(r["id"])})
        return {"withdrawn": r["id"]}

    # ---------------------------------------------------------------------------------------------------- send
    def send(self, draft, authority):
        """The one sender: email, text, invite answers, events with guests and unsubscribe emails. Saved as not known
        before anything is handed over; only the answer or check_sent changes that.
        Takes: draft (a draft id; or, for a send with no draft (the Claude app, a rule), the whole message as for
        gate.draft), authority (see the top of this file).  Gives: {"sent": True/False/None, "draft": id, "why"};
        None means not known (Send stays off until it is). "calendar" is there when an invite answer's email went but your
        answer was not confirmed on your own Google calendar: the words that say so."""
        authority, cap = authority or {}, None
        if isinstance(draft, dict):           # a send with no draft: nothing is recorded while sending is off
            if self._has("settings") and self.desk.settings.get("sending_on") is False:
                self.log(entry={"what": "send_refused", "items": [], "by": self._by(authority),
                                "detail": {"why": "sending is off", "kind": draft.get("kind") or "email"}})
                return {"sent": False, "why": "sending is off"}
            row = self._record_send(draft, authority)
            if isinstance(row, str):
                self.log(entry={"what": "send_refused", "items": [], "by": self._by(authority),
                                "detail": {"why": row, "kind": draft.get("kind") or "email"}})
                return {"sent": False, "why": row}
        else:
            row = self._row(draft)
        if row is None:
            return {"sent": False, "why": "no such draft"}
        did, c = row["id"], json.loads(row["content"])
        if self._has("settings") and self.desk.settings.get("sending_on") is False:
            return self._refuse_send(row, authority, "sending is off")
        if row["state"] not in SENDABLE:
            return {"sent": False, "draft": did, "why": f"this draft is {row['state']}"}
        by = authority.get("by")
        if by in ("press", "app"):
            target = f"{did}:{row['fingerprint']}" if by == "press" else "app:" + fingerprint(c.get("app_email"))
            if not self._use_yes(authority.get("yes"), "send", target):
                return self._refuse_send(row, authority, "no yes for this exact send, or it was already used")
            who = "press" if by == "press" else "app"
        elif by == "rule":
            if row["kind"] == "addition":
                return self._refuse_send(row, authority, "an addition's message goes only after your Send")
            if row["kind"] == "unsubscribe":
                return self._refuse_send(row, authority, "a rule may only suggest an unsubscribe, never send it")
            if not self._has("rules"):
                return self._refuse_send(row, authority, "rules are not built yet")
            # judged on whom it really reaches: a text in a conversation goes to that conversation, whatever number is named
            # with it; an event goes to every guest. And on its words, all of them (only the saved ones may go).
            to, ev = list(c.get("to") or []), c.get("event") or {}
            if row["kind"] == "text" and c.get("conversation"):
                to = [c["conversation"]]
            if row["kind"] == "event":
                if (ev.get("action") or "add") != "add" or c.get("calendar") is None:
                    return self._refuse_send(row, authority, "a rule may not change or remove an event that has guests")
                to = list(ev.get("guests") or [])
            ok = self.desk.rules.permits(rule=authority.get("rule"), action={
                "type": "send", "kind": row["kind"], "mailbox": row["mailbox"], "to": to,
                "cc": c.get("cc") or [], "bcc": c.get("bcc") or [], "guests": list(ev.get("guests") or []),
                "conversation": c.get("conversation"), "subject": c.get("subject") or "", "words": c.get("body") or "",
                "event": {k: v for k, v in ev.items() if k != "id"} or None, "files": [f.get("name") for f in c.get("files") or []],
                "answers": c.get("answers")})
            if not (ok or {}).get("permits"):
                return self._refuse_send(row, authority, (ok or {}).get("why") or "the rule has no send permission for this")
            cap = self.desk.settings.get("rule_send_cap") if self._has("settings") else 0
            who = f"rule:{authority.get('rule')}"
        else:
            return self._refuse_send(row, authority, "no authority to send: needs your press, a rule's send "
                                                     "permission, or the Claude app's own ask")
        mid = row["message_id"] or (self._new_message_id(row["mailbox"]) if row["kind"] in EMAIL_KINDS
                                    else f"assistant-{uuid.uuid4().hex}")
        if row["kind"] == "event":
            c["event"] = dict(c.get("event") or {})
            c["event"].setdefault("id", str(uuid.uuid4()))   # its own id, so check_sent can find it
        mime = None
        if row["kind"] in EMAIL_KINDS:               # built before it counts as handed over: what cannot be built is not sent
            try:
                mime = self._mime({**row, "message_id": mid}, c)
            except Exception as e:  # noqa: BLE001 - nothing was handed over
                why = f"this email could not be built ({str(e)[:120] or type(e).__name__})"
                self._set(did, state="not_sent", why=why)
                self.log(entry={"what": "send_refused", "items": [did], "by": self._by(authority), "card": row["card"],
                                "detail": {"why": why, "kind": row["kind"]}})
                return {"sent": False, "draft": did, "why": why}
        with self._run_lock:
            if did in self._running:
                return {"sent": False, "draft": did, "why": "already sending"}
            self._running.add(did)
        try:
            # saved as not known, with its Message-ID and time, before anything is handed over; Send goes off. Synced
            # to disk, so a power cut cannot roll it back to waiting after the add-on has sent it. A rule's send takes its
            # place under the daily cap in this same step, so sends at the same time, or a restart, cannot pass the cap.
            over = False
            with self._db.write(durable=True) as con:
                over = cap is not None and self._capped(con) >= cap
                n = 0 if over else con.execute(
                    "UPDATE drafts SET state='not_known', message_id=?, handed_at=?, content=?, why=NULL, "
                    "updated=? WHERE id=? AND fingerprint=? AND state IN ('waiting','not_sent')",
                    (mid, _iso(), json.dumps(c), _iso(), did, row["fingerprint"])).rowcount
                if n and cap is not None:
                    con.execute("INSERT INTO gate_capped(at, what) VALUES(?,?)", (_iso(), f"draft {did} {who}"))
            if over:
                return self._refuse_send(row, authority, f"the daily cap on rule sends ({cap}) is reached")
            if not n:
                return {"sent": False, "draft": did, "why": "already taken, or just changed"}
            row = self._row(did)
            res, said = self._hand_over(row, c, mime), ""
            if res.get("sent") is True:              # still running, so check_sent leaves it alone meanwhile
                said = self._set_answer(row, c) if row["kind"] == "invite_answer" else ""     # before "sent": a stop here is looked at again
                self._set(did, state="sent")
        finally:
            with self._run_lock:
                self._running.discard(did)
        log = {"what": "send", "items": [did], "by": who, "card": row["card"],
               "detail": {"kind": row["kind"], "mailbox": row["mailbox"], "to": c.get("to"), "cc": c.get("cc"),
                          "bcc": c.get("bcc"), "subject": c.get("subject"), "message_id": mid}}
        if res.get("sent") is True:
            self._after_send(row, c, save=row["kind"] not in ("text", "event"), result=res, said=said)
            kept = self.log(entry={**log, "detail": {**log["detail"], "ending": "sent", "calendar": said or None}, "undo": res.get("undo")})
            return {"sent": True, "draft": did, "message_id": mid, **({"calendar": said} if said else {}),
                    **({"undo": kept["saved"]} if res.get("undo") else {})}
        if res.get("sent") is False:
            if res.get("differs"):
                self._not_as_shown(row, c, res.get("server"), res["why"])
            else:
                self._set(did, state="not_sent", why=res.get("why") or "not sent")
            self.log(entry={**log, "detail": {**log["detail"], "ending": "not sent", "why": res.get("why")}})
            return {"sent": False, "draft": did, "why": res.get("why") or "not sent"}
        self.log(entry={**log, "detail": {**log["detail"], "ending": "not known", "why": res.get("why")}})
        self.check_sent(draft=did)
        now = self._row(did)
        if now["state"] == "sent":
            return {"sent": True, "draft": did, "message_id": mid}
        if now["state"] == "not_sent":            # the look found the event there, with other guests than approved
            return {"sent": False, "draft": did, "why": now["why"]}
        return {"sent": None, "draft": did, "message_id": mid,
                "why": res.get("why") or "it is not known whether it went; Send stays off until it is"}

    def _hand_over(self, row, c, mime=None):
        """Hands the message to the one part that sends it. Gives: {"sent": True/False/None, "why"}."""
        kind = row["kind"]
        try:
            if kind in EMAIL_KINDS:
                if not self._has("mailsvc"):
                    return {"sent": False, "why": "mail is not built yet"}
                r = self.desk.mailsvc.send_raw(mime=mime, mailbox=c.get("send_as") or row["mailbox"], to=c.get("to") or [],
                                               cc=c.get("cc") or [], bcc=c.get("bcc") or [],
                                               subject=c.get("subject") or "", message_id=row["message_id"],
                                               _key=self._key)
                r = r if isinstance(r, dict) else {}
                return {"sent": ENDING.get(r.get("ending")), "why": r.get("why")}
            if kind == "event":
                return self._hand_over_event(c)
            if kind == "text":
                if not self._has("texts"):
                    return {"sent": False, "why": "texts are not built yet"}
                if self._guard():
                    return {"sent": False, "why": "build guard: no text is sent while the assistant is being built"}
                r = self.desk.texts.send_raw(number=(c.get("to") or [""])[0], words=c.get("body") or "",
                                             conversation=c.get("conversation") or "", message_id=row["message_id"],
                                             _key=self._key) or {}
                return {"sent": ENDING.get(r.get("result")), "why": r.get("why")}
            if kind == "addition":
                if not self._has("runner"):
                    return {"sent": False, "why": "the session runner is not built yet"}
                r = self.desk.runner.addition(message={"addition": row["mailbox"], "to": c.get("to"),
                                                       "body": c.get("body"), "files": c.get("files"),
                                                       "conversation": c.get("conversation"), "id": row["message_id"]})
                return r if isinstance(r, dict) else {}
        except Exception as e:  # noqa: BLE001 - whatever happened during the hand-over, the ending is not known
            self.desk.log.error("hand-over of draft %s: %s: %s", row["id"], type(e).__name__, e)
            return {"sent": None, "why": f"no clear answer from the hand-over ({type(e).__name__})"}
        return {"sent": False, "why": f"no way to send a {kind}"}

    def _hand_over_event(self, c):
        """An event with guests: added, or an existing one with guests edited or removed. A clear refusal or a save
        that did not happen is not sent; no answer, or a write whose outcome the add-on could not see, is not known."""
        if not self._has("cal"):
            return {"sent": False, "why": "the calendar is not built yet"}
        ev = dict(c.get("event") or {})
        action = ev.pop("action", None) or "add"
        try:
            if action == "add":
                r = self.desk.cal.change(action="add", calendar=c.get("calendar"), event=ev, keep_guests=True,
                                         _key=self._key) or {}
                done = r.get("saved")
            elif action == "edit":
                fields = {k: v for k, v in ev.items() if k not in ("id", "base", "occurrence")}      # its guests too
                r = self.desk.cal.change(action="edit", calendar=c.get("calendar"), event_id=ev.get("id"),
                                         base=ev.get("base"), event=fields, occurrence=ev.get("occurrence"),
                                         guests_ok=True, _key=self._key) or {}
                done = r.get("saved")
            elif action == "remove":
                r = self.desk.cal.change(action="remove", calendar=c.get("calendar"), event_id=ev.get("id"),
                                         base=ev.get("base"), occurrence=ev.get("occurrence"), guests_ok=True,
                                         _key=self._key) or {}
                done = r.get("removed")
            else:
                return {"sent": False, "why": f"no such event change: {action}"}
        except Exception as e:  # noqa: BLE001 - the ending depends on what failed
            text = str(e)
            if type(e).__name__ in ("MailNoAnswer",) or "outcome unknown" in text or "no answer" in text:
                return {"sent": None, "why": f"no clear answer from the calendar ({text[:160]})"}
            return {"sent": False, "why": text[:200] or type(e).__name__}
        server = r.get("server")
        if r.get("guests") is not None:
            server = {**(server or {}), "guests": r["guests"]}
        if done:
            differs = self._guests_differ(ev, server) if action != "remove" and server is not None else ""
            if differs:
                return {"sent": False, "why": differs, "differs": True, "server": {**server, "etag": r.get("etag")}}
            # the kept copy of a removed or edited event stays with the log's line, for your Undo
            undo = {"type": "event_" + {"edit": "change"}.get(action, action), "calendar": c.get("calendar"), "event_id": ev.get("id"),
                    "etag": r.get("etag"), "kept": r["kept"], "date_only": bool(r.get("date_only")), "guests": True} \
                if action != "add" and r.get("kept") else None
            return {"sent": True, "why": "", "undo": undo}
        why = r.get("why") or r.get("found_by") or ("it changed on Google since it was shown" if
                                                   r.get("changed_on_server") or r.get("changed_since_shown") else
                                                   "the calendar did not save it")
        return {"sent": False, "why": why}

    def _guard(self):
        """Is the build guard on? (See the top of this file.)"""
        return build_guard(self.desk.data_dir)

    def _mime(self, row, c):
        """The whole email exactly as approved: a plain and a formatted part (and an invite answer's calendar part), then
        the files; 7-bit whatever the letters, CRLF, no Bcc header."""
        m = EmailMessage(policy=email.policy.SMTP)
        m["Date"] = email.utils.formatdate(localtime=True)
        # subject, addresses and ids are written by hand: the mail library codes or cuts one that is longer than a line
        top = _fold("From", [c.get("send_as") or row["mailbox"]], "") + _subject(_one_line(c.get("subject")))
        top += _fold("To", c["to"], ",") if c.get("to") else ""
        top += _fold("Cc", c["cc"], ",") if c.get("cc") else ""
        top += _fold("Message-ID", [row["message_id"]], "")
        replied, refs = _ids(c.get("in_reply_to"))[:1], _ids(c.get("references"))
        top += _fold("In-Reply-To", replied, "") if replied else ""
        top += _fold("References", refs, "") if refs else ""

        def part(s):
            # else the library may pick 8-bit, or leave in a control character the add-on refuses
            return {} if re.fullmatch(r"[\t\r\n -~]*", s) else {"cte": "quoted-printable"}
        body = c.get("body") or ""
        formatted = _formatted(body)
        m.set_content(body, charset="utf-8", **part(body))
        m.add_alternative(formatted, subtype="html", charset="utf-8", **part(formatted))
        cal = c.get("calendar_part")
        if cal and cal.get("text"):
            m.add_alternative(cal["text"], subtype="calendar", charset="utf-8", params={"method": "REPLY"}, **part(cal["text"]))
        f = c.get("ics_file")
        if f and f.get("text"):
            m.add_attachment(f["text"].encode("utf-8"), maintype="application", subtype="ics",
                             filename=f.get("name") or "invite.ics")
        for a in c.get("files") or []:
            data = base64.b64decode(a["base64"])
            name = _one_line(a.get("name")) or "file"
            ctype = str(a.get("type") or mimetypes.guess_type(name)[0] or "").split(";")[0].strip().lower()
            if not re.fullmatch(r"(application|audio|font|image|model|text|video)/[a-z0-9][a-z0-9.+_-]*", ctype):
                ctype = "application/octet-stream"        # an attached email or a made-up type goes as a plain file
            main, _, sub = ctype.partition("/")
            m.add_attachment(data, maintype=main, subtype=sub, filename=name)
        return top + m.as_bytes(policy=email.policy.SMTP).decode("ascii")

    def _after_send(self, row, c, save, result=None, said=""):
        """Store, index, card: what follows a send, from send or from check_sent finding it. said: what the card must also
        say (your answer not confirmed on your own calendar)."""
        answer = {"answer": c.get("answer")} if row["kind"] == "invite_answer" else {}
        mid, card = row["message_id"], row["card"]
        result = result or {}
        stored = None
        if save and self._has("store"):
            addition = row["kind"] == "addition"
            own_id = (result.get("id") if addition and result.get("id") else None) or _bare_id(mid)
            refs = [x for x in re.findall(r"<([^<>\s]+)>", str(c.get("references") or ""))]
            msg = {"channel": f"addition:{row['mailbox'] or ''}" if addition else "email",
                   "mailbox": row["mailbox"] or "", "message_id": own_id,
                   "thread": (refs[0] if refs else "") or _bare_id(c.get("in_reply_to")) or c.get("conversation")
                   or own_id, "folder": "Sent",
                   "date": _iso(), "direction": "out", "from_key": row["mailbox"],
                   "to_keys": (c.get("to") or []) + (c.get("cc") or []), "subject": c.get("subject"),
                   "body": c.get("body"), "in_reply_to": c.get("in_reply_to"), "refs": c.get("references"),
                   "card": card, "state": "sorted" if card else "new"}
            got = self.desk.store.save(messages=[msg]) or {}
            stored = ((got.get("new") or []) + (got.get("known") or []) or [None])[0]
            if self._has("index"):
                self.desk.index.add(messages=[msg])
            if card and stored is not None:
                self.desk.store.mark(ids=[stored], state="sorted")
        if card and self._has("cards"):
            self.desk.cards.note(card=card, sub_card=row["sub_card"], line=f"Sent: {c.get('subject') or row['kind']}" +
                                 (f". {said}" if said else ""), draft=row["id"], message_id=mid, **answer)
            if row["sub_card"]:
                if row["then_do"] == "wait":
                    self.desk.cards.wait(card=card, sub_card=row["sub_card"], until=row["wait_until"], whose=row["wait_for"])
                else:
                    self.desk.cards.sub_close(card=card, sub_card=row["sub_card"], reason="sent", evidence=mid, **answer)
            else:                                # once no other draft on it waits, a send from a card closes it (note 42), unless the work goes on
                with self._db.read() as con:        # after it: then wait parks the card for that reply instead (decision 152)
                    waits = con.execute("SELECT 1 FROM drafts WHERE card=? AND state='waiting' AND id<>?", (card, row["id"])).fetchone()
                if not waits and row["then_do"] == "wait":
                    self.desk.cards.wait(card=card, until=row["wait_until"], whose=row["wait_for"])
                elif not waits:
                    self.desk.cards.close(card=card, reason="sent", evidence=mid)
        elif not card and row["kind"] not in ("text", "event"):
            added = {}
            thread = msg["thread"] if save and self._has("store") else (_bare_id(c.get("in_reply_to")) or
                                                                       c.get("conversation"))
            if self._has("cards") and stored is not None:
                added = self.desk.cards.add_message(thread=thread, message=stored) or {}
            if not added.get("added") and self._has("sort") and stored is not None:
                self.desk.sort.new_mail(ids=[stored])

    def _record_send(self, msg, authority):
        """A send with no draft gets the same record (the Claude app's email, a rule's). The Claude app cannot put it on
        a card, and may send email only. An incomplete one is refused before anything is kept.
        Gives: the record, or why not (words)."""
        kind = msg.get("kind") or "email"
        if kind not in KINDS:
            return f"no such kind of send: {kind}"
        if authority.get("by") == "app" and kind != "email":
            return "the Claude app may send email only"
        c = _whole_letters({k: msg.get(k) for k in ("to", "cc", "bcc", "subject", "body", "files", "conversation", "in_reply_to",
                                                    "references", "event", "calendar")})
        mailbox = str(msg.get("mailbox") or "").lower() or None
        try:
            c["files"] = self._files(c["files"], [])
            self._addresses(kind, c)
            if kind == "event" and not c.get("calendar") and self._has("settings"):
                c["calendar"] = self.desk.settings.get("new_event_calendar")
            why = self._whole(kind, c, mailbox)
        except (ValueError, TypeError, AttributeError) as e:
            why = str(e)
        if why:
            return why
        card = msg.get("card") if authority.get("by") not in ("app",) else None
        if authority.get("by") == "app":
            c["app_email"] = msg
        now = _iso()
        with self._db.write() as con:
            did = con.execute("INSERT INTO drafts(kind, mailbox, content, fingerprint, state, card, source, created, updated) "
                              "VALUES(?,?,?,?, 'waiting', ?,?,?,?)",
                              (kind, mailbox, json.dumps(c), self._print(kind, mailbox, c), card,
                               "send:" + str(authority.get("by") or "unknown"), now, now)).lastrowid
        return self._row(did)

    def _refuse_send(self, row, authority, why):
        """A refused send. The record of a send that had no draft is dropped, so it never waits with Send on."""
        if str(row.get("source") or "").startswith("send:") and row["state"] in SENDABLE:
            self._set(row["id"], state="dropped", why=why)
        self.log(entry={"what": "send_refused", "items": [row["id"]], "by": self._by(authority), "card": row["card"],
                        "detail": {"why": why, "kind": row["kind"]}})
        return {"sent": False, "draft": row["id"], "why": why}

    @staticmethod
    def _capped(con):
        """How many of today's places under the daily cap are taken: each rule send takes one as it is handed over, however it
        ends. His own presses take none (decision 27)."""
        return con.execute("SELECT count(*) FROM gate_capped WHERE at>=?",
                           (dt.datetime.combine(dt.date.today(), dt.time()).isoformat(sep=" "),)).fetchone()[0]

    @staticmethod
    def _new_message_id(mailbox):
        dom = (mailbox or "").rsplit("@", 1)[-1] if "@" in (mailbox or "") else "assistant.invalid"
        return f"<assistant.{uuid.uuid4().hex}@{dom}>"

    # --------------------------------------------------------------------------------------------- unsubscribe
    def unsubscribe(self, message, press):
        """Unsubscribe by the message's own header: one-click post, or an email through the sender; a web page only as
        a link for you. Your press is the yes for that one item: it must be an unsubscribe press naming exactly this
        message; obeys the sending switch; never counts toward the daily cap, which is for rules, and is never refused by it; logged as a send.
        Takes: message {mailbox, message_id, list_unsubscribe, list_unsubscribe_post, card}, press {id, type
        ("unsubscribe"), items [{mailbox, message_id}]}.
        Gives: {"done": True, "how"} / {"done": False, "why" or "link"}."""
        if not press or not press.get("id"):
            return {"done": False, "why": "needs your press"}
        item = {"mailbox": str(message.get("mailbox") or "").lower(), "message_id": _bare_id(message.get("message_id"))}
        given = [{"mailbox": str(i.get("mailbox") or "").lower(), "message_id": _bare_id(i.get("message_id"))}
                 for i in press.get("items") or [] if isinstance(i, dict)]
        if press.get("type") != "unsubscribe" or _items_key(given) != _items_key([item]):
            return {"done": False, "why": "a press counts only for its own action and its exact message"}
        if self._has("settings") and self.desk.settings.get("sending_on") is False:
            return {"done": False, "why": "sending is off"}
        links = re.findall(r"<([^>]+)>", message.get("list_unsubscribe") or "")
        https = [u for u in links if u.lower().startswith("https://")]
        mailto = [u for u in links if u.lower().startswith("mailto:")]
        one_click = "list-unsubscribe=one-click" in (message.get("list_unsubscribe_post") or "").lower().replace(" ", "")
        if not (https or mailto):
            return {"done": False, "why": "the message has no unsubscribe header"}
        if not (one_click and https) and not mailto:
            if self._has("web"):
                self.desk.web.refresh(change={"open_link": https[0], "card": message.get("card")})
            return {"done": False, "link": https[0], "why": "this one needs its web page; the link is on the card"}
        if not self._use_presses([press["id"]], f"unsubscribe {item['message_id']}"):
            return {"done": False, "why": "that press was already used"}
        row = None
        if not (one_click and https):
            u = urllib.parse.urlparse(mailto[0])
            q = urllib.parse.parse_qs(u.query)
            row = self._record_send({"kind": "unsubscribe", "mailbox": message.get("mailbox"), "to": [urllib.parse.unquote(u.path)],
                                     "subject": (q.get("subject") or ["unsubscribe"])[0],
                                     "body": (q.get("body") or ["unsubscribe"])[0], "card": message.get("card")}, {"by": "press"})
            if isinstance(row, str):
                return {"done": False, "why": row}
        if one_click and https:
            ok, why = self._post_one_click(https[0])
            self.log(entry={"what": "unsubscribe", "items": [item], "by": "press:" + press["id"],
                            "card": message.get("card"), "detail": {"how": "one-click", "ok": ok, "why": why}})
            return {"done": ok, "how": "one-click", "why": why}
        yes = self._make_yes("send", f"{row['id']}:{row['fingerprint']}", "press:" + press["id"])
        r = self.send(draft=row["id"], authority={"by": "press", "yes": yes})
        self.log(entry={"what": "unsubscribe", "items": [item], "by": "press:" + press["id"],
                        "card": message.get("card"), "detail": {"how": "email", "draft": row["id"], "sent": r.get("sent")}})
        return {"done": r.get("sent") is True, "how": "email", "why": r.get("why", ""), "draft": row["id"]}

    def _post_one_click(self, url):
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if self._guard() and not (host == "example.test" or host.endswith(".example.test")):
            return False, "build guard: a one-click unsubscribe posts only to an example.test address while building"
        try:
            req = urllib.request.Request(url, data=b"List-Unsubscribe=One-Click", method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return 200 <= r.status < 300, f"HTTP {r.status}"
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"

    # ----------------------------------------------------------------------------------------------------- act
    def act(self, action, authority):
        """Mail, calendar and contact changes, each by its own rule (ROLES and the map text).
        Takes: action {type (mark_read, mark_unread, flag, unflag, move, take_back, archive, trash, delete_forever,
        event_add, event_change, event_remove, contact_add, contact_change, contact_remove), items (mail: [{mailbox,
        message_id, date}]; an event or contact: [its id]), folder, event, event_id, base, before, calendar, occurrence,
        ics (event_add, by a press only: the invite's calendar text, saved whole, its guests dropped; the press names its
        UID), contact {vcard, book_id, id}, card}, authority.
        Gives: {"done": True, "line", "undo": log id} (for a saved event also "event_id" and "base", its version mark; for a contact_add "contact_id"; for an event_add
        of one that is there already the line says so, undo is None and nothing is logged) /
        {"done": False, "why"} (a failed event_add also says its "event_id": asked again with that id in event it never
        makes a second event) / {"done": False, "needs_press": yes id, "list"} / {"done": False, "ask", "calendars"}
        (which calendar)."""
        action = dict(action or {})
        authority = authority or {}
        t = action.get("type")
        items = list(action.get("items") or [])
        if t not in TYPES:
            return {"done": False, "why": f"no such action: {t}"}
        if t in ("event_add", "event_change") and (action.get("event") or {}).get("guests"):
            return {"done": False, "why": "an event with guests goes to a draft", "draft": True}
        given = {str((action.get("event") or {}).get("id") or "")} | {str(i) for i in items if isinstance(i, (str, int))}
        items, why = self._named(t, items, action, authority.get("by"))
        # an event whose id the gate made itself, now or in an add that then failed, is never one the owner had
        ours = t == "event_add" and not why and not action.get("ics") and (items[0] not in given or self._made_before(items))
        if why:
            self.log(entry={"what": "refused:" + t, "items": items, "by": self._by(authority), "card": authority.get("card"),
                            "detail": {"why": why}})
            return {"done": False, "why": why}
        rules, extra = [t], None
        if t in ("move", "take_back"):
            # a move is judged by where it lands: into an archive folder it is archiving, into trash or junk trashing,
            # and it must pass that action's own rule (both, if it would be both)
            lands, why = self._lands(items, action.get("folder"))
            if why:
                self.log(entry={"what": "refused:" + t, "items": items, "by": self._by(authority),
                                "card": authority.get("card"), "detail": {"why": why}})
                return {"done": False, "why": why}
            rules = sorted(lands) or [t]
        for rule_t in rules:
            ok, why, extra = self._may_act(rule_t, items, action, authority)
            if not ok:
                self.log(entry={"what": "refused:" + t, "items": items, "by": self._by(authority),
                                "card": authority.get("card"), "detail": {"why": why, "judged_as": rule_t}})
                return {"done": False, "why": why}
        if extra:                                    # the list first, then one press
            if self._has("web"):
                self.desk.web.refresh(change={"needs_press": extra})
            return {"done": False, **extra}
        if t == "event_add":
            if not self._has("cal"):
                return {"done": False, "why": "the calendar is not built yet"}
            if not action.get("calendar") and self._has("settings"):
                action["calendar"] = self.desk.settings.get("new_event_calendar")
            try:
                cals = (self.desk.cal.calendars() or {}).get("calendars") or []
            except Exception as e:  # noqa: BLE001
                return {"done": False, "why": str(e) or type(e).__name__}
            writable = [k for k in cals if k.get("writable")]
            if not any(k.get("id") == action.get("calendar") for k in writable):
                return {"done": False, "ask": "Which calendar should this go on?",
                        "calendars": [{"id": k.get("id"), "name": k.get("name")} for k in writable],
                        "why": "no calendar you can write to" if not writable else "pick a calendar"}
        try:
            res, undo = self._do(t, items, action, ours)
        except Exception as e:  # noqa: BLE001 - the add-on said no, or is not linked
            res, undo = {"ok": False, "why": str(e) or type(e).__name__}, None
        if res.get("ok") is False:
            self.log(entry={"what": "failed:" + t, "items": items, "by": self._by(authority),
                            "card": authority.get("card"), "detail": {**res, "id_made_here": True} if ours else res})
            out = {"done": False, "why": res.get("why") or "it did not work", "failed": res.get("failed")}
            if res.get("draft"):
                out["draft"] = True
            if t == "event_add":
                out["event_id"] = (action.get("event") or {}).get("id")
            return out
        if res.get("already"):                       # nothing was done, so there is nothing to log, note or undo
            line = f"Already on your calendar: {res['already']}"
            if self._has("web"):
                self.desk.web.refresh(change={"line": line, "undo": None})
            return {"done": True, "line": line, "undo": None, "event_id": res.get("event_id"), "base": res.get("base")}
        line = self._line(t, res.get("items") or items, action, undo)     # what was really done, by subject or name
        if res.get("failed"):
            line += f"; not done for {len(res['failed'])}: {res['failed'][0].get('error') or 'the add-on could not do it'}"
        entry = self.log(entry={"what": t, "items": items, "by": self._by(authority), "card": authority.get("card"),
                                "detail": {k: action.get(k) for k in ("folder", "calendar")}, "undo": undo})
        log_id = entry["saved"] if undo is not None else None
        if self._has("web"):
            self.desk.web.refresh(change={"line": line, "undo": log_id})
        if authority.get("role") in ("card", "addition") and authority.get("card") and self._has("cards"):
            self.desk.cards.note(card=authority["card"], line=line, undo=log_id)     # a helper's change, on your press or not
        return {"done": True, "line": line, "undo": log_id,
                **({"event_id": res.get("event_id"), "base": res.get("base")} if t in EVENT_TYPES else {}),
                **({"contact_id": undo.get("contact_id")} if t == "contact_add" and undo else {})}     # the new contact's id (note 47)

    def _made_before(self, items):
        """Is this event's id one the gate made itself, for an add whose last try failed?"""
        with self._db.read() as con:
            r = con.execute("SELECT what, detail FROM action_log WHERE what IN ('event_add', 'failed:event_add') AND items=? ORDER BY id DESC LIMIT 1",
                            (json.dumps(items, default=str),)).fetchone()
        return r is not None and r["what"] == "failed:event_add" and bool((json.loads(r["detail"] or "null") or {}).get("id_made_here"))

    @staticmethod
    def _named(t, items, action, by):
        """The items an action is about, and what it then does, held to each other: the thing changed is always the thing
        named. Gives: (items, why not or "")."""
        if t in MAIL_TYPES or t == "hide":
            if not items:
                return items, "no email was named, so nothing was done"
            if not all(isinstance(i, dict) and i.get("mailbox") and i.get("message_id") for i in items):
                return items, "each email is named by its mailbox, Message-ID and date"
            return items, ""
        ev = action["event"] = dict(action.get("event") or {})
        if t in ("contact_change", "contact_remove"):
            action["contact"] = dict(action.get("contact") or {})
            where, key = action["contact"], "id"
        elif t in ("event_change", "event_remove"):
            where, key = action, "event_id"
        elif t == "event_add":
            where, key = ev, "id"
            if action.get("ics"):
                if by != "press":
                    return items, "an invite's calendar text is saved only with your press"
                text = re.sub(r"^BEGIN:VALARM[\s\S]*?^END:VALARM", "", re.sub(r"\r?\n[ \t]", "", str(action["ics"])), flags=re.M)
                uids = set(u.strip() for u in re.findall(r"^UID(?:;[^:\r\n]*)?:(.+)$", text, re.M))
                if len(uids) != 1 or ev.get("id") not in (None, "", *uids):
                    return items, "the invite's calendar text is not one event, or not the one named"
                ev["id"] = uids.pop()
        else:                                    # a new contact: there is nothing yet that a name could miss
            return items, ""
        if len(items) > 1 or not all(isinstance(i, (str, int)) and str(i) for i in items):
            return items, "name one at a time, by its id"
        if items and where.get(key) in (None, ""):
            where[key] = str(items[0])
        if items and str(items[0]) != str(where[key]):
            return items, "what was named is not what would be changed"
        if t == "event_add":
            ev[key] = str(ev.get(key) or uuid.uuid4())      # its own id, so asking again never makes a second event
        elif where.get(key) in (None, ""):
            return items, "which one was not named"
        return items or [str(where[key])], ""

    def _lands(self, items, folder):
        """Where a move or take back lands, read from the mailbox's own folders (by role and by name, any case, any
        prefix). Gives ({"archive"} / {"trash"} / both / empty, why not) ; a folder that cannot be found is refused."""
        want = str(folder or "").strip()
        if not want:
            return set(), "which folder it goes to"
        if not self._has("mailsvc"):
            return set(), "mail is not built yet"
        try:
            boxes = {str(b.get("mailbox") or "").lower(): b for b in (self.desk.mailsvc.accounts() or {}).get("mailboxes") or []}
        except Exception as e:  # noqa: BLE001 - not knowing where it lands, it is not moved
            return set(), f"cannot tell where that folder is ({str(e)[:120]}), so nothing was moved"
        lands = set()
        for box in {str(i.get("mailbox") or "").lower() for i in items} or {""}:
            folders = (boxes.get(box) or {}).get("folders")
            if folders is None:
                return set(), f"no such mailbox: {box}"
            low = want.lower()
            hit = next((f for f in folders if low in ROLES and str(f.get("role") or "").lower() == low), None) or \
                next((f for f in folders if str(f.get("path") or "").lower() == low), None)
            if hit is None:
                return set(), f"no folder {want} in {box}"
            path = str(hit.get("path") or "")
            parts = [p.strip().lower() for p in re.split(r"[/\\.]", path) if p.strip()]
            above = [f for f in folders if path.lower().startswith(str(f.get("path") or "").lower() + "/")]
            for f in [hit] + above:
                kind = LANDS.get(str(f.get("role") or "").lower())
                if kind:
                    lands.add(kind)
            lands |= {LANDS[p] for p in parts if p in LANDS}
            lands |= {LANDS[low]} if low in LANDS else set()
        return lands, ""

    def _may_act(self, t, items, action, a):
        by = a.get("by")
        if by == "press":
            p = a.get("press") or {}
            if t in ("archive", "trash"):
                return False, f"{t} is never a button", None
            if t == "delete_forever":
                why = self._use_press(p.get("id"), f"{t} {len(items)}", yes=p.get("yes"), kind="delete_forever",
                                      target=json.dumps(_items_key(items)))
                if why:
                    return False, why, None
                return True, "", None
            if p.get("type") != t or not p.get("items") or _items_key(p["items"]) != _items_key(items):
                return False, "a press counts only for its own action and its exact items", None
            why = self._use_press(p.get("id"), f"{t} {len(items)}")
            return (False, why, None) if why else (True, "", None)
        if by == "words":
            # your own message, from the server's record of the turn: it covers every item named in calls of this
            # type during that turn (the pass, and with it this authority, ends with the turn). A main turn started by a
            # card helper's request or a card's reply carries no chat message of yours: it may mark and move, no more.
            if a.get("role") != "main":
                return False, "your own words count only from your chat", None
            chat = str(a.get("message_id") or "").startswith("chat:")
            if t in NO_YES:
                return True, "", None
            if not chat:
                return False, f"{t.replace('_', ' ')} only in a turn your own chat message started", None
            if t in ("archive", "trash"):
                return True, "", None
            if t in ("contact_remove", "delete_forever"):
                yes = self._make_yes(t, json.dumps(_items_key(items)), "words:" + str(a["message_id"]))
                return True, "", {"needs_press": yes, "type": t, "list": items}
            return False, "no such action", None
        if by == "helper":
            if a.get("role") not in ("card", "addition") or not a.get("card"):
                return False, "a helper acts only in its own card's turn", None
            if t in NO_YES:
                return True, "", None
            return False, {**ASK_TOP, "contact_remove": "deleting a contact needs your press on the button naming it"}.get(
                t, f"a helper may not {t.replace('_', ' ')}"), None
        if by == "rule":
            if t not in NO_YES and t not in ("trash", "hide"):
                return False, f"no rule may {t.replace('_', ' ')}", None
            if not self._has("rules"):
                return False, "rules are not built yet", None
            ok = self.desk.rules.permits(rule=a.get("rule"), action={"type": t, "items": items,
                                                                     "folder": action.get("folder")})
            if not (ok or {}).get("permits"):
                return False, "the rule does not permit this", None
            return True, "", None
        if by == "program":                      # contacts that fill in by themselves (note 47): add any; remove only its own
            if a.get("part") != "contacts.fill" or t not in ("contact_add", "contact_remove"):
                return False, "the program itself may only add a contact, or remove one it added", None
            if t == "contact_remove":
                if not self._has("contacts"):
                    return False, "contacts are not built yet", None
                ids = [str((action.get("contact") or {}).get("id") or "")] + [str(i) for i in items or []]
                if not all(i and (self.desk.contacts.known(contact_id=i) or {}).get("added") for i in set(ids)):
                    return False, "the program removes only a contact it added itself", None
            return True, "", None
        return False, "no authority", None

    def _do(self, t, items, action, ours=False):
        """Does it. ours: an event to add has an id the gate made. Gives: (result, how to undo or None)."""
        if t == "hide":                          # the desk's own mark only: the message stays in its mailbox (note 35)
            if not self._has("store"):
                return {"ok": False, "why": "the store is not built yet"}, None
            named = [{"mailbox": i["mailbox"], "message_id": i["message_id"]} for i in items]
            if not (self.desk.store.mark(ids=named, state="hidden", why="hide") or {}).get("saved"):
                return {"ok": False, "why": "the message is not in the assistant's store"}, None
            if self._has("index"):
                self.desk.index.add(changes={"type": "hide", "items": items})
            return {"ok": True, "items": items}, {"type": "hide", "items": items}
        if t in MAIL_TYPES:
            if not self._has("mailsvc"):
                return {"ok": False, "why": "mail is not built yet"}, None
            boxes = {}
            for i in items:
                boxes.setdefault(str(i.get("mailbox") or "").lower(), []).append(
                    {k: i[k] for k in ("message_id", "date", "folder") if k in i})
            done, failed = [], []
            for box, its in boxes.items():
                r = self.desk.mailsvc.change(mailbox=box, items=its, change=CHANGE[t], folder=action.get("folder"),
                                             _key=self._key) or {}
                for x in r.get("results") or []:
                    one = {"mailbox": box, "message_id": x.get("message_id"), "date": x.get("date"),
                           "undo": x.get("undo"), "after": x.get("after"), "subject": x.get("subject")}
                    (done if x.get("ok") else failed).append(dict(one, error=x.get("error")))
            if self._has("store") and done:
                ids = [{"mailbox": d["mailbox"], "message_id": d["message_id"]} for d in done]
                if t in STORE_STATE:
                    self.desk.store.mark(ids=ids, state=STORE_STATE[t])
                elif t in ("move", "trash"):
                    self.desk.store.mark(ids=ids, state="folder", folder=action.get("folder") or "Trash")
            if self._has("index") and done:
                self.desk.index.add(changes={"type": t, "items": done, "folder": action.get("folder")})
            if not done:
                return {"ok": False, "why": (failed[0].get("error") if failed else "") or "the add-on did none of it",
                        "failed": failed}, None
            undo = None if t == "delete_forever" else {"type": t, "items": done, "folder": action.get("folder")}
            return {"ok": True, "failed": failed, "items": done}, undo
        if t in EVENT_TYPES:
            if not self._has("cal"):
                return {"ok": False, "why": "the calendar is not built yet"}, None
            ev = action.get("event") or {}
            # an existing event that has guests is refused by the add-on here (no guests_ok): it goes to a draft
            if t == "event_add":
                r = self.desk.cal.change(action="add", calendar=action.get("calendar"), event=ev, _key=self._key,
                                         **({"ics": action["ics"]} if action.get("ics") else {})) or {}     # whole series
            elif t == "event_change":
                r = self.desk.cal.change(action="edit", calendar=action.get("calendar"), event_id=action.get("event_id"),
                                         base=action.get("base"), event=ev, occurrence=action.get("occurrence"),
                                         _key=self._key) or {}
            else:
                r = self.desk.cal.change(action="remove", calendar=action.get("calendar"),
                                         event_id=action.get("event_id"), base=action.get("base"),
                                         occurrence=action.get("occurrence"), _key=self._key) or {}
            if r.get("has_guests"):
                return {"ok": False, "why": "an event with guests goes to a draft, sent only by your Send",
                        "draft": True}, None
            if r.get("changed_on_server") or r.get("changed_since_shown"):
                return {"ok": False, "why": "the event changed on Google since it was shown; look again"}, None
            if not (r.get("saved") or r.get("removed")):
                return {"ok": False, "why": r.get("found_by") or r.get("why") or "the calendar did not do it"}, None
            server = r.get("server") or {}
            eid = server.get("id") or r.get("id") or action.get("event_id") or ev.get("id")
            undo = {"type": t, "calendar": action.get("calendar"), "event_id": eid, "etag": r.get("etag"), "kept": r.get("kept"),
                    "card": action.get("card"), "date_only": bool(r.get("date_only")), "name": server.get("title") or ev.get("title")}
            if r.get("already_there") and not ours:      # nothing was added: no Undo, which would take off the owner's own event
                return {"ok": True, "event_id": eid, "base": r.get("etag"), "already": undo["name"] or "this event"}, None
            return {"ok": True, "event_id": eid, "base": r.get("etag")}, undo
        if not self._has("contacts"):
            return {"ok": False, "why": "contacts are not built yet"}, None
        ct = action.get("contact") or {}
        op = {"contact_add": "create", "contact_change": "update", "contact_remove": "delete"}[t]
        r = self.desk.contacts.change(action=op, book_id=ct.get("book_id"), contact_id=ct.get("id"), vcard=ct.get("vcard"),
                                      _key=self._key) or {}
        if not (r.get("saved") or r.get("removed")):
            return {"ok": False, "why": r.get("why") or "the address book did not do it"}, None
        fn = re.search(r"^FN(?:;[^:\r\n]*)?:(.+)$", str(r.get("kept") or ct.get("vcard") or ""), re.M | re.I)
        return {"ok": True}, {"type": t, "contact_id": r.get("id") or ct.get("id"), "book_id": r.get("book_id") or
                              ct.get("book_id"), "kept": r.get("kept"), "name": fn.group(1).strip() if fn else None,
                              "left": None if t == "contact_remove" else r.get("now") or ct.get("vcard")}      # the card as this change left it

    @staticmethod
    def _line(t, items, action, undo=None):
        n = len(items)
        what = {"mark_read": "Marked read", "mark_unread": "Marked unread", "flag": "Flagged", "unflag": "Unflagged",
                "move": f"Moved to {action.get('folder')}", "take_back": "Taken back", "archive": "Archived",
                "trash": "Moved to Trash", "delete_forever": "Deleted for good", "event_add": "Event added",
                "event_change": "Event changed", "event_remove": "Event removed", "contact_add": "Contact added",
                "contact_change": "Contact changed", "contact_remove": "Contact deleted", "hide": "Hidden (it stays in your mailbox)"}[t]
        if t not in MAIL_TYPES and t != "hide":
            name = (undo or {}).get("name")
            said = what + (f": {name}" if name else "")
            if t == "contact_change":                # an address or number that is replaced or taken away is named, old and new
                old, new = _reach((undo or {}).get("kept")), _reach((action.get("contact") or {}).get("vcard"))
                gone, come = [x for x in old if x not in new], [x for x in new if x not in old]
                if gone:
                    said += f" (was {', '.join(gone)}; now {', '.join(come) or 'none in its place'})"
                elif come:
                    said += f" (added {', '.join(come)})"
            return said
        names = [str(i.get("subject")) for i in items if isinstance(i, dict) and i.get("subject")]
        shown = "; ".join(names[:10]) + (f"; and {len(names) - 10} more" if len(names) > 10 else "")
        return f"{what}: {n} email{'s' if n != 1 else ''}" + (f" ({shown})" if shown else "")

    # ---------------------------------------------------------------------------------------------------- undo
    def undo(self, entry):
        """Takes back a reversible action; a deleted event or contact comes back from the kept copy with the same id;
        an event taken back reopens its main card, if it had closed, with its Calendar sub-card. An event or contact changed
        since is left as it is, and what it takes away or replaces is kept in the log.
        Takes: entry (an action log id).  Gives: {"undone": True} / {"undone": False, "why"}."""
        with self._db.read() as con:
            r = con.execute("SELECT * FROM action_log WHERE id=?", (int(entry),)).fetchone()
        u = json.loads(r["undo"]) if r is not None and r["undo"] else None
        if u is None:
            return {"undone": False, "why": "nothing to undo"}
        if r["undone_at"]:
            return {"undone": False, "why": "already undone"}
        t, partly, got = u["type"], "", {}
        # an event with guests reaches them again: keep_guests makes the link hold it to the sending switch, as any send
        guests = {"keep_guests": True} if u.get("guests") else {}
        try:
            if t == "hide":
                items = u.get("items") or []
                self.desk.store.mark(ids=[{"mailbox": i["mailbox"], "message_id": i["message_id"]} for i in items], state="unhidden")
                if self._has("index"):
                    self.desk.index.add(changes={"type": "undo:hide", "items": items})
                ids = [int(i["id"]) for i in items if str(i.get("id", "")).isdigit()]     # the store numbers the sorter named with them
                if ids and str(r["by"] or "").startswith("rule:") and self._has("sort"):     # a rule's hide undone: straight to a card (review 7b L1)
                    self.desk.sort.new_mail(ids=ids, not_rule=str(r["by"]).split(":", 1)[1])
            elif t in MAIL_TYPES:
                if not self._has("mailsvc"):
                    return {"undone": False, "why": "mail is not built yet"}
                groups = {}
                for i in u.get("items") or []:
                    back = i.get("undo") or {}
                    key = (i["mailbox"], INVERSE[t], None) if t in INVERSE else \
                        (i["mailbox"], back.get("change") or "take_back", back.get("folder"))
                    groups.setdefault(key, []).append(i)
                back_now, left, why = [], [], ""
                for (box, change, folder), its in groups.items():
                    ask = []
                    for i in its:
                        # where it is now, so only that copy is taken away and its other labels stay
                        now = (i.get("undo") or {}).get("from") or (i["after"] if isinstance(i.get("after"), str) else None) or \
                            (u.get("folder") if t in ("move", "take_back") else None)
                        ask.append({"message_id": i["message_id"], "date": i["date"],
                                    **({"folder": now} if now and t not in INVERSE else {})})
                    try:
                        res = self.desk.mailsvc.change(mailbox=box, items=ask, change=change, folder=folder,
                                                       _key=self._key) or {}
                    except Exception as e:  # noqa: BLE001 - this group stays to be undone; the others go on
                        why, res = str(e) or type(e).__name__, {"results": []}
                    good = {(_bare_id(x.get("message_id")), x.get("date")) for x in res.get("results") or [] if x.get("ok")}
                    why = why or next((x.get("error") or "" for x in res.get("results") or [] if not x.get("ok")), "")
                    ok = [i for i in its if (_bare_id(i["message_id"]), i["date"]) in good]
                    left += [i for i in its if i not in ok]
                    back_now += ok
                    if not ok:
                        continue
                    ids = [{"mailbox": i["mailbox"], "message_id": i["message_id"]} for i in ok]
                    if self._has("store"):           # the state as before, its own folder too
                        if t in STORE_BACK:
                            self.desk.store.mark(ids=ids, state=STORE_BACK[t])
                        if t in ("move", "trash", "take_back") and folder:
                            self.desk.store.mark(ids=ids, state="folder", folder=folder)
                    if self._has("index"):
                        self.desk.index.add(changes={"type": "undo:" + t, "items": ok, "folder": folder})
                if not back_now:
                    return {"undone": False, "why": why or "it could not be taken back"}
                if left:
                    partly = f"{len(back_now)} of {len(back_now) + len(left)} taken back; the others: {why or 'could not be taken back'}"
                    with self._db.write() as con:        # Undo stays, for the ones still to do
                        con.execute("UPDATE action_log SET undo=? WHERE id=?", (json.dumps({**u, "items": left}, default=str), r["id"]))
            elif t in EVENT_TYPES:
                if not self._has("cal"):
                    return {"undone": False, "why": "the calendar is not built yet"}
                if t == "event_add":
                    got = self.desk.cal.change(action="remove", calendar=u["calendar"], event_id=u["event_id"],
                                               base=u.get("etag"), _key=self._key) or {}
                    if not got.get("removed"):
                        return {"undone": False, "why": "the event changed on Google since it was added; look again"}
                elif t == "event_change" or u.get("date_only"):
                    # the add-on's own kept copy of the event before the edit, or before one date was taken out of its series,
                    # goes back, over the version that left
                    if not u.get("kept"):
                        return {"undone": False, "why": "no copy of the event before the change was kept"}
                    if not u.get("etag"):
                        return {"undone": False, "why": "the version the change left is not known, so it cannot be put back safely; "
                                                        "put it right in the calendar"}
                    got = self.desk.cal.change(action="restore", calendar=u["calendar"], event_id=u["event_id"],
                                               base=u["etag"], text=u["kept"], _key=self._key, **guests) or {}
                    if not got.get("saved"):
                        return {"undone": False, "why": got.get("why") or "the event changed on Google since the change; look again"}
                else:
                    got = self.desk.cal.change(action="put_back", calendar=u["calendar"], text=u.get("kept"),
                                               _key=self._key, **guests) or {}
                    if not got.get("accepted"):              # "there" alone may be another event with its id
                        return {"undone": False, "why": got.get("why") or "the event could not be put back" + (
                            ": one with its id is already there" if got.get("there") else "")}
                if t in ("event_add", "event_remove") and r["card"] and self._has("cards"):
                    # its main card opens again, if it had closed, with its Calendar sub-card
                    self.desk.cards.reopen(card=r["card"], only_if_closed=True)
                    self.desk.cards.sub_open(card=r["card"], sub_card="Calendar")
            else:
                if not self._has("contacts"):
                    return {"undone": False, "why": "contacts are not built yet"}
            if t in CONTACT_TYPES and u.get("where") == "assistant":
                # a contact kept only in the assistant (note 47): its own added list, never the address book
                got = self.desk.contacts.change(**({"action": "delete", "contact_id": u.get("contact_id")} if t == "contact_add" else
                                                   {"action": "put_back", "entry": u.get("kept")}), where="assistant", _key=self._key) or {}
                if not (got.get("saved") or got.get("removed")):
                    return {"undone": False, "why": got.get("why") or "the assistant's own contact list did not take it back"}
            elif t in CONTACT_TYPES:
                if t != "contact_add" and not u.get("kept"):
                    return {"undone": False, "why": "no copy of the contact from before was kept"}
                if t != "contact_remove" and not u.get("left"):
                    return {"undone": False, "why": "what the change left is not known, so it cannot be taken back safely; "
                                                    "put it right in the address book"}
                # the add-on reads the contact again first, and leaves it alone when it is no longer as the change left it
                if t == "contact_add":
                    got = self.desk.contacts.change(action="delete", contact_id=u["contact_id"], expect=u["left"], _key=self._key)
                elif t == "contact_change":
                    got = self.desk.contacts.change(action="update", contact_id=u["contact_id"], vcard=u["kept"], expect=u["left"],
                                                    _key=self._key)
                else:
                    got = self.desk.contacts.change(action="put_back", book_id=u.get("book_id"), vcard=u["kept"],
                                                    _key=self._key)
                got = got or {}
                if got.get("changed_since"):
                    return {"undone": False, "why": f"the contact was changed since ({_card_changes(u['left'], got.get('now'))}), so it was left as it is; "
                                                    "put it right in the address book"}
                if t != "contact_remove" and got.get("kept") and _card_lines(got["kept"]) != _card_lines(u["left"]):
                    # an add-on that did not look: what it replaced or took away was changed since, and goes straight back
                    self.log(entry={"what": "undo", "items": [r["id"]], "by": "press", "card": r["card"],
                                    "detail": {"of": r["what"], "put_back": True, "kept": got["kept"]}})
                    back = self.desk.contacts.change(**(
                        {"action": "put_back", "book_id": got.get("book_id") or u.get("book_id")} if t == "contact_add" else
                        {"action": "update", "contact_id": u["contact_id"]}), vcard=got["kept"], _key=self._key) or {}
                    return {"undone": False, "why": f"the contact was changed since ({_card_changes(u['left'], got['kept'])}), so " + (
                        "it was left as it is" if back.get("saved") else "Undo stopped, but the contact could not be put back; its copy is in the action log")}
                if not ((got or {}).get("saved") or (got or {}).get("removed")):
                    return {"undone": False, "why": "the address book did not take it back"}
        except Exception as e:  # noqa: BLE001 - the add-on said no, or is not linked
            return {"undone": False, "why": str(e) or type(e).__name__}
        if not partly:
            with self._db.write() as con:
                con.execute("UPDATE action_log SET undone_at=? WHERE id=?", (_iso(), r["id"]))
        line = "Partly undone: " + partly if partly else "Undone: " + str(r["what"]).replace("_", " ") + (
            f" ({u['name']})" if u.get("name") else "")
        self.log(entry={"what": "undo", "items": [r["id"]], "by": "press", "card": r["card"],
                        "detail": {"of": r["what"], "partly": partly or None, "kept": got.get("kept")}})      # the copy of what it replaced or took away
        if self._has("web"):
            self.desk.web.refresh(change={"line": line, "undone": r["id"]})
        return {"undone": False, "why": partly, "entry": r["id"]} if partly else {"undone": True, "entry": r["id"]}

    # ----------------------------------------------------------------------------------------------------- log
    # ----------------------------------------------------------------------------------- the Allow (note 49)
    def app_wait(self, tool, input, connector, asker, card, text):  # noqa: A002 - the map's name
        """Keeps a connector run's waiting action, the one owner of the Allow's state.  Takes: tool, input (the exact
        input), connector, asker (a card or "main"), card (where it shows), text (the Allow text, at most 20,000
        letters).  Gives: {"action": id}, or {"action": None, "why"}."""
        text = str(text or "")
        if len(text) > APP_TEXT_MOST:
            return {"action": None, "why": "it is too long to show, so nothing was done"}
        now = _iso()
        with self._db.write() as con:
            n = con.execute("INSERT INTO app_actions(tool, input, connector, asker, card, text, state, made, updated) "
                            "VALUES(?,?,?,?,?,?, 'waiting', ?,?)",
                            (str(tool), json.dumps(input, sort_keys=True, default=str), connector, json.dumps(asker, default=str),
                             None if card is None else str(card), text, now, now)).lastrowid
        return {"action": n}

    def app_waiting(self, card=None):
        """A card's waiting and allowed actions, or with no card every one with its card (read inside a cards write).
        Takes: card or nothing.  Gives: {"actions": [{id, tool, input (the exact input), connector, asker, card, text, state}]}."""
        sql, args = "SELECT * FROM app_actions WHERE state IN ('waiting','allowed')", ()
        if card is not None:
            sql, args = sql + " AND card=?", (str(card),)
        with self._db.read() as con:
            rows = con.execute(sql + " ORDER BY id", args).fetchall()
        return {"actions": [{**{k: r[k] for k in ("id", "tool", "connector", "card", "text", "state")},
                             "input": _app_json(r["input"]), "asker": _app_json(r["asker"])} for r in rows]}

    def app_allow(self, action, press):
        """Your Allow press: takes only a waiting action and makes it allowed, so a second press is refused.
        Takes: action (id), press {id}.  Gives: {"allowed": True} / {"allowed": False, "why"}."""
        pid = (press or {}).get("id")
        if not pid:
            return {"allowed": False, "why": "it needs your press"}
        with self._db.write() as con:
            done = con.execute("UPDATE app_actions SET state='allowed', press=?, updated=? WHERE id=? AND state='waiting'",
                               (str(pid), _iso(), _int(action))).rowcount
        return {"allowed": True} if done else {"allowed": False, "why": "that action is not waiting for your Allow"}

    def app_check(self, pass_, tool, input):  # noqa: A002 - the map's name
        """For the connector run's hook (tools.apptools op check): allows only a tool on the pass's run_tools: in a
        reading run a tool marked reads; in an Allow run the one allowed action, the same tool with equal input, once
        (then used).  Takes: pass_ {role, job, action, run_tools}, tool, input.  Gives: {"allow": True} / {"allow": False, "why"}."""
        p = pass_ or {}
        if p.get("role") != "apprun" or str(tool) not in set(p.get("run_tools") or []):
            return {"allow": False, "why": "that tool is not allowed in this run"}
        if p.get("action") is None:
            if p.get("exact") is not None and json.dumps(input, sort_keys=True, default=str) != p["exact"]:
                return {"allow": False, "why": "only the one read asked for, with its exact input"}
            if self._app_marks().get(str(tool)) == "reads":
                return {"allow": True}
            return {"allow": False, "why": "it acts, so it needs the owner's Allow first"}
        want = json.dumps(input, sort_keys=True, default=str)
        with self._db.write() as con:
            done = con.execute("UPDATE app_actions SET state='used', updated=? WHERE id=? AND state='allowed' AND tool=? AND input=?",
                               (_iso(), _int(p["action"]), str(tool), want)).rowcount
        return {"allow": True} if done else {"allow": False, "why": "only the one call the owner allowed, with its exact input, once"}

    def app_end(self, action, answered):
        """Every ending of an Allow run: used stays used; still allowed after a run that answered is dropped (never put
        back); still allowed after a failed or cut-off run goes back to waiting.  Takes: action, answered.
        Gives: {"state", "say", "card" (the card the action is on), "closed" (whether that card is closed)}."""
        with self._db.write() as con:
            r = con.execute("SELECT state, card FROM app_actions WHERE id=?", (_int(action),)).fetchone()
            if r is None:
                return {"state": None, "say": "There is no such action.", "card": None, "closed": False}
            state, card = r["state"], r["card"]
            if state == "allowed":
                state = "dropped" if answered else "waiting"
                con.execute("UPDATE app_actions SET state=?, press=NULL, updated=? WHERE id=?", (state, _iso(), _int(action)))
            try:                                                 # the cards share this database; its card's status is only read
                c = con.execute("SELECT status FROM cards WHERE id=?", (_int(card),)).fetchone() if card is not None else None
            except sqlite3.OperationalError:                     # no cards table: no card is known closed
                c = None
        closed = c is not None and c["status"] == "closed"
        say = {"used": "The call was made.",
               "dropped": "Nothing was done, and the Allow is put away: the tool may be gone or renamed in that connector, or the "
                          "connector may need its own sign-in in a background run.",
               "waiting": "It was not done. It can be allowed again."}.get(state, "")
        return {"state": state, "say": say, "card": card, "closed": closed}

    def app_move(self, card=None, action=None):
        """An action whose card closed goes to an allow card of its own (key allow-<action id>, top), opened outside
        any write; then the action is re-pointed to it, keeping its id and state.  Takes: card (its waiting and allowed actions), or
        action (that one in any state: a used or dropped one too, at its ending, for its outcome line).  Gives: {"moved": [{"action", "card"}]}."""
        if card is None and action is None:
            return {"moved": []}
        with self._db.read() as con:
            rows = (con.execute("SELECT * FROM app_actions WHERE state IN ('waiting','allowed') AND card=?", (str(card),)) if action is None else
                    con.execute("SELECT * FROM app_actions WHERE id=?", (_int(action),))).fetchall()
        moved = []
        for r in rows:
            got = (self.desk.cards.open_note(content={"kind": "allow", "key": f"allow-{r['id']}", "title": f"Allow: {r['tool']}",
                                                      "top": True}) or {}) if self._has("cards") else {}
            if got.get("card") is None:
                continue
            with self._db.write() as con:
                con.execute("UPDATE app_actions SET card=?, updated=? WHERE id=?", (str(got["card"]), _iso(), r["id"]))
            moved.append({"action": r["id"], "card": str(got["card"])})
        return {"moved": moved}

    def _app_marks(self):
        """Each tool's mark, reads or acts, as app_tools.json in the data folder keeps them; a tool not there acts."""
        try:
            with open(os.path.join(self.desk.data_dir, "app_tools.json"), encoding="utf-8") as f:
                kept = json.load(f)
        except (OSError, ValueError):
            return {}
        return {t: v.get("marks") if isinstance(v, dict) else v for c in (kept.get("connectors") or {}).values() for t, v in ((c or {}).get("tools") or {}).items()}

    def log(self, entry):
        """A plain record of everything done and on whose authority.  Takes: entry {what, items, by, card, detail,
        undo}.  Gives: {"saved": log id}."""
        with self._db.write() as con:
            lid = con.execute("INSERT INTO action_log(at, what, items, by, detail, undo, card) VALUES(?,?,?,?,?,?,?)",
                              (_iso(), entry.get("what"), json.dumps(entry.get("items"), default=str), entry.get("by"),
                               json.dumps(entry.get("detail"), default=str), json.dumps(entry.get("undo"), default=str),
                               None if entry.get("card") is None else str(entry.get("card")))).lastrowid
        self.desk.log.info("record %s %s", "action", {"what": entry.get("what"), "items": entry.get("items"), "by": entry.get("by"),
                                                      "card": entry.get("card"), "ending": entry.get("detail"), "log": lid})
        return {"saved": lid}

    # ------------------------------------------------------------------------------------------------- helpers
    def _row(self, did):
        try:
            did = int(did)
        except (TypeError, ValueError):
            return None
        with self._db.read() as con:
            r = con.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone()
        return dict(r) if r else None

    def _set(self, did, state, why=None):
        with self._db.write() as con:
            con.execute("UPDATE drafts SET state=?, why=?, updated=? WHERE id=?", (state, why, _iso(), did))

    def _shown(self, did):
        return self._shown_row(self._row(did))

    def _shown_row(self, r):
        c = json.loads(r["content"])
        state = "sending" if r["id"] in self._running else r["state"]
        return {"id": r["id"], "kind": r["kind"], "channel": _channel(r["kind"]), "mailbox": r["mailbox"], "from": c.get("send_as") or r["mailbox"],
                "state": state, "why": r["why"], "fingerprint": r["fingerprint"], "card": r["card"],
                "sub_card": r["sub_card"], "then": r["then_do"], "message_id": r["message_id"],
                "time": r["handed_at"], "send_on": state in SENDABLE,
                **{k: c.get(k) for k in ("to", "cc", "bcc", "subject", "body", "answer", "event", "calendar",
                                         "conversation", "note")},
                "files": [{"name": f.get("name"), "type": f.get("type")} for f in c.get("files") or []]}

    def _make_yes(self, kind, target, by):
        yid = secrets.token_urlsafe(24)
        with self._db.write() as con:
            con.execute("INSERT INTO gate_yes(id, kind, target, made_at, by) VALUES(?,?,?,?,?)",
                        (yid, kind, target, _iso(), by))
        return yid

    def _use_yes(self, yid, kind, target):
        if not yid:
            return False
        with self._db.write() as con:
            return con.execute("UPDATE gate_yes SET used_at=? WHERE id=? AND kind=? AND target=? AND used_at IS NULL",
                               (_iso(), yid, kind, target)).rowcount == 1

    def _use_presses(self, ids, what):
        if not ids or not all(isinstance(i, str) and i for i in ids):
            return False
        with self._db.write() as con:
            if con.execute(f"SELECT 1 FROM gate_press WHERE id IN ({','.join('?' * len(ids))})", ids).fetchone():
                return False
            for i in ids:
                con.execute("INSERT INTO gate_press(id, used_at, what) VALUES(?,?,?)", (i, _iso(), what))
        return True

    def _use_press(self, pid, what, yes=None, kind=None, target=None):
        """One press, and with it the gate's yes when one is named, used in one step: a press already used is refused
        before the yes is looked at, so it never burns a list's yes. Gives: "" when used, or why not."""
        if not isinstance(pid, str) or not pid:
            return "needs your press"
        with self._db.write() as con:
            if con.execute("SELECT 1 FROM gate_press WHERE id=?", (pid,)).fetchone():
                return "that press was already used"
            if kind is not None:
                if not yes or con.execute("UPDATE gate_yes SET used_at=? WHERE id=? AND kind=? AND target=? AND "
                                          "used_at IS NULL", (_iso(), yes, kind, target)).rowcount != 1:
                    return ("delete for good needs your own words in the chat, then one press on that exact list"
                            if kind == "delete_forever" else "no yes for exactly this")
            con.execute("INSERT INTO gate_press(id, used_at, what) VALUES(?,?,?)", (pid, _iso(), what))
        return ""

    @staticmethod
    def _by(a):
        by = (a or {}).get("by")
        if by == "press":
            return "press:" + str(((a.get("press") or {}).get("id")) or a.get("yes") or "")
        if by == "words":
            return "words:" + str(a.get("message_id"))
        if by == "rule":
            return "rule:" + str(a.get("rule"))
        if by == "helper":
            return f"helper:{a.get('role')}:{a.get('card')}"
        if by == "program":
            return "program:" + str(a.get("part"))
        return str(by or "none")
