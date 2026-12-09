"""The Claude desktop app's mail connector (map part "appmail", function "serve" and "send"): a stdio MCP server, one JSON message
per line (the wire format of assistant\\door_mcp.py). Standard library only. The app starts it; it runs only while the app does.

Reading works with the assistant off: mail_search opens the assistant's search index file read-only, mail_list asks the add-on's door for mail newer
than the index and for Drafts, Junk or Trash by date, mail_open and mail_attachment open a message or a file through the same door.
mail_save_draft puts a finished .eml file in a Drafts folder through the same door and sends nothing.
mail_send goes only to the assistant's tool door, with the connector's pass, after the app's own question was answered yes (the hook in
hooks\\ask.py asked first and left the one-time mark). With no matching mark, a mode that skips permissions, or the assistant off, it is
refused and says why; the assistant turns a markless send into a draft on a card.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lib import deskmail as dm  # noqa: E402

CAP = 200
TOOLS = [
    {"name": "mail_search", "description": "Search all the owner's mail and stored texts in the assistant's search index (works with the assistant off). "
     "words: every word must appear; who: a name or address in the sender or recipients (or sender / recipient / subject on their own); "
     "date_from, date_to: ISO date or ms (to is exclusive); mailbox: an address; message_id; thread: a message_id of the thread, or a text "
     "conversation; channel: mail or text; page: {before, n}. "
     "Gives headers newest first, each with mailbox, message_id and date, which mail_open needs.",
     "inputSchema": {"type": "object", "properties": {k: {"type": "string"} for k in (
         "words", "who", "sender", "recipient", "subject", "mailbox", "message_id", "thread", "channel")} | {
         "date_from": {"type": ["string", "integer"]}, "date_to": {"type": ["string", "integer"]},
         "page": {"type": "object", "properties": {"before": {"type": "integer"}, "n": {"type": "integer"}}}}, "additionalProperties": False}},
    {"name": "mail_list", "description": "List mail the index may not hold yet, through the mail add-on's door: with no folder, mail newer than the "
     "index (or than since, in ms); with folder drafts, junk or trash, that folder by date (days back, default 7). mailbox: an address "
     "(none = every mailbox). cap: at most 200.",
     "inputSchema": {"type": "object", "properties": {"mailbox": {"type": "string"}, "folder": {"type": "string", "enum": ["drafts", "junk", "trash"]},
                                                      "since": {"type": "integer"}, "days": {"type": "integer"}, "cap": {"type": "integer"}},
                     "additionalProperties": False}},
    {"name": "mail_open", "description": "Open one message through the mail add-on's door: its words, safe layout and attachment list. "
     "Needs mailbox, message_id and date (ms) as a search or list gave them.",
     "inputSchema": {"type": "object", "properties": {"mailbox": {"type": "string"}, "message_id": {"type": "string"}, "date": {"type": "integer"}},
                     "required": ["mailbox", "message_id", "date"], "additionalProperties": False}},
    {"name": "mail_attachment", "description": "Open one attached file (base64) of a message, by the part name mail_open listed.",
     "inputSchema": {"type": "object", "properties": {"mailbox": {"type": "string"}, "message_id": {"type": "string"}, "date": {"type": "integer"},
                                                      "part": {"type": "string"}},
                     "required": ["mailbox", "message_id", "date", "part"], "additionalProperties": False}},
    {"name": "mail_send", "description": "Send one email through the assistant's safety gate. The app asks the owner first, every time. Needs the assistant "
     "running. mailbox: the address to send from; to, cc, bcc: lists of addresses; subject; body; files: [{name, type, base64}].",
     "inputSchema": {"type": "object", "properties": {"mailbox": {"type": "string"}, "to": {"type": "array", "items": {"type": "string"}},
                                                      "cc": {"type": "array", "items": {"type": "string"}}, "bcc": {"type": "array", "items": {"type": "string"}},
                                                      "subject": {"type": "string"}, "body": {"type": "string"},
                                                      "files": {"type": "array", "items": {"type": "object"}}},
                     "required": ["mailbox", "to", "subject", "body"], "additionalProperties": False}},
    {"name": "mail_save_draft", "description": "Save one finished email file (.eml, attachments inside it) as a DRAFT in a mailbox's Drafts folder through the "
     "assistant, with no window and no screen control. It never sends: the owner reviews and sends it from Thunderbird. Needs the assistant "
     "and Thunderbird running. mailbox: the address of the account; path: the full path of the .eml file on this computer.",
     "inputSchema": {"type": "object", "properties": {"mailbox": {"type": "string"}, "path": {"type": "string"}},
                     "required": ["mailbox", "path"], "additionalProperties": False}},
]


def _cap(v, default=50):
    try:
        return max(1, min(int(v), CAP))
    except (TypeError, ValueError):
        return default


def run(name, a, cfg=None):
    """One tool call. Gives (result dict, is_error)."""
    cfg = cfg or dm.config()
    a = a or {}
    if not isinstance(a, dict):
        return {"ok": False, "why": "Arguments come by name."}, True
    try:
        json.dumps(a, ensure_ascii=False).encode()
    except UnicodeEncodeError:                        # it cannot be searched for, printed or sent as it stands; it is never quietly changed
        return {"ok": False, "why": "The request holds half of a letter or emoji. Write that part again and ask once more."}, True
    if name == "mail_search":
        try:
            idx = dm.open_index(cfg)
            keys = ("words", "who", "sender", "recipient", "subject", "date_from", "date_to", "mailbox", "message_id", "thread", "channel", "page")
            return idx.search(**{k: a[k] for k in keys if a.get(k) not in (None, "")}), False
        except FileNotFoundError as e:
            return {"ok": False, "why": str(e)}, True
        except ValueError as e:                       # the index says what it cannot search for, or which date it cannot read
            return {"ok": False, "why": "That search could not be made: %s" % e}, True
        except Exception as e:  # noqa: BLE001 - the index could not be read: plain words
            return {"ok": False, "why": "The search index could not be read (%s)." % type(e).__name__}, True
    if name == "mail_list":
        cap = _cap(a.get("cap"))
        if a.get("folder"):
            r = dm.addon_door("/folder", {"box": a.get("mailbox"), "role": a["folder"], "days": a.get("days") or 7, "cap": cap}, cfg)
        else:
            since = a.get("since")
            if since is None:
                try:
                    since = dm.open_index(cfg).newest_mail()
                except Exception:  # noqa: BLE001 - no index yet: everything the door will give, newest first, up to the cap
                    since = 0
            r = dm.addon_door("/list", {"box": a.get("mailbox"), "since": since, "cap": cap}, cfg)
        return r, r.get("ok") is False
    if name in ("mail_open", "mail_attachment"):
        if not (a.get("mailbox") and a.get("message_id") and a.get("date") is not None):
            return {"ok": False, "why": "mailbox, message_id and date are needed, as a search gave them."}, True
        params = {"box": a["mailbox"], "mid": str(a["message_id"]).strip("<>"), "date": a["date"]}
        if name == "mail_attachment":
            params["part"] = a.get("part")
            r = dm.addon_door("/attachment", params, cfg, timeout=150)
        else:
            r = dm.addon_door("/open", params, cfg)
        return r, r.get("ok") is False
    if name == "mail_send":
        r = dm.desk_door({"tool": "app", "args": {"op": "send", "email": a}}, cfg, timeout=260)      # longer than the assistant's own wait for a send's ending
        if r.get("sent") is True:
            return r, False
        if r.get("no_answer"):
            return {"sent": None, "why": r["why"] + " It is not known whether the email went. Look in Sent before sending it again."}, True
        why = r.get("why") or ("The assistant did not send it." if not r.get("kept_as_draft") else "")
        if r.get("kept_as_draft"):
            why = (why + " " if why else "") + "It was kept as a draft on a card, with a Send button, for the owner."
        return {"sent": False, "why": why, **{k: r[k] for k in ("kept_as_draft", "draft") if k in r}}, True
    if name == "mail_save_draft":
        r = dm.desk_door({"tool": "app", "args": {"op": "save_draft", "mailbox": a.get("mailbox"), "path": a.get("path")}}, cfg, timeout=150)
        if r.get("done") is True:
            return r, False
        return {"done": False, "why": r.get("why") or "The assistant did not save the draft."}, True
    return {"ok": False, "why": "no such tool: %s" % name}, True


def answer(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        ver = (msg.get("params") or {}).get("protocolVersion") or "2024-11-05"
        return {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": ver, "capabilities": {"tools": {}},
                                                        "serverInfo": {"name": "assistant-mail", "version": "1"}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params") or {}
        out, bad = run(p.get("name"), p.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": json.dumps(out, default=str)}], "isError": bool(bad)}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if mid is None:
        return None                                   # a notification needs no answer
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "no such method: %s" % method}}


def main():
    for line in sys.stdin.buffer:                     # the app writes UTF-8, whatever this computer's code page; answers are plain ASCII JSON
        try:
            msg = json.loads(line.decode("utf-8-sig"))
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        try:
            out = answer(msg)
        except Exception as e:  # noqa: BLE001 - one odd request never ends the connector
            out = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": "this request failed (%s)" % type(e).__name__}}
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
