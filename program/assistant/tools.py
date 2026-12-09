"""Tool door (map part "tools"): how a session reaches the desk, by pass.

A pass names the role and the card; a new one is made each turn and refused once the turn has ended. Passes live only in
this process's memory: never in a brief, on a command line or in a file. The runner hands a pass to its run through the
run's environment, and the run's one tool server (assistant\\door_mcp.py) sends it in the connection header to the door on
the page server (POST /door, refused unless it came in on this computer). The Claude app connector's pass is made once
(kept locked by Secrets at first run); only its hash is kept here, so it survives a restart.

A request: {"tool": "look" | "mail" | "act" | "ask" | "main" | "tasks" | "app" | "added", "args": {"op": ..., ...}}.
{"tool": "list"} answers which tools and ops this pass may use.
"""
import base64
import datetime as dt
import hashlib
import html
import io
import json
import os
import re
import secrets
import threading
import time
import zipfile
import zlib

from assistant import cards, dbx
from assistant.index import line

OPS = {
    "look": ["cards", "past_card", "rules", "texts", "text_file", "text_link", "hide_list", "formats"],
    "mail": ["find", "search", "read", "attachment", "accounts", "calendars", "events", "contacts",
             "mark_read", "mark_unread", "flag", "unflag", "move", "take_back", "archive", "trash", "delete_forever",
             "event_add", "event_change", "event_remove", "contact_add", "contact_change", "contact_remove", "draft", "save_draft"],
    "act": ["write", "close", "sub_close", "wait", "draft", "propose", "vote", "rule_used", "bring_in", "own_card", "build_list", "attach"],
    "keep": ["put", "get"],               # an add-on's own stored data in the assistant (row 272)
    "run": ["now", "state"],              # an add-on's section runs its own timed part now and follows it (row 274)
    "main": ["ask_card", "reserved", "open_card", "close_card"],
    "tasks": ["make", "list", "change", "delete", "run_now", "runs"],     # the assistant's own scheduled tasks, shaped like Claude's (row 235)
    "app": ["mark", "send", "save_draft"],
    "apptools": ["list", "use", "check", "answer"],
}
# Every door op in plain words, for every place that shows a pass, a tool or a mark to the user (0.1.35 design 4.11); never the op's own name.
PLAIN = {"look.cards": "read your cards", "look.past_card": "read your past cards", "look.rules": "read your rules", "look.texts": "read your texts",
         "look.text_file": "put a text's file on its card", "look.text_link": "check the phone link", "look.hide_list": "read your hide list",
         "look.formats": "read the card formats", "mail.find": "search your mail", "mail.search": "search your mailboxes", "mail.read": "read your mail",
         "mail.attachment": "open mail attachments", "mail.accounts": "list your mailboxes", "mail.calendars": "list your calendars",
         "mail.events": "read your calendar", "mail.contacts": "read your contacts", "mail.mark_read": "mark mail read", "mail.mark_unread": "mark mail unread",
         "mail.flag": "flag mail", "mail.unflag": "unflag mail", "mail.move": "move mail", "mail.take_back": "take mail back",
         "mail.archive": "archive mail", "mail.trash": "trash mail on your press", "mail.delete_forever": "delete mail for good on your words",
         "mail.event_add": "add calendar entries", "mail.event_change": "change calendar entries", "mail.event_remove": "remove calendar entries",
         "mail.contact_add": "add contacts", "mail.contact_change": "change contacts", "mail.contact_remove": "remove contacts on your press",
         "mail.draft": "write drafts for you to send", "mail.save_draft": "save a finished email in a Drafts folder", "act.write": "write its cards", "act.close": "close its cards", "act.sub_close": "close parts of its cards",
         "act.wait": "park its cards", "act.draft": "write drafts for you to send", "act.propose": "propose rules", "act.vote": "vote on rules",
         "act.rule_used": "note the rules it used", "act.bring_in": "bring its messages into your mail and texts", "act.own_card": "make its own cards",
         "act.build_list": "set the plan of the add-on it is building", "act.attach": "put files on its cards",
         "keep.put": "keep its data in the assistant", "keep.get": "read the data it kept", "run.now": "run its add-on's timed part now", "run.state": "see how its add-on's timed part's run went", "main.ask_card": "ask a card",
         "main.reserved": "ask for your Allow", "main.open_card": "open a card", "main.close_card": "close a card",
         "tasks.make": "make scheduled tasks", "tasks.list": "list your scheduled tasks", "tasks.change": "change scheduled tasks",
         "tasks.delete": "delete scheduled tasks", "tasks.run_now": "run a scheduled task now", "tasks.runs": "read a scheduled task's runs",
         "app.mark": "mark the Claude app's sends", "app.send": "send from the Claude app", "app.save_draft": "save a draft from the Claude app", "apptools.list": "list your connections",
         "apptools.use": "use your connections", "apptools.check": "check each step with the assistant's gate", "apptools.answer": "read its own answers",
         "ask": "ask the main chat"}


def plain(op, connection=None):
    """A door op in plain words; apptools.use with its connection names the connection ("use your Ramp connection")."""
    if op == "apptools.use" and connection:
        return f"use your {re.sub(r'^claude_ai_', '', str(connection)).replace('_', ' ')} connection"
    return PLAIN.get(str(op), "use a tool of the assistant")


CHANGES = {"mark_read", "mark_unread", "flag", "unflag", "move", "take_back", "archive", "trash", "delete_forever",
           "event_add", "event_change", "event_remove", "contact_add", "contact_change", "contact_remove", "save_draft"}
APP_STALE_S = 86400   # the connector list is looked up again after a day (decision 157)
ROLES = ("card", "sorting", "checker", "main", "builder", "addition", "page", "app", "apprun", "interface")


# what mail.find takes, by Index.search's own names; "person" is its "who" (a request's "who" is the asker, from the pass)
FIND = ("words", "sender", "recipient", "subject", "date_from", "date_to", "mailbox", "message_id", "thread", "channel", "page")


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _docx(data):
    """The words of an Office file (docx, xlsx, pptx), from its own zip of XML."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in sorted(z.namelist()):
            if re.match(r"(word/(document|footnotes)|xl/sharedStrings|xl/worksheets/sheet\d+|ppt/slides/slide\d+)\.xml$", n) and z.getinfo(n).file_size < 50_000_000:
                x = re.sub(r"</(w:p|w:tr|a:p|si|row)>", "\n", z.read(n).decode("utf-8", "replace"))
                out.append(html.unescape(re.sub(r"<[^>]+>", " ", x)))
    return re.sub(r"[ \t]+", " ", "\n".join(out)).strip()


def _pdf(data):
    """The plain text strings of a PDF, as far as the standard library can read them (a scan, or letters coded by the
    file's own table, gives nothing)."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        try:
            s = zlib.decompressobj().decompress(m.group(1), 5_000_000)
        except zlib.error:
            continue
        if b"BT" not in s:
            continue
        for part in re.findall(rb"\((?:\\.|[^\\()])*\)|T[*dDJj]", s):
            out.append(re.sub(r"\\([()\\])", r"\1", part[1:-1].decode("latin-1")) if part[:1] == b"(" else "\n" if part != b"TJ" else " ")
    text = re.sub(r"\n\s*\n+", "\n", "".join(out)).strip()
    plain = sum(c.isprintable() or c == "\n" for c in text)
    return text if text and plain / len(text) > 0.9 else ""


def _lean(text):
    """An email's words for a run: every link whole (a run may open it, row 277); runs of empty space made one."""
    text = re.sub(r"[­͏​-‍⁠﻿]+", "", text)
    return re.sub(r"(?:[ \t  ]*\r?\n){3,}", "\n\n", re.sub(r"[ \t  ]{2,}", "  ", text)).strip()


def _short(h):
    """A found header with only what a card's helper uses: where the message is, who, when, what about."""
    out = {k: h[k] for k in ("mailbox", "message_id", "date", "from", "to", "subject") if h.get(k)}
    if isinstance(out.get("to"), list) and len(out["to"]) > 3:
        out["to"] = out["to"][:3] + [f"and {len(out['to']) - 3} more"]
    if h.get("thread") and h["thread"] != h.get("message_id"):
        out["thread"] = h["thread"]
    if h.get("channel") == "text":
        out["channel"] = "text"
    return {**out, **({"sent": True} if h.get("sent") else {}), **({"read": False} if h.get("read") is False else {})}


def _brief_card(c):
    """A card in a list for a run: what it is, how it stands, and what the owner answered on it."""
    out = {k: c[k] for k in ("card", "status", "area", "sender", "date", "title", "timing", "until", "whose") if c.get(k)}
    subs = [{k: s[k] for k in ("sub_card", "name", "state", "line") if s.get(k)} for s in c.get("sub_cards") or []]
    said = [x.get("words") for x in [*(c.get("log") or []), *(x for s in c.get("sub_cards") or [] for x in s.get("log") or [])] if x.get("who") == "you"]
    return {**out, **({"sub_cards": subs} if subs else {}), **({"owner_said": said} if said else {})}


def _as_text(f):
    """An attached file for the main session: documents turned to text, never the raw bytes.
    Gives: {"name", "type", "size", "text"}; with text None and why when it holds no words the desk can read."""
    f = f or {}
    out = {k: f.get(k) for k in ("name", "type", "size")}
    name, kind = str(f.get("name") or "").lower(), str(f.get("type") or "").lower()
    try:
        data = base64.b64decode(f.get("base64") or "")
        if name.endswith((".docx", ".xlsx", ".pptx")):
            text = _docx(data)
        elif name.endswith(".pdf") or "pdf" in kind:
            text = _pdf(data)
        elif kind.startswith("text/") or name.endswith((".txt", ".csv", ".md", ".json", ".xml", ".html", ".htm", ".ics", ".log")):
            text = data.decode("utf-8", "replace")
            if "html" in kind or name.endswith((".html", ".htm")):
                text = html.unescape(re.sub(r"<(script|style)\b.*?</\1\s*>|<[^>]+>", " ", text, flags=re.S | re.I))
        else:
            text = ""
    except (ValueError, KeyError, zipfile.BadZipFile):
        text = ""
    return {**out, "text": text[:200_000]} if text.strip() else {
        **out, "text": None, "why": "this file could not be turned to text here; a card's helper can open it on its card"}


def _int(v, default):
    try:
        return max(1, int(v))
    except (TypeError, ValueError):
        return default


def gate_roles():
    from assistant.gate import ACTING_ROLES
    return ACTING_ROLES


def _canon(item):
    return json.dumps(item, sort_keys=True)


def _refused(why):
    return {"ok": False, "refused": True, "why": why}


def _mark(v):
    """A tool's mark in app_tools.json, {"marks": ...} (INTERFACES) or the plain word the runner keeps; anything else acts."""
    m = v.get("marks") if isinstance(v, dict) else v
    return m if m in ("reads", "changes", "acts") else "acts"      # row 281: a changes tool is shown as changes


class Tools:
    def __init__(self, desk):
        self.desk = desk
        self._passes = {}
        self._lock = threading.Lock()
        self._db = dbx.open(desk.data_dir)
        self._db.ensure("CREATE TABLE IF NOT EXISTS tools_app_pass (hash TEXT PRIMARY KEY, made TEXT NOT NULL)")

    def _has(self, part):
        return getattr(self.desk, part, None) is not None

    # -------------------------------------------------------------------------------------------- issue_pass
    def issue_pass(self, role=None, card=None, turn=None, tools=None, end=None, job=None, action=None, run_tools=None, connection=None, exact=None,
                   folder=None, cwd=None, seen=None, asker=None, show_card=None, owner=None):
        """A pass naming the role and the card, new each turn, refused once the turn has ended.
        Takes: role (card, sorting, checker, main, builder, addition, page, app, apprun), job (the run's job), action (an Allow run's one kept call),
        run_tools and exact (an exact read: its one tool and its one input, as JSON), folder (a builder's additions folder), cwd (where the run
        starts), seen (every web address in the run's message and brief: the run may open these), asker and show_card (a task run: who hears it,
        and where its waits show), card, turn (the server's record of the turn:
        {message_id, words} of your own message for a main turn, or what was typed on a card), tools (an addition's or a
        page piece's named tools), connection (an addition's or page piece's own Claude connection, by its record); or end (a pass): the turn has
        ended, drop it. The gate's check (gate.app_check) reads and keeps its run's state on this pass (seen addresses, used press items).
        A card's turn also says: yes (the pressed button's one-use yes {id, type, items}, made by cards.press; it works
        once and dies with the pass), yours (True: your press or words started it), shown (True: you have been shown the
        card), not_shown (sub-cards you have not been shown), own_sent (True: the card was made from a question or promise
        in your own sent mail). One left out of a turn record counts as no; a pass with no turn record at all is not
        held to them, so the runner always gives one.
        Gives: {"pass": token} / {"ended": True}.  The app connector's pass (role "app") does not end."""
        if end is not None:
            with self._lock:
                gone = self._passes.pop(end, None)
            return {"ended": gone is not None}
        if role not in ROLES:
            raise ValueError(f"no such role: {role}")
        token = secrets.token_urlsafe(32)
        if role == "app":
            with self._db.write() as con:
                con.execute("DELETE FROM tools_app_pass")         # one connector pass at a time
                con.execute("INSERT INTO tools_app_pass(hash, made) VALUES(?,?)", (_hash(token), dt.datetime.now().isoformat()))
            return {"pass": token}
        if role in ("card", "addition") and not card:
            raise ValueError("a card's pass names its card")
        with self._lock:
            self._passes[token] = {"role": role, "card": None if card is None else str(card), "turn": dict(turn or {}),
                                   "tools": list(tools or []), "made": dt.datetime.now().isoformat(), "job": job, "action": action,
                                   "run_tools": list(run_tools or []), "exact": exact, "folder": folder, "cwd": cwd, "seen": list(seen or []),
                                   "asker": asker, "show_card": None if show_card is None else str(show_card), "owner": owner or None,
                                   **({"connection": str(connection) if connection else None} if role in ("addition", "page") else {})}
        return {"pass": token}

    def _pass(self, token):
        if not isinstance(token, str) or not token:
            return None
        with self._lock:
            p = self._passes.get(token)
        if p is not None:
            return p
        with self._db.read() as con:
            if con.execute("SELECT 1 FROM tools_app_pass WHERE hash=?", (_hash(token),)).fetchone():
                return {"role": "app", "card": None, "turn": {}, "tools": []}
        return None

    # -------------------------------------------------------------------------------------------------- serve
    def serve(self, request, token):
        """Receives each tool request and checks the pass.  Takes: request {tool, args}, token (the pass, from the
        connection header).  Gives: the result, or {"ok": False, "refused": True, "why"}.  Every request, allowed,
        refused or failed, also writes its record tool line to the log (note 51)."""
        seen = {}
        out = self._serve(request, token, seen)
        request = request if isinstance(request, dict) else {}
        args = request.get("args") if isinstance(request.get("args"), dict) else {}
        short = {k: (len(v) if isinstance(v, (list, dict)) else f"({len(v)} characters)" if isinstance(v, str) and len(v) > 300 else v)
                 for k, v in out.items()} if isinstance(out, dict) else out          # long words (a connection's answer) never whole in the log
        self.desk.log.info("record %s %s", "tool", {
            "role": seen.get("role"), "card": seen.get("card"),
            "tool": f"{request.get('tool')} {args.get('op') or args.get('name') or ''}".strip(),
            "input": {k: v for k, v in args.items() if k not in ("op", "who")}, "result": short})
        return out

    def _serve(self, request, token, seen):
        p = self._pass(token)
        if p is None:
            return _refused("no valid pass: the turn has ended, or it was never given")
        seen.update(role=p["role"], card=p["card"])
        request = request if isinstance(request, dict) else {}
        tool = request.get("tool")
        args = dict(request.get("args") or {})
        args.pop("who", None)                    # who is asking comes from the pass, never from the request
        who = {"role": p["role"], "card": p["card"], "turn": p["turn"], **({"connection": p.get("connection")} if p["role"] == "addition" else {})}
        if tool == "list":
            return {"ok": True, "tools": self._list(p)}
        if not self._has("gate"):
            return _refused("the safety gate is not built yet")
        if tool == "ask":
            name = "ask"
        elif tool == "added":
            name = "added." + str(args.get("name"))
        elif tool in OPS and args.get("op") in OPS[tool]:
            name = f"{tool}.{args['op']}"
        else:
            return _refused(f"no such tool: {tool} {args.get('op') or ''}".strip())
        ok = self.desk.gate.allowed(role=p["role"], tool=name, named=p["tools"]) or {}
        if not ok.get("allowed"):
            return _refused(ok.get("why") or f"{p['role']} may not use {name}")
        if p["role"] in ("card", "addition") and args.get("card") in (None, ""):      # row 276: its own card unless it names another
            args["card"] = p["card"]
        args["who"] = who
        try:
            return self._dispatch(tool, args, p, who)
        except Exception as e:  # noqa: BLE001 - a part failed (mail not linked, ...): the session gets plain words
            self.desk.log.warning("door %s failed: %s: %s", name, type(e).__name__, e)
            return {"ok": False, "why": str(e) or type(e).__name__}

    def _dispatch(self, tool, args, p, who):
        if tool == "added":
            if not self._has("changes"):
                return {"ok": False, "not_built": "changes"}
            return self.desk.changes.load(added_tool=args.get("name"), request=args, who=who)
        if tool == "look":
            return self.look(query=args)
        if tool == "mail":
            return self.mail(request=args)
        if tool == "act":
            return self.act(action=args)
        if tool == "ask":
            args.pop("only_connection", None)                       # a page piece's ask is a normal main turn (0.1.35 design 4.6)
            if p["role"] == "page":                                 # a page piece's pass names its add-on part, never a card; its add-on goes on the turn (row 270)
                return self.ask(card=None, request=args, addon=self._addon_of(p["card"]))
            return self.ask(card=p["card"], request=args)
        if tool == "keep":                                   # row 272: the add-on's own store, by its own key; its pass names the part, the store is the add-on's
            if not self._has("changes"):
                return {"ok": False, "not_built": "changes"}
            # rows 281, 293: from names another add-on, whose data it may read, never change (changes.keep refuses a put there)
            return self.desk.changes.keep(part=p["card"], op=args["op"], key=args.get("key"), value=args.get("value"), from_addon=args.get("from"))
        if tool == "run":                                    # row 274: only its own add-on's timed part; the pass names the page part
            if not self._has("changes"):
                return {"ok": False, "not_built": "changes"}
            return self.desk.changes.run(part=p["card"], op=args["op"], name=args.get("name"))
        if tool == "tasks":                                  # making one needs no Allow: it can be deleted (row 235)
            if not self._has("tasks"):
                return {"ok": False, "not_built": "tasks"}
            op, name = args["op"], args.get("name")
            if op == "make":
                return self.desk.tasks.make(task={k: args.get(k) for k in ("name", "title", "prompt", "description", "when")}, by=who)
            if op == "list":
                return self.desk.tasks.list()
            if op == "change":
                return self.desk.tasks.change(name=name, task={k: args.get(k) for k in ("title", "prompt", "description", "when", "on")})
            if op == "delete":
                return self.desk.tasks.delete(name=name)
            if op == "run_now":
                return self.desk.tasks.run_now(name=name)
            return self.desk.tasks.runs(name=name, n=args.get("n"))
        if tool == "main":
            if args["op"] in ("open_card", "close_card"):      # in any turn (row 276)
                if not self._has("cards"):
                    return {"ok": False, "not_built": "cards", "why": "cards are not built yet"}
                if args["op"] == "close_card":                      # your own chat message closes it, seen or not; a waiting draft keeps it (decision 155)
                    card = str(args.get("card_asked") or "")
                    if not card:
                        return _refused("name the card: card_asked")
                    if any(str(d.get("card")) == card for d in (self.desk.gate.drafts() or {}).get("drafts") or []):
                        return {"closed": False, "why": "a draft on it still waits for your Send; send or drop it first"}
                    return self.desk.cards.close(card=card, reason=cards.CHAT, evidence=str(p["turn"].get("words") or "")[:500] or "your chat message")
                names = ("channel", "message_id", "thread") if args.get("channel") == "text" else ("mailbox", "message_id", "date")
                if any(args.get(k) in (None, "") for k in names):
                    return _refused("name the message: " + ", ".join(names))
                return self.desk.cards.open(**{k: args[k] for k in names})
            if not self._has("main"):
                return {"ok": False, "not_built": "main"}
            if args["op"] == "ask_card":
                return self.desk.main.ask_card(card=args.get("card_asked"), question=args.get("question"))
            return self.desk.main.reserved(tool=args.get("tool"), input=args.get("input"), turn=p["turn"], why=args.get("why"))
        if tool == "apptools":
            return self.apptools(request=args, run=p)
        if args["op"] == "mark":                 # app
            return self.desk.gate.app_mark(mark={"session": args.get("session"), "mode": args.get("mode"),
                                                 "email": args.get("email"), "fingerprint": args.get("fingerprint")})
        if args["op"] == "save_draft":           # the Claude app: a finished .eml into a Drafts folder, never a send (row 367)
            return self.mail(request={"op": "save_draft", "mailbox": args.get("mailbox"), "path": args.get("path"), "who": who})
        return self.mail(request={**args, "op": "send"})

    def _list(self, p):
        out = {}
        if not self._has("gate"):
            return out
        for tool, ops in OPS.items():
            ok = [op for op in ops if (self.desk.gate.allowed(role=p["role"], tool=f"{tool}.{op}", named=p["tools"]) or {}).get("allowed")]
            if ok:
                out[tool] = ok
        if (self.desk.gate.allowed(role=p["role"], tool="ask", named=p["tools"]) or {}).get("allowed"):
            out["ask"] = []
        if self._has("changes") and p["role"] not in ("app", "checker"):        # row 281: every role that acts
            added = [t for t in (self.desk.changes.load(kind="tool") or {}).get("tools") or []
                     if (self.desk.gate.allowed(role=p["role"], tool="added." + t["name"], named=p["tools"]) or {}).get("allowed")]
            if added:
                out["added"] = added
        return out

    # --------------------------------------------------------------------------------------------------- look
    def look(self, query):
        """Cards, rules that fit, past cards, your text conversations; the hide list, for the main session only (note 28).
        Takes: query {op: cards | past_card | rules | texts | text_file | text_link | hide_list | formats, ...}.  Gives: results;
        for hide_list {"entries": [{sender, words, channel, why, added}]}."""
        op, who = query.get("op"), query.get("who") or {}
        if op == "hide_list":
            if not self._has("sort"):
                return {"ok": False, "not_built": "sort"}
            got = self.desk.sort.add_hide(list=True) or {}
            return {"entries": [{k: e.get(k) for k in ("sender", "words", "channel", "why", "added")} for e in got.get("entries") or []]}
        if op == "texts":
            if not self._has("texts"):
                return {"ok": False, "not_built": "texts"}
            return self.desk.texts.list(conversation=query.get("conversation"))
        if op == "text_file":
            if not self._has("cards"):
                return {"ok": False, "not_built": "cards"}
            return self.desk.cards.add_file(card=who.get("card"), source="text", file=query.get("file"))
        if op == "text_link":
            if not self._has("texts"):
                return {"ok": False, "not_built": "texts"}
            return self.desk.texts.link_report()
        if op == "rules":
            if not self._has("rules"):
                return {"ok": False, "not_built": "rules"}
            return self.desk.rules.find(sender=query.get("sender"), domain=query.get("domain"),
                                        category=query.get("category"), channel=query.get("channel"))
        if op == "formats":                                     # the format library, for a card's clean-up (decision 183)
            if not self._has("cards"):
                return {"ok": False, "not_built": "cards"}
            return self.desk.cards.formats(full=True)
        if op in ("cards", "past_card"):
            if not self._has("cards"):
                return {"ok": False, "not_built": "cards"}
            got = self.desk.cards.record(card=query.get("card_asked"), query=query.get("query"),
                                         for_card=who.get("card"), role=who.get("role"))
            if query.get("card_asked") or not isinstance(got, dict) or not isinstance(got.get("cards"), list):
                return got
            return {**got, "cards": [_brief_card(c) for c in got["cards"]]}          # a list says what each is; card_asked gives one whole
        return _refused(f"no such look: {op}")

    # ----------------------------------------------------------------------------------------------- apptools
    def apptools(self, request, run=None):
        """Every tool his Claude app has (note 49).  Takes: request {op: list | use (connector: one name or several, row 314; task) | check (tool, input, event, result)}; run
        (the pass: list and use for card helpers, the main session, add-ons and page pieces, every connection (0.1.35 design 4.6); check for any
        Claude run's own hook, for that run's job: the one gate check in front of every call).  Gives: list {"connectors": [{name, tools: [{name,
        marks}]}], "left_out"}; use {"queued": job} (a task run, every tool under the gate), or for a name not on the list the list; check {"allow":
        bool, "why", "wait"} / {"ok": True} after a call."""
        op, who = request.get("op"), request.get("who") or {}
        if op == "check":
            if request.get("job") is not None and str(request["job"]) != str((run or {}).get("job")):
                return _refused("that pass is for another run")
            return self.desk.gate.app_check(run, request.get("tool"), request.get("input"), result=request.get("result"),
                                            event="post" if request.get("event") == "post" else "pre")
        try:
            with open(os.path.join(self.desk.data_dir, "app_tools.json"), encoding="utf-8") as f:
                kept = json.load(f)
        except (OSError, ValueError):
            kept = {}
        has = {name: c for name, c in (kept.get("connectors") or {}).items() if (c or {}).get("works") is not False}   # not one that needs connecting (row 353)
        shown = {"connectors": [{"name": name, "tools": [{"name": t, "marks": _mark(v)}
                                                          for t, v in ((c or {}).get("tools") or {}).items()]}
                                for name, c in has.items()], "left_out": kept.get("left_out") or []}
        run = run or {}
        own = run.get("role") in ("addition", "page")                  # an add-on's program or its page: its answers come back to it
        if op == "answer":                                      # an add-on's own ask, by its id: waiting, or its answer (decision 163)
            if not own:
                return _refused("answer is only for an add-on's own asks")
            if not self._has("changes"):
                return {"ok": False, "not_built": "changes"}
            return self.desk.changes.answer(addition=run.get("card"), ask=str(request.get("ask") or ""))
        if op == "list":
            path = os.path.join(self.desk.data_dir, "app_tools.json")
            old = not os.path.isfile(path) or time.time() - os.path.getmtime(path) > APP_STALE_S
            if old and self._has("runner") and getattr(self.desk.runner, "app_look", None):    # never looked up, or a day ago (decision 157)
                got = line(self.desk, "runner.app_look", lambda: self.desk.runner.app_look()) or {}
                if not shown["connectors"]:
                    shown["looking"] = ("Your Claude app's connectors are being looked up now. Ask again in a minute or two." if "queued" in got
                                        else f"Your Claude app's connectors could not be looked up: {got.get('failed') or got.get('why') or 'no answer'}")
            return shown
        given = request.get("connector")                        # row 314: one connector's name, or several (a list, or names split by commas)
        names = list(dict.fromkeys(str(n).strip() for n in (given if isinstance(given, list) else str(given or "").split(",")) if str(n).strip()))
        request = {**request, "connector": ", ".join(names)}
        anyjob = not names and not request.get("tool") and str(request.get("task") or "").strip()
        gone = [n for n in names if n not in has] or ([] if names or anyjob else [""])
        if gone:                                                # row 274: a job naming no connector has every tool
            return {"ok": False, "why": f"no connector named {', '.join(gone)!r}; these are the ones there are", **shown}
        if not self._has("runner"):
            return {"ok": False, "not_built": "runner"}
        turn = who.get("turn") or {}
        if own:                                                 # an add-on's answer comes back to it, under its own ask id (decision 163)
            if not self._has("changes"):
                return {"ok": False, "not_built": "changes"}
            ask, token = str(request.get("ask") or "")[:80] or secrets.token_hex(8), secrets.token_hex(8)
            self.desk.changes.app_asked(addition=run.get("card"), ask=ask, token=token)          # kept first, so no answer comes before it
            asker = {"call": "changes.app_answer", "args": {"addition": run.get("card"), "ask": ask, "token": token}}
            if request.get("tool"):                             # an exact read: one reading tool of that connection, its own result back (decision 167)
                tool = str(request["tool"])
                conn = next((n for n in names if tool.startswith(f"mcp__{n}__")), request["connector"])     # row 314: whichever named connection has it
                marks = {t["name"]: t["marks"] for c in shown["connectors"] for t in c["tools"]}
                why = ("input must be the tool's input, as an object" if not isinstance(request.get("input", {}), dict) else
                       f"{tool} is not one of {conn}'s tools" if not tool.startswith(f"mcp__{conn}__") or tool not in marks else None)    # any tool, under the gate (row 281)
                if why:
                    self.desk.changes.app_answer(**asker["args"], done={"ok": False, "why": why})
                    return _refused(why)
                got = self.desk.runner.apprun(connector=conn, read={"tool": tool, "input": request.get("input", {})}, asker=asker)
            else:
                got = self.desk.runner.apprun(connector=request.get("connector") or None, task=request.get("task"), asker=asker)
            if isinstance(got, dict) and "queued" in got:
                return {"queued": got["queued"], "ask": ask}
            self.desk.changes.app_answer(**asker["args"], done={"ok": False, "why": (got or {}).get("why") if isinstance(got, dict) else "it could not be asked"})
            return got
        else:
            asker = ({"call": "main.chat", "args": {"message_id": turn.get("message_id"), "card": who.get("card")}} if who.get("role") == "main"
                     else {"call": "cards.say", "args": {"card": who.get("card")}})      # the runner's asker shape: its answer comes back as a turn
        return self.desk.runner.apprun(connector=request.get("connector") or None, task=request.get("task"), asker=asker)

    # --------------------------------------------------------------------------------------------------- mail
    def mail(self, request):
        """Every add-on function, by role: find, search, read, attachment, mailboxes and folders, calendars, events,
        contacts, changes (through the gate), drafts; and the Claude app connector's send.
        Takes: request {op, ...}.  Gives: results, or what was done."""
        op, who = request.get("op"), request.get("who") or {}
        if op == "find":
            if not self._has("index"):
                return {"ok": False, "not_built": "index"}
            find = {k: request[k] for k in FIND if request.get(k) not in (None, "")}
            find["page"] = {"n": 20, **(find["page"] if isinstance(find.get("page"), dict) else {})}      # "next" in the answer gives the rest
            got = self.desk.index.search(who=request.get("person") or None, **find)
            return {**got, "headers": [_short(h) for h in got["headers"]]} if who.get("role") == "card" and isinstance(got, dict) and got.get("headers") else got
        if op in ("search", "read", "accounts") or (op == "attachment" and (who.get("role") == "main" or not who.get("card"))):   # no card: its words (row 276)
            if not self._has("mailsvc"):
                return {"ok": False, "not_built": "mailsvc"}
            if op == "search":
                return self.desk.mailsvc.search(mailbox=request.get("mailbox"), sender=request.get("sender"),
                                                recipient=request.get("recipient"), subject=request.get("subject"),
                                                date_from=request.get("date_from"), date_to=request.get("date_to"),
                                                message_id=request.get("message_id"), folder=request.get("folder"),
                                                cap=_int(request.get("cap"), 50), after_key=request.get("after_key"))     # pages as needed (row 283)
            if op == "read":
                mb = str(request.get("mailbox") or "").lower()
                if mb and request.get("message_id") and self._has("store"):                   # a message an add-on brought in is read from the store, as texts are (decision 168)
                    kept = [m for m in self.desk.store.get(mailbox=mb, message_id=request.get("message_id"), channel="addition:" + mb) or []]
                    if kept:
                        m = kept[-1]
                        return {"ok": True, "channel": m.get("channel"), "from": m.get("from_key"), "to": m.get("to_keys"), "subject": m.get("subject"),
                                "date": m.get("date"), "direction": m.get("direction"), "thread": m.get("thread"), "message_id": m.get("message_id"),
                                "attachments": [{"name": a.get("name"), "mime": a.get("mime"), "size": a.get("size")} for a in m.get("attachments") or []],
                                "text": _lean(str(m.get("body") or ""))}
                got = self.desk.mailsvc.read(mailbox=request.get("mailbox"), message_id=request.get("message_id"),
                                             date=request.get("date"))
                # its words are enough for a run: the page's html is three times as long, and is paid for again at every step of the turn
                if isinstance(got, dict) and str(got.get("text") or "").strip():
                    return {**{k: v for k, v in got.items() if k != "html"}, "text": _lean(str(got["text"]))}
                return got
            if op == "accounts":
                return self.desk.mailsvc.accounts()
            return _as_text(self.desk.mailsvc.attachment(mailbox=request.get("mailbox"), message_id=request.get("message_id"),
                                                         date=request.get("date"), part=request.get("part"),
                                                         name=request.get("name")))
        if op == "attachment":
            if not self._has("cards"):
                return {"ok": False, "not_built": "cards"}
            return self.desk.cards.add_file(card=who.get("card"), source="email", mailbox=request.get("mailbox"),
                                            message_id=request.get("message_id"), date=request.get("date"),
                                            part=request.get("part"), name=request.get("name"))
        if op in ("calendars", "events"):
            if not self._has("cal"):
                return {"ok": False, "not_built": "cal"}
            if op == "calendars":
                return self.desk.cal.calendars()
            return self.desk.cal.events(date_from=request.get("date_from"), date_to=request.get("date_to"),
                                        calendars=request.get("calendars"))
        if op == "contacts":
            if not self._has("contacts"):
                return {"ok": False, "not_built": "contacts"}
            return self.desk.contacts.lookup(name=request.get("name"))
        if op in CHANGES:
            turn = who.get("turn") or {}
            helped = who.get("role") == "main" and not str(turn.get("message_id") or "").startswith("chat:") and turn.get("card")    # noted on its card when there is one
            action = {k: v for k, v in request.items() if k not in ("op", "who")}
            got = self.desk.gate.act(action={**action, "type": op}, authority=self._authority(who, op, action.get("items")))
            if helped and (got or {}).get("done") and self._has("cards"):
                self.desk.cards.note(card=turn["card"], line=got.get("line"), undo=got.get("undo"))
            return got
        if op == "draft":
            return self.desk.gate.draft(draft=self._draft(request, who))
        if op == "send" and who.get("role") == "app":
            email = request.get("email")
            if not isinstance(email, dict) or email.get("kind") not in (None, "", "email"):
                return {"sent": False, "why": "the Claude app may send email only"}
            if not email.get("mailbox"):
                return {"sent": False, "why": "say which mailbox it goes from (mailbox)"}
            mark = self.desk.gate.app_mark(email=email) or {}
            if mark.get("good"):
                return self.desk.gate.send(draft=email, authority={"by": "app", "yes": mark.get("yes")})
            d = self.desk.gate.draft(draft={**{k: email.get(k) for k in ("mailbox", "to", "cc", "bcc", "subject",
                                                                          "body", "files")}, "kind": "email",
                                            "source": "app"}) or {}
            if self._has("cards") and d.get("drafted"):
                note = self.desk.cards.open_note(content={"kind": "app_send", "key": "app-send-%s" % d["drafted"],
                                                          "title": "An email the Claude app wanted to send",
                                                          "text": mark.get("why"), "draft": d["drafted"]}) or {}
                # the draft is that card's, so its Send closes it (stage2-rulings gap 7); an email that itself names a card,
                # which the connector's tool cannot do, is put on no card (stage1-fix-decisions 11)
                if note.get("card") is not None and "card" not in email and "sub_card" not in email:
                    self.desk.gate.draft(draft={"id": d["drafted"], "source": "app", "card": note["card"]})
            return {"sent": False, "kept_as_draft": d.get("drafted") or None,
                    "why": mark.get("why") if d.get("drafted") else d.get("why") or mark.get("why")}
        return _refused(f"no such mail tool: {op}")

    @staticmethod
    def _draft(request, who):
        """Whose draft it is comes from the pass: a card's helper drafts on its own card, the main session on none."""
        d = {k: v for k, v in request.items() if k not in ("op", "who", "card", "source")}
        if who.get("role") in ("card", "addition"):
            d["card"] = who.get("card")
        else:
            d.pop("sub_card", None)
        d["source"] = who.get("role")
        return d

    def _authority(self, who, op, items):
        """Whose say it is, from the pass only. A card helper's change of exactly the type and items of the turn's one-use
        yes is your press, once."""
        turn = who.get("turn") or {}
        if who.get("role") == "app" and op == "save_draft":          # the connector's own pass, for this one op (row 367)
            return {"by": "app", "role": "app"}
        if who.get("role") == "main":
            return {"by": "words", "role": "main", "message_id": turn.get("message_id")}
        if who.get("role") in gate_roles():
            base = {"role": who.get("role"), "card": who.get("card") or turn.get("card")}
            with self._lock:
                yes = turn.get("yes")
                if who["role"] == "card" and isinstance(yes, dict) and yes.get("id") and yes.get("type") == op and items and \
                        sorted(map(_canon, yes.get("items") or [])) == sorted(map(_canon, items)):
                    turn.pop("yes")
                    return {**base, "by": "press", "press": {k: yes[k] for k in ("id", "type", "items")}}
            return {**base, "by": "helper"}
        return {"by": "none"}

    def _may_close(self, card, sub, turn):
        """May a helper close this card (or its sub-card sub)? Gives: why not, or ""."""
        got = self.desk.gate.drafts() or {}
        for d in got.get("drafts") or []:
            if str(d.get("card")) == str(card) and (sub is None or d.get("sub_card") is None or str(d["sub_card"]) == str(sub)):
                return "a draft on it still waits for the owner's Send; it stays open"
        if sub is None and turn and self._has("cards") and (self.desk.cards.record(card=card, role="door") or {}).get("task"):
            return ""                                           # a scheduled task's run with nothing to show closes unseen (row 235)
        return ""                                               # shown to the owner or not, it may close (row 276)

    # ---------------------------------------------------------------------------------------------------- act
    def act(self, action):
        """Write the card, close it, wait, draft an email or text, propose or vote on a rule; for an addition whose pass
        names it, bring in a message or make a card with no message behind it.
        Takes: action {op, ...}.  Gives: result."""
        op, who = action.get("op"), action.get("who") or {}
        card = action.get("card") or who.get("card")
        a = {k: v for k, v in action.items() if k not in ("op", "who")}
        if op == "draft":
            return self.desk.gate.draft(draft=self._draft(action, who))
        if op in ("propose", "vote", "rule_used"):
            if not self._has("rules"):
                return {"ok": False, "not_built": "rules"}
            if op == "propose":
                # row 319: a rule the chat proposes (the main session's, or an add-on's builder in building mode) is written out and approved in the
                # chat, wherever the user is, on no card; row 270: one an add-on's own program offers is approved in its section, on no card
                role, turn = who.get("role"), who.get("turn") or {}
                addon = turn.get("addon") if role == "main" else self._addon_of(who.get("card")) if role == "addition" else None
                chat = role == "main" and bool(turn.get("message_id")) or role == "builder" and turn.get("building") is True
                more = {"place": {"chat": True}} if chat else {"place": {"addon": str(addon)}} if addon else {}
                return self.desk.rules.propose(text=a.get("text"), categories=a.get("categories"), card=None if role == "addition" else card,
                                               by_press=turn.get("rule_press") is True, **more)
            if op == "vote":
                return self.desk.rules.vote(rule=a.get("rule"), up=bool(a.get("up")), why=a.get("why"), card=card)
            return self.desk.rules.used(rule=a.get("rule"), card=card)
        if op == "bring_in":
            return self._bring_in(a, who)
        if not self._has("cards"):
            return {"ok": False, "not_built": "cards"}
        if op == "write":
            return self.desk.cards.write(card=card, content=a.get("content"))
        turn = who.get("turn") or {}
        if op in ("close", "sub_close"):
            why = self._may_close(card, a.get("sub_card") if op == "sub_close" else None, turn)
            if why:
                return {"closed": False, "why": why}
        if op == "close":
            return self.desk.cards.close(card=card, reason=a.get("reason"), evidence=a.get("evidence"))
        if op == "sub_close":
            return self.desk.cards.sub_close(card=card, sub_card=a.get("sub_card"), reason=a.get("reason"),
                                             evidence=a.get("evidence"))
        if op == "wait":
            return self.desk.cards.wait(card=card, sub_card=a.get("sub_card"), until=a.get("until"), whose=a.get("whose"))
        if op == "build_list":                                  # row 316: only the builder run of an add-on in building mode changes its plan
            if not self._has("changes"):
                return {"ok": False, "not_built": "changes"}
            building = who.get("role") == "builder" and turn.get("building") is True and turn.get("addon")
            if not building:                                    # row 318: never from a card, the chat or anything else
                from assistant.changes import ONLY_SETTINGS     # here, not at the top: changes reads this module
                return _refused(ONLY_SETTINGS)
            return self.desk.changes.revise(plan=a.get("plan"), addon=str(turn["addon"]))
        if op == "own_card":                                    # an add-on's card is a card: its helper has every tool (0.1.35 design 4.6)
            return self.desk.cards.open_note(content={"kind": "addition", "title": a.get("title"), "text": a.get("text"), "addition": card})
        if op == "attach":
            return self._attach(a, who)
        return _refused(f"no such act: {op}")

    def _attach(self, a, who):
        """act attach {path, name?, to_card?} (0.1.35 design 4.5): a file on this computer copied onto a card, a .txt beside a document. A card's
        helper: its own card; the main session, an add-on and its page piece: to_card, any card (row 281). The assistant's
        own records and sign-ins are refused."""
        from assistant import gate as _gate
        path = str(a.get("path") or "")
        if not path or not os.path.isabs(os.path.expanduser(path)):
            return _refused("attach takes the file's full path (path)")
        if _gate.protected_path(self.desk.data_dir, path, False):
            return _refused("that is the assistant's own record or sign-in; it is never put on a card")
        role = who.get("role")
        if role == "card":
            card = who.get("card")
        else:
            card = str(a.get("to_card") or "")
            if not card:
                return _refused("say which card it goes on (to_card)")
        return self.desk.cards.add_file(card=card, source="path", file=os.path.expanduser(path), name=a.get("name"))

    def _bring_in(self, a, who):
        m = dict(a.get("message") or {})
        if not m.get("message_id"):
            return _refused("a message needs its own id")
        m["channel"] = f"addition:{who.get('card')}"
        m["mailbox"] = str(who.get("card"))
        if not m.get("date"):
            return _refused("a message needs its date")
        mine = {}
        if m.get("direction") == "out":          # an own message: is it one the desk sent through this addition?
            mine = self.desk.gate.drafts(match={"channel": "addition", "conversation": m.get("thread"),
                                                "words": m.get("body"), "time": m.get("date"),
                                                "message_id": m.get("message_id")}) or {}
        if mine.get("match") is not None:
            return {"ok": True, "known": True, "why": "the assistant sent this one"}
        if not self._has("store"):
            return {"ok": False, "not_built": "store"}
        got = self.desk.store.save(messages=[m], update=True) or {}
        if got.get("changed") and self._has("index"):            # edited in its app: searched as it is now (decision 168)
            self.desk.index.add(messages=[m])
        if not got.get("new"):
            return {"ok": True, "known": True, **({"changed": True} if got.get("changed") else {})}
        if self._has("index"):
            self.desk.index.add(messages=[m])
        added = {}
        if self._has("cards"):
            added = self.desk.cards.add_message(thread=m.get("thread") or m["message_id"], message=got["new"][0]) or {}
        if not added.get("added") and self._has("sort"):
            self.desk.sort.new_mail(ids=got["new"])
        return {"ok": True, "new": got["new"]}

    # ---------------------------------------------------------------------------------------------------- ask
    def _addon_of(self, part):
        """The add-on a part (an add-on program or page piece, by its pass) belongs to, by its id; None when there is none."""
        if not part or not self._has("changes"):
            return None
        try:
            return self.desk.changes.addon_of(part=part)
        except Exception:  # noqa: BLE001 - no add-on known: nothing placed
            return None

    def ask(self, card, request, addon=None):
        """Leaves a request for the main session and ends; it never waits.  Takes: card, request, addon (a page piece's own add-on, row 270).
        Gives: {"asked": True}; the answer is the card's next turn."""
        if not self._has("main"):
            return {"ok": False, "not_built": "main"}
        more = {"addon": addon} if addon else {}
        got = self.desk.main.help(card=card, request={k: v for k, v in (request or {}).items() if k != "who"}, **more)
        return got if isinstance(got, dict) and not got.get("asked") else {"asked": True}      # a request not taken is said, never "asked"
