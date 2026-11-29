r"""More than one email from one instruction in Talk to your assistant goes only on the owner's yes to a list (his decision,
spec 9.10: "Send all asks for a second confirmation"; no count limit). One email still goes on his "send it" (chat._send).

    make(ids, when, batch)   the list card in Cards: each email's recipients and subject, with Send them and Don't send.
                             One card per message: called again in the same message, the same card lists them all.
    is_list(item)            True for that card
    choices(item)            its two buttons while it is open
    handle(rec)              his press on it: Send them sends each listed email once, by the page's own Send code
                             (answers._owner_send, send.py) as his press; Don't send (or Done) sends none and says so
"""
import json

import common

PREFIX = "live:sendlist-"
SEND, DONT = "Send them", "Don't send"


def is_list(item):
    return str((item or {}).get("source_key") or "").startswith(PREFIX)


def choices(item):
    return [] if (item or {}).get("state") == "done" else [SEND, DONT]


def _who(e):
    return ", ".join(list(e.get("to") or []) + list(e.get("cc") or []) + list(e.get("bcc") or [])) or "no one"


def _row(e):
    return f"To {_who(e)}: {e.get('subject') or '(no subject)'}"


def make(ids, when, batch):
    """The list card for these Drafts cards. Returns the card (decorated), or None when none of them is a waiting draft."""
    import answers
    import items
    import ready
    emails = []
    for iid in dict.fromkeys(ids):
        card = answers._as_it_stands(iid) or items.card_for(iid, wait=True)
        d = (card or {}).get("draft") if isinstance((card or {}).get("draft"), dict) else None
        if not card or not str(card.get("source_key") or "").startswith(ready.KEY) or not d or card.get("state") == "done":
            continue
        p = ready.payload(d)
        emails.append({"id": iid, "account": p["account"], "to": p["to"], "cc": p["cc"], "bcc": p["bcc"], "subject": p["subject"]})
    if not emails:
        return None
    n = len(emails)
    detail = (f"Nothing has gone yet. You asked me to send {n} emails, so I need your yes on this list first.\n\n"
              + "\n".join(f"{k}. {_row(e)}" for k, e in enumerate(emails, 1))
              + f"\n\nSend them sends each one once. Don't send keeps all {n} in Drafts, in the Email part of your page.")
    iid, _ = items.upsert(f"{PREFIX}{batch}", "chat", kind="question", area="From you", state="question", status=None,
                          title=f"Send these {n} emails?", detail=detail, asks=[f"Send these {n} emails?"],
                          source_who=common.owner(), source_when=when,
                          source_ref=f"You asked me, {when.month}/{when.day} {when.strftime('%I:%M %p').lstrip('0')}",
                          why="You asked me to send more than one email at once.", extra={"send_list": {"emails": emails}})
    item = items.card_for(iid)
    if item is not None:
        answers._patch_snapshot([item])
    return item


def said(item):
    """The line Talk to your assistant says when the list card is made."""
    n = len(((item or {}).get("extra") or {}).get("send_list", {}).get("emails") or []) if isinstance((item or {}).get("extra"), dict) else 0
    return (f"Nothing is sent yet. I put the {n} emails on a list in Cards, \"Send these {n} emails?\". "
            "Press Send them there to send them all, or Don't send to keep them in Drafts.")


def _press(rec):
    """'send', 'dont' or None for what he pressed."""
    act = rec.get("action")
    text = " ".join(str(rec.get("text") or "").split())
    if act in ("done", "not_mine"):
        return "dont"
    if act != "answer":
        return None
    if text.startswith("{"):        # a card's own press (No, Done, Drop)
        try:
            name = str((json.loads(text).get("press") or {}).get("name") or "")
        except (ValueError, AttributeError):
            name = ""
        return "dont" if name in ("no", "done", "drop") else None
    low = text.lower().rstrip(".!")
    if low == SEND.lower():
        return "send"
    if low in (DONT.lower(), "dont send", "no"):
        return "dont"
    return None


def handle(rec):
    """His press on the list card. Returns what the page's answer path returns."""
    import time
    import answers
    import items
    import ready
    t0 = time.time()
    iid = str(rec.get("id") or "")
    item = answers._as_it_stands(iid)
    if not is_list(item):
        return {"ok": False, "error": "That list of emails is gone. Nothing was sent.", "items": []}
    when = answers._when(rec)
    stamp = f"{when.month}/{when.day} {when.strftime('%I:%M %p').lstrip('0')}"
    emails = [e for e in ((item.get("extra") or {}).get("send_list") or {}).get("emails") or [] if isinstance(e, dict)] \
        if isinstance(item.get("extra"), dict) else []
    what = _press(rec)
    if item.get("state") == "done":
        said = "You already answered this list. Nothing more was sent."
        return {"ok": True, "items": [item], "result": said, "thought": False, "sent": False, "secs": {}}
    if what is None:
        said = "Nothing was sent. Press Send them or Don't send on this list."
        return {"ok": True, "items": [item], "result": said, "thought": False, "sent": False, "secs": {}}
    changed = []
    if what == "dont":
        said = f"You said don't send {stamp}. None of the {len(emails)} emails went. They're still in Drafts."
        status, sent = "Not sent", 0
    else:
        sent, lines = 0, []
        for e in emails:
            card = answers._as_it_stands(e.get("id")) or items.card_for(e.get("id"), wait=True)
            d = (card or {}).get("draft") if isinstance((card or {}).get("draft"), dict) else None
            subj = e.get("subject") or "An email with no subject"
            if not card or not str(card.get("source_key") or "").startswith(ready.KEY) or not d or card.get("state") == "done":
                lines.append(f"{subj}: already sent or put away, so I didn't send it again.")
                continue
            p = ready.payload(d)
            if [p["account"], p["to"], p["cc"], p["bcc"], p["subject"]] != [e.get("account"), e.get("to"), e.get("cc"), e.get("bcc"), e.get("subject")]:
                lines.append(f"{subj}: it changed after this list, so I didn't send it. It's still in Drafts.")
                continue
            one = {"id": e["id"], "action": "answer", "device": rec.get("device"), "at": rec.get("at"), "label": SEND,
                   "text": json.dumps({"send_email": p})}
            out = answers._owner_send(one)
            for _ in range(3):         # the store busy with a check: wait for it and send, rather than leave the email unsent
                if out.get("sent") or not out.get("busy"):
                    break
                time.sleep(2)
                out = answers._owner_send(one)
            changed += out.get("items") or []
            if out.get("sent"):
                sent += 1
            else:
                lines.append(f"{subj}: {out.get('result')}")
        said = f"Sent {sent} of {len(emails)}." + (" " + " ".join(lines) if lines else "")
        status = "Sent" if sent == len(emails) else "Partly sent" if sent else "Not sent"
    landed, _ = answers._land(answers._set(iid, did=f"{stamp}: {said}", state="done", status=status,
                                           answer=SEND if what == "send" else DONT, answered_at=when, done_at=common.now()))
    if landed is not None:
        changed.append(landed)
    answers._record(rec, t0, item, "send_list", said, True, False)
    return {"ok": True, "items": changed, "result": said, "thought": False, "sent": sent > 0,
            "secs": {"own": round(time.time() - t0, 3)}}
