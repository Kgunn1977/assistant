r"""The plain script check on written text (no AI): after a step writes words people read, this flags what the writing guide
(prompts\voice.md) rules out and logs it. It only flags: it never blocks, rewrites or changes the text.

    flags(text)        -> a list of {"kind": "word" | "date" | "card number", "found": "...", "why": "..."}
    log(step, text)    -> the same list, and one line in logs\voice_flags.jsonl when there is any

Words: every inside term in the guide's word list (its left column), read from the guide itself so there is one list.
Dates: a date that is not written the way the guide says ("Tue 12/1"): an ISO date, a month name with a day, "N working
days", a full weekday beside a numeric date. A {day:...} marker is not flagged: the engine words it as the guide does
before anyone reads it (dates.py).
"""
import json
import os
import re

import paths

GUIDE = os.path.join(paths.PROMPTS, "voice.md")
LOG = os.path.join(paths.HOME, "logs", "voice_flags.jsonl")

_WD = r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day"
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATES = [
    (re.compile(r"(?<![\d:-])\d{4}-\d{2}-\d{2}(?![\d-])"), "write the day as \"Tue 12/1\""),
    (re.compile(r"\b" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?\b"), "write the day as \"Tue 12/1\""),
    (re.compile(r"\b\d+\s+working\s+days?\b", re.I), "never \"N working days\""),
    (re.compile(r"\b" + _WD + r",?\s+\d{1,2}/\d{1,2}\b"), "the short weekday: \"Tue 12/1\""),
]
CARD_NUMBER = re.compile(r"\bL\d{3,}\b")
_terms = {}


def terms():
    """{inside term (lower case): its plain words}, from the guide's word list."""
    try:
        mtime = os.path.getmtime(GUIDE)
        if _terms.get("mtime") == mtime:
            return _terms["terms"]
        with open(GUIDE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return {}
    found, on = {}, False
    for line in lines:
        if line.startswith("## "):
            on = line.strip().lower() == "## word list"
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not on or len(cells) != 2 or cells[0] in ("Inside term", "---") or set(cells[0]) <= set("-"):
            continue
        for term in cells[0].split(", "):
            if term and "..." not in term and term.lower() != cells[1].lower():
                found[term.lower()] = cells[1]
    _terms.update(mtime=mtime, terms=found)
    return found


# fields of an ACTION line that the program reads and no person does: a card's or an email's number, a key, an address
NOT_SHOWN = {"type", "about", "id", "message", "item_key", "key", "do", "kind", "state", "settled", "account", "to", "cc",
             "bcc", "conversation", "meaning", "next_check", "day", "start", "end", "find", "on_day", "calendar", "folder", "session"}


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)
    elif isinstance(v, dict):
        for k, x in v.items():
            if k not in NOT_SHOWN:
                yield from _strings(x)


def shown(text):
    """The words of a reply a person reads: its SOURCE and CARDS lines left out, and of each ACTION line only the fields
    shown on the page (NOT_SHOWN are the program's own)."""
    out = []
    for line in str(text or "").split("\n"):
        head = line.strip().upper()
        if head.startswith(("SOURCE:", "CARDS:")):
            continue
        if head.startswith("ACTION:"):
            try:
                out += list(_strings(json.loads(line.strip()[7:].strip())))
            except ValueError:
                pass
            continue
        out.append(line)
    return "\n".join(out)


def flags(text):
    text = shown(text)
    out = []
    for term, plain in terms().items():
        m = re.search(r"(?<![\w])" + re.escape(term) + r"(?![\w])", text, re.I)
        if m:
            out.append({"kind": "word", "found": m.group(0), "why": f"write: {plain}"})
    for rx, why in DATES:
        for m in rx.finditer(text):
            out.append({"kind": "date", "found": m.group(0), "why": why})
    for m in CARD_NUMBER.finditer(text):
        out.append({"kind": "card number", "found": m.group(0), "why": "name the card by its title"})
    return out


def log(step, text):
    """flags(text), written to the log with the step's name and the text's start when there are any. Never raises."""
    try:
        got = flags(text)
        if got:
            os.makedirs(os.path.dirname(LOG), exist_ok=True)
            import datetime as dt
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": dt.datetime.now().isoformat(timespec="seconds"), "step": step, "flags": got,
                                    "text": str(text)[:200]}) + "\n")
        return got
    except Exception:  # noqa: BLE001  a check never stops a step
        return []
