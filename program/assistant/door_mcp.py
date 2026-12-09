"""The tool door as a Claude run's one tool server (MCP over stdio, one JSON message per line).

The runner starts every Claude run with this as its door server, beside his own servers. The turn's pass is in the file
runs\\pass-<job> (0.1.35 design 4.2), named to this bridge alone in its own server settings as DESK_PASS_FILE, so no shell the
run starts inherits it; never on the command line or in the brief. Each tool request is forwarded to the door on the page
server, inside this computer only, with the pass in the connection header. The door checks the pass and the role; this
bridge decides nothing.

Environment: DESK_PASS_FILE (required), DESK_DOOR (default http://127.0.0.1:8770/door).
"""
import json
import os
import sys
import urllib.error
import urllib.request

DOOR = os.environ.get("DESK_DOOR", "http://127.0.0.1:8770/door")
HELP = {
    "look": "Look at cards, past cards, rules that fit, and text conversations. op: cards, past_card, rules, texts, text_file, text_link (the text link's state and its logs, no arguments), hide_list (main session only, no arguments: each hide entry's sender, words or kind, why and when added), formats (no arguments: the format library, for a card's clean-up). A list of cards is short; "
            "card_asked (its number) gives one whole.",
    "mail": "Mail, calendar and contacts through the assistant: find (the index: words, person, sender, recipient, subject, date_from, "
            "date_to, mailbox, message_id, thread, channel, page), search (mailbox, sender, recipient, subject, date_from, date_to, "
            "message_id, folder; cap: how many at most, after_key: the key of the last one shown, for the next page), read and attachment (mailbox, message_id, date), accounts, calendars, events, contacts; changes "
            "(mark_read, move, ...: items [{mailbox, message_id, date}], folder) and draft (kind, mailbox, to, cc, bcc, subject, body, "
            "answers, answer, event, calendar, conversation) go through the safety gate. event_add, event_change, event_remove: items [the "
            "event's id; several at once for a change or remove], event, event_id, base (the version shown), calendar, occurrence (one date of a series), ics (event_add, only by the "
            "owner's press: the invite's calendar text; items then names its UID). contact_add, contact_change, contact_remove: items [the "
            "contact's id; several at once for a change or remove], contact {vcard, book_id, id}. save_draft (mailbox, path: the full path of a finished .eml file) "
            "puts that email in the mailbox's Drafts folder with its attachments; it sends nothing.",
    "act": "Write (content), close (reason, evidence), sub_close (sub_card, reason, evidence) or park (wait: sub_card, until, whose) your card, or another card named by card (its number); "
           "draft an email or text; propose (text, categories), vote on (rule, up, why) or note the use of a rule (rule_used: rule); for an "
           "addition, bring_in (message) and own_card (title, text); attach (path: a file on this computer, name: what to call it, to_card: the card, "
           "for the main session and an add-on) puts the file on the card, where a file view shows it (views: {kind: file, source: {card_file: its name}}); "
           "build_list (plan: the whole plan of the add-on being built, every part) is only for the builder of an add-on in building mode, "
           "started from its button in Settings: each part is taken in at once and its folder made.",
    "keep": "An add-on's own stored data in the assistant, by its own key: put (key, value: any JSON) keeps it, get (key) gives it back; get (from: another add-on's name, key) reads that add-on's data, never changes it; "
            "it survives switching, reloads and restarts.",
    "run": "An add-on's section runs its own add-on's timed part now: now (name: the part; none: its one timed part) starts it, or follows the "
           "run already going; state (name) gives {state: running, done, failed or never, started, ended, ok, words: what it printed, why}. Never "
           "another add-on's part.",
    "ask": "Leave a request for the main session. It never waits; the answer comes as your card's next turn.",
    "main": "Main session only: ask a card a question (ask_card: card_asked, question), or a reserved tool with the owner's Allow (reserved: "
            "tool, input, why). Only in a turn the owner's own chat message started: open_card for a message "
            "(mailbox, message_id, date; or channel \"text\", message_id, thread), and close_card (card_asked) when the owner asks to close it.",
    "tasks": "The assistant's own scheduled tasks, as Claude's are: anything the owner wants done again and again, or once at a later time. "
             "make (name: small letters, digits and dashes; title; prompt: what to do, whole, in the owner's words, since each run starts with "
             "nothing else; description: one line; when: a time of day \"09:00\", days and a time \"mon,wed 07:30\" or \"weekdays 07:30\", an "
             "interval \"every 60 minutes\" (1 or more), or one time \"once 2026-12-10 15:00\"), list, change (name and only what changes: "
             "title, prompt, description, when, on), delete (name), run_now (name), runs (name, n: its past runs, newest first). Making one "
             "needs no Allow; say what you made. Each run is a card's turn with every tool, and its result shows as a card.",
    "app": "The Claude app connector: leave the one-time mark (mark), send (send), or save a finished .eml file in a mailbox's Drafts folder without sending it (save_draft: mailbox, path).",
    "apptools": "Every connector and server the owner's Claude app has (Ramp, Drive, Slack and the like): list (each one and its tools, "
                "marked reads, changes or acts). Your own run already has them all as tools of its own; use (connector, task: what to look up or "
                "do, in plain words) is for an add-on's program or page piece: a task run with every tool, whose answer comes back by answer (ask): "
                "waiting, allow (a step waits for the owner's Allow on a card), or answered with its words; it never shows in the chat. "
                "Instead of a task it may give tool and input: one reading tool, called once with exactly that input, "
                "and its answer's words are that tool's own result. check is the gate's own, asked before every call. "
}
# What each op takes, by the names assistant\tools.py reads (a change, a draft: the gate's). tests\test_tools.py holds the two together.
_MSG, _EVENT = "mailbox message_id date", "items event event_id base calendar occurrence"
_DRAFT = ("kind mailbox to cc bcc subject body files answers answer event calendar conversation sub_card then wait_until wait_for id drop")
FIELDS = {tool: {op: names.split() for op, names in ops.items()} for tool, ops in {
    "look": {"cards": "query", "past_card": "card_asked query", "rules": "sender domain category channel", "texts": "conversation", "text_file": "file", "text_link": "", "hide_list": "", "formats": ""},
    "mail": {"find": "words person sender recipient subject date_from date_to mailbox message_id thread channel page",
             "search": "mailbox sender recipient subject date_from date_to message_id folder cap after_key", "read": _MSG, "attachment": _MSG + " part name",
             "accounts": "", "calendars": "", "events": "date_from date_to calendars", "contacts": "name",
             **dict.fromkeys(("mark_read", "mark_unread", "flag", "unflag", "take_back", "archive", "trash", "delete_forever"), "items"), "move": "items folder",
             "event_add": _EVENT + " ics", "event_change": _EVENT, "event_remove": _EVENT,
             **dict.fromkeys(("contact_add", "contact_change", "contact_remove"), "items contact"), "draft": _DRAFT, "save_draft": "mailbox path"},
    "act": {"write": "content", "close": "reason evidence", "sub_close": "sub_card reason evidence", "wait": "sub_card until whose", "draft": _DRAFT,
            "propose": "text categories", "vote": "rule up why", "rule_used": "rule", "bring_in": "message", "own_card": "title text", "build_list": "plan",
            "attach": "path name to_card"},
    "keep": {"put": "key value", "get": "key from"},
    "run": {"now": "name", "state": "name"},
    "main": {"ask_card": "card_asked question", "reserved": "tool input why", "open_card": _MSG + " channel thread", "close_card": "card_asked"},
    "tasks": {"make": "name title prompt description when", "list": "", "change": "name title prompt description when on", "delete": "name",
              "run_now": "name", "runs": "name n"},
    "app": {"mark": "session mode email fingerprint", "send": "email", "save_draft": "mailbox path"},
    "apptools": {"list": "", "use": "connector task ask tool input", "check": "tool input job event result", "answer": "ask"},
}.items()}
FIELDS["ask"] = {None: ["request"]}
_STR, _OBJ = {"type": "string"}, {"type": "object"}
_LIST = {"type": "array", "items": {"type": "string"}}
_BUTTON = ("{kind: \"standard\" or \"own\", name (a standard one's: got, hide, spam, unsub, remind, wait, draft, cal, rule), face (short), hover (one line), "
           "follows: [rule ids], against: [rule ids], hear_back: true or false, closes_card: true or false (own buttons: always; true when the press "
           "closes the card at once and its work runs unseen; false on a sub-card), yes: {type, items} only for one that needs a yes; type actions lists "
           "exactly what its press lets run, each once: items [{tool, input} | {command: the exact line} | {upload: a file on this card, to: {from_item: "
           "the number, from 1, of the item whose answer gives the address}}]}")
CARD = ("write: the whole card, as an object, never as text: {tag: \"need\" (Needs your OK), \"q\" (Question) or \"fyi\" (For you to know), tag_words: its words, "
        "area, sender, date, title, what: [bullet], about: {mailbox, message_id, date, channel} (only when not set), "
        "background: [{date, words, source}], could_not_confirm: [words], buttons: [" + _BUTTON + "], "
        "sub_cards: [{sub_card: its id if it exists, name, question, buttons: [as above], event, open_again: {message, why}}], timing, alert: true or false, "
        "event: {title, start, end, all_day, place, repeat}, covers: [message ids in this version], "
        "views: [{kind: rule (rule), thread (channel text and conversation, or channel email and messages: [source]), contact (name), file (source with part "
        "or name, or {card_file: a file you put on this card}), day or week (date YYYY-MM-DD), item (what: order, invoice or job; source), addon (addon, item), updates}], at most 20, "
        "interface: {name, use (one line: how the user is meant to use it), meant (the name its hand-back gives that use), html (the assistant's own classes, "
        "no formatting of its own, its hand-back sent from a button's click)} or {format: a saved one's name}, rules_applied: [{rule, how (how it changed the card), why}]}. A source is {mailbox, "
        "message_id, date}, with part and name too for an attached file, {channel, message_id} for a text, or a list of them.")
KIND = {  # a field's form; one not here is plain text
    "content": {**_OBJ, "description": CARD},
    "date": {"description": "the message's date, as it was given"},
    "date_from": {"description": "from: ms, or YYYY-MM-DD"}, "date_to": {"description": "to: ms, or YYYY-MM-DD"},
    "page": {**_OBJ, "description": "{before: the cursor from the last answer, n: how many}"},
    "items": {"type": "array", "description": "mail: [{mailbox, message_id, date}]; an event or a contact: [its id]"},
    "event": {**_OBJ, "description": "title, start, end, all_day, location, description; for a draft also guests, or action (edit, remove) with id and base"},
    "contact": {**_OBJ, "description": "{vcard, book_id, id}"}, "calendars": _LIST, "to": _LIST, "cc": _LIST, "bcc": _LIST,
    "calendar": {**_STR, "description": "the calendar's id"}, "occurrence": {"description": "one date of a series: its recurrence_id"},
    "base": {"description": "the version mark shown"}, "ics": {**_STR, "description": "only by the owner's press: the invite's calendar text"},
    "kind": {**_STR, "enum": ["email", "reply", "reply_all", "forward", "text", "invite_answer", "event", "addition"]},
    "answers": {**_OBJ, "description": "the email it answers or forwards: {mailbox, message_id, date}"},
    "answer": {**_STR, "enum": ["accept", "maybe", "decline"]}, "files": {"type": "array", "description": "[{name, type, path (a file of this card)}]"},
    "then": {**_STR, "enum": ["close", "wait"]}, "wait_until": {**_STR, "description": "YYYY-MM-DD"}, "until": {**_STR, "description": "YYYY-MM-DD"},
    "id": {"description": "a waiting draft of yours, to change it"}, "drop": {"type": "boolean"}, "up": {"type": "boolean"},
    "text": {"description": "propose: {name (a short title, two to four words), when, do, because, unless, does: {type, folder; for a send also what (reply, reply_all, forward, email, text, "
                            "event), to, subject, words: the exact words}}, type one of mark_read, mark_unread, flag, unflag, move, trash, send, event_add, "
                            "contact_add, unsubscribe, hide, spam, remind, wait, draft, close, separate_card (each message it fits gets a card of its own, never joined to another); leave does out when none fits; own_card: the words"},
    "categories": {**_OBJ, "description": "{channel, senders, domains, subjects}"}, "rule": {"description": "the rule's number"}, "message": _OBJ,
    "input": {"description": "what that tool takes"},
    "when": {"description": "a time of day \"09:00\", days and a time \"mon,wed 07:30\", an interval \"every 60 minutes\", or one time "
                            "\"once 2026-12-10 15:00\""},
    "on": {"type": "boolean"}, "n": {"type": "integer"}, "query": {"description": "senders, domains, words, channel"}, "email": _OBJ,
    "file": {"description": "the file's id or name, as texts gave it"}, "plan": {**_OBJ, "required": ["title", "says", "parts"], "properties": {
        "title": _STR, "says": {**_STR, "description": "what the add-on does as a whole, in plain words"},
        "parts": {"type": "array", "description": "the build list: every part of the add-on, each built on the one Approve (decision 181)", "items": {**_OBJ, "required": ["says", "kind", "name"], "properties": {
        "says": {**_STR, "description": "what this part does, in plain words; with code also what it does"},
        "kind": {**_STR, "enum": ["page", "style", "brief", "check", "timed job", "tool", "connector"],
                 "description": "page: a piece of the page in its own frame; style: CSS for the page; brief: only to change one made before (anything else that changes how things are done is a rule); check: a sorting "
                                "check that can only say make a card; tool: one your sessions can use; connector: another message channel"},
        "name": {**_STR, "description": "small letters, digits, dashes; never starting as- (kept for the official add-ons)"},
        "connection": {**_STR, "description": "an add-on: the Claude connectors it uses, by their names in apptools list, separated by commas"},
        "acts": {**_LIST, "description": "kind page, a connector add-on: each connector tool (full name, mcp__<connection>__<tool>) its section offers the user directly (fill a field, upload a file, clear an item); the user's press on the button the assistant draws beside the section is the OK for that one act"},
        "pass": {**_LIST, "description": "with code: the door tools its program may use, like mail.find, mail.read, act.own_card, act.bring_in; leave out for none"},
        "brief": {**_STR, "enum": ["card", "card_edit", "card_check", "main", "sorting", "sent", "rule_check", "style"], "description": "kind brief, changing one made before: which brief"},
        "every": {"description": "kind timed job: minutes (1 or more), or a time of day like \"07:30\""},
        "replaces": {**_STR, "description": "the name of the addition it changes, if it is there already"}}}}}},
}
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # loopback goes direct, never via a proxy


def _pass():
    """The run's pass, read from its file at each request (the file goes when the turn ends)."""
    try:
        with open(os.environ.get("DESK_PASS_FILE", ""), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _door(body):
    req = urllib.request.Request(DOOR, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "X-Desk-Pass": _pass()})
    try:
        with _opener.open(req, timeout=120) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read() or b"{}")
        except ValueError:
            return {"ok": False, "why": f"door answered HTTP {e.code}"}
    except (urllib.error.URLError, OSError) as e:
        return {"ok": False, "why": f"the assistant is not reachable ({type(e).__name__}); is it running?"}


def _tools():
    got = _door({"tool": "list"})
    out = []
    for name, ops in (got.get("tools") or {}).items():
        if name == "added":                                     # the owner's own additions: [{name, says}]
            out.append({"name": name, "description": "Tools the owner added. " + " ".join(f"{t['name']}: {t['says']}" for t in ops),
                        "inputSchema": {"type": "object", "required": ["name"], "properties": {
                            "name": {"type": "string", "enum": [t["name"] for t in ops]}, "input": {**_OBJ, "description": "what that tool is given"}}}})
            continue
        props = {"op": {"type": "string", "enum": ops}} if ops else {}
        mine = FIELDS.get(name, {})                             # only the fields of the ops this pass may use
        props.update((f, KIND.get(f, _STR)) for op in ops or [None] for f in mine.get(op, []))
        out.append({"name": name, "description": HELP.get(name, name),
                    "inputSchema": {"type": "object", "properties": props,
                                    "required": ["op"] if ops else [], "additionalProperties": True}})
    return out


def _answer(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        ver = (msg.get("params") or {}).get("protocolVersion") or "2024-11-05"
        return {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": ver, "capabilities": {"tools": {}},
                                                        "serverInfo": {"name": "desk-door", "version": "1"}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": _tools()}}
    if method == "tools/call":
        p = msg.get("params") or {}
        r = _door({"tool": p.get("name"), "args": p.get("arguments") or {}})
        bad = r.get("refused") or r.get("ok") is False
        return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps(r, ensure_ascii=False)}],
                                                        "isError": bool(bad)}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is None:
        return None                              # a notification needs no answer
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no such method: {method}"}}


def main():
    for line in sys.stdin.buffer:                # Claude writes UTF-8, whatever this computer's code page; answers are plain ASCII JSON
        try:
            msg = json.loads(line.decode("utf-8-sig"))
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        try:
            out = _answer(msg)
        except Exception as e:  # noqa: BLE001 - one odd request never ends the bridge
            out = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": f"this request failed ({type(e).__name__})"}}
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
