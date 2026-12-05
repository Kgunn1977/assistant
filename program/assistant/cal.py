"""Calendar (map part `calendar`): his Google calendars through Thunderbird, by the add-on's own calendar module (P10, P22, P23, P30), and the answer to
an invite built from the invite's own lines (P17, P31). Requests travel the add-on's link: self.desk.mailsvc.listen(op=...)."""
import base64
import re
from datetime import datetime, timezone

from assistant.gate import is_gate_key

ANSWERS = {"ACCEPTED": "Accepted", "TENTATIVE": "Tentative", "DECLINED": "Declined"}
_WORD = {"accept": "ACCEPTED", "accepted": "ACCEPTED", "yes": "ACCEPTED", "maybe": "TENTATIVE", "tentative": "TENTATIVE",
         "decline": "DECLINED", "declined": "DECLINED", "no": "DECLINED"}
_OUTLOOK = re.compile(r"https://(?:outlook\.office(?:365)?\.com|outlook\.live\.com|outlook\.cloud\.microsoft)/[^\s\"'<>)]*", re.I)
_TIME = re.compile(r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+[A-Z][a-z]+\.?\s+\d{1,2},?\s+\d{4}[^<\n]{0,60}?\d{1,2}:\d{2}\s*(?:[AaPp]\.?[Mm]\.?)?[^<\n]{0,40}"
                   r"|\b\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}\s*(?:[AaPp]\.?[Mm]\.?)?[^<\n]{0,40}")


class Cal:
    """Calendars, events, checked changes, Outlook-only invites, and invite answers."""

    def __init__(self, desk):
        self.desk = desk

    def calendars(self):
        """His calendars and which are read-only. Result: {"calendars": [{"id", "name", "type", "kind" (plain, wrapped or other), "read_only",
        "disabled", "owner" (the Google mailbox whose own calendar it is, or ""), "writable"}]}. Writable means a Google calendar Thunderbird keeps (CalDAV), not read-only and not switched off."""
        v = self.desk.mailsvc.listen(op="cal_calendars")
        cals = v.get("calendars", [])
        for c in cals:
            c["writable"] = c.get("type") == "caldav" and not c.get("read_only") and not c.get("disabled")
        return {"calendars": cals}

    def events(self, date_from, date_to, calendars=None):
        """Events between two dates (ms), each date of a series on its own. calendars: ids, or None for every calendar switched on.
        Result: {"events": [{"calendar", "calendar_owner" (the Google mailbox whose own calendar it is, or ""), "id", "recurrence_id", "title", "start", "end", "all_day", "location", "description", "status", "organizer",
        "attendees": [{"email", "status", "name"}], "repeats", "etag" (Thunderbird's version mark, "" when it has none)}], "errors": [...]}"""
        return self.desk.mailsvc.listen(op="cal_events", args={"from": date_from, "to": date_to, "calendars": calendars}, timeout=150)

    def change(self, action, calendar, event_id=None, base=None, event=None, occurrence=None, ics=None, text=None, answer=None, me=None,
               remove_date=False, keep_guests=False, guests_ok=False, _key=None):
        """Adds, edits or removes an event, puts a removed one back, or sets his own answer on an invite. Every write is checked: an edit goes with the
        version mark shown (base); if the event changed on Google meanwhile Google refuses it (412), the change there is kept, no window opens, and the
        result carries the event as it is now. A remove reads the event again right before deleting and deletes only if it is unchanged since shown
        (Google does not refuse a stale delete), and gives back the kept copy for undo (P22, P30).
        action: add (event {id?, title, start, end, all_day, location, description, guests?} or ics: an invite's text, saved whole, the series and its
        moved dates too, with its own id and without its guests unless keep_guests; with ics the event's fields are not used). An add whose id is
        already there answers saved with already_there and that event, never a second one,
        edit (event_id, base, event fields; occurrence = a date's recurrence_id in ms to change only that date, with remove_date to drop it),
        remove (event_id, base; occurrence for one date only), put_back (text: the kept copy), restore (undo of an edit: event_id, base = the
        version the edit left, text = the copy kept before it), answer (event_id, answer, base; me: his address).
        An edit or remove of an event that has guests is refused ({"has_guests": True}) unless guests_ok (only the gate's send of the owner's
        draft sets it). event.guests (addresses, the owner not among them) is the whole list wanted: with keep_guests on an add or guests_ok on an
        edit they are written, the owner as organizer; without it the write is refused ({"has_guests": True}). An edit with no "guests" leaves them.
        Only the safety gate calls this (its own key, _key); otherwise PermissionError.
        Result: the add-on's answer: {"saved"/"removed", "id", "changed_on_server"?, "changed_since_shown"?, "has_guests"?, "etag" (the version
        after the write, also after one date was removed), "server": the event now as the server has it (for an edit of one date, that date), "guests"
        (its guests' addresses as the server has them, the organizer left out; on every saved add and edit), "kept"?, ...}. A write that went
        through but could not be read back is an error with "outcome unknown" in it. One that reaches people and was never taken by the add-on:
        {"saved": False, "removed": False, "not_taken": True, "why"}."""
        if not is_gate_key(self.desk, _key):
            raise PermissionError("only the safety gate may change a calendar")
        args = {"action": action, "calendar": calendar, "id": event_id, "base": base, "event": event, "occurrence": occurrence, "ics": ics, "text": text,
                "me": me, "remove_date": bool(remove_date), "keep_guests": bool(keep_guests), "guests_ok": bool(guests_ok)}
        if action == "answer":
            args["status"] = _status(answer)
        return self.desk.mailsvc.listen(op="cal_change", args={k: v for k, v in args.items() if v is not None}, timeout=200, _key=_key)

    def outlook_only(self, mailbox, message_id, date):
        """An invite that came without its calendar part: one html part and a link to Microsoft's own Outlook address, from any sender (P17). It cannot
        be answered by email. Result: {"outlook_only": True, "link", "time_text"} or {"outlook_only": False}."""
        r = self.desk.mailsvc.read(mailbox=mailbox, message_id=message_id, date=date)
        if r.get("calendar") or any(str(a.get("name", "")).lower().endswith(".ics") for a in r.get("attachments") or []):
            return {"outlook_only": False}
        types = [t for t in r.get("part_types") or [] if not t.startswith("multipart/")]
        html = r.get("html") or ""
        m = _OUTLOOK.search(html.replace("&amp;", "&"))
        if types != ["text/html"] or not m:
            return {"outlook_only": False}
        t = _TIME.search(re.sub(r"<[^>]+>", " ", html))
        return {"outlook_only": True, "link": m.group(0), "time_text": re.sub(r"\s+", " ", t.group(0)).strip() if t else ""}

    def invite_reply(self, mailbox, message_id, date, answer, my_name="", identities=None):
        """Reads an invite by its own message (never through a capped list) from its calendar part, which can be a part of the message or an attached
        file, and builds the answer (accept, maybe or decline) from the invite's own lines. The answer goes twice in the email: as the message's
        calendar part and as the attached invite.ics; Outlook ignored an answer that was only attached (P17).
        identities: that mailbox's own addresses in Thunderbird; the answer is made as the one the invite names ("me" in the result), the mailbox's
        first address before the others. An invite that names none of them is refused, saying whom it went to.
        Result: {"ok": True, "me", "status", "subject", "to" (organizer), "calendar_part": {"type": "text/calendar; method=REPLY; charset=UTF-8", "text"},
        "file": {"name": "invite.ics", "type": "application/ics", "text"}, "uid", "events"} or {"ok": False, "why"}.
        The message shape that passed: mixed( alternative( text, html?, text/calendar; method=REPLY ), invite.ics )."""
        status = _status(answer)
        mine = list(dict.fromkeys(str(a).lower() for a in [mailbox] + list(identities or [])))
        r = self.desk.mailsvc.read(mailbox=mailbox, message_id=message_id, date=date)
        ics = (r.get("calendar") or {}).get("text") or ""
        if "BEGIN:VCALENDAR" not in ics:
            att = next((a for a in r.get("attachments") or [] if str(a.get("name", "")).lower().endswith(".ics") or "calendar" in str(a.get("type", ""))), None)
            if att:
                f =self.desk.mailsvc.attachment(mailbox=mailbox, message_id=message_id, date=date, part=att.get("part"))
                ics = base64.b64decode(f.get("base64", "")).decode("utf-8", "replace")
        if "BEGIN:VCALENDAR" not in ics:
            return {"ok": False, "why": "The invite has no calendar part."}
        guests = list(dict.fromkeys(a[7:].lower() for ve in re.findall(r"^BEGIN:VEVENT\r?$[\s\S]*?^END:VEVENT\r?$", ics, re.M) for a in _read_invite(ics, ve)["attendees"]))
        me = next((a for a in mine if a in guests), mine[0])
        try:
            text = _answer_ics(ics, me, my_name, status, datetime.now(timezone.utc))
        except ValueError as e:
            why = str(e)
            if me not in guests and guests and "not a guest" in why:
                why += "; it went to " + ", ".join(guests[:5]) + (f" and {len(guests) - 5} more" if len(guests) > 5 else "")
            return {"ok": False, "why": why}
        inv = _read_invite(ics)
        return {"ok": True, "status": status, "me": me, "subject": ANSWERS[status] + ": " + inv["title"], "to": inv["organizer"],
                "calendar_part": {"type": "text/calendar; method=REPLY; charset=UTF-8", "text": text},
                "file": {"name": "invite.ics", "type": "application/ics", "text": text},
                "uid": _unfold(_ics_line(inv["ve"], "UID")).split(":", 1)[-1].strip(), "events": text.count("BEGIN:VEVENT")}


# ---------------------------------------------------------------------- pure parts: raw.js readInvite and answerIcs, in Python
def _status(answer):
    s = str(answer or "").strip()
    s = _WORD.get(s.lower(), s.upper())
    if s not in ANSWERS:
        raise ValueError("unknown answer: use accept, maybe or decline")
    return s


def _ics_line(ics, name):
    m = re.search(r"^" + name + r"[;:][^\r\n]*(?:\r?\n[ \t][^\r\n]*)*", ics, re.M)
    return m.group(0) if m else ""


def _unfold(s):
    return re.sub(r"\r?\n[ \t]", "", s)


def _tail(line):
    m = re.search(r"(mailto:[^\s;:\"]+)\s*$", line, re.I)
    return m.group(1) if m else ""


def _read_invite(ics, ve=None):
    """Method, organizer, attendee addresses (as written, with mailto:) and title of one VEVENT (the first, when ve is not given)."""
    if ve is None:
        at = ics.find("BEGIN:VEVENT")
        if at < 0:
            return None
        end = ics.find("END:VEVENT", at)
        ve = ics[at:end if end >= 0 else None]
    m = re.search(r"^METHOD:(\S+)", ics, re.M | re.I)
    title = re.sub(r"^SUMMARY(;(?:\"[^\"]*\"|[^\":])*)?:", "", _unfold(_ics_line(ve, "SUMMARY")))
    return {"ve": ve, "method": (m.group(1) if m else "").upper(), "organizer": _tail(_unfold(_ics_line(ve, "ORGANIZER")))[7:].lower(),
            "attendees": [a for a in (_tail(x) for x in re.findall(r"^ATTENDEE[;:].*$", _unfold(ve), re.M)) if a],
            "title": re.sub(r"\\([,;\\])", r"\1", title).strip()}


def _answer_ics(invite, me, my_name, status, now):
    """raw.js answerIcs: the invite's own lines as they came (ORGANIZER, UID, RECURRENCE-ID, SUMMARY, DTSTART, DTEND, SEQUENCE; DURATION too), one
    ATTENDEE with his address exactly as the invite wrote it, its time zones. For an invite that holds a series and its moved dates in one text,
    one answer VEVENT for each of them in which he is a guest (new: the kit answered one VEVENT per mail)."""
    if status not in ANSWERS:
        raise ValueError("unknown answer")
    clean = re.sub(r"^BEGIN:VALARM[\s\S]*?^END:VALARM\r?\n?", "", invite, flags=re.M)
    if not re.search(r"^METHOD:REQUEST\s*$", clean, re.M | re.I):
        raise ValueError("this is not an invitation (no METHOD:REQUEST)")
    blocks = re.findall(r"^BEGIN:VEVENT\r?$[\s\S]*?^END:VEVENT\r?$", clean, re.M)
    if not blocks:
        raise ValueError("no event in the invite")
    cn = ";CN=" + my_name.strip() if re.fullmatch(r"[A-Za-z][A-Za-z .'-]{0,60}", my_name or "") else ""
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    out = []
    for ve in blocks:
        inv = _read_invite(clean, ve)
        addr = next((a for a in inv["attendees"] if a[7:].lower() == me), None)
        if not addr:
            continue
        keep = [(n, _ics_line(ve, n)) for n in ("ORGANIZER", "UID", "RECURRENCE-ID", "SUMMARY", "DTSTART", "DTEND", "DURATION", "SEQUENCE")]
        keep = [x for x in keep if x[1]]
        names = {n for n, _ in keep}
        if not {"UID", "DTSTART", "ORGANIZER"} <= names:
            raise ValueError("UID, DTSTART or ORGANIZER missing in the invite")
        att = "ATTENDEE;PARTSTAT=" + status + cn + ":" + addr
        out += ["BEGIN:VEVENT"] + [x[1] for x in keep] + ([] if "SEQUENCE" in names else ["SEQUENCE:0"]) + \
               ["DTSTAMP:" + stamp, re.sub(r"(.{73})(?=.)", "\\1\r\n ", att), "END:VEVENT"]
    if not out:
        raise ValueError("this address is not a guest in the invite")
    zones = re.findall(r"^BEGIN:VTIMEZONE[\s\S]*?^END:VTIMEZONE", clean, re.M)
    text = "\r\n".join(["BEGIN:VCALENDAR", "PRODID:-//Assistant//EN", "VERSION:2.0", "CALSCALE:GREGORIAN", "METHOD:REPLY"] + zones + out + ["END:VCALENDAR", ""])
    return re.sub(r"\r?\n", "\r\n", text)
