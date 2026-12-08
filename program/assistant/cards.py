"""Cards (map part "cards"): every card and its full record. A card's helper can be thrown away; the record cannot.

Shapes: rules\\stage2.md section 1, with stage2-rulings.md. Tables of its own in the desk's one database: cards, cards_msgs (what is on a card), cards_versions
(every version a helper wrote), cards_history (the whole record; rows with a who are the card's log), cards_turns, cards_done.

Nothing is lost or answered twice: a change of a card and what must follow it (a helper's turn, a check, the steps after a close) are saved in one step, the
second as a row of cards_turns. The call is made after that, and made again by cards.wake when a stop came in between. A row goes away in the same step that
saves its answer, so an answer handed on twice finds nothing to do. No other part is ever called while the database is held.

Every helper's turn names this part as the one to ask back: cards.press and cards.say for a press and for typed words, cards.judge for the others, which only
looks whether the card was really handed in. Until a first version passes its check the card is not on the list, unless you made it with the Card button.
"""
import base64
import datetime as dt
import email.utils
import hashlib
import json
import mimetypes
import os
import re
import threading
import uuid
from html.parser import HTMLParser

from assistant import dbx
from assistant.changes import code_words
from assistant.index import line

NOTE = "#note:"             # a message a rule gives its own card: the card's thread is the conversation, this, and the message's id

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL, channel TEXT, thread TEXT, note_key TEXT,
  listed INTEGER NOT NULL DEFAULT 0, until TEXT, made TEXT NOT NULL, find TEXT, data TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS cards_one_thread ON cards(channel, thread) WHERE status<>'closed' AND thread IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS cards_one_note ON cards(note_key) WHERE status<>'closed' AND note_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS cards_msgs (card INTEGER NOT NULL, message INTEGER NOT NULL, channel TEXT, mailbox TEXT, message_id TEXT, date TEXT, who TEXT,
  subject TEXT, kind TEXT NOT NULL, unsub INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (card, message));
CREATE INDEX IF NOT EXISTS cards_msgs_mid ON cards_msgs(message_id);
CREATE TABLE IF NOT EXISTS cards_versions (card INTEGER NOT NULL, n INTEGER NOT NULL, state TEXT NOT NULL, fixes INTEGER NOT NULL, yours INTEGER NOT NULL,
  covers TEXT NOT NULL, content TEXT NOT NULL, time TEXT NOT NULL, PRIMARY KEY (card, n));
CREATE TABLE IF NOT EXISTS cards_history (id INTEGER PRIMARY KEY, card INTEGER NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL, who TEXT, words TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS cards_history_card ON cards_history(card, id);
CREATE TABLE IF NOT EXISTS cards_turns (id INTEGER PRIMARY KEY AUTOINCREMENT, card INTEGER NOT NULL, kind TEXT NOT NULL, job INTEGER,
  quiet INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cards_done (job INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS cards_state (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cards_formats (name TEXT PRIMARY KEY, says TEXT NOT NULL, builtin INTEGER NOT NULL, added TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0,
  meant TEXT, html TEXT)
"""
# Decision 183 (smart cards). The views a card may place, each the page's own drawing filled with this card's items (decisions 184, 185): what each
# needs. "allow" and "updates" are drawn from what the program holds; "allow" is handed only by the program (decision 190).
VIEWS = {"rule": ("rule",), "thread": ("channel",), "contact": ("name",), "file": ("source",), "day": ("date",), "week": ("date",), "item": ("source",),
         "addon": ("addon",), "updates": (), "allow": ()}
MOST_VIEWS = 20                                                         # decision 185; row 307: a sane size, never a cut of real work
MOST_INTERFACE = 500_000                                                # row 307: letters in a card's own interface
PLAIN_TOOLS = {"Write": "writes the file", "Edit": "changes the file", "MultiEdit": "changes the file", "NotebookEdit": "changes the notebook",
               "Bash": "runs on this computer", "PowerShell": "runs on this computer", "WebFetch": "opens the web page"}     # a press's step, in words
# The format library's own formats (decision 188): the program's drawing, listed with what each is for; never removed.
BUILT_IN = (("Card rows", "The card itself: status, area, title, What this is, Background, buttons and Timing."),
            ("Sub-cards", "Two or more things to decide on one card, each with its own question and buttons."),
            ("Invite: Calendar and Reply", "An invite's two parts: putting it on the calendar, and the answer to send."),
            ("Rule drawing", "A rule drawn as the Rule book draws it, to read, answer or change on the card."),
            ("Allow lines", "An action of a Claude app tool that waits for your Allow, with its Allow button."),
            ("Drafts", "An email or text written for you, with Send, Edit and Drop."))
# An interface of its own uses only what the page's own look gives it (decision 186, made an allow-list under the owner's rule "Fix principles
# first"): these tags, each with these attributes ("*": on any tag; "aria-*": any aria- name). Anything not listed is refused here and taken out by
# the page's frame as it draws (cards.js holds the same list, as one line of JSON; a test keeps the two one).
INTERFACE_OK = {"*": ["id", "class", "title", "hidden", "role", "tabindex", "lang", "aria-*"], "html": [], "head": [], "body": [], "script": [],
                "div": [], "span": [], "p": [], "br": [], "hr": [], "b": [], "strong": [], "i": [], "em": [], "h1": [], "h2": [], "h3": [],
                "ul": [], "ol": ["start", "reversed"], "li": ["value"], "dl": [], "dt": [], "dd": [], "section": [], "article": [], "header": [], "footer": [],
                "table": [], "caption": [], "thead": [], "tbody": [], "tfoot": [], "tr": [], "th": ["colspan", "rowspan", "headers", "scope", "abbr"],
                "td": ["colspan", "rowspan", "headers"], "form": ["name"], "fieldset": ["name", "disabled"], "legend": [], "label": ["for"],
                "input": ["type", "name", "value", "checked", "disabled", "readonly", "required", "min", "max", "step", "minlength", "maxlength", "pattern",
                          "placeholder", "multiple", "list", "autocomplete", "inputmode"],
                "select": ["name", "multiple", "disabled", "required"], "option": ["value", "selected", "disabled", "label"], "optgroup": ["label", "disabled"],
                "textarea": ["name", "placeholder", "disabled", "readonly", "required", "minlength", "maxlength"], "button": ["type", "name", "value", "disabled"],
                "output": ["for", "name"], "details": ["open"], "summary": [], "time": ["datetime"], "meter": ["value", "min", "max", "low", "high", "optimum"],
                "progress": ["value", "max"], "a": ["href"], "img": ["src", "alt"]}
# what the page's two roots wear: they choose the page's look and theme, so nothing in an interface may wear them
ROOT_WORDS = {"id": ["root", "deskcards"], "class": ["desk", "deskroot"]}
_ADDRESS = {"href": ("#",), "src": ("data:image/", "https://")}  # a link only within the form; a picture carried in it or from the web (row 307)


class _Look(HTMLParser):
    """Reads an interface's markup and keeps the first thing it may not use (decision 186)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.bad = ""

    def handle_starttag(self, tag, attrs):
        if self.bad:
            return
        if tag not in INTERFACE_OK or tag in ("html", "head", "body"):
            self.bad = f"the tag {tag}"
            return
        for name, value in attrs:
            value = (value or "").strip()
            if not (name in INTERFACE_OK["*"] or name in INTERFACE_OK[tag] or name.startswith("aria-")):
                self.bad = f"the attribute {name} on {tag}"
            elif name in _ADDRESS and not value.lower().startswith(_ADDRESS[name]):
                self.bad = f"the address {value[:60]}"
            elif name == "id" and value.lower() in ROOT_WORDS["id"] or name == "class" and set(value.lower().split()) & set(ROOT_WORDS["class"]):
                self.bad = f"the page's own {name} {value[:60]}"
            if self.bad:
                return

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if not self.bad and tag not in INTERFACE_OK:
            self.bad = f"the tag {tag}"


def _own_look(html_text):
    """What an interface uses that the page's look does not give it (decision 186), or "" when it uses only that."""
    p = _Look()
    p.feed(html_text)
    p.close()
    return p.bad
TAGS = {"need": "Needs your OK", "q": "Question", "fyi": "For you to know"}
NOTE_TAGS = {"question": ("q", "Question"), "junk": ("q", "Question"), "problem": ("need", "Problem"), "summary": ("fyi", "Summary"), "change": ("need", "Change"),
             "allow": ("need", "Needs your OK"), "app_send": ("need", "Needs your OK")}
CARD_FORMAT = 1                      # raise by one when a change in this program changes how a card is written or shown
ADDON_CARD = ("This card is one add-on. What an add-on is (row 262): 1. one extra section of the assistant, alongside Cards, Mail, Texts, Calendar and "
              "Contacts, exactly one, never none and never more; 2. made only on this card, which the Add an add-on button in Settings opened, and "
              "changed only on this same card, which opens right where the user asks for the change (in Settings, in its own section, under a card, "
              "or in the chat) and is approved there: regular "
              "work and repeated tasks (like a daily report) are not add-ons, the user asks the assistant for those; 3. its section is where the user "
              "uses it (for a chat app, a regular message view); 4. whatever it needs to work (bringing messages in, sending replies, background work) "
              "lives inside it and never shows as its own thing, and cards it makes go into the normal Cards section, like mail and texts; 5. it follows "
              "the user's rules like anything else, and the user takes it off with one Remove. "
              "The assistant draws this card itself from the plan: never write it, and never give it buttons. Its top line asks what the user would like "
              "to do, its bullets are the plan, and its State line says where it stands: not built yet, being built, built, or not made and why. "
              "Every reply in which the user says anything about what the add-on should do, from the very first, calls act build_list first with the "
              "whole plan as it stands, every part, so the bullets show it at once; a part the user's words did not change is repeated word for word, "
              "since a part that reads differently is built again; then answer in a few plain words. Also while it is being built: "
              "build_list takes the changed plan in and the changed or added part is built when the build before it ends; never say the plan cannot "
              "change. Say the add-on's state only as the State line or build_list's answer says it, never from memory. Never change the plan without "
              "the user's words. Work out with the user, one short question at a time, what the add-on should do. An add-on has every tool Claude has, "
              "as any card's helper does (row 274): its section and its parts hand any job to the assistant (find a file, upload it with a "
              "connector, add a memo, run its own timed part now), which runs it with every tool and gives the result back, so never plan or say "
              "that an add-on has no way to do what Claude can do; what sends, deletes or pays waits for the user's press. When it works in an app, it uses a connection the "
              "user has already hooked up to Claude (apptools list shows them): ask which. If none fits, say to connect it to Claude first (in the "
              "Claude app, under its connectors), then come back, and stop there. The plan: a title that is the add-on's name as the user would say it, "
              "one to three words (like Slack); what the add-on does as a whole; and the fewest parts that do the job, each with what it does, its "
              "kind, a name of small letters, digits and dashes that never starts with as-, and connection set to the connectors it works in (as many as "
              "it needs). Exactly one part is kind page: its one section, which draws the app's own items itself and can use every tool, reads freely and "
              "acts only after the user's press. A connector add-on lets the user work each item it shows directly, wherever the connection has a tool "
              "for it (row 305): fill in the item's fields, upload a file or photo to it, and clear it or mark it done, from its section and from the "
              "cards it makes; the page part's acts lists each such tool by its full name, and the user's press on the button the assistant draws "
              "beside the section is the OK for that one act. Its section keeps what it shows in the assistant's database (row 272): it draws at once from what it kept, then refreshes in "
              "the background and keeps the new data, so it is never blank and never fetches everything again each time it is opened. "
              "When its app carries messages between people, one way in brings every message in and out into the assistant's messages: one "
              "part, kind timed job on the same connection, as often as the user wants (every minute or more); never a second part that also brings them in. Cards for those messages "
              "come from the assistant's normal sorting into the Cards section, never from a part of their own. No two parts do the same job. "
              "Something the user wants done on a schedule is a scheduled task (tasks make), never an add-on. Never ask whether to keep a part the "
              "add-on needs; its pass comes with its connection, so never ask about passes.")
CARD_BRIEFS = ("card.md", "card_check.md", "card_edit.md", "writing.md")    # the briefs that write a card; a change in any of them rebuilds the cards
STD = {"got": ("Got it", "Closes this card. Nothing is sent."),
       "hide": ("Hide these", "No more cards for mail like this. It still arrives in your mailbox."),
       "spam": ("Mark as spam", "Hides mail like this from the assistant."),
       "unsub": ("Unsubscribe", "Asks this sender's list to stop sending to you."),
       "remind": ("Remind me", "The card comes back at the time you pick."),
       "wait": ("Wait for reply", "The card comes back when they answer, or after 2 working days."),
       "draft": ("Draft a reply", "I write a reply. Nothing goes until you press Send."),
       "cal": ("Add to calendar", "Opens a small form. You check it, then save."),
       "rule": ("Make a rule", "I propose a rule and show it to you first.")}
# Every word a card shows fits its channel (decision 194, widened under the owner's rule "Fix principles first"): STD holds the email words; a card
# about a text or an add-on's message gets these in their place. Faces stay one across channels; hovers, fan choices, press records and rule words
# change. Kept apart from STD, so the card mark (and so a rebuild of every card) is not moved by them.
CHANNEL_WORDS = {
    "email": {"hide": STD["hide"][1], "spam": STD["spam"][1], "by": "Email address", "one": "email", "many": "mail"},
    "text": {"hide": "No more cards for texts like this. They still arrive in your texts.", "spam": "Hides texts like this from the assistant.",
             "by": "This number", "one": "text", "many": "texts"},
    "other": {"hide": "No more cards for messages like this. They still arrive where they came.", "spam": "Hides messages like this from the assistant.",
              "by": "This sender", "one": "message", "many": "messages"}}


def channel_kind(channel):
    """The words a card speaks in: "email" (also a card with no message), "text", or "other" (an add-on's own messages)."""
    return "email" if channel in (None, "", "email", "mail") else "text" if channel == "text" else "other"


def std_words(name, channel=None):
    """A standard button's (face, hover) on a card of this channel."""
    face, hover = STD[name]
    return face, CHANNEL_WORDS[channel_kind(channel)].get(name, hover) if name in ("hide", "spam") else hover


_WRITES, _FORM = "I write the answer. Nothing goes until you press Send.", "Opens a small form. You check it, then save."
PART = {"got": ("Got it", "Closes this part."), "remind": ("Remind me", "This part comes back at the time you pick."),
        "wait": ("Wait for reply", "This part waits for an answer, up to 2 working days. The other parts carry on."),
        "draft": ("Draft a reply", "I write a reply. Nothing goes until you press Send."), "cal": ("Add to calendar", _FORM),
        "put_cal": ("Put it on my calendar", _FORM), "move_cal": ("Move it to the new time", "Moves that event on your calendar."),
        "off_cal": ("Take it off my calendar", "Takes that event off your calendar."), "accept": ("Accept", _WRITES), "maybe": ("Maybe", _WRITES),
        "decline": ("Decline", _WRITES + " Once sent, the Calendar part closes too."), "outlook": ("Open in Outlook", "Opens the invite's own web page.")}
ABOVE = ("rule", "hide", "spam", "unsub", "got")                  # the only buttons above sub-cards
# row 264: whether a press closes the card, the program's own tag on every button (closes_card), never shown. The standard buttons that close it;
# Remind me and Wait for reply park it, so they are not closing. On a sub-card only Got it closes (that part).
CLOSES = ("got", "hide", "spam", "unsub")
NO_TAG = ("each of your own buttons says closes_card: true when pressing it finishes the card (it closes at once and its work runs unseen), "
          "false when the card stays open")
NO_PART = "There is no such part on this card."
ANSWERED = {"accept": "Accepted", "maybe": "Answered maybe", "decline": "Declined"}
FIXES, PAGE, WORDS = 2, 100, 20_000
SYSTEM_KEYS = ("claude-signin", "claude-waiting")     # problem cards about the system itself (decision 59); a caller may also say system: True
CHAT = "you asked in the chat"                                             # the main session closed it at your own chat message
PROGRAM = ("sent", "hidden", "answered", "allowed", "press", CHAT)              # reasons the desk's own parts close a card with; the tool door judges a helper's close
REPORTS = ("button", "words", "main_question")
CLOSING = ("The card closed at this press, as its button says. Do what the button says with nothing shown: write no card, ask nothing on it, and end "
           "with no report. If it cannot be done, say why in one plain line.")
REBUILD = ("The assistant was updated. Write this card again from what it was built out of: its messages and the background you already found, in its "
           "record. Search for nothing new and fetch nothing. Redo only its wording and buttons. Keep everything already done on it: presses, answers, drafts "
           "waiting for Send, its history, its status and its sub-cards' states. Close nothing, park nothing, draft nothing.")


def _iso(t=None):
    return (t or dt.datetime.now()).isoformat(timespec="seconds")


def _s(v, most=4000):
    return "" if v is None else dbx.safe(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)).strip()[:most]


def _list(v):
    return list(v) if isinstance(v, (list, tuple)) else [] if v is None else [v]


def _bare(mid):
    return str(mid or "").strip().strip("<>")


def _number(v):
    """A phone number by its last 10 digits, as the sorter reads a text's sender; None for anything else."""
    s = str(v or "")
    digits = re.sub(r"\D", "", s)
    return digits[-10:] if len(digits) >= 10 and not re.search(r"[^\W\d_]", s) else None


def _name(key):
    n, a = email.utils.parseaddr(str(key or ""))
    return n or a or str(key or "")


def _when(v):
    """A day or a time as its own words say it, for a wait."""
    try:
        d = dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone().replace(tzinfo=None) if d.tzinfo else d


def _day(v):
    d = _when(v)
    return f"{d:%a, %b} {d.day}" if d else str(v)


def _working_days(n):
    d = dt.date.today()
    while n:
        d += dt.timedelta(days=1)
        n -= d.weekday() < 5
    return d.isoformat()


_NO_FACE = re.compile(r"\b(trash|archive|delete this email)\b", re.I)
_MONTHS = {m: k for k, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE = re.compile(rf"\b(?P<y>\d{{4}})-(?P<m>\d\d)-(?P<d>\d\d)\b|\b{_MON}\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+\d{{4}})?|"
                   rf"\b(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}(?:,?\s+\d{{4}})?|\b(?P<m4>\d{{1,2}})/(?P<d4>\d{{1,2}})(?:/\d{{2,4}})?\b", re.I)


_PREVIEW = re.compile(r"\b(the )?card (now|will now|has been|is now|now shows|now asks)\b|\bupdated the card\b|\bI (changed|updated|rewrote) the card\b", re.I)


def _no_preview(words, content):
    """Row 303: a reply shown with its new card says nothing the card itself shows: a sentence that tells of the card's change, or names two or more
    of its new buttons, is left out. Gives: the words left."""
    faces = [str(b.get("face") or "").strip().lower() for b in (content or {}).get("buttons") or [] if isinstance(b, dict)]
    faces = [f for f in faces if len(f) > 2]
    keep, cut = [], False
    for s in re.split(r"(?<=[.!?])\s+|\n+", str(words or "")):
        low = s.lower()
        if _PREVIEW.search(s) or sum(f in low for f in faces) >= 2:
            cut = True
        elif s.strip():
            keep.append(s.strip())
    return " ".join(keep) if cut else str(words or "")


def _facts(text):
    """What an edit may not change in a piece of a card: its numbers, dates (however written), addresses, links and quoted words."""
    out = set(re.findall(r"https?://\S+|[^\s<>\"'(),;]+@[^\s<>\"'(),;]+[^\s<>\"'(),;.]", text)) | {q.strip(" .,") for q in re.findall(r"[\"“]([^\"”]+)[\"”]", text)}

    def day(m):
        month = m["m"] or m["m4"] or _MONTHS[(m[4] or m[7]).lower()]
        out.add(("day", int(month), int(m["d"] or m["d2"] or m["d3"] or m["d4"])))
        return " "
    return out | {n.replace(",", "") for n in re.findall(r"\d+(?:[.,:]\d+)*", _DATE.sub(day, text))}


def _subject(s):
    return re.sub(r"^\s*((re|fwd?|aw|wg)\s*(\[\d+\])?\s*:\s*)+", "", str(s or ""), flags=re.I).strip()


# --------------------------------------------------------------------------------------------- an invite's calendar text
def _offset(block, t):
    """Minutes from UTC at wall time t, by the invite's own VTIMEZONE block."""
    best = None
    for part in re.findall(r"^BEGIN:(?:STANDARD|DAYLIGHT)\r?$[\s\S]*?^END:", block, re.M):
        get = lambda n: (re.search(rf"^{n}[^:\r\n]*:(\S+)", part, re.M) or [None, ""])[1]                # noqa: B023, E731 - used at once
        sign, start, rule = get("TZOFFSETTO"), get("DTSTART"), get("RRULE")
        if not re.fullmatch(r"[+-]\d{4,6}", sign):
            continue
        minutes = (int(sign[1:3]) * 60 + int(sign[3:5])) * (-1 if sign[0] == "-" else 1)
        m, d = re.search(r"BYMONTH=(\d+)", rule), re.search(r"BYDAY=(-?\d+)(SU|MO|TU|WE|TH|FR|SA)", rule)
        onsets = []
        for year in (t.year - 1, t.year):
            if m and d:
                month, n, want = int(m[1]), int(d[1]), ["MO", "TU", "WE", "TH", "FR", "SA", "SU"].index(d[2])
                days = [x for x in (dt.date(year, month, 1) + dt.timedelta(days=i) for i in range(31)) if x.month == month and x.weekday() == want]
                onsets.append(dt.datetime.combine(days[n - 1 if n > 0 else n], dt.time(2)))
            else:
                onsets.append(dt.datetime(1970, 1, 1))
        on = max((o for o in onsets if o <= t), default=None)
        if on and (best is None or on > best[0]):
            best = (on, minutes)
    return best[1] if best else None


def _time(text, ve, name):
    """(ms, all day) of DTSTART, DTEND or RECURRENCE-ID."""
    m = re.search(rf"^{name}((?:;[^:\r\n]*)?):(\d{{8}})(?:T(\d{{6}})(Z?))?", ve, re.M)
    if not m:
        return None, False
    t = dt.datetime.strptime(m[2] + (m[3] or "000000"), "%Y%m%d%H%M%S")
    if not m[3]:
        return int(t.timestamp() * 1000), True
    zone = re.search(r"TZID=\"?([^;:\"]+)", m[1])
    off = 0 if m[4] else None
    if zone:
        block = next((b for b in re.findall(r"^BEGIN:VTIMEZONE\r?$[\s\S]*?^END:VTIMEZONE", text, re.M) if re.search(rf"^TZID:{re.escape(zone[1])}\s*$", b, re.M)), "")
        off = _offset(block, t)
    if off is not None:
        t = (t - dt.timedelta(minutes=off)).replace(tzinfo=dt.timezone.utc)
    return int(t.timestamp() * 1000), False


def _repeats(rule):
    m = dict(x.split("=", 1) for x in rule.split(";") if "=" in x)
    unit, n = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}.get(m.get("FREQ"), ""), m.get("INTERVAL", "1")
    said = f"Repeats every {unit}." if n == "1" else f"Repeats every {n} {unit}s."
    if not unit:
        said = "It repeats."
    if m.get("COUNT"):
        said = said[:-1] + f", {m['COUNT']} times."
    u = m.get("UNTIL", "")[:8]
    return said[:-1] + f", until {_day(f'{u[:4]}-{u[4:6]}-{u[6:]}')}." if len(u) == 8 else said


def _read_ics(ics):
    """An invite's text as the card keeps it: {method, uid, sequence, event, ics, repeat_words, occurrence}, or None."""
    text = re.sub(r"\r?\n[ \t]", "", str(ics or ""))
    clean = re.sub(r"^BEGIN:VALARM[\s\S]*?^END:VALARM\r?\n?", "", text, flags=re.M)
    all_ = re.findall(r"^BEGIN:VEVENT\r?$[\s\S]*?^END:VEVENT", clean, re.M)
    if not all_:
        return None
    ve = next((v for v in all_ if not re.search(r"^RECURRENCE-ID", v, re.M)), all_[0])

    def get(name, where=ve):
        m = re.search(rf"^{name}(?:;(?:\"[^\"]*\"|[^\":\r\n])*)?:(.*?)\r?$", where, re.M)
        return re.sub(r"\\n", "\n", re.sub(r"\\([,;\\])", r"\1", m[1]), flags=re.I).strip() if m else ""
    start, all_day = _time(text, ve, "DTSTART")
    end, _ = _time(text, ve, "DTEND")
    uid = get("UID")
    if not uid or start is None:
        return None
    if end is None:
        p = re.fullmatch(r"P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?)?", get("DURATION"))
        end = start + (sum(int(x or 0) * k for x, k in zip(p.groups(), (10080, 1440, 60, 1))) * 60000 if p else 86400000 if all_day else 3600000)
    seq = max([int(s) for s in (get("SEQUENCE", v) for v in all_) if s.isdigit()] or [0])
    rule = get("RRULE")
    return {"method": (get("METHOD", clean) or "REQUEST").upper(), "uid": uid, "sequence": seq, "ics": ics, "repeat_words": _repeats(rule) if rule else None,
            "occurrence": _time(text, ve, "RECURRENCE-ID")[0],
            "event": {"title": get("SUMMARY"), "start": start, "end": end, "all_day": all_day, "place": get("LOCATION"), "repeat": rule or None}}


class Cards:
    def __init__(self, desk):
        self.desk = desk
        self._db = dbx.open(desk.data_dir)
        self._db.ensure(SCHEMA)
        self._lock = threading.Lock()
        self._sending, self._mine = set(), set()           # rows being called for now; rows made since this start
        self._held = {}                                    # rows the runner took while no helper can run (its answer said held)

    # ------------------------------------------------------------------------------------------------------- small helpers
    def _has(self, part):
        return getattr(self.desk, part, None) is not None

    def _get(self, con, card):
        try:
            r = con.execute("SELECT * FROM cards WHERE id=?", (int(str(card)),)).fetchone()
        except ValueError:
            return None
        return {**json.loads(r["data"]), **{k: r[k] for k in r.keys() if k != "data"}} if r else None

    @staticmethod
    def _put(con, c):
        own = ("id", "status", "channel", "thread", "note_key", "listed", "until", "made", "find")
        con.execute("UPDATE cards SET status=?, listed=?, until=?, find=?, data=? WHERE id=?",
                    (c["status"], int(c["listed"]), c["until"], c["find"], json.dumps({k: v for k, v in c.items() if k not in own}, default=str), c["id"]))

    def _add(self, con, card, kind, who=None, words=None, **data):
        """One line of the record. With who (you, card, main) it is also in the card's log, and in the log file as a
        record card line (note 51)."""
        n = con.execute("INSERT INTO cards_history(card, time, kind, who, words, data) VALUES(?,?,?,?,?,?)",
                        (int(card), _iso(), kind, who, dbx.safe(words), json.dumps(data, default=str) if data else None)).lastrowid
        self.desk.log.info("record %s %s", "card", {"card": str(card), "kind": kind, "who": who, "words": _s(words, 200)})
        return n

    def _turn(self, con, card, kind, **data):
        n = con.execute("INSERT INTO cards_turns(card, kind, data) VALUES(?,?,?)", (int(card), kind, dbx.safe(json.dumps(data, default=str)))).lastrowid
        self._mine.add(n)
        return n

    @staticmethod
    def _msgs(con, card):
        return [dict(r) for r in con.execute("SELECT * FROM cards_msgs WHERE card=? ORDER BY date, message", (int(card),))]

    @staticmethod
    def _keep_msg(con, card, m, kind=None):
        con.execute("INSERT OR IGNORE INTO cards_msgs(card, message, channel, mailbox, message_id, date, who, subject, kind, unsub) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (int(card), m["id"], m["channel"], m["mailbox"], m["message_id"], m["date"], m["from_key"], m["subject"],
                     kind or ("own" if m["direction"] == "out" else "in"), int(bool(m.get("list_unsubscribe")))))

    @staticmethod
    def _version(con, card, n=None):
        r = con.execute("SELECT * FROM cards_versions WHERE card=? AND n=?" if n else "SELECT * FROM cards_versions WHERE card=? ORDER BY n DESC LIMIT 1",
                        (int(card), n) if n else (int(card),)).fetchone()
        return {**dict(r), "covers": json.loads(r["covers"]), "content": json.loads(r["content"])} if r else None

    def _content(self, con, c):
        """What is shown: the program's own words (a note, a failed card), else the version that passed."""
        if c.get("program"):
            return c["program"]
        v = self._version(con, c["id"], c["shown"]) if c.get("shown") else None
        return v["content"] if v else {}

    @staticmethod
    def _unseen(msgs, c):
        """Received messages that are not in what you were shown."""
        return [m for m in msgs if m["kind"] == "in" and m["message"] not in c["covers"]]

    def _show(self, card, show="card"):
        line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"card": str(card), "show": show}))

    @staticmethod
    def _std(*names, channel=None):
        return [{"button": n, "kind": "standard", "name": n, "face": std_words(n, channel)[0], "hover": std_words(n, channel)[1], "follows": [], "against": [],
                 "hear_back": False, "yes": None, "closes_card": n in CLOSES} for n in names]

    @staticmethod
    def _tagged(b, part=False):
        """Row 264: the button with its closes_card, as written, else from the program's own table (a button stored before 0.1.39 has none): a standard
        one by name, a program button by its call (an answer closes its question card; Approve leaves an add-on's card open), any other not closing."""
        if isinstance(b.get("closes_card"), bool):
            return b
        if b.get("kind") == "standard":
            closes = b.get("name") == "got" if part else b.get("name") in CLOSES
        elif isinstance(b.get("does"), dict):
            closes = not part and b["does"].get("call") != "changes.apply"
        else:
            closes = False
        return {**b, "closes_card": closes}

    @staticmethod
    def _worded(buttons, channel):
        """Standard buttons in the card's channel's words, however they were stored (a card written before kept the email words); a standard
        button given its own face (a close_face Got it) keeps its own words. Each with its closes_card (row 264)."""
        return [Cards._tagged({**b, "hover": std_words(b["name"], channel)[1]} if b.get("kind") == "standard" and b.get("name") in STD and b.get("face") == STD[b["name"]][0]
                else b) for b in buttons]

    # ----------------------------------------------------------------------------------------------- sub-cards, kept on the card
    @staticmethod
    def _part_std(*names):
        return [{"button": n, "kind": "standard", "name": n, "face": PART[n][0], "hover": PART[n][1], "follows": [], "against": [], "hear_back": False, "yes": None,
                 "closes_card": n == "got"} for n in names]

    @staticmethod
    def _part(c, sub):
        return next((s for s in c.get("subs") or [] if s["sub_card"] == str(sub)), None)

    @staticmethod
    def _named(c, name):
        return next((s for s in c.get("subs") or [] if s["name"] == name), None)

    def _new_part(self, con, c, name, question="", buttons=None, event=None, **more):
        c["part_no"] = c.get("part_no", 0) + 1
        s = {"sub_card": f"{c['id']}.{c['part_no']}", "name": name, "question": question, "state": "open", "line": "", "until": None, "whose": None,
             "buttons": buttons or self._part_std("got"), "draft": None, "answer": None, "event": event, "event_id": None, "base": None, "calendar": None, "saved": False, **more}
        c.setdefault("subs", []).append(s)
        self._add(con, c["id"], "part made", None, name, sub=s["sub_card"])
        return s

    def _open_part(self, con, c, s, why=""):
        if s["state"] != "open":
            s.update(state="open", line="", until=None, whose=None)
            self._add(con, c["id"], "part opened", None, why, sub=s["sub_card"])

    def _settle(self, con, c, his_got=False):
        """A card with sub-cards takes its state from them.  Takes: his_got (his Got it on the card itself: its waiting rule questions are left out of the
        close answer only, so cards.close moves them to their note card; a question still keeps it open, never parked; note 27).
        Gives: True when all are closed and nothing on the card itself is open, so it is to close."""
        subs = c.get("subs") or []
        if subs and c["status"] != "closed":
            waiting = [s for s in subs if s["state"] == "waiting"]
            if any(s["state"] == "open" for s in subs) or c.get("asked") or c.get("news") or (c["questions"] and (waiting or not his_got)):
                c.update(status="open", until=None, whose=None)
            elif waiting:
                c.update(status="waiting", until=min(s["until"] for s in waiting), whose=next((s["whose"] for s in waiting if s["whose"]), None), due=False)
            else:
                self._put(con, c)
                return True
        self._put(con, c)
        return False

    @staticmethod
    def _mail(m):
        """A message for a helper or a check: its real ids and its words."""
        out = {k: m.get(k) for k in ("id", "channel", "mailbox", "message_id", "date", "direction", "subject")}
        return {**out, "from": m.get("from_key"), "to": m.get("to_keys"), "words": str(m.get("body") or "")[:WORDS],
                "files": [a.get("name") for a in m.get("attachments") or []], "unsubscribe_header": bool(m.get("list_unsubscribe"))}

    # ------------------------------------------------------------------------------------------- what must follow, and its calls
    def _send(self, n):
        """Makes the call a row of cards_turns stands for, once. Gives: the job's number, or None (cards.wake tries it again)."""
        with self._lock:
            if n in self._sending:
                return None
            self._sending.add(n)
        try:
            with self._db.read() as con:
                r = con.execute("SELECT * FROM cards_turns WHERE id=?", (n,)).fetchone()
                if r is None:
                    return None
                if r["job"] is not None:
                    return r["job"]
                c, d = self._get(con, r["card"]), json.loads(r["data"])
                v = self._version(con, r["card"], d["version"]) if r["kind"] == "check" else None
            if r["kind"] == "after_close":
                return self._after_close(n, r["card"], d)
            if c is None or (c["status"] == "closed" and r["kind"] != "closing"):      # a closing press's work runs on its closed card (row 265)
                with self._db.write() as con:
                    con.execute("DELETE FROM cards_turns WHERE id=?", (n,))
                return None
            if not self._has("runner"):
                self.desk.log.info("card %s waits: the runner is not there", r["card"])
                return None
            card = str(r["card"])
            if r["kind"] == "check" and d.get("edit"):
                got = self.desk.runner.once(brief="card_edit", input={k: p["text"] for k, p in self._pieces(c, v["content"]).items()}, card=card, yours=d["yours"],
                                            messages=v["covers"], asker={"call": "cards.judge", "args": {"card": card, "version": d["version"], "turn": n, "edit": d["edit"]}})
            elif r["kind"] == "check":
                got = self.desk.runner.once(brief="card_check", input=self._to_check(c, v), card=card, yours=d["yours"], messages=v["covers"],
                                            asker={"call": "cards.judge", "args": {"card": card, "version": d["version"], "turn": n}})
            else:
                got = self._ask_helper(n, r, c, d)
            return self._job(n, got)
        except Exception as e:  # noqa: BLE001 - it stays in line and is tried again at the next look
            self.desk.log.error("card turn %s could not be asked for: %s: %s", n, type(e).__name__, e)
            return None
        finally:
            with self._lock:
                self._sending.discard(n)

    def _ask_helper(self, n, r, c, d):
        """The helper's turn a row of cards_turns stands for (runner.helper). Gives: the runner's answer."""
        message = d["message"]
        if n not in self._mine:
            again = "The assistant stopped while this was being asked, so it may have been asked before. Look first at what is already done."
            message = {"note": again, "of": message}
        if str(c.get("note_key") or "").startswith("change-"):         # an add-on's card carries its own instruction, never the card brief (decision 181)
            built = c.get("helper_note")                                # a built add-on's Change card: its plan as built now (row 267)
            message = {"note": ADDON_CARD + ("\n\n" + built if built else ""), "of": message}      # a note around the user's words (decision 204)
        call = {"button": "cards.press", "closing": "cards.press", "words": "cards.say", "main_question": "cards.say"}.get(r["kind"], "cards.judge")
        return self.desk.runner.helper(card=str(r["card"]), message=message, kind="button" if r["kind"] == "closing" else r["kind"], sub_card=d.get("sub"), messages=d.get("messages") or [],
                                       yes=d.get("yes"), yours=bool(d.get("yours")), own_sent=bool(c.get("own_sent")), date=d.get("date"),
                                       asker={"call": call, "args": {"card": str(r["card"]), "turn": n}})

    def _job(self, n, got):
        """Saves the job the runner gave a turn row; an answer that says held (no helper can run now) is kept for open_note."""
        job = (got or {}).get("queued")
        if isinstance(got, dict) and got.get("held"):
            self._held[n] = got["held"]
        with self._db.write() as con:
            con.execute("UPDATE cards_turns SET job=? WHERE id=?", (job, n))
        return job

    def _note_turn(self, n):
        """A note card's helper turn, asked for at once; one not taken is asked again by cards.wake. Gives: the job, or None."""
        with self._lock:
            if n in self._sending:
                return None
            self._sending.add(n)
        try:
            with self._db.read() as con:
                r = con.execute("SELECT * FROM cards_turns WHERE id=?", (n,)).fetchone()
                c = self._get(con, r["card"]) if r is not None else None
            if c is None or r["job"] is not None or not self._has("runner"):
                return None if c is None or r["job"] is None else r["job"]
            return self._job(n, self._ask_helper(n, r, c, json.loads(r["data"])))
        except Exception as e:  # noqa: BLE001 - it stays in line and is tried again at the next look
            self.desk.log.error("card turn %s could not be asked for: %s: %s", n, type(e).__name__, e)
            return None
        finally:
            with self._lock:
                self._sending.discard(n)

    def _after_close(self, n, card, d):
        with self._db.read() as con:                                  # a closing press's work still runs: the session ends after it (row 265)
            if con.execute("SELECT 1 FROM cards_turns WHERE card=? AND kind='closing'", (int(str(card)),)).fetchone():
                return None
        if self._has("runner") and not d.get("reopened"):
            self.desk.runner.end(card=str(card))
        if d.get("drop"):
            for one in (line(self.desk, "gate.drafts", lambda: self.desk.gate.drafts()) or {}).get("drafts") or []:
                if str(one.get("card")) == str(card) and one.get("state") in ("waiting", "not_sent"):
                    self.desk.gate.draft(draft={"id": one["id"], "source": "card", "card": str(card), "drop": True})
        if d["handled"]:
            self.desk.store.mark(ids=d["handled"], state="handled")
        if d["back"] or d.get("held"):
            if not self._has("sort"):
                return None
            if d["back"]:
                self.desk.sort.new_mail(ids=d["back"], old_card=str(card))
            if d.get("held"):
                self.desk.sort.new_mail(held=True)
        if d.get("drop_check") is not None:
            line(self.desk, "rules.edit", lambda: self.desk.rules.edit(rule=d["drop_check"], change={"drop_check": True}), raises=True)
        for q in d.get("questions") or []:
            self.open_note(content={"kind": "question", "key": f"rule-{q['rule']}", "title": "A rule waits for your yes", "text": q["text"], "rule": q["rule"],
                                    "buttons": q["buttons"]})
        with self._db.write() as con:
            con.execute("DELETE FROM cards_turns WHERE id=?", (n,))
        return None

    def _queued(self, n):
        job = self._send(n)
        return {"queued": job if job is not None else f"turn {n}"}          # not taken yet: it is saved, and asked for again at the next look

    def _took(self, con, turn, done):
        """The answer of a turn, taken once. Gives: its row, or None when it was taken before."""
        if done.get("job") is not None and not con.execute("INSERT OR IGNORE INTO cards_done(job) VALUES(?)", (done["job"],)).rowcount:
            return None
        if turn is None:
            return {"kind": None, "data": {}}
        r = con.execute("SELECT * FROM cards_turns WHERE id=?", (turn,)).fetchone()
        if r is None:
            return None
        con.execute("DELETE FROM cards_turns WHERE id=?", (turn,))
        return {**dict(r), "data": json.loads(r["data"])}

    def _drafts_of(self, card):
        """The drafts waiting on a card: [(draft, its sub-card or None, its kind)]."""
        got = line(self.desk, "gate.drafts", lambda: self.desk.gate.drafts())
        return [(d["id"], d.get("sub_card"), d.get("kind")) for d in (got or {}).get("drafts") or [] if str(d.get("card")) == str(card) and d.get("state") in ("waiting", "not_sent")]

    def _drop_drafts(self, card, sub, kind=None):
        for d, on, what in self._drafts_of(card):
            if str(on) == str(sub) and kind in (None, what):
                line(self.desk, "gate.draft", lambda: self.desk.gate.draft(draft={"id": d, "source": "card", "card": str(card), "drop": True}))      # noqa: B023

    def _reply(self, con, c, words, drafts, sub=None):
        """A helper's words in the log of the card or the sub-card; each new draft goes on a line of its own, because the page draws it from there."""
        known = c.setdefault("drafts", [])
        for d, on, _ in [x for x in drafts if x[0] not in known]:
            s = self._part(c, on) if on else None
            mine = (s["sub_card"] if s else None) == sub
            self._add(con, c["id"], "draft", "card", words if words and mine else "A draft is ready. Nothing goes until you press Send.", draft=d, sub=s["sub_card"] if s else None)
            if s:
                s["draft"] = d
            known.append(d)
            words = "" if mine else words
        if words:
            self._add(con, c["id"], "reply", "card", words, sub=sub)

    # -------------------------------------------------------------------------------------------------------- open
    def open(self, mailbox=None, message_id=None, date=None, channel=None, thread=None, messages=None, old_card=None, why=None, wait=None, yours=False):
        """Makes a card for a message and starts its helper; a thread that has an open or waiting card takes the message on that one.
        Takes: mailbox, message_id, date; for a text or an addition's message channel, message_id, thread. Internal: messages (store numbers: all that is
        left of one thread, for one card), old_card, why (what you promised or asked in your own sent mail), wait {whose, until} (a question you sent),
        yours (True: your Card button, so it shows at once as Being written).  Gives: {"card": id, "made": bool} or {"card": None, "why"}."""
        rows = self._opening(mailbox, message_id, date, channel, thread)
        if messages:
            rows += [m for m in self.desk.store.get(ids=messages) or [] if m["id"] not in {r["id"] for r in rows}]
        if not rows:
            return {"card": None, "made": False, "ok": False, "why": "That message could not be found."}
        first, rows = rows[0], sorted(rows, key=lambda m: (m["date"], m["id"]))
        older = line(self.desk, "index.search", lambda: self.desk.index.search(thread=first["thread"], channel="mail" if first["channel"] in (None, "", "email") else first["channel"],
                                                                               page={"n": 20}))
        mids = {m["message_id"] for m in rows}
        inv = self._invite(rows)
        turn, done = None, False
        alone = self._own_card(first)
        with self._db.write() as con:
            r = (None if alone else con.execute("SELECT id FROM cards WHERE status<>'closed' AND channel=? AND thread=?", (first["channel"], first["thread"])).fetchone()) or \
                (con.execute("SELECT id FROM cards WHERE status<>'closed' AND json_extract(data,'$.invite.uid')=?", (inv["uid"],)).fetchone() if inv and inv.get("uid") else None) or \
                con.execute("SELECT c.id FROM cards c JOIN cards_msgs m ON m.card=c.id WHERE c.status<>'closed' AND m.message_id=? AND m.channel=?",
                            (first["message_id"], first["channel"])).fetchone()
            if r:
                card, made = r["id"], False
                turn = self._join(con, self._get(con, card), rows, yours=yours, inv=inv)
                done = bool(turn and inv)
                if yours:
                    con.execute("UPDATE cards SET listed=1 WHERE id=?", (card,))
            else:
                made = True
                last = con.execute("SELECT id FROM cards WHERE channel=? AND thread=? ORDER BY id DESC LIMIT 1", (first["channel"], first["thread"])).fetchone()
                old = str(old_card) if old_card is not None else str(last["id"]) if last and not alone else None
                who = first["from_key"] if first["direction"] == "in" else "You to " + ", ".join(_name(t) for t in first["to_keys"][:3])
                own = bool(why or wait)
                until = _when((wait or {}).get("until")) if wait else None
                data = {"about": {k: first[k] for k in ("mailbox", "message_id", "date", "channel")}, "sender": _name(who), "date": rows[-1]["date"],
                        "title": first["subject"] or _s(first["body"], 80), "covers": [first["id"]] if yours else [], "shown": 0, "fails": 0, "own_sent": own,
                        "why": why, "old_card": old, "whose": (wait or {}).get("whose"), "questions": [], "due": False}
                card = con.execute("INSERT INTO cards(status, channel, thread, listed, until, made, find, data) VALUES(?,?,?,?,?,?,?,?)", (
                    "waiting" if wait else "open", first["channel"], dbx.safe(first["thread"] + NOTE + first["message_id"] if alone else first["thread"]), int(yours),
                    ((wait or {}).get("until") if until else _working_days(2)) if wait else None, _iso(), "", dbx.safe(json.dumps(data)))).lastrowid
                for m in rows:
                    self._keep_msg(con, card, m)
                self._add(con, card, "made", old_card=old, why=why, wait=wait)
                if inv:
                    self._first_invite(con, self._get(con, card), inv)
                turn = self._turn(con, card, "write", yours=yours, date=rows[-1]["date"], messages=[m["id"] for m in rows], message={
                    "write_about": [{k: m[k] for k in ("id", "mailbox", "message_id", "date", "channel")} for m in rows], "made_because": why,
                    "waits_for": wait, "past_card_of_this_conversation": old,
                    "older_in_this_conversation": [h for h in (older or {}).get("headers") or [] if isinstance(h, dict) and _bare(h.get("message_id")) not in mids]})
        line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=[m["id"] for m in rows if m["state"] == "new"], state="sorted"))
        if done:
            self._old_answers(card)
        if yours or not made:
            self._show(card, "list")
        if turn:
            self._send(turn)
        return {"card": str(card), "made": made}

    def separate(self, message):
        """Does a rule in use give this message (a store row) a card of its own, never joined to another? For sorting.  Gives: True or False."""
        return self._own_card(message)

    def _own_card(self, m):
        """Does a rule in use say this message gets a card of its own, never joined to another (does separate_card; decision 155)?"""
        if not self._has("rules"):
            return False
        got = line(self.desk, "rules.find", lambda: self.desk.rules.find(sender=m["from_key"], category=m["subject"] or "", channel=m["channel"]), default={}) or {}
        return any((r.get("does") or {}).get("type") == "separate_card" for r in got.get("rules") or [])

    # ------------------------------------------------------------------------------------------------------ invites
    def _invite(self, rows):
        """The newest received email's calendar part, or its link when it came with only that; None when it is no invite."""
        for m in reversed([m for m in rows if m["channel"] == "email" and m["direction"] == "in"]):
            ref = {k: m[k] for k in ("mailbox", "message_id", "date")}
            mail = line(self.desk, "mailsvc.read", lambda: self.desk.mailsvc.read(**ref))                                                # noqa: B023 - called at once
            if not isinstance(mail, dict):
                continue
            ics = (mail.get("calendar") or {}).get("text")
            part = next((a for a in mail.get("attachments") or [] if str(a.get("name") or "").lower().endswith(".ics") or "calendar" in str(a.get("type"))), None)
            if not ics and part:
                f = line(self.desk, "mailsvc.attachment", lambda: self.desk.mailsvc.attachment(**ref, part=part.get("part"), name=part.get("name"))) or {}        # noqa: B023
                ics = base64.b64decode(f.get("base64") or "").decode("utf-8", "replace")
            got = _read_ics(ics) if ics else None
            if got and got["method"] in ("REQUEST", "CANCEL"):
                return {**got, **ref, "message": m["id"]}
            if not ics and "outlook." in str(mail.get("html") or "").lower():
                only = line(self.desk, "cal.outlook_only", lambda: self.desk.cal.outlook_only(**ref)) or {}                           # noqa: B023
                if only.get("outlook_only"):
                    return {"method": "LINK", "uid": None, "sequence": 0, "ics": None, "repeat_words": None, "occurrence": None, "link": only["link"], **ref, "message": m["id"],
                            "event": {"title": _subject(m["subject"]), "start": None, "end": None, "all_day": False, "place": "", "repeat": None}, "time_text": only.get("time_text")}
        return None

    def _first_invite(self, con, c, inv):
        """A new card for an invite: its Calendar and Reply parts, made by the program; an event saved from an older card is known here too."""
        old = con.execute("SELECT id FROM cards WHERE id<>? AND json_extract(data,'$.invite.uid')=? ORDER BY id DESC LIMIT 1", (c["id"], inv["uid"])).fetchone() if inv["uid"] else None
        was = self._named(self._get(con, old["id"]), "Calendar") if old else None
        had = {k: was[k] for k in ("event_id", "base", "calendar", "saved")} if was and was["saved"] else {}
        if old:
            c["old_card"] = str(old["id"])
        c["invite"] = inv
        if inv["method"] == "CANCEL":
            if had:
                s = self._new_part(con, c, "Calendar", "It was canceled. The event is on your calendar.", self._part_std("off_cal", "got"), inv["event"])
                s.update(had)
        else:
            link = inv["method"] == "LINK"
            s = self._new_part(con, c, "Calendar", "It moved. The event on your calendar has the old time." if had else
                               f"The invite came without its calendar part. It says: {inv.get('time_text') or 'no time'}." if link else "Not put on your calendar from here yet.",
                               self._part_std("move_cal" if had else "put_cal" if link else "cal", "remind", "got"), inv["event"])
            s.update(had)
            self._new_part(con, c, "Reply", "It can be answered only on its own web page." if link else "Your answer is asked for.",
                           self._part_std(*(("outlook", "got") if link else ("accept", "maybe", "decline", "remind", "got"))))
        self._put(con, c)

    def _next_invite(self, con, c, inv):
        """An update or a cancellation of the invite on this card: both parts come back, or only Calendar."""
        now, cal, reply = c.get("invite"), self._named(c, "Calendar"), self._named(c, "Reply")
        if not now or not cal or inv["uid"] != now["uid"] or inv["sequence"] < now["sequence"] or (
                inv["sequence"] == now["sequence"] and inv["method"] == now["method"] and inv["event"] == now["event"]):
            return False
        c["invite"], cal["event"] = inv, inv["event"]
        if inv["method"] == "CANCEL":
            self._open_part(con, c, cal, "It was canceled.")
            cal.update(question="It was canceled." + (" The event is on your calendar." if cal["saved"] else ""), buttons=self._part_std(*(["off_cal"] if cal["saved"] else []), "got"))
            if reply:
                reply.update(state="closed", line="It was canceled, nothing to answer", until=None, whose=None)
        else:
            start = inv["event"]["start"]
            when = f"New time: {_day(dt.datetime.fromtimestamp(start / 1000).isoformat())}" + ("" if inv["event"]["all_day"] else f" at {dt.datetime.fromtimestamp(start / 1000):%I:%M %p}".replace(" 0", " ")) + "."
            for s in (cal, reply):
                if s:
                    self._open_part(con, c, s, "The invite changed.")
                    s["question"] = "The invite changed. " + when
            cal["buttons"] = self._part_std("move_cal" if cal["saved"] else "cal", "remind", "got")
        c["covers"] = sorted({*c["covers"], inv["message"]})              # the program has shown it already
        return True

    def _old_answers(self, card):
        """An answer still waiting for your Send, to the invite as it was before: dropped."""
        with self._db.read() as con:
            s = self._named(self._get(con, card), "Reply")
        if s:
            self._drop_drafts(card, s["sub_card"], "invite_answer")
            with self._db.write() as con:
                self._add(con, card, "note", "card", "The invite changed, so an answer written before is dropped.", sub=s["sub_card"])

    def _opening(self, mailbox, message_id, date, channel, thread):
        """The message a card is made for, as the store holds it; an older email the desk does not hold is read from Thunderbird and stored."""
        if channel not in (None, "email"):
            got = self.desk.store.get(channel=channel, message_id=message_id, **({"thread": thread} if thread else {})) or []
            return got[:1]
        got = self.desk.store.get(mailbox=mailbox, message_id=message_id, channel="email") or []
        if got:
            return got[:1]
        m = self.desk.mailsvc.read(mailbox=mailbox, message_id=message_id, date=date) or {}
        if not m.get("message_id"):
            return []
        refs = re.findall(r"<([^<>\s]+)>", str(m.get("references") or ""))
        mine = [str(a).lower() for b in (line(self.desk, "mailsvc.accounts", lambda: self.desk.mailsvc.accounts()) or {}).get("mailboxes") or []
                for a in [b.get("mailbox"), *(b.get("identities") or [])]]
        folders = [f.get("path") if isinstance(f, dict) else f for f in m.get("folders") or []]
        sender = (_list(m.get("from")) or [""])[0]
        saved = self.desk.store.save(messages=[{
            "mailbox": mailbox, "message_id": m["message_id"], "date": m.get("date") or date, "thread": (refs or [_bare(m.get("in_reply_to")) or _bare(m["message_id"])])[0],
            "folder": folders[0] if folders else None, "direction": "out" if email.utils.parseaddr(str(sender))[1].lower() in mine else "in", "from_key": str(sender),
            "to_keys": [email.utils.formataddr(p) for p in email.utils.getaddresses([str(t) for t in _list(m.get("to"))]) if p[1]],"subject": m.get("subject"), "body": m.get("text") or m.get("html"), "in_reply_to": m.get("in_reply_to"),
            "refs": m.get("references"), "list_unsubscribe": m.get("list_unsubscribe"), "list_unsubscribe_post": m.get("list_unsubscribe_post"), "state": "sorted",
            "attachments": [{k: a.get(k) for k in ("name", "size")} | {"mime": a.get("type")} for a in m.get("attachments") or []]}]) or {}
        return self.desk.store.get(ids=(saved.get("new") or saved.get("known"))[:1]) or []

    # ------------------------------------------------------------------------------------------------- add_message
    def _join(self, con, c, rows, yours=False, inv=None):
        """New messages on an open or waiting card, in one step with what must follow. Gives: the helper's turn, or None when none was new."""
        have, fresh = self._msgs(con, c["id"]), []
        for m in rows:
            same = next((h for h in have if h["message"] == m["id"] or (h["message_id"] == m["message_id"] and h["channel"] == m["channel"])), None)
            if same:
                if same["message"] != m["id"]:                       # the same email in another of your mailboxes: only that place
                    self._add(con, c["id"], "place", mailbox=m["mailbox"], message=m["id"])
            elif m["message_id"] in c.get("sent", []):
                self._keep_msg(con, c["id"], m, "desk")              # sent by the desk from this card
            else:
                self._keep_msg(con, c["id"], m)
                fresh.append(m)
        if not fresh:
            return None
        self._add(con, c["id"], "message", messages=[m["id"] for m in fresh])
        got = [m for m in fresh if m["direction"] == "in"]
        if c.get("subs"):
            known = bool(inv) and self._next_invite(con, c, inv)
            for s in c["subs"] if got else []:
                if s["state"] == "waiting" and s["whose"] and any(self._is_from(m["from_key"], s["whose"]) for m in got):
                    self._open_part(con, c, s, f"{s['whose']} answered.")
                    known = True
            c["news"] = bool(c.get("news") or (got and not known))            # Got it on the card itself, unless its helper says which part it is about
            self._settle(con, c)
        elif c["status"] == "waiting" and got:
            c.update(status="open", until=None, whose=None, hold=None)
            self._put(con, c)
        return self._turn(con, c["id"], "new_message", yours=yours, messages=[m["id"] for m in fresh], message={"new_messages": [self._mail(m) for m in fresh]})

    @staticmethod
    def _is_from(key, whose):
        key, name, whose = str(key or "").lower(), _name(key).lower(), str(whose).lower()
        return bool(key) and (whose in key or name in whose)

    def add_message(self, message, card=None, thread=None):
        """A new message in the thread of an open or waiting card joins that card; a message already on it counts once.
        Takes: message (a store number) with thread; or with card: a message matched to a hand-over, whose id is only added (a closed card's record too).
        Gives: {"added": True, "card": id} or {"added": False}; a closed card takes no other message: it goes to the sorter."""
        rows = self.desk.store.get(ids=[message]) or []
        if not rows:
            return {"added": False}
        m, turn, inv = rows[0], None, None
        if card is None:
            with self._db.read() as con:
                r = con.execute("SELECT id FROM cards WHERE status<>'closed' AND channel=? AND thread=?", (m["channel"], str(thread if thread is not None else m["thread"]))).fetchone()
                inv = bool(r and self._get(con, r["id"]).get("invite"))
            inv = self._invite(rows) if inv else None
        if card is None and self._own_card(m):                     # a rule gives it a card of its own: the sorter makes it
            return {"added": False}
        with self._db.write() as con:
            if card is not None:
                c = self._get(con, card)
                if c is None:
                    return {"added": False}
                self._keep_msg(con, c["id"], m, "desk")
            else:
                r = con.execute("SELECT id FROM cards WHERE status<>'closed' AND channel=? AND thread=?", (m["channel"], str(thread if thread is not None else m["thread"]))).fetchone()
                if r is None:
                    return {"added": False}
                c = self._get(con, r["id"])
                turn = self._join(con, c, rows, inv=inv)
        if turn and inv:
            self._old_answers(c["id"])
        line(self.desk, "store.mark", lambda: self.desk.store.mark(ids=[m["id"]], state="sorted"))
        if turn:
            self._show(c["id"], "list")
            self._send(turn)
        return {"added": True, "card": str(c["id"])}

    # -------------------------------------------------------------------------------------------------------- write
    def write(self, card, content, rule=None):
        """Takes the card a helper hands in; the check is its own job, and the card is shown once it passes.
        Takes: card, content (the card shape). Internal: rule (a rule's question, put on the card by the program and not judged: content {text, buttons
        [{face, hover, does {call, args}}]}; with no buttons: Yes and No).  Gives: {"received": True, "version": n} or {"received": False, "why"}."""
        if rule is not None:
            return self._ask_rule(card, content, rule)
        with self._db.read() as con:
            c = self._get(con, card)
            msgs = self._msgs(con, c["id"]) if c else []
        if c is None or c["status"] == "closed":
            return {"received": False, "why": "this card is closed" if c else "no such card"}
        if str(c.get("note_key") or "").startswith("change-") and c.get("as_is"):     # row 257: an add-on's card is drawn by the assistant
            return {"received": False, "why": "the assistant draws this add-on's card from its plan; change the plan with build_list and answer in words"}
        clean = self._clean(content, c, msgs)
        if isinstance(clean, str):
            return {"received": False, "why": clean}
        with self._db.write() as con:
            c = self._get(con, card)
            if c["status"] == "closed":
                return {"received": False, "why": "this card is closed"}
            msgs, last = self._msgs(con, c["id"]), self._version(con, c["id"])
            turns = [{**dict(t), "data": json.loads(t["data"])} for t in con.execute(
                "SELECT * FROM cards_turns WHERE card=? AND quiet=0 AND kind NOT IN ('check','after_close') ORDER BY id", (c["id"],))]
            n = last["n"] + 1 if last else 1
            waiting = {i for t in turns[1:] for i in t["data"].get("messages") or []}              # of turns still in line: not read yet
            named = {str(x) for x in _list(content.get("covers")) if isinstance(x, (str, int))}
            covers = [m["message"] for m in msgs if m["message"] not in waiting or {str(m["message"]), m["message_id"], f"<{m['message_id']}>"} & named]
            fix = next((t for t in turns if t["kind"] == "fix"), None)
            for k, some in enumerate([clean["buttons"], *(s["buttons"] for s in clean["subs"])]):
                for b in some:                                        # an own button's id is this version's alone, so an old page never presses another one
                    if b["kind"] == "own":
                        b["button"] = f"{n}-{k}-{b['button']}"
            con.execute("UPDATE cards_versions SET state='replaced' WHERE card=? AND state='received'", (c["id"],))
            con.execute("DELETE FROM cards_turns WHERE card=? AND kind='check'", (c["id"],))
            yours = any(t["data"].get("yours") for t in turns)
            con.execute("INSERT INTO cards_versions(card, n, state, fixes, yours, covers, content, time) VALUES(?,?,'received',?,?,?,?,?)", (
                c["id"], n, fix["data"]["fixes"] if fix else 0, int(yours), json.dumps(covers), dbx.safe(json.dumps(clean, default=str)), _iso()))
            turn = self._turn(con, c["id"], "check", version=n, yours=yours, edit=1)          # its words are edited first, then it is judged
        self._send(turn)
        return {"received": True, "version": n}

    @staticmethod
    def _pieces(c, x):
        """The wordings the helper wrote, by id: {id: {"text", "put": sets it, "most": letters}}. Nothing else of a card is ever given to the edit run."""
        out = {}

        def piece(name, where, key, most=4000):
            if isinstance(where[key], str) and where[key].strip():
                out[name] = {"text": where[key], "most": most, "put": lambda text: where.__setitem__(key, text)}

        def buttons(name, some):
            for k, b in enumerate(some):
                if b["kind"] == "own":
                    piece(f"{name}button {k + 1} face", b, "face", 80)
                    piece(f"{name}button {k + 1} hover", b, "hover", 400)
        piece("title", x, "title", 300)
        for k in range(len(x["what"])):
            piece(f"bullet {k + 1}", x["what"], k)
        for k, b in enumerate(x["background"]):
            piece(f"background {k + 1}", b, "words")
        for k in range(len(x["could_not_confirm"])):
            piece(f"could not confirm {k + 1}", x["could_not_confirm"], k)
        buttons("", x["buttons"])
        for k, s in enumerate(x.get("subs") or []):
            if not (c.get("invite") and s["name"] in ("Calendar", "Reply")):      # the program's own
                if s["sub_card"]:
                    piece(f"sub-card {k + 1} name", s, "name", 80)
                elif not any(p["name"] == s["name"] for p in c.get("subs") or []):          # a name that finds its sub-card stays
                    piece(f"sub-card {k + 1} name", s, "name", 80)
                piece(f"sub-card {k + 1} question", s, "question")
                buttons(f"sub-card {k + 1} ", s["buttons"])
        piece("timing", x, "timing", 400)
        return out

    def _edited(self, card, version, done, turn, edit):
        """The edit run's answer: the words it reworded are put in, then the check is asked. Unreadable, it is asked once more; after that, or when the run
        failed, the helper's words stay. A card is never lost by it."""
        new = None
        if done.get("ok"):
            text = str(done.get("words") or "")
            try:
                new = json.loads(text[text.index("{"):text.rindex("}") + 1])
            except ValueError:
                pass
        again = done.get("ok") and not isinstance(new, dict) and edit < 2
        with self._db.write() as con:
            if self._took(con, turn, done) is None:
                return {"pass": False, "why": "answered before"}
            c, v = self._get(con, card), self._version(con, card, version)
            if c is None or c["status"] == "closed" or v is None or v["state"] != "received":
                return {"pass": False, "why": "that version was replaced, or its card has closed"}
            if isinstance(new, dict):
                pieces, was, kept = self._pieces(c, v["content"]), {}, []
                for name, text in new.items():
                    p, text = pieces.get(name), _s(text) if isinstance(text, str) else ""
                    if not p or not text or text == p["text"]:
                        continue
                    if len(text) > p["most"] or _facts(text) != _facts(p["text"]) or (name.endswith("face") and _NO_FACE.search(text)):
                        kept.append(name)                             # longer than fits, or a number, date, link or quoted words differ
                        continue
                    p["put"](text)
                    was[name] = [p["text"], text]
                con.execute("UPDATE cards_versions SET content=? WHERE card=? AND n=?", (dbx.safe(json.dumps(v["content"], default=str)), c["id"], version))
                self._add(con, c["id"], "edit", None, None, version=version, changed=was, kept=kept)
            elif not again:
                self.desk.log.warning("card %s version %s keeps its helper's words: the edit %s", card, version, "could not be read" if done.get("ok") else "failed")
            turn = self._turn(con, c["id"], "check", version=version, yours=bool(v["yours"]), **({"edit": edit + 1} if again else {}))
        return self._queued(turn)

    def _clean(self, x, c, msgs):
        """The helper's card in the one shape the page shows, or the words that say what is wrong with it."""
        if not isinstance(x, dict):
            return "the card comes as an object"
        if x.get("tag") not in TAGS:
            return "tag is need, q or fyi"
        title, what = _s(x.get("title"), 300), [_s(w) for w in _list(x.get("what")) if _s(w)]
        if not title or not what:
            return "a card has a title and What this is"
        given, offered = _list(x.get("buttons")), c.get("offered") or []
        picks = {}                                                    # an offered action keeps its saved does; the helper words its face and hover (note 52)
        for k, b in enumerate(given):
            if isinstance(b, dict) and b.get("offered") is not None:
                n = int(b["offered"]) if str(b["offered"]).strip().isdigit() else 0
                if not 1 <= n <= len(offered):
                    return f"offered is a number from 1 to {len(offered)}, the action's place in the matter's offered list" if offered else "this card has no offered actions"
                given[k] = b = {**b, "name": None, "kind": "own"}                   # a button with an offered action is always your own: a name on it is dropped
                picks[f"own{k + 1}"] = offered[n - 1]["does"]
        buttons = self._clean_buttons(given, STD, lambda *n: self._std(*n, channel=c.get("channel")), any(m["unsub"] for m in msgs), mail=msgs)
        if isinstance(buttons, str):
            return buttons
        waits = any(a.get("state") == "waiting" for a in self._app_actions(c["id"])) if c.get("id") is not None else False
        faces = (["allow", "don t allow"] if waits or c.get("note") == "allow" else []) + [re.sub(r"\W+", " ", str(b.get("face") or "")).strip().lower() for b in buttons]
        twice = next((f for k, f in enumerate(faces) if f and f in faces[:k]), None)
        if twice:                                                     # row 254: no two buttons on a card share a face
            return (f'no two buttons on a card may share a face: "{twice}" is twice' +
                    ("; the program adds Allow and Don't allow for the action waiting here, so give neither" if waits or c.get("note") == "allow" else ""))
        for b in buttons:
            if b["button"] in picks:
                b["does"] = picks[b["button"]]
        subs = []
        for s in _list(x.get("sub_cards")):
            old = self._part(c, s.get("sub_card")) if isinstance(s, dict) else None
            if not isinstance(s, dict) or (s.get("sub_card") and not old) or not (old or _s(s.get("name"))):
                return "a sub-card comes as an object with a name, or with the id of one that is on the card"
            some = self._clean_buttons(s.get("buttons"), {n: PART[n] for n in ("got", "remind", "wait", "draft", "cal")}, self._part_std, mail=msgs)
            if isinstance(some, str):
                return some
            again = s.get("open_again") if isinstance(s.get("open_again"), dict) else None
            subs.append({"sub_card": old["sub_card"] if old else None, "name": _s(s.get("name"), 80) or old["name"], "question": _s(s.get("question")), "buttons": some,
                         "event": s.get("event") if isinstance(s.get("event"), dict) else None, "open_again": again})
        if not c.get("subs") and len(subs) == 1:
            return "sub-cards are for two or more things; one thing is the card itself"
        back = [{"date": _s(b.get("date"), 40), "words": _s(b.get("words")), "source": b.get("source") if isinstance(b.get("source"), (dict, list)) else None}
                for b in _list(x.get("background")) if isinstance(b, dict)]
        ev = x.get("event") if isinstance(x.get("event"), dict) else None
        book = self._book() if x.get("views") or x.get("rules_applied") else []
        views = self._views(x.get("views"), book)
        if isinstance(views, str):
            return views
        iface = self._interface(x.get("interface"))
        if isinstance(iface, str):
            return iface
        applied = self._applied(x.get("rules_applied"), book)
        if isinstance(applied, str):
            return applied
        return {"views": views, "interface": iface, "rules_applied": applied,                                       # decision 183
                "tag": x["tag"], "tag_words": TAGS[x["tag"]], "area": _s(x.get("area"), 40), "sender": _s(x.get("sender"), 200), "title": title, "what": what,
                "background": back, "could_not_confirm": [_s(w) for w in _list(x.get("could_not_confirm")) if _s(w)], "buttons": buttons, "subs": subs,
                "timing": _s(x.get("timing"), 400), "alert": x.get("alert") is True, "event": ev,
                "about": x.get("about") if isinstance(x.get("about"), dict) and not c.get("about") else None,
                "kind_of_mail": _s(x.get("kind_of_mail"), 60)}                # the kind words This kind prefills, given by record as hide_kind (note 50)

    @staticmethod
    def _press_lines(yes, mail=()):
        """What a press will do, in plain words drawn from its yes's own items (fault 2: never from the helper's hover words), one line per item;
        or the words that say why it cannot be drawn (then the button is refused). mail: the card's messages, so an email is named by its subject."""
        items, kind = yes.get("items"), str(yes.get("type") or "")
        if not isinstance(items, list) or not items:
            return "a button's yes lists its items"
        said = {str(m.get("message_id")): m for m in mail or () if isinstance(m, dict)}
        val = lambda v: (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))[:300]      # noqa: E731
        out = []
        for i, it in enumerate(items):
            if kind == "actions":
                if not isinstance(it, dict):
                    return f"step {i + 1} of a button's yes is not one of: a tool with its input, a command, an upload"
                if it.get("tool") and isinstance(it.get("input"), dict) and len(it) == 2:
                    t = str(it["tool"])
                    parts = t.split("__")
                    app = re.sub(r"^claude_ai_", "", parts[1]).replace("_", " ") if len(parts) >= 3 else ""
                    name = re.sub(r"^" + re.escape(app.lower().replace(" ", "_")) + "_", "", parts[-1]) if app else parts[-1]
                    name = PLAIN_TOOLS.get(name, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).replace("_", " ").lower())
                    args = ", ".join(f"{str(k).replace('_', ' ')}: {val(v)}" for k, v in it["input"].items()
                                     if not code_words(val(v)) and not re.search(r"(id|uuid|token|key|secret|path|file)$", str(k), re.I))
                    out.append((f"{app}: {name}" if app else name[:1].upper() + name[1:]) + (f" ({args})" if args else ""))
                elif isinstance(it.get("command"), str) and it["command"].strip() and len(it) == 1:
                    out.append("Runs a command on this computer")             # row 251: plain; the command itself is folded under Show what it runs
                elif it.get("upload") and isinstance(it.get("to"), dict) and len(it) == 2:
                    n = it["to"].get("from_item")
                    src = items[n - 1] if isinstance(n, int) and 1 <= n <= len(items) and n - 1 != i else None
                    if not (isinstance(src, dict) and src.get("tool")):
                        return f"step {i + 1} of a button's yes sends a file to the address another step gives, and names no such step"
                    out.append(f"Sends a file on this card to the address step {n} gives back")
                else:
                    return f"step {i + 1} of a button's yes is not one of: a tool with its input, a command, an upload"
            else:
                if isinstance(it, dict) and it.get("message_id"):
                    m = said.get(str(it["message_id"]))
                    what = f'the email "{m.get("subject") or ""}" from {m.get("who") or "its sender"}' if m else f"the email {it['message_id']}"
                elif isinstance(it, dict) and it:
                    what = ", ".join(f"{str(k).replace('_', ' ')}: {val(v)}" for k, v in it.items())
                elif isinstance(it, (str, int)) and str(it).strip():
                    what = str(it)
                else:
                    return f"item {i + 1} of a button's yes cannot be shown"
                out.append(kind.replace("_", " ").capitalize() + ": " + what)
        if sum(map(len, out)) > 4000:
            return "a button's yes is too long to show under it; give fewer or shorter steps"
        return out

    @staticmethod
    def _clean_buttons(given, names, std, unsub=False, mail=()):
        """The buttons in the shape the page shows, or the words that say what is wrong. A button with a yes carries shows: what its press will
        do, drawn from the yes's own items; a yes that cannot be drawn is refused."""
        buttons, seen = [], set()
        for k, b in enumerate(_list(given)):
            if not isinstance(b, dict):
                return "each button comes as an object"
            rules = {w: [str(r) for r in _list(b.get(w)) if isinstance(r, (str, int))] for w in ("follows", "against")}
            name = str(b.get("name") or "").strip()
            if b.get("kind") == "standard" or name in STD or name in PART:
                if name in names and name not in seen and (name != "unsub" or unsub):         # else: not for here, twice, or nothing to unsubscribe from
                    seen.add(name)
                    buttons.append({**std(name)[0], **rules})
                continue
            face = _s(b.get("face"), 80)
            yes = b.get("yes") if isinstance(b.get("yes"), dict) and b["yes"].get("type") and b["yes"].get("items") else None
            if not face:
                return "a button has a short face"
            if not isinstance(b.get("closes_card"), bool):                  # row 264: every button says whether it closes the card
                return NO_TAG + f'; "{face}" says neither'
            if b["closes_card"] and names is not STD:
                return f'"{face}" is on a sub-card: its closes_card is false (a part closes when its work is done)'
            if re.search(r"\b(trash|archive|delete this email)\b", face, re.I) and (yes or {}).get("type") not in ("trash", "archive"):
                return "a Trash or Archive button carries its yes: type trash or archive, with the exact items; its press is the user's yes"
            shows = Cards._press_lines(yes, mail) if yes else []
            if isinstance(shows, str):
                return shows
            code = [it["command"] if isinstance(it, dict) and isinstance(it.get("command"), str) else json.dumps(it, ensure_ascii=False, default=str)
                    for it in (yes or {}).get("items") or []] if (yes or {}).get("type") == "actions" else []     # row 252: collapsed under the steps
            buttons.append({"button": f"own{k + 1}", "kind": "own", "name": None, "face": face, "hover": _s(b.get("hover"), 400), **rules,
                            "hear_back": b.get("hear_back") is True, "closes_card": b["closes_card"], "yes": {k2: yes[k2] for k2 in ("type", "items")} if yes else None,
                            **({"shows": shows} if shows else {}), **({"code": code} if code else {})})
        # Got it is added only where nothing is answered: never beside answers, which close the card themselves (decision 115)
        return buttons if "got" in seen or any(b["kind"] == "own" for b in buttons) else buttons + std("got")

    @staticmethod
    def _views(given, book=(), program=False):
        """Decision 183, part 3: the views a card places, each with its items; the page draws each as its own tab does. Gives: the list, or the words
        that say what is wrong. program: a card the program raises (open_note), which may also hand the Allow lines."""
        out, rules = [], {str(r.get("rule")) for r in book or []}
        for v in _list(given):
            if not isinstance(v, dict) or v.get("kind") not in VIEWS or (v["kind"] == "allow" and not program):
                return "a view is an object whose kind is one of " + ", ".join(k for k in VIEWS if k != "allow")
            k = v["kind"]
            if any(v.get(f) in (None, "", {}, []) for f in VIEWS[k]):
                return f"a {k} view needs " + " and ".join(VIEWS[k])
            one = {"kind": k}
            if k == "rule":
                if not program and str(v["rule"]) not in rules:
                    return f"a rule view names a rule in the Rule book; there is no rule {v['rule']}"
                one["rule"] = v["rule"]
            elif k == "thread":
                if v["channel"] == "text" and _s(v.get("conversation"), 200):
                    one.update(channel="text", conversation=_s(v["conversation"], 200))
                elif v["channel"] == "email" and [m for m in _list(v.get("messages")) if isinstance(m, dict) and m.get("message_id")]:
                    one.update(channel="email", messages=[{f: m.get(f) for f in ("mailbox", "message_id", "date")} for m in _list(v["messages"])
                                                          if isinstance(m, dict) and m.get("message_id")][:10])
                else:
                    return "a thread view is a text conversation (channel text, conversation) or emails (channel email, messages: [{mailbox, message_id, date}])"
            elif k == "contact":
                one["name"] = _s(v["name"], 200)
            elif k in ("file", "item"):
                s = v["source"]
                if k == "file" and isinstance(s, dict) and s.get("card_file"):          # a file on this card itself (act attach, 0.1.35 design 4.5)
                    name = _s(s["card_file"], 200)
                    if not name or name != os.path.basename(name) or name in (".", ".."):
                        return "a file view's card_file is the name of a file on this card"
                    out.append({"kind": "file", "source": {"card_file": name}})
                    continue
                if not isinstance(s, dict) or not s.get("message_id") or (k == "file" and not (s.get("part") or s.get("name"))):
                    return f"a {k} view's source is {{mailbox, message_id, date}}" + (", with part or name; or {card_file: a file on this card}" if k == "file" else "")
                one["source"] = {f: s[f] for f in ("mailbox", "message_id", "date", "part", "name", "channel", "thread") if s.get(f) is not None}
                if k == "item":
                    one["what"] = _s(v.get("what"), 40) or "item"
            elif k in ("day", "week"):
                if not re.fullmatch(r"\d{4}-\d\d-\d\d", str(v["date"])) or _when(v["date"]) is None:
                    return f"a {k} view's date is YYYY-MM-DD"
                one["date"] = str(v["date"])
            elif k == "addon":
                one["addon"] = _s(v["addon"], 80)
                if isinstance(v.get("item"), dict):
                    one["item"] = v["item"]
            out.append(one)
        if len(out) > MOST_VIEWS:
            return f"a card places at most {MOST_VIEWS} views"
        return out

    def _interface(self, x):
        """Decision 183, part 4: the card's own small interface, {name, use (how the user is meant to use it), meant (the name its hand-back gives
        that use), html}, or {format: a saved one's name}. It is drawn in its own frame with the assistant's style sheets, so it carries no
        formatting of its own; it reads, hands the user's input back, and may act under the gate (row 307). Gives: it, None, or the words that say what is wrong."""
        if x in (None, {}, ""):
            return None
        if not isinstance(x, dict):
            return "interface is an object: {name, use, meant, html}, or {format}"
        if x.get("format"):
            with self._db.read() as con:
                r = con.execute("SELECT * FROM cards_formats WHERE name=? AND builtin=0", (_s(x["format"], 60),)).fetchone()
            if r is None:
                return f"there is no saved interface named {x['format']} in the format library"
            return {"name": r["name"], "use": r["says"], "meant": r["meant"], "html": r["html"], "format": True}
        name, use, meant, html = _s(x.get("name"), 60), _s(x.get("use"), 200), _s(x.get("meant"), 40), str(x.get("html") or "")
        if not (name and use and meant and html.strip()):
            return "an interface has a name, its use (one line: how the user is meant to use it), meant (the name its hand-back gives that use) and html"
        if len(html) > MOST_INTERFACE:
            return f"an interface's html is at most {MOST_INTERFACE:,} letters"
        bad = _own_look(html)
        if bad:
            return ("an interface uses only what the assistant's own look gives it; it may not use " + bad + ". Allowed: these tags, each with "
                    "the attributes listed (\"*\" on any tag), and no id or class the page's own roots wear (" + ", ".join(ROOT_WORDS["id"] + ROOT_WORDS["class"])
                    + "); a link goes only to #, a picture only as data:image/ or https: " + json.dumps({k: v for k, v in INTERFACE_OK.items() if k not in ("html", "head", "body")}, separators=(",", ":")))
        return {"name": name, "use": use, "meant": meant, "html": html}

    @staticmethod
    def _applied(given, book=()):
        """Clean-up (decision 183): each rule that shaped the card, how it changed it and why. Gives: the list, or the words that say what is wrong."""
        out, rules = [], {str(r.get("rule")) for r in book or []}
        for a in _list(given):
            if not isinstance(a, dict) or not _s(a.get("how"), 300) or not _s(a.get("why"), 300):
                return "each rules_applied entry is {rule, how (how it changed the card), why}"
            if str(a.get("rule")) not in rules:
                return f"rules_applied names a rule in the Rule book; there is no rule {a.get('rule')}"
            out.append({"rule": str(a["rule"]), "how": _s(a["how"], 300), "why": _s(a["why"], 300)})
        return out

    def _take_parts(self, con, c, v):
        """The sub-cards of a version that passed. One left out stays as it is; one you closed or set waiting opens only for a message you had not been shown."""
        about = False
        for x in v["content"].get("subs") or []:
            s = self._part(c, x["sub_card"]) if x["sub_card"] else self._named(c, x["name"])
            if s is None:
                s = self._new_part(con, c, x["name"], x["question"], x["buttons"], x["event"])
                if c["status"] == "waiting":                          # made from a question you sent: each part waits as the card did
                    s.update(state="waiting", until=c["until"], whose=c.get("whose"))
                about = True
                continue
            if not (c.get("invite") and s["name"] in ("Calendar", "Reply")):          # those two are the program's
                s.update(name=x["name"], question=x["question"], buttons=x["buttons"], event=x["event"] or s["event"])
            again = x["open_again"]
            if again:
                names = {str(again.get("message")), _bare(again.get("message"))}
                if any(m["message"] not in c["covers"] and {str(m["message"]), m["message_id"]} & names for m in self._msgs(con, c["id"])):
                    self._open_part(con, c, s, _s(again.get("why")))
                    about = True
        if about:
            c["news"] = False

    def _ask_rule(self, card, content, rule):
        x = content if isinstance(content, dict) else {"text": content}
        text = _s(x.get("text") or x.get("question") or " ".join(_s(w) for w in _list(x.get("what"))) or x.get("title"))
        if not text:
            return {"received": False, "why": "the question has no words"}
        ask = _list(x.get("buttons")) or [{"face": f, "hover": h, "does": {"call": "rules.confirm", "args": {"rule": rule, "answer": a}}} for f, h, a in (
            ("Yes, make this rule", "The rule is in use from now on.", "yes"), ("No rule", "The rule is not used. It stays in the Rule book as refused.", "no"))]
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None or c["status"] == "closed":
                return {"received": False, "why": "this card is closed"}
            c["questions"] = [q for q in c["questions"] if str(q["rule"]) != str(rule)] + [{"rule": rule, "text": text, "buttons": self._own(ask, f"rule{rule}")}]
            if c["status"] == "waiting":
                c["status"] = "open"
                c["hold"] = None
            c["listed"] = 1
            self._put(con, c)
            self._add(con, c["id"], "rule question", None, text, rule=rule)
            n = (self._version(con, c["id"]) or {"n": 0})["n"]
        self._show(card)
        return {"received": True, "version": n}

    @staticmethod
    def _own(buttons, first="own"):
        """The program's own buttons: what a press on one does is saved with it, never taken from the page."""
        return [{"button": b.get("button") or f"{first}-{k + 1}", "kind": "own", "name": None, "face": _s(b.get("face"), 80), "hover": _s(b.get("hover"), 400), "follows": [],
                 "against": [], "hear_back": True, "yes": None, "does": b.get("does")} for k, b in enumerate(buttons) if isinstance(b, dict) and b.get("face")]

    # -------------------------------------------------------------------------------------------------------- judge
    def judge(self, card, version=None, done=None, turn=None, edit=None):
        """The check of a version: plain words, enough to decide, real links, and the other tests of its brief; failing, it goes back to its helper, twice
        at most. Its words are edited by the writing guide first, as a run of its own.
        Takes: card, version. Internal: done, turn (the runner's answer; with no version: a helper's turn has ended), edit (the edit run, and which try).
        Gives: {"queued": job}, or by done {"pass": bool, "why"}."""
        if done is None:
            with self._db.write() as con:
                c, v = self._get(con, card), self._version(con, card)
                if c is None or c["status"] == "closed" or v is None or v["state"] != "received" or (version is not None and v["n"] != version):
                    return {"pass": False, "why": "that version was replaced, or its card has closed"}
                con.execute("DELETE FROM cards_turns WHERE card=? AND kind='check'", (c["id"],))
                turn = self._turn(con, c["id"], "check", version=v["n"], yours=bool(v["yours"]), **({"edit": edit} if edit else {}))
            return self._queued(turn)
        if edit:
            return self._edited(card, version, done, turn, edit)
        if version is None:
            return self._turn_ended(card, done, turn)
        words, next_turn, failed = str(done.get("words") or "").strip(), None, None
        lines = [x.strip() for x in words.splitlines() if x.strip()]
        good = bool(done.get("ok")) and not any(re.match(r"not pass", x, re.I) for x in lines) and \
            any(re.fullmatch(r"\W*pass\W*", x, re.I) for x in lines[:1] + lines[-1:])
        with self._db.write() as con:
            if self._took(con, turn, done) is None:
                return {"pass": False, "why": "answered before"}
            c, v = self._get(con, card), self._version(con, card, version)
            if c is None or c["status"] == "closed" or v is None or v["state"] != "received" or version <= c["shown"]:
                return {"pass": False, "why": "that version was replaced, or its card has closed"}
            if not done.get("ok"):                                    # the runner has called cards.failed
                con.execute("UPDATE cards_versions SET state='not checked' WHERE card=? AND n=?", (c["id"], version))
                self._unheld(con, c)
                return {"pass": False, "why": done.get("why")}
            if good:
                con.execute("UPDATE cards_versions SET state='shown' WHERE card=? AND n=?", (c["id"], version))
                self._take_parts(con, c, v)
                c.update(shown=version, program=None, failed=None, fails=0, listed=1, covers=sorted(set(c["covers"]) | set(v["covers"])))
                c["about"] = c.get("about") or v["content"].get("about")
                msgs = self._msgs(con, c["id"])
                c["date"] = max([m["date"] for m in msgs if m["message"] in c["covers"]] or [c["date"]])
                if c.get("hold") and not self._unseen(msgs, c):      # a wait kept until this version was shown
                    c.update(status="waiting", until=c["hold"]["until"], whose=c["hold"]["whose"], hold=None)
                c["find"] = " ".join([*(str(m["who"]) for m in msgs), v["content"]["title"], *v["content"]["what"]]).lower()
                rebuilt = c.pop("rebuilding", None)
                held = c.pop("held_reply", None)
                self._settle(con, c)
                self._add(con, c["id"], "version shown", version=version)
                if held:                                              # row 303: the reply that speaks of this version shows with it, never before
                    self._reply(con, c, _no_preview(held["words"], v["content"]), [], held.get("sub"))
                self._used(con, c, v["content"])
            elif v["fixes"] < FIXES:
                con.execute("UPDATE cards_versions SET state='sent back' WHERE card=? AND n=?", (c["id"], version))
                self._add(con, c["id"], "check", None, words, version=version)
                next_turn = self._turn(con, c["id"], "fix", yours=bool(v["yours"]), fixes=v["fixes"] + 1, message=f"Version {version} did not pass. Put every fault right and hand the card in again. Its words had been edited by the writing guide first, so a fault may quote the edited ones.\n\n{words}")
            else:
                con.execute("UPDATE cards_versions SET state='not passed' WHERE card=? AND n=?", (c["id"], version))
                self._add(con, c["id"], "check", None, words, version=version)
                failed = "It did not pass its check, after two tries to put it right."
                self._unheld(con, c)
        if good:
            if self._drafts_of(card):
                with self._db.write() as con:
                    self._bump(con, "Drafts")
            self._show(card)
            if rebuilt:
                self._count(card, "rebuilt")                          # decision 103
                self._rebuild_next()                                  # a card written again after an update alerts nobody
            else:
                line(self.desk, "notify.consider", lambda: self.desk.notify.consider(card=self._shape_of(card)))
        elif failed:
            self.failed(card=card, why=failed)
        elif next_turn:
            self._send(next_turn)
        return {"pass": good, "why": "" if good else words}

    def _unheld(self, con, c):
        """Row 303: a reply held for a version that is never shown goes in now, with a line saying the card did not change."""
        held = c.pop("held_reply", None)
        if held:
            self._reply(con, c, held["words"], [], held.get("sub"))
            self._add(con, c["id"], "failed", "card", "The card itself was not changed: its new version could not be shown.", sub=held.get("sub"))
            self._put(con, c)

    def _turn_ended(self, card, done, turn):
        """A turn that had to hand in the card has ended. One that did not is a failed one, so no message waits without a card."""
        drafts, missed = self._drafts_of(card), False
        with self._db.write() as con:
            t, c = self._took(con, turn, done), self._get(con, card)
            if t is None or c is None or c["status"] == "closed":
                return {"pass": True, "why": ""}
            self._reply(con, c, "", drafts)
            self._put(con, c)
            v = self._version(con, c["id"])
            need = set(t["data"].get("messages") or []) - set(c["covers"])
            missed = bool(done.get("ok")) and (v is None or bool(need - set(v["covers"])) or (t["kind"] == "fix" and v["state"] == "sent back") or
                                               (t["kind"] == "rebuild" and v["n"] <= t["data"].get("start", 0)))
        if missed:
            self.failed(card=card, why="Its helper ended without handing in the card.")
        else:
            self._show(card)
        return {"pass": not missed, "why": ""}

    def _to_check(self, c, v):
        links, known = [], self._found_before(c) if c.get("rebuilding") else None
        for b in v["content"]["background"]:
            for s in _list(b["source"]):
                if known is not None:                                 # written again after an update: only what it already held counts, nothing is searched
                    links.append({"words": b["words"], "found": isinstance(s, dict) and _bare(s.get("message_id")) in known})
                    continue
                got = line(self.desk, "index.search", lambda: self.desk.index.search(message_id=s.get("message_id"))) if isinstance(s, dict) and s.get("message_id") else None  # noqa: B023
                links.append({"words": b["words"], "found": bool((got or {}).get("headers"))})
            if not b["source"]:
                links.append({"words": b["words"], "found": False, "why": "it names no source"})
        with self._db.read() as con:
            said = [r["words"] for r in con.execute("SELECT words FROM cards_history WHERE card=? AND who='you' ORDER BY id", (c["id"],))]
            if c.get("old_card"):
                said += ["On the card before this one: " + r["words"] for r in con.execute("SELECT words FROM cards_history WHERE card=? AND who='you' ORDER BY id", (int(c["old_card"]),))]
        rows = self.desk.store.get(ids=v["covers"]) if v["covers"] else []
        card = {**{k: x for k, x in v["content"].items() if k != "subs"}, "sub_cards": v["content"].get("subs") or [],
                "parts already on the card": [{k: s[k] for k in ("sub_card", "name", "question", "state")} for s in c.get("subs") or []]}
        out = {"card": card, "messages": [self._mail(m) for m in rows or []], "links": links, "already settled": said}
        if c.get("matter"):                                           # a card the program raised: its matter, for the check's test 14 (decision 189)
            out["matter"] = c["matter"]
        return out

    # ------------------------------------------------------------------------------------------------------- presses
    def _pressed(self, con, c, saved, press, how="", sub=None):
        """Your press in the record and the log, in the page's own words."""
        all_ = self._buttons(con, c, sub)
        n = next((k for k, b in enumerate(all_, 1) if b["button"] == saved["button"]), 0)
        words = f"{saved['face']}." if sub else f"Do option {n}: {saved['face']}" + (f", {how}." if how else f". {saved['hover']}")
        self._add(con, c["id"], "press", "you", words, button=saved, press=(press or {}).get("id"), sub=sub)

    def _buttons(self, con, c, sub=None):
        if sub is not None:
            return [self._tagged(b, part=True) for b in (self._part(c, sub) or {}).get("buttons") or []]
        x = self._content(con, c)
        own = list((x.get("buttons") if x else self._std("got", "hide", "spam", "remind")) or [])             # Being written: you can still put it away
        if c.get("subs"):                                             # above them only what is about the whole card, and Got it when it has something to do
            done = c.get("asked") or c.get("news") or all(s["state"] == "closed" for s in c["subs"])
            own = [b for b in own if b.get("name") in ABOVE and b["name"] != "got"] + (self._std("got") if done else [])
        return self._worded(own, c.get("channel"))                                                    # a waiting rule's Yes and No are in its rule_asks sub-card only (note 31)

    def _rule_vote(self, card, saved, press):
        if self._has("rules") and (saved.get("kind") == "standard" or saved.get("follows") or saved.get("against")):
            line(self.desk, "rules.answered", lambda: self.desk.rules.answered(card=str(card), button=saved, press=press))

    def standard(self, card, button, press=None, sub_card=None, choice=None):
        """A standard button: the program does it, the same way every time.
        Takes: card, button (got, hide, spam, unsub, remind, wait, draft, cal, rule; on a sub-card also put_cal, move_cal, off_cal, accept, maybe, decline,
        outlook), sub_card, choice (hide and spam {by: "address"} or {by: "subject", words}; remind {until}; wait {until, whose}; cal and put_cal {event,
        calendar}), press.  Gives: {"done": True, "undo"} / {"done": False, "why"} / {"choose": {words, sender}} / {"queued": job} / {"drafted": id} /
        {"form": {event, calendars, calendar, repeat_words, only_this_date}}."""
        if sub_card is not None:
            return self._part_button(card, str(sub_card), button, press, choice if isinstance(choice, dict) else {})
        if button not in STD:
            return {"done": False, "why": "That button is on a part of a card only."}
        choice = choice if isinstance(choice, dict) else {}
        with self._db.read() as con:
            c = self._get(con, card)
            if c is None:
                return {"done": False, "why": "There is no such card."}
            saved = next((b for b in self._buttons(con, c) if b.get("name") == button), self._std(button, channel=c.get("channel"))[0])
            msgs = self._msgs(con, c["id"])
        if c["status"] == "closed":
            return {"done": True, "undo": None} if button == "got" else {"done": False, "why": "This card is closed."}
        if c.get("subs") and button not in ABOVE:
            return {"done": False, "why": "That button is on the parts of this card."}
        if button == "cal":
            return self._calendar(c, None, saved, press, choice)
        if button == "got":
            with self._db.write() as con:
                self._pressed(con, c, saved, press)
                c = self._get(con, card)
                stays = False
                if c.get("subs"):                                     # you have seen the new message or the answer
                    c.update(asked=False, news=False)
                    stays = not self._settle(con, c, his_got=True)
            self._rule_vote(card, saved, press)
            if stays:
                self._show(card)
                return {"done": True, "undo": None}
            got = self.close(card=card, reason=saved.get("face") or "Got it", evidence="your press", press=press or {"id": None})
            return {"done": bool(got["closed"]), "undo": None, "why": got.get("why")}
        if button in ("draft", "rule"):
            return self._ask(c, saved, press, {"pressed": STD[button][0], "do": "Write the reply as a draft." if button == "draft" else "Propose the rule. The owner's own Make a rule press asked for it."})
        if button in ("remind", "wait"):
            until = choice.get("until") or (_working_days(2) if button == "wait" else (dt.date.today() + dt.timedelta(days=1)).isoformat())
            whose = None
            if button == "wait":
                whose = _s(choice.get("whose"), 200) or c.get("whose") or _name(next((m["who"] for m in reversed(msgs) if m["kind"] == "in"), "")) or c["sender"].removeprefix("You to ")
            got = self.wait(card=card, until=until, whose=whose)
            if not (got.get("waiting") or got.get("kept")):
                return {"done": False, "why": got.get("why")}
            with self._db.write() as con:
                self._pressed(con, c, saved, press)
            self._rule_vote(card, saved, press)
            return {"done": True, "undo": None, "until": got.get("until"), "whose": got.get("whose")}
        if button == "unsub":
            return self._unsubscribe(c, saved, press, msgs)
        return self._hide(c, saved, press, msgs, choice)

    def _part_button(self, card, sub, button, press, choice):
        """A standard button on a sub-card: it is about that one only."""
        with self._db.read() as con:
            c = self._get(con, card)
            s = self._part(c, sub) if c else None
        if s is None or c["status"] == "closed":
            return {"done": False, "why": "This card is closed." if c and s else NO_PART}
        saved = next((b for b in s["buttons"] if b.get("name") == button), None)
        if saved is None:
            return {"done": False, "why": "The card has changed since, and that button is not on it any more. Look again."}
        if button == "got":
            with self._db.write() as con:
                self._pressed(con, c, saved, press, sub=sub)
            got = self.sub_close(card=card, sub_card=sub, reason="Got it", evidence="your press", press=press or {"id": None})
            return {"done": bool(got["closed"]), "undo": None, "why": got.get("why")}
        if button in ("remind", "wait"):
            until = choice.get("until") or (_working_days(2) if button == "wait" else (dt.date.today() + dt.timedelta(days=1)).isoformat())
            whose = (_s(choice.get("whose"), 200) or s.get("whose") or c["sender"].removeprefix("You to ")) if button == "wait" else None
            got = self.wait(card=card, sub_card=sub, until=until, whose=whose)
            if not got.get("waiting"):
                return {"done": False, "why": got.get("why")}
            with self._db.write() as con:
                self._pressed(con, c, saved, press, sub=sub)
            return {"done": True, "undo": None, "until": until, "whose": whose}
        if button == "draft":
            return self._ask(c, saved, press, {"pressed": "Draft a reply", "do": "Write the reply as a draft."}, sub=sub)
        if button == "outlook":
            link = (c.get("invite") or {}).get("link")
            line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"open_link": link, "card": str(card)}))
            return {"done": True, "undo": None, "link": link}
        if button in ANSWERED:
            return self._answer_invite(c, s, saved, press)
        return self._calendar(c, s, saved, press, choice)

    def _answer_invite(self, c, s, saved, press):
        """Accept, Maybe, Decline: the answer is a draft, and your Send sends it."""
        inv = c.get("invite") or {}
        self._drop_drafts(c["id"], s["sub_card"], "invite_answer")
        got = self.desk.gate.draft(draft={"kind": "invite_answer", "mailbox": inv.get("mailbox"), "answer": saved["name"], "card": str(c["id"]), "sub_card": s["sub_card"],
                                          "then": "close", "answers": {k: inv.get(k) for k in ("mailbox", "message_id", "date")}, "source": "card"}) or {}
        if not got.get("drafted"):
            return {"done": False, "why": got.get("why") or "The answer could not be written."}
        with self._db.write() as con:
            c = self._get(con, c["id"])
            self._pressed(con, c, saved, press, sub=s["sub_card"])
            self._reply(con, c, "Here is the answer. Nothing goes until you press Send. Editing changes its words only, not the answer itself.",
                        [(got["drafted"], s["sub_card"], "invite_answer")], s["sub_card"])
            self._put(con, c)
        self._show(c["id"])
        return {"drafted": got["drafted"]}

    def _calendar(self, c, s, saved, press, choice):
        """Add to calendar and the like: the form, then your confirm saves it through the gate; Move and Take off act on the event saved from here."""
        what, name, card, sub = s or c, saved["name"], str(c["id"]), s["sub_card"] if s else None
        inv = c.get("invite") if s and s["name"] == "Calendar" else None
        with self._db.read() as con:
            ev = dict((s or {}).get("event") or ({} if s else c.get("event") or self._content(con, c).get("event")) or {})
        fields = {"title": ev.get("title") or c["title"], "start": ev.get("start"), "end": ev.get("end"), "all_day": bool(ev.get("all_day")), "place": ev.get("place") or "",
                  "repeat": ev.get("repeat")}

        def act(kind, item, **more):
            return self.desk.gate.act(action={"type": kind, "items": [item], "card": card, **more},
                                      authority={"by": "press", "press": {"id": (press or {}).get("id"), "type": kind, "items": [item]}, "card": card}) or {}
        if name in ("move_cal", "off_cal"):
            if not what.get("event_id"):
                return {"done": False, "why": "The assistant has not saved this event."}
            more = {"calendar": what["calendar"], "event_id": what["event_id"], "base": what["base"], **({"occurrence": inv["occurrence"]} if inv and inv["occurrence"] else {})}
            if name == "move_cal":
                got = act("event_change", what["event_id"], event={"title": fields["title"], "start": fields["start"], "end": fields["end"], "all_day": fields["all_day"],
                                                                   "location": fields["place"]}, **more)
            else:
                got = act("event_remove", what["event_id"], **more)
            why = got.get("why") or "It did not work."
            return self._on_calendar(c, s, saved, press, got, "Moved to the new time" if name == "move_cal" else "Taken off your calendar", name == "move_cal") \
                if got.get("done") else {"done": False, "why": why}
        cals = [k for k in (line(self.desk, "cal.calendars", lambda: self.desk.cal.calendars()) or {}).get("calendars") or [] if k.get("writable")]
        mine = line(self.desk, "settings.get", lambda: self.desk.settings.get("new_event_calendar"))
        seq = inv["sequence"] if inv else 0
        form = {"form": {"event": {**fields, "sequence": seq}, "calendars": cals, "calendar": mine if any(k["id"] == mine for k in cals) else None,
                         "repeat_words": inv["repeat_words"] if inv else None, "only_this_date": bool(inv and inv["method"] == "LINK") or bool(not inv and fields["repeat"])}}
        new = choice.get("event") if isinstance(choice.get("event"), dict) else None
        if new is None:
            return form
        if new.get("sequence", seq) != seq:
            return {"done": False, "why": "The invite changed meanwhile. Press the button again for the new one.", **form}
        if not any(k["id"] == choice.get("calendar") for k in cals):
            return {"done": False, "why": "Pick a calendar you can write to."}
        same = inv and inv["ics"] and all((new.get(k) or None) == (fields[k] or None) for k in ("title", "start", "end", "all_day", "place"))
        if inv and inv["repeat_words"] and not same:
            return {"done": False, "why": "A repeating invite is saved as it came. Save it unchanged, then change it on your calendar."}
        with self._db.write() as con:                                 # its id is kept before the save, so a repeat after a stop never makes a second event
            now = self._get(con, c["id"])
            keep = self._part(now, sub) if sub else now
            eid = inv["uid"] if same else keep.get("new_id") or str(uuid.uuid4())
            if not same:
                keep["new_id"] = eid
            self._put(con, now)
        got = act("event_add", eid, calendar=choice["calendar"], event={"id": eid, "title": _s(new.get("title"), 300), "start": new.get("start"), "end": new.get("end"),
                                                                        "all_day": bool(new.get("all_day")), "location": _s(new.get("place"))}, **({"ics": inv["ics"]} if same else {}))
        if not got.get("done"):
            return {"done": False, "why": got.get("why") or got.get("ask") or "It was not saved."}
        got.setdefault("event_id", eid)
        cal = next(k for k in cals if k["id"] == choice["calendar"])
        day = _day(dt.datetime.fromtimestamp(new["start"] / 1000).isoformat()) if isinstance(new.get("start"), (int, float)) else ""
        return self._on_calendar(c, s, saved, press, got, f"On your {cal.get('name') or cal['id']} calendar" + (f", {day}" if day else ""), True, cal["id"])

    def _on_calendar(self, c, s, saved, press, got, said, there, calendar=None):
        sub = s["sub_card"] if s else None
        with self._db.write() as con:
            now = self._get(con, c["id"])
            keep = self._part(now, sub) if sub else now
            keep.update(saved=there, event_id=got.get("event_id") or keep.get("event_id"), base=got.get("base"), new_id=None, **({"calendar": calendar} if calendar else {}))
            self._put(con, now)
            self._pressed(con, now, saved, press, sub=sub)
            self._add(con, c["id"], "calendar", "card", got.get("line") or said, undo=got.get("undo"), sub=sub)
        if s:
            self.sub_close(card=c["id"], sub_card=sub, reason=said, evidence="your press", press=press or {"id": None})
        else:
            self._rule_vote(c["id"], saved, press)
            self.close(card=c["id"], reason=said, evidence="your press", press=press or {"id": None})
        return {"done": True, "undo": got.get("undo")}

    @staticmethod
    def _hide_by(msgs):
        """The card's last received message and the sender Hide these hides by (an address, or a number for a text): (message, sender) or (None, "")."""
        m = next((x for x in reversed(msgs) if x["kind"] == "in"), None)
        if m is None:
            return None, ""
        return m, email.utils.parseaddr(str(m["who"]))[1] if m["channel"] == "email" else str(m["who"])

    def _hide(self, c, saved, press, msgs, choice):
        m, sender = self._hide_by(msgs)
        if m is None:
            return {"done": False, "why": "There is no received message on this card to hide by."}
        by, said = choice.get("by"), channel_kind(m["channel"])
        if by == "kind":
            return self._hide_kind(c, saved, press, m, sender, choice)
        if by == "subject" and said != "email":                        # only an email has a subject; a text or an add-on's message is hidden by its sender
            return {"done": False, "why": f"A {CHANNEL_WORDS[said]['one']} has no subject to hide by. Use {CHANNEL_WORDS[said]['by']}."}
        if by not in ("address", "subject"):
            kind = ""
            if said == "email" and saved.get("name") == "hide":       # This kind is only under Hide these, and only for email
                with self._db.read() as con:
                    kind = _s(self._content(con, c).get("kind_of_mail"), 60)
            return {"choose": {"words": _subject(m["subject"]) if said == "email" else "", "sender": sender, "kind": kind}}
        if not self._has("sort"):
            return {"done": False, "why": "The hide list is not built yet."}
        got = self.desk.sort.add_hide(sender=sender, by=by, words=choice.get("words") if by == "subject" else None, why=saved["name"], message=m["message"],
                                      card=str(c["id"]), by_press=True) or {}
        if got.get("saved") in (None, False):
            return {"done": False, "why": got.get("why") or "It was not saved."}
        made = {}
        face = CHANNEL_WORDS[said]["by"] if by == "address" else "Subject"     # the fan's own choice on this card's channel, Hide these and Mark as spam alike (decision 194)
        if saved.get("name") == "hide" and self._has("rules"):     # a hide press's rule is in use at level 2 at once (decision 110)
            words = got.get("words") if by == "subject" else None
            made = line(self.desk, "rules.propose", lambda: self.desk.rules.propose(
                text={"name": f"Hide {words or sender}"[:80], "when": (f"mail from {sender} comes" + (f' with "{words}" in its subject' if words else "") if said == "email"
                                                                       else f"a {CHANNEL_WORDS[said]['one']} from {sender} comes"),
                      "do": "hide it", "because": "you pressed Hide these, " + face, "unless": "", "does": {"type": "hide"}},
                categories={"channel": m["channel"], "senders": [sender], "subjects": [{"name": words, "words": [words]}] if words else []},
                card=str(c["id"]), kind_press=True)) or {}
        with self._db.write() as con:
            self._pressed(con, c, saved, press, face)
        self._rule_vote(c["id"], saved, press)
        self.close(card=c["id"], reason=saved["face"], evidence="your press", press=press or {"id": None})
        return {"done": True, "undo": got["saved"], "sender": sender, "words": got.get("words"), **({"rule": made["rule"]} if made.get("received") else {})}

    def _hide_kind(self, c, saved, press, m, sender, choice):
        """Hide these, This kind (note 27, decisions 104, 105): his one press makes the rule, no wider than this sender, marked kind_press, in use at level
        2; once it is received the card closes as Hide these closes it. A clash or a failed check comes on a new card at the top."""
        if saved.get("name") != "hide":
            return {"done": False, "why": "This kind is only under Hide these."}
        if channel_kind(m["channel"]) != "email":
            w = CHANNEL_WORDS[channel_kind(m["channel"])]
            return {"done": False, "why": f"A {w['one']} has no kind to hide by. Use {w['by']}."}
        kind = _s(choice.get("words"), 60).strip()
        if not kind:
            return {"done": False, "why": "Say what kind of mail it is."}
        if not self._has("rules"):
            return {"done": False, "why": "Rules are not built yet."}
        got = self.desk.rules.propose(text={"name": f"Hide {kind}"[:80], "when": f"mail from {sender} is {kind}", "do": "hide it", "because": "you pressed Hide these, This kind",
                                            "unless": "", "does": {"type": "hide"}},
                                      categories={"channel": "email", "senders": [sender]}, card=str(c["id"]), kind_press=True) or {}
        if not got.get("received"):
            return {"done": False, "why": got.get("why") or "It was not saved."}
        with self._db.write() as con:
            self._pressed(con, c, saved, press, "This kind")
        self.close(card=c["id"], reason=saved["face"], evidence="your press", press=press or {"id": None})
        return {"done": True, "rule": got["rule"]}

    def _unsubscribe(self, c, saved, press, msgs):
        m = next((x for x in reversed(msgs) if x["unsub"]), None)
        rows = self.desk.store.get(ids=[m["message"]]) if m else None
        if not rows:
            return {"done": False, "why": "The message has no unsubscribe line."}
        if not (press or {}).get("id"):
            return {"done": False, "why": "It needs your press."}
        item = {"mailbox": rows[0]["mailbox"], "message_id": rows[0]["message_id"]}
        with self._db.write() as con:
            self._pressed(con, c, saved, press)
        got = self.desk.gate.unsubscribe(message={**item, "list_unsubscribe": rows[0]["list_unsubscribe"], "list_unsubscribe_post": rows[0]["list_unsubscribe_post"],
                                                  "card": str(c["id"])}, press={"id": press["id"], "type": "unsubscribe", "items": [item]}) or {}
        if got.get("done") is not True:
            why = got.get("why") or "It did not work."
            with self._db.write() as con:
                self._add(con, c["id"], "unsubscribe", "card", "Not unsubscribed: " + why + (f" {got['link']}" if got.get("link") else ""))
            self._show(c["id"])
            return {"done": False, "why": why, **({"link": got["link"]} if got.get("link") else {})}
        self._rule_vote(c["id"], saved, press)
        if not c.get("subs"):                                         # with sub-cards it does its work and leaves them
            self.close(card=c["id"], reason="Unsubscribe", evidence="your press", press=press)
        return {"done": True, "undo": None}

    def _asked(self, con, c, sub):
        """Your press or words: a closed or waiting sub-card opens; on the card itself it stays until you press Got it."""
        if sub:
            self._open_part(con, c, self._part(c, sub), "You pressed or typed there.")
        elif c.get("subs"):
            c["asked"] = True
        self._settle(con, c)

    def _ask(self, c, saved, press, message, yes=None, sub=None):
        """A press that its helper does: the card shows it is working."""
        with self._db.write() as con:
            for t in con.execute("SELECT * FROM cards_turns WHERE card=? AND kind='button' AND quiet=0", (c["id"],)).fetchall():
                d = json.loads(t["data"])
                if d.get("button") == saved["button"] and d.get("sub") == sub:
                    return {"queued": t["job"] if t["job"] is not None else f"turn {t['id']}"}                  # being worked on already
            c = self._get(con, c["id"])
            if c["status"] == "closed":
                return {"ok": False, "why": "This card is closed."}
            self._pressed(con, c, saved, press, sub=sub)
            self._asked(con, c, sub)
            turn = self._turn(con, c["id"], "button", yours=True, button=saved["button"], hear=bool(saved.get("hear_back")), yes=yes, message=message, sub=sub)
        self._show(c["id"], "working")
        self._rule_vote(c["id"], saved, press)
        return self._queued(turn)

    def press(self, card, button=None, press=None, sub_card=None, done=None, turn=None):
        """You pressed one of the card's own buttons.  Takes: card, button (its id), press. Internal: done, turn (the runner's answer).
        Gives: {"queued": job} or {"ok": False, "why"}; for a button of the desk's own question cards, what it did."""
        if done is not None:
            return self._answered(card, done, turn)
        if str(button or "").startswith("allow-"):
            return self._allow(card, str(button)[len("allow-"):], press)
        if str(button or "").startswith("deny-"):
            return self._deny(card, str(button)[len("deny-"):], press)
        sub = None if sub_card is None else str(sub_card)
        with self._db.read() as con:
            c = self._get(con, card)
            saved = next((b for b in self._buttons(con, c, sub) if b["button"] == str(button) and b["kind"] == "own"), None) if c else None
        if c is None or c["status"] == "closed":
            return {"ok": False, "why": "This card is closed." if c else "There is no such card."}
        if saved is None:
            return {"ok": False, "why": "The card has changed since, and that button is not on it any more. Look again."}
        if saved.get("does"):
            return self._does(c, saved, press)
        if saved["yes"] and not (press or {}).get("id"):
            return {"ok": False, "why": "It needs your press."}
        # the one-use yes: from the button saved on the card and the server's own press id, never from the request
        yes = {"id": press["id"], "type": saved["yes"]["type"], "items": saved["yes"]["items"]} if saved["yes"] else None
        if saved.get("closes_card") and sub is None:
            return self._closing(c, saved, press, yes)
        return self._ask(c, saved, press, {"pressed": saved["face"], "it_says": saved["hover"], "hears_back": saved["hear_back"]}, yes, sub)

    def _closing(self, c, saved, press, yes):
        """Row 265: a button tagged as closing. The card closes at the press, before any work; the press's work is a turn of kind closing, which the
        close leaves in line and which runs with nothing shown. The close's own after-work (the session's end) waits until it is answered. Its
        failure is a new card; the closed card does not come back."""
        with self._db.write() as con:
            for t in con.execute("SELECT data FROM cards_turns WHERE card=? AND kind='closing'", (c["id"],)).fetchall():
                if json.loads(t["data"]).get("button") == saved["button"]:
                    return {"ok": True, "repeat": True}                # pressed already: done once
            now = self._get(con, c["id"])
            if now["status"] == "closed":
                return {"ok": False, "why": "This card is closed."}
            self._pressed(con, now, saved, press)
            turn = self._turn(con, c["id"], "closing", yours=True, button=saved["button"], face=saved["face"], title=self._content(con, now).get("title") or now["title"],
                              yes=yes, message={"pressed": saved["face"], "it_says": saved["hover"], "closed": CLOSING})
            con.execute("UPDATE cards_turns SET quiet=1 WHERE id=?", (turn,))
        got = self.close(card=c["id"], reason=saved["face"], evidence="your press", press=press)
        if not got.get("closed"):
            with self._db.write() as con:
                con.execute("DELETE FROM cards_turns WHERE id=?", (turn,))
            return {"ok": False, "why": got.get("why") or "This card could not be closed."}
        self._rule_vote(c["id"], saved, press)
        return self._queued(turn)

    def _closed_work(self, card, t, done):
        """The answer of a closing press's work (row 265): nothing on the closed card; a failure is a new card in plain words. Then the close's own
        after-work, which waited for it, is done."""
        if not done.get("ok"):
            d = t["data"]
            self.open_note(content={"kind": "problem", "key": f"press-{card}-{t['id']}", "as_is": True, "title": f'"{d.get("face")}" was not done',
                                    "text": f'You pressed {d.get("face")} on the card "{d.get("title")}". That card closed at once, but what the button does was '
                                            f'not done: {_s(done.get("why"), 400) or "its helper stopped"}. The closed card is under Done; open it again to try once more.'})
        with self._db.read() as con:
            left = [r["id"] for r in con.execute("SELECT id FROM cards_turns WHERE card=? AND kind='after_close'", (int(str(card)),))]
        for n in left:
            self._send(n)

    def _allow(self, card, n, press):
        """His Allow on an action his Claude app's tool waits for (note 49): only on an open card, only for an action the gate lists as waiting
        there; writes his press and hands it to the runner. The card is never closed by it."""
        if not (press or {}).get("id"):
            return {"ok": False, "why": "It needs your press."}
        with self._db.read() as con:
            c = self._get(con, card)
        if c is None or c["status"] == "closed":
            return {"ok": False, "why": "This card is closed." if c else "There is no such card."}
        if not any(str(a["id"]) == n and a["state"] == "waiting" for a in self._app_actions(c["id"])):
            return {"ok": False, "why": "That action is not waiting for your Allow any more. Look again."}
        if not self._has("runner"):
            return {"ok": False, "why": "Allow is not built yet."}
        with self._db.write() as con:
            self._add(con, c["id"], "button", "you", "Allow", press=press.get("id"))
        return self.desk.runner.apprun(action=int(n), press=press)

    def _deny(self, card, n, press):
        """His Don't allow (row 254): the waiting action is dropped, never done; its own allow card closes, another card keeps a line."""
        if not (press or {}).get("id"):
            return {"ok": False, "why": "It needs your press."}
        with self._db.read() as con:
            c = self._get(con, card)
        if c is None or c["status"] == "closed":
            return {"ok": False, "why": "This card is closed." if c else "There is no such card."}
        got = self.desk.gate.app_close(action=int(n), why="not allowed") if self._has("gate") else {}
        if not (got or {}).get("dropped"):
            return {"ok": False, "why": "That action is not waiting for your Allow any more. Look again."}
        with self._db.write() as con:
            self._add(con, c["id"], "button", "you", "Don't allow", press=press.get("id"))
            self._add(con, c["id"], "button", "card", "Not allowed, so it was not done.")
        if c.get("note") == "allow" and not any(a.get("state") == "waiting" for a in self._app_actions(c["id"])):
            self.close(card=c["id"], reason="not allowed", evidence="your press on Don't allow", press=press)
        self._show(c["id"])
        return {"ok": True, "done": True, "undo": None}

    def _app_actions(self, card=None):
        """The gate's waiting and allowed actions of a card (or every one): the only gate call made inside a cards write."""
        if not self._has("gate"):
            return []
        try:
            got = self.desk.gate.app_waiting(card=None if card is None else str(card))
        except Exception:  # noqa: BLE001 - not built: no Allow shows
            return []
        return [a for a in (got or {}).get("actions") or [] if isinstance(a, dict)]

    def _does(self, c, saved, press):
        """A button the program made: it calls the one function saved with it, from this list."""
        d, a = self.desk, dict(saved["does"].get("args") or {})
        if saved["does"].get("call") == "rules.confirm":
            a["card"] = str(c["id"])
        calls = {"rules.confirm": lambda: d.rules.confirm(**a), "rules.check": lambda: d.rules.check(**a), "rules.set_level": lambda: d.rules.set_level(**a),
                 "rules.wrong": lambda: d.rules.wrong(**a), "main.reserved": lambda: d.main.reserved(allow=True, press=press, **a),
                 "changes.apply": lambda: d.changes.apply(**a), "changes.undo": lambda: d.changes.undo(**a), "setup.style": lambda: d.setup.style(**a),
                 "setup.retest": lambda: d.setup.retest(press=press, **a),"setup.update": lambda: d.setup.update(**a), "settings.set": lambda: d.settings.set(**a),
                 "gate.undo": lambda: d.gate.undo(**a), "runner.app_signin": lambda: d.runner.app_signin()}
        call = str(saved["does"].get("call"))
        if call not in calls or not self._has(call.split(".")[0]):
            return {"ok": False, "why": f"{saved['face']} is not built yet."}
        try:
            got = calls[call]()
        except Exception as e:  # noqa: BLE001 - the card stays, with its button
            return {"ok": False, "why": str(e) or type(e).__name__}
        got = got if isinstance(got, dict) else {}
        bad = got.get("ok") is False or got.get("not_built") or any(got.get(k) is False for k in ("saved", "allowed", "undone"))
        with self._db.write() as con:
            now = self._get(con, c["id"])
            if now["status"] != "closed":
                self._pressed(con, now, saved, press)
                if bad:
                    self._add(con, c["id"], "button", "card", got.get("why") or "That did not work.")
                elif call == "rules.confirm":
                    now["questions"] = [q for q in now["questions"] if str(q["rule"]) != str(a.get("rule"))]
                    self._put(con, now)
        if bad:
            return {"ok": False, "why": got.get("why") or "That did not work."}
        if call == "rules.confirm":
            self._close_asking(a.get("rule"))
        if saved.get("closes_card"):                                  # row 264: its tag says the answer finishes the card (a change's Approve does not)
            self.close(card=c["id"], reason="answered", evidence=f"your press on {saved['face']}")
        self._show(c["id"])
        return {"ok": True, "done": True, "undo": None}

    def say(self, card, words=None, sub_card=None, from_main=False, done=None, turn=None):
        """You typed on the card.  Takes: card, words. Internal: from_main (the main session's question), done, turn.
        Gives: {"queued": job} or {"ok": False, "why"}; the reply goes in the card's log."""
        if done is not None:
            return self._answered(card, done, turn)
        sub, words = None if sub_card is None else str(sub_card), _s(words, 50_000)
        if not words:
            return {"ok": False, "why": "There are no words."}
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None or c["status"] == "closed":
                return {"ok": False, "why": "This card is closed." if c else "There is no such card."}
            if sub and not self._part(c, sub):
                return {"ok": False, "why": NO_PART}
            self._add(con, c["id"], "words", "main" if from_main else "you", words, sub=sub)
            if not from_main:
                self._asked(con, c, sub)
            turn = self._turn(con, c["id"], "main_question" if from_main else "words", yours=not from_main, message=words, sub=sub)
        self._show(card, "working")
        return self._queued(turn)

    def _answered(self, card, done, turn):
        """What came of a press or of typed words, once."""
        drafts = self._drafts_of(card)
        on = line(self.desk, "settings.get", lambda: self.desk.settings.get("report_back"), default=False) is True
        with self._db.write() as con:
            t, c = self._took(con, turn, done), self._get(con, card)
            if t is None or c is None:
                return {"ok": True}
            words = _s(done.get("words"), 50_000) if done.get("ok") else ""
            if t["kind"] == "closing":                                # its card closed at the press: only its record (row 265)
                self._add(con, c["id"], "press done" if done.get("ok") else "press failed", None, words or _s(done.get("why")))
            elif c["status"] != "closed":
                sub = t["data"].get("sub")
                words = words if t["kind"] != "button" or on or t["data"].get("hear") else ""
                v = self._version(con, c["id"])
                if words and v is not None and v["state"] == "received" and v["n"] > (c.get("shown") or 0):
                    c["held_reply"] = {"words": words, "sub": sub, "version": v["n"]}      # row 303: shown only with the card it speaks of
                    words = ""
                self._reply(con, c, words, drafts, sub)
                if not done.get("ok"):
                    self._add(con, c["id"], "failed", "card", "That was not done: " + _s(done.get("why") or "its helper failed"), sub=sub)
                self._put(con, c)
        if t["kind"] == "closing":
            self._closed_work(card, t, done)
            return {"ok": bool(done.get("ok")), "words": words}
        if t["kind"] == "main_question":
            line(self.desk, "main.card_replied", lambda: self.desk.main.card_replied(card=str(card), answer=words or "No answer: " + _s(done.get("why"))))
        self._show(card, "reply")
        return {"ok": bool(done.get("ok")), "words": words}

    # -------------------------------------------------------------------------------------------------------- close
    def close(self, card, reason, evidence, press=None):
        """Closes only with a reason and evidence, then its session is deleted. A helper never closes a card with something you have not been shown.
        Takes: card, reason, evidence. Internal: press (your press closed it, which also drops the drafts waiting on it).
        Gives: {"closed": True} or {"closed": False, "why"}."""
        if not str(reason or "").strip() or not str(evidence or "").strip():
            return {"closed": False, "why": "a card closes only with a reason and evidence"}
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None:
                return {"closed": False, "why": "no such card"}
            if c["status"] == "closed":
                return {"closed": True}
            if c.get("subs") and not (reason in ("hidden", CHAT) or reason in (STD["hide"][0], STD["spam"][0]) and press is not None) and (
                    any(s["state"] != "closed" for s in c["subs"]) or c.get("asked") or c.get("news")):
                return {"closed": False, "why": "a card with parts closes when all of them are closed and nothing on the card itself waits for Got it"}
            for s in c.get("subs") or []:
                if s["state"] != "closed":
                    s.update(state="closed", line=str(reason), until=None, whose=None)
            msgs = self._msgs(con, c["id"])
            unseen = self._unseen(msgs, c)
            helper = press is None and reason not in PROGRAM and not c.get("note")
            if helper and (not c["listed"] or not (c.get("shown") or c.get("program")) or unseen):
                return {"closed": False, "why": "the owner has not been shown all of it; with nothing to do it is For you to know, with Got it"}
            handled = [m["message"] for m in msgs if m["kind"] == "desk" or m["message"] in c["covers"] or helper or reason == CHAT]
            back = [m["message"] for m in msgs if m["message"] not in handled]
            con.executemany("DELETE FROM cards_msgs WHERE card=? AND message=?", [(c["id"], i) for i in back])
            con.execute("DELETE FROM cards_turns WHERE card=? AND kind NOT IN ('after_close','closing')", (c["id"],))
            con.execute("UPDATE cards_versions SET state='dropped' WHERE card=? AND state='received'", (c["id"],))
            ask = [] if c.get("note") else c["questions"]
            turn = self._turn(con, c["id"], "after_close", handled=handled, back=back, drop=press is not None, questions=ask,
                              held=c.get("note") == "junk" and press is not None,
                              drop_check=c.get("rule") if press is not None and str(c["note_key"]).startswith("rule-check-") else None)
            c.update(status="closed", until=None, whose=None, hold=None, due=False, questions=[], closed={"reason": str(reason), "evidence": str(evidence), "time": _iso()})
            self._put(con, c)
            self._add(con, c["id"], "closed", None, f"{reason}. {evidence}", handed_back=back)
        self._show(card, "list")
        self._send(turn)
        if self._has("gate"):                                         # its Allow actions go to cards of their own (decision 56), outside the write
            line(self.desk, "gate.app_move", lambda: self.desk.gate.app_move(card=str(c["id"])))
        self._count(c["id"], None)                                    # a card closed while it waited to be written again leaves the countdown
        return {"closed": True}

    def sub_open(self, card=None, sub_card=None, draft=None, **more):
        """Opens a waiting or closed sub-card again. From the gate: draft=True (a draft that names no sub-card: the one its turn is about, or a new one;
        None on a card with no sub-cards); sub_card "Calendar" (an event was taken back).  Gives: {"sub_card": id} or {"sub_card": None, "why"}."""
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None or not c.get("subs"):
                return {"sub_card": None, "why": "this card has no parts"}
            if draft:
                about = [json.loads(t["data"]).get("sub") for t in con.execute("SELECT data FROM cards_turns WHERE card=? AND quiet=0 ORDER BY id", (c["id"],))]
                s = next((self._part(c, i) for i in about if i), None) or self._new_part(con, c, "Draft", "A draft waits for your Send.")
            else:
                s = self._part(c, sub_card) or (self._named(c, "Calendar") if sub_card == "Calendar" else None)
                if s is None:
                    return {"sub_card": None, "why": NO_PART}
            if sub_card == "Calendar" and s["event_id"]:              # the event was added and is taken back, or was taken off and is back
                s["saved"] = not s["saved"]
                s["buttons"] = self._part_std("off_cal", "got") if s["saved"] else self._part_std("cal", "remind", "got")
                s["question"] = "It is on your calendar." if s["saved"] else "It is not on your calendar."
                if not s["saved"]:
                    s["event_id"] = None
            self._open_part(con, c, s, "Opened again.")
            if c["status"] == "closed":
                if con.execute("SELECT 1 FROM cards WHERE status<>'closed' AND thread=? AND channel=?", (c["thread"], c["channel"])).fetchone():
                    return {"sub_card": None, "why": "its conversation has a newer card"}
                c["status"] = "open"
            self._settle(con, c)
        self._show(card)
        return {"sub_card": s["sub_card"]}

    def sub_close(self, card=None, sub_card=None, reason=None, evidence=None, answer=None, press=None):
        """Closes one sub-card, with its reason and evidence; when the last one closes, so does the card, unless something on the card itself waits for
        Got it.  Takes: card, sub_card, reason, evidence, answer (accept, maybe or decline, once sent). Internal: press (yours: drops the draft on it).
        Gives: {"closed": True, "card_status"} or {"closed": False, "why"}."""
        if not str(reason or "").strip() or not str(evidence or "").strip():
            return {"closed": False, "why": "a part closes only with a reason and evidence"}
        with self._db.write() as con:
            c = self._get(con, card)
            s = self._part(c, sub_card) if c else None
            if s is None:
                return {"closed": False, "why": NO_PART}
            if press is None and not answer and reason != "sent" and (not c["listed"] or self._unseen(self._msgs(con, c["id"]), c)):
                return {"closed": False, "why": "the owner has not been shown all of it"}
            said = f"{ANSWERED[answer]}, sent" if answer in ANSWERED else "Sent" if reason == "sent" else _s(reason, 300)
            s.update(state="closed", line=said + ("" if said.startswith("On your") else f", {_day(dt.date.today().isoformat())}"), until=None, whose=None, answer=answer or s["answer"])
            self._add(con, c["id"], "part closed", None, f"{reason}. {evidence}", sub=s["sub_card"])
            cal = self._named(c, "Calendar") if answer == "decline" else None
            if cal and cal["saved"]:
                self._open_part(con, c, cal, "You declined.")
                cal.update(question="You declined, but it is on your calendar.", buttons=self._part_std("off_cal", "got"))
            elif cal and cal["state"] != "closed":
                cal.update(state="closed", line="You declined", until=None, whose=None)
            last, status = self._settle(con, c), c["status"]
        if press is not None:
            self._drop_drafts(card, s["sub_card"])
        if last:
            got = self.close(card=card, reason=str(reason) if press is None else "Every part is closed", evidence=evidence, press=press)
            status = "closed" if got["closed"] else "open"
        self._show(card)
        return {"closed": True, "card_status": status}

    # --------------------------------------------------------------------------------------------------------- wait
    def wait(self, card, sub_card=None, until=None, whose=None):
        """Parks a card until a date, or until someone's reply (then always with a date too: 2 working days unless told otherwise).
        Takes: card, until (a day or a time), whose.  Gives: {"waiting": True, "until", "whose"}; {"waiting": False, "why"}, with "kept": True when the
        date is kept but the card stays on the list until a message you have not seen is shown."""
        whose = _s(whose, 200) or None
        until = str(until).strip() if until else _working_days(2) if whose else ""
        when = _when(until)
        if when is None or (when.date() if len(until) <= 10 else when) <= (dt.date.today() if len(until) <= 10 else dt.datetime.now()):
            return {"waiting": False, "why": "a wait needs a day to come, or someone whose reply it waits for"}
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None or c["status"] == "closed":
                return {"waiting": False, "why": "this card is closed" if c else "no such card"}
            unseen = self._unseen(self._msgs(con, c["id"]), c)
            if whose and any(self._is_from(m["who"], whose) for m in unseen):
                return {"waiting": False, "why": f"{whose} has answered already; the card will show it"}
            said = (f"Waiting for {whose} until " if whose else "Back ") + _day(until)
            s = self._part(c, sub_card) if sub_card is not None else None
            if (s is None) != (not c.get("subs")):
                return {"waiting": False, "why": "each part of this card waits by itself; name one" if c.get("subs") else NO_PART}
            if s:
                s.update(state="waiting", until=until, whose=whose, line=said)
                self._add(con, c["id"], "wait", None, said, until=until, whose=whose, sub=s["sub_card"])
                self._settle(con, c)
        if s:
            self._show(card)
            return {"waiting": True, "until": until, "whose": whose}
        with self._db.write() as con:
            c = self._get(con, card)
            if unseen:
                c["hold"] = {"until": until, "whose": whose}
            else:
                c.update(status="waiting", until=until, whose=whose, due=False, hold=None)
            self._put(con, c)
            self._add(con, c["id"], "wait", None, said, until=until, whose=whose)
        self._show(card, "list")
        if unseen:
            return {"waiting": False, "kept": True, "until": until, "whose": whose, "why": "a new message is on it; it waits once you have been shown that"}
        return {"waiting": True, "until": until, "whose": whose}

    def wake(self):
        """Brings back the cards that are due; also asks again for what a stop or a fault left unasked.  Takes: nothing.  Gives: {"woken": [card ids]}."""
        woken, turns, now = [], [], dt.datetime.now()
        with self._db.write() as con:
            for r in con.execute("SELECT id FROM cards WHERE status<>'closed' AND json_array_length(data,'$.subs')>0").fetchall():
                c = self._get(con, r["id"])
                due = [s for s in c["subs"] if s["state"] == "waiting" and (_when(s["until"]) or now) <= now]
                for s in due:
                    said = f"You waited for {s['whose']}, and no answer has come." if s["whose"] else "Its day has come."
                    self._open_part(con, c, s, said)
                    turns.append(self._turn(con, c["id"], "due", message=f"{s['name']}: {said}", sub=s["sub_card"]))
                if due:
                    c["due"] = True
                    self._settle(con, c)
                    woken.append(str(c["id"]))
            for r in con.execute("SELECT id, until FROM cards WHERE status='waiting' AND until IS NOT NULL AND coalesce(json_array_length(data,'$.subs'),0)=0").fetchall():
                when = _when(r["until"])
                if when is None or when > now:
                    continue
                c = self._get(con, r["id"])
                said = f"You waited for {c['whose']}, and no answer has come." if c.get("whose") else "Its day has come."
                c.update(status="open", until=None, whose=None, due=True)
                self._put(con, c)
                self._add(con, c["id"], "due", None, said)
                if not c.get("note"):
                    turns.append(self._turn(con, c["id"], "due", message=said))
                woken.append(str(c["id"]))
            turns += [r["id"] for r in con.execute("SELECT id FROM cards_turns WHERE job IS NULL ORDER BY id") if r["id"] not in turns]
            con.execute("DELETE FROM cards_done WHERE job < (SELECT MAX(job) FROM cards_done) - 5000")
        for card in woken:
            self._show(card, "list")
            line(self.desk, "notify.consider", lambda: self.desk.notify.consider(card=self._shape_of(card)))              # noqa: B023 - called at once
        for t in turns:
            self._send(t)
        self._rebuild_next()
        return {"woken": woken}

    # ------------------------------------------------------------------------------------------------------- reopen
    def reopen(self, card, words=None, only_if_closed=False):
        """A closed card opened again: a new helper reads the record. When its thread has an open or waiting card, that one opens instead.
        Takes: card, words (what you typed). Internal: only_if_closed.  Gives: {"card": id, "reopened": bool}."""
        with self._db.read() as con:
            left = [r["id"] for r in con.execute("SELECT id FROM cards_turns WHERE card=? AND kind='after_close'", (int(str(card)),))]
        for t in left:
            self._send(t)                                             # the close is finished first
        turn, words = None, _s(words, 50_000)
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None:
                return {"card": None, "reopened": False, "ok": False, "why": "There is no such card."}
            if c["status"] != "closed":
                other = c["id"]
                if only_if_closed:
                    return {"card": str(c["id"]), "reopened": False}
            else:
                r = con.execute("SELECT id FROM cards WHERE status<>'closed' AND ((thread=? AND channel=?) OR note_key=?)", (c["thread"], c["channel"], c["note_key"])).fetchone()
                other = r["id"] if r else None
                if r:
                    self._add(con, r["id"], "linked", None, f"You opened card {c['id']} of this conversation.", old_card=str(c["id"]))
            if other is None:
                for t in con.execute("SELECT * FROM cards_turns WHERE card=? AND kind='after_close'", (c["id"],)).fetchall():
                    con.execute("UPDATE cards_turns SET data=? WHERE id=?", (json.dumps({**json.loads(t["data"]), "reopened": True, "drop": False}), t["id"]))
                c.update(status="open", listed=1, due=False)
                self._put(con, c)
                self._add(con, c["id"], "reopened")
                if words:
                    self._add(con, c["id"], "words", "you", words)
                    turn = self._turn(con, c["id"], "words", yours=True, message=words)
                elif not c.get("note"):
                    turn = self._turn(con, c["id"], "reopen", yours=True, message="Carry on from the record.")
        if other is not None:
            if words:
                self.say(card=other, words=words)
            self._show(other, "open")
            return {"card": str(other), "reopened": False}
        self._show(card, "list")
        if turn:
            self._send(turn)
        return {"card": str(card), "reopened": True}

    # ------------------------------------------------------------------------------------------------------ rebuild
    def rebuild(self, version=None):
        """Decision 101: right after an update, every open and waiting card is written again by its own helper from what it was built out of, with
        nothing searched; only its wording and buttons change, and what you already did on it stays. Once per version, all at once through the runner
        (up to five at a time, as new cards are), in the background; a card whose new version fails keeps the one it had. Closed cards are left.
        Only when something that writes cards changed since the last rebuild (the card briefs or CARD_FORMAT), never for a version alone.
        Takes: version (the program's version as installed).  Gives: {"rebuilding": [card ids]}, empty when nothing that writes cards changed."""
        version, mark = str(version or ""), self._card_mark()
        with self._db.write() as con:
            r = con.execute("SELECT value FROM cards_state WHERE name='rebuilt_for'").fetchone()
            if r is not None and re.fullmatch(r"\d+(\.\d+)*", r["value"]):      # kept by a version before this rule: its cards are as written now
                con.execute("INSERT OR REPLACE INTO cards_state(name, value) VALUES('rebuilt_for',?)", (mark,))
                return {"rebuilding": []}
            if not version or (r is not None and r["value"] == mark):
                return {"rebuilding": []}
            ids = [str(x["id"]) for x in con.execute("SELECT id FROM cards WHERE status IN ('open','waiting') AND COALESCE(note_key,'')<>'rebuild-count' ORDER BY id").fetchall()
                   if self._shows(self._get(con, x["id"])) and not self._get(con, x["id"]).get("as_is")]
            con.executemany("INSERT OR REPLACE INTO cards_state(name, value) VALUES(?,?)", [("rebuilt_for", mark), ("rebuild_left", json.dumps(ids))])
            count = self._count_card(con, ids) if ids else None
        self.desk.log.info("version %s: %d cards to write again", version, len(ids))
        if count:
            self._show(count, "list")
        self._rebuild_next()
        return {"rebuilding": ids}

    @staticmethod
    def _card_mark():
        """What writes cards, as one mark: CARD_FORMAT, the card briefs' contents, and the card words kept in code (the standard buttons, the run
        messages, how a card's pieces are put together and checked). A brief that cannot be read counts as changed."""
        import inspect
        from assistant import runner
        h = hashlib.sha256(str(CARD_FORMAT).encode())
        def code(f):
            try:
                return inspect.getsource(f)
            except (OSError, TypeError):
                return f.__name__ + "|missing"
        for part in (repr(STD), repr(PART), repr(runner.KINDS), code(Cards._pieces), code(Cards._to_check), code(runner.Runner._brief),
                     code(runner.Runner._message)):
            h.update(part.replace("\r\n", "\n").encode())
        for name in CARD_BRIEFS:
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "briefs", name), "rb") as f:
                    h.update(name.encode() + b"|" + f.read().replace(b"\r\n", b"\n"))
            except OSError:
                h.update(name.encode() + b"|missing")
        return "cards-" + h.hexdigest()[:16]

    def _count_card(self, con, ids):
        """Decision 103: the one top card that counts down the cards written again after an update, in the program's own words; it is never shown
        by a helper, so it is never in a rebuild itself. A countdown still open from a rebuild before goes on with this one. Gives: its id."""
        r = con.execute("SELECT id FROM cards WHERE status<>'closed' AND note_key='rebuild-count'").fetchone()
        if r is None:
            data = {"about": None, "sender": "Your assistant", "date": _iso(), "title": "", "covers": [], "shown": 0, "fails": 0, "own_sent": False,
                    "questions": [], "due": False, "note": "summary", "program": None, "ticks": None, "lines": [], "rule": None, "addition": None,
                    "matter": None, "offered": [], "words": None, "top": 2}   # the countdown sits above every other top card
            n = con.execute("INSERT INTO cards(status, note_key, listed, made, find, data) VALUES('open','rebuild-count',1,?,?,?)",
                            (_iso(), "your assistant cards rebuilt after the update", json.dumps(data))).lastrowid
            self._add(con, n, "made", None, "the countdown of cards written again after the update")
        else:
            n = r["id"]
        state = {"card": n, "of": len(ids), "left": list(ids), "rebuilt": 0, "kept": 0}
        con.execute("INSERT OR REPLACE INTO cards_state(name, value) VALUES('rebuild_count',?)", (json.dumps(state),))
        self._count_words(con, state)
        return n

    def _count_words(self, con, state):
        """The countdown card's words: how many are left of how many, or at zero how many were rebuilt and how many kept their old version."""
        c = self._get(con, state["card"])
        if c is None or c["status"] == "closed":
            return
        left, of = len(state["left"]), state["of"]
        if left:
            title = f"Rebuilding your cards after the update: {left} of {of} left"
            what = ["The assistant was updated, so each open and waiting card is being written again with the new wording and buttons. What you did on them stays.",
                    f"{left} of {of} left."]
        else:
            title = f"Your cards are rebuilt after the update: {state['rebuilt']} rebuilt, {state['kept']} kept their old version"
            what = [f"{state['rebuilt']} rebuilt, {state['kept']} kept their old version, because writing them again did not work."
                    if state["kept"] else f"All {state['rebuilt']} rebuilt."]
        c.update(title=title, program={"tag": "fyi", "tag_words": "For you to know", "area": "Assistant", "title": title, "what": what, "background": [],
                                       "could_not_confirm": [], "buttons": [], "timing": "", "alert": False, "event": None})
        self._put(con, c)

    def _count(self, card, how):
        """One card written again after an update is shown (how "rebuilt") or kept its old version (how "kept"): the countdown card goes down by
        one, and at zero it says how many of each and closes itself (decision 103)."""
        with self._db.write() as con:
            r = con.execute("SELECT value FROM cards_state WHERE name='rebuild_count'").fetchone()
            state = json.loads(r["value"]) if r else None
            if not state or str(card) not in state["left"]:
                return
            state["left"].remove(str(card))
            if how:                                                    # None: the card was closed, counted as neither
                state[how] += 1
            con.execute("UPDATE cards_state SET value=? WHERE name='rebuild_count'", (json.dumps(state),))
            self._count_words(con, state)
        if state["left"]:
            self._show(state["card"])
        else:
            self.close(card=state["card"], reason="done", evidence=f"{state['rebuilt']} rebuilt, {state['kept']} kept their old version")

    @staticmethod
    def _shows(c):
        """Does the card show something to write again: a helper's version, or the program's own words (a program-made or failed card)?"""
        return bool(c and (c.get("shown") or c.get("program")))

    def _rebuild_next(self):
        """Every card left to write again after an update, handed to the runner together; the runner runs them as it runs new cards, up to five at
        once, one turn at a time per card (decision 101). Later calls (a card's version shown, failed and kept, cards.wake) find nothing left."""
        turns = []
        with self._db.write() as con:
            r = con.execute("SELECT value FROM cards_state WHERE name='rebuild_left'").fetchone()
            left = json.loads(r["value"]) if r else []
            if not left:
                return None
            for card in left:
                c = self._get(con, card)
                if c is None or c["status"] == "closed" or not self._shows(c) or c.get("rebuilding"):
                    continue
                c["rebuilding"] = True
                self._put(con, c)
                self._add(con, c["id"], "rebuild")
                turns.append(self._turn(con, c["id"], "rebuild", yours=False, messages=[], start=(self._version(con, c["id"]) or {"n": 0})["n"], message=REBUILD))
            con.execute("UPDATE cards_state SET value=? WHERE name='rebuild_left'", (json.dumps([]),))
        for turn in turns:
            self._send(turn)
        return None

    def _found_before(self, c):
        """The messages a card was built out of: its own, and every source its shown version's background named."""
        with self._db.read() as con:
            known = {_bare(m["message_id"]) for m in self._msgs(con, c["id"]) if m["message_id"]}
            v = self._version(con, c["id"], c["shown"]) if c.get("shown") else None
        for b in (v or {"content": {}})["content"].get("background") or []:
            known |= {_bare(s.get("message_id")) for s in _list(b.get("source")) if isinstance(s, dict) and s.get("message_id")}
        return known

    # ------------------------------------------------------------------------------------------------ failed, retry
    def failed(self, card, why):
        """A card whose helper failed: it shows the messages themselves, says what failed and offers Try again; after the second time only its own chat.
        Takes: card, why.  Gives: {"card": id, "try_again": bool}."""
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None or c["status"] == "closed":
                return {"card": str(card), "try_again": False}
            kept = bool(c.pop("rebuilding", None))
            if kept:                                                  # written again after an update: it keeps the version it had
                self._put(con, c)
                self._add(con, c["id"], "rebuild failed", None, _s(why, 1000))
        if kept:
            self.desk.log.warning("card %s keeps its version: writing it again after the update failed: %s", card, _s(why, 300))
            self._count(card, "kept")                                 # decision 103
            self._rebuild_next()
            return {"card": str(card), "try_again": False, "kept": True}
        with self._db.write() as con:
            c = self._get(con, card)
            if c["status"] == "closed":
                return {"card": str(card), "try_again": False}
            msgs = self._msgs(con, c["id"])
            new = [m for m in msgs if m["message"] not in c["covers"] or not self._content(con, c)]
            x = self._content(con, c) or {"tag": "", "tag_words": "Not written", "area": "", "title": c["title"], "what": [], "background": [], "could_not_confirm": [],
                                          "buttons": self._std(*(["got", "remind"] if c.get("own_sent") else ["got", "hide", "spam", "remind"]), channel=c.get("channel")), "timing": "", "alert": False, "event": None}
            x = {**x, "background": list(x["background"]) + [{"date": m["date"], "words": f"{_name(m['who'])}: {m['subject'] or 'a message'}", "source": {
                k: m[k] for k in ("mailbox", "message_id", "date", "channel")}} for m in new]}
            c["fails"] = c.get("fails", 0) + 1
            c.update(program=x, covers=[m["message"] for m in msgs], listed=1, failed={"why": _s(why, 1000) or "the helper failed", "try_again": c["fails"] < 2}, hold=None)
            con.execute("UPDATE cards_turns SET quiet=1 WHERE card=? AND kind NOT IN ('check','after_close')", (c["id"],))          # not shown as working any more
            self._put(con, c)
            self._add(con, c["id"], "failed", None, _s(why, 1000))
        self._show(card, "list")
        return {"card": str(card), "try_again": c["failed"]["try_again"]}

    def retry(self, card):
        """Your Try again press on a failed card: its helper writes it again.  Takes: card.  Gives: {"queued": job} or {"ok": False, "why"}."""
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None or c["status"] == "closed" or not (c.get("failed") or {}).get("try_again"):
                return {"ok": False, "why": "There is nothing to try again on this card."}
            c["failed"]["try_again"] = False
            self._put(con, c)
            self._add(con, c["id"], "try again")
            turn = self._turn(con, c["id"], "again", yours=True, messages=[m["message"] for m in self._msgs(con, c["id"])],
                              message="What failed: " + c["failed"]["why"] + "\nAlso see to anything typed or pressed on this card that has no answer yet.")
        self._show(card, "working")
        return self._queued(turn)

    # ---------------------------------------------------------------------------------------------- note, open_note
    def note(self, card, line=None, sub_card=None, draft=None, message_id=None, undo=None, answer=None, rule=None):  # noqa: A002 - the callers' name
        """Adds to a card's history.  Takes: card, line; draft, message_id (what was sent from it), undo (an action log id), answer (an invite's); rule: that
        rule's question is taken off the card.  Gives: {"saved": True}."""
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None:
                return {"saved": False, "why": "no such card"}
            mid = _bare(message_id)
            if mid and mid in c.get("sent", []):
                return {"saved": True}                                # this send is noted already
            if mid:
                c["sent"] = c.get("sent", []) + [mid]
            if rule is not None:
                c["questions"] = [q for q in c["questions"] if str(q["rule"]) != str(rule)]
            self._put(con, c)
            if line:
                self._add(con, c["id"], "note", "card", line, sub=str(sub_card) if sub_card else None, undo=undo, about_draft=draft, message_id=mid or None, answer=answer, rule=rule)
        self._show(card)
        if rule is not None:
            self._close_asking(rule)
        return {"saved": True}

    def _close_asking(self, rule):
        """A rule is answered: the question cards of their own that ask the same are closed."""
        with self._db.read() as con:
            ids = [r["id"] for r in con.execute("SELECT id FROM cards WHERE status<>'closed' AND note_key=?", (f"rule-{rule}",))]
        for i in ids:
            self.close(card=i, reason="answered", evidence="your answer on this rule")

    def close_note(self, key, reason, evidence):
        """Closes every open card whose note key equals key, or, when key ends with ':', begins with it (so "addon" never closes "addon-version"),
        as the assistant's own close.  Takes: key, reason, evidence.  Gives: {"closed": how many}."""
        key = str(key or "")
        if not key:
            return {"closed": 0}
        with self._db.read() as con:
            rows = con.execute("SELECT id, note_key FROM cards WHERE status<>'closed' AND note_key IS NOT NULL").fetchall()
        ids = [r["id"] for r in rows if (r["note_key"].startswith(key) if key.endswith(":") else r["note_key"] == key)]
        return {"closed": sum(1 for i in ids if self.close(card=i, reason=reason, evidence=evidence).get("closed"))}

    def open_note(self, content):
        """A card with no message behind it: what the caller gives is the card's matter, and its helper writes the card (note 52). Takes: content {kind
        (problem, question, junk, summary, change, allow, app_send, addition), key (one card per key while it is open; the same key gives its helper a new
        turn), only_open (as_is only: change the open card of that key, never make one), title, text, draft, buttons [{face, hover, does {call, args}}] (offered actions), lines, ticks, rule, addition (the add-on that made
        it: its helper has every tool, as on any card), system (a problem with the system itself), task (the scheduled task whose run it is),
        listed (True: shown at once, Being written, as a problem is: the add-on card the Settings button opens), helper_note (more words for an add-on
        card's helper, never shown: a built add-on's plan on its Change card, row 267)}.  Gives: {"card": id}."""
        x = content or {}
        kind, key = str(x.get("kind") or "question"), _s(x.get("key"), 300) or None
        tag = NOTE_TAGS.get(kind, ("fyi", "For you to know"))
        lines = [one if isinstance(one, dict) else {"line": one} for one in _list(x.get("lines"))]
        # a caller's own button id stays the button's id through every redraw (row 271: the add-on card's approve and cancel never trade places)
        offered = [{"face": _s(b.get("face"), 80), "hover": _s(b.get("hover"), 400), "does": b["does"], **({"button": _s(b["button"], 40)} if b.get("button") else {})}
                   for b in _list(x.get("buttons")) if isinstance(b, dict) and b.get("face") and isinstance(b.get("does"), dict)]
        if x.get("rule") is not None and not offered and kind == "question":
            offered = [{"face": f, "hover": h, "does": {"call": "rules.confirm", "args": {"rule": x["rule"], "answer": a}}} for f, h, a in (
                ("Yes", "The rule is in use from now on.", "yes"), ("No", "The rule is not used. It stays in the Rule book as refused.", "no"))]
        title = _s(x.get("title"), 300) or tag[1]
        what = [w for w in _s(x.get("text"), 20_000).splitlines() if w.strip()] + [_s(one.get("line")) for one in lines]
        # decision 183, part 6: the views that fit what the program raises: a rule's card its rule, an Allow card the Allow lines, an add-on's card that
        # add-on's own view, and whatever the caller hands (an update card: the Updates view; decision 190)
        fit = ([{"kind": "rule", "rule": x["rule"]}] if x.get("rule") is not None else []) + ([{"kind": "allow"}] if kind in ("allow", "app_send") else []) + \
              ([{"kind": "addon", "addon": x["addition"]}] if kind == "addition" and x.get("addition") else []) + _list(x.get("views"))
        views = self._views([v for k, v in enumerate(fit) if v not in fit[:k]], program=True)
        if isinstance(views, str):
            raise ValueError(views)
        # the matter the helper writes the card from (note 52); offered actions are the only press calls, each named by its number
        matter = {"kind": kind, "key": key, "title": title, "text": _s(x.get("text"), 20_000), "lines": lines, "ticks": x.get("ticks"), "draft": x.get("draft"),
                  "rule": x.get("rule"), "offered": [{"offered": k + 1, **b} for k, b in enumerate(offered)], "views": views}
        # the program's own words: shown only on a card about the system itself, and only while no helper can run (decision 59), or as_is
        words = {"tag": tag[0], "tag_words": tag[1], "area": "Assistant", "title": title, "what": what or [title], "background": [],
                 "could_not_confirm": [], "buttons": self._own(offered) + self._std("got", "remind"), "timing": "", "alert": kind == "problem", "event": None,
                 "views": views}
        extra = {"ticks": x.get("ticks"), "lines": lines, "rule": x.get("rule"), "addition": x.get("addition"), "matter": matter, "offered": offered, "words": words,
                 "top": bool(x.get("top")), **({"task": _s(x["task"], 60)} if x.get("task") else {}),     # a scheduled task's run (row 235)
                 **({"owner": _s(x["owner"], 80)} if x.get("owner") else {}),     # the add-on or change it belongs to: closes with it (row 251)
                 **({"helper_note": _s(x["helper_note"], 20_000)} if x.get("helper_note") else {})}     # more for its helper, never shown (row 267)
        if x.get("as_is"):                                            # final words from the program (the What's new card): shown at once, no helper, not rebuilt
            close = [{**self._std("got")[0], "face": _s(x["close_face"], 80), "hover": _s(x.get("close_hover"), 400)}] if x.get("close_face") else []
            # close_face: a Got it under the caller's own words (the update card's Not now); an add-on's card never has the standard ones (row 257)
            words["buttons"] = (self._own(offered) + close) or ([] if kind == "change" else self._std("got"))
            extra.update(as_is=True, program=words)
            with self._db.write() as con:
                r = con.execute("SELECT id FROM cards WHERE status<>'closed' AND note_key=?", (key,)).fetchone() if key else None
                if r:
                    c = self._get(con, r["id"])
                    c.update(**extra, listed=1)
                    self._put(con, c)
            if r:
                self._show(c["id"])                                   # the page shows the new words at once (row 257)
                return {"card": c["id"]}
            with self._db.write() as con:
                if x.get("only_open"):                                # a change to a card that may have been closed: never a new card
                    return {"card": None}
                data = {"about": None, "sender": "Your assistant", "date": _iso(), "title": title, "covers": [], "shown": 0, "fails": 0, "own_sent": False, "questions": [],
                        "due": False, "note": kind, **extra}
                n = con.execute("INSERT INTO cards(status, note_key, listed, made, find, data) VALUES('open',?,1,?,?,?)",
                                (key, _iso(), f"your assistant {title}".lower(), dbx.safe(json.dumps(data, default=str)))).lastrowid
                self._add(con, n, "made", None, title)
            self._show(n, "list")
            return {"card": n}
        with self._db.write() as con:
            r = con.execute("SELECT id FROM cards WHERE status<>'closed' AND note_key=?", (key,)).fetchone() if key else None
            if r:                                                     # an update from the program: one new turn with the new matter
                c = self._get(con, r["id"])
                c.update(**extra)
                self._put(con, c)
                turn = self._turn(con, c["id"], "new_message", message={"matter": matter, "note": "The program has new matter for this card."}, messages=[])
            else:
                data = {"about": None, "sender": "Your assistant", "date": _iso(), "title": title, "covers": [], "shown": 0, "fails": 0, "own_sent": False, "questions": [],
                        "due": False, "note": kind, "program": None, **extra}
                n = con.execute("INSERT INTO cards(status, note_key, listed, made, find, data) VALUES('open',?,?,?,?,?)",   # a problem is listed at once, Being written
                                (key, int(kind == "problem" or x.get("listed") is True), _iso(), f"your assistant {title}".lower(), dbx.safe(json.dumps(data, default=str)))).lastrowid
                c = self._get(con, n)
                self._add(con, n, "made", None, title)
                turn = self._turn(con, n, "write", message={"matter": matter}, messages=[])
            if x.get("draft") is not None:
                self._reply(con, c, "", [(x["draft"], None, None)])
                self._put(con, c)
        job = self._note_turn(turn)
        if (job is None or self._held.pop(turn, None)) and kind == "problem" and (key in SYSTEM_KEYS or x.get("system") is True):
            with self._db.write() as con:                             # no helper can run: the system's own problem shows in the program's words
                c = self._get(con, c["id"])
                if not c.get("shown"):
                    c.update(program=words, listed=1)
                    self._put(con, c)
            if not r:
                line(self.desk, "notify.consider", lambda: self.desk.notify.consider(card=self._shape_of(c["id"])))
        self._show(c["id"], "list")
        return {"card": str(c["id"])}

    # ------------------------------------------------------------------------------------------ the format library, a card's own interface
    @staticmethod
    def _seed(con):
        con.executemany("INSERT OR IGNORE INTO cards_formats(name, says, builtin, added, used) VALUES(?,?,1,'built in',0)", BUILT_IN)

    def _bump(self, con, *names):
        self._seed(con)
        for n in names:
            con.execute("UPDATE cards_formats SET used=used+1 WHERE name=?", (n,))

    def _used(self, con, c, x):
        """Decision 188: a version shown counts once for each format it uses."""
        names = ["Card rows"] + (["Sub-cards"] if x.get("subs") else []) + (["Invite: Calendar and Reply"] if c.get("invite") else [])
        names += ["Rule drawing"] if any(v["kind"] == "rule" for v in x.get("views") or []) or c.get("rule") is not None else []
        names += ["Allow lines"] if c.get("note") in ("allow", "app_send") else []
        names += [x["interface"]["name"]] if (x.get("interface") or {}).get("format") else []
        self._bump(con, *names)

    def formats(self, remove=None, full=False):
        """Decision 183, part 5: the format library. Its own formats, and each interface a card built that was used as its helper meant, with what it
        is for, when it was added and how often a shown card used it. Takes: remove (a saved interface's name: it leaves the library; a card that
        shows it keeps it; the built-in ones are the program's own drawing and stay), full (for a card's helper in clean-up: each saved one's markup
        and the name its use is handed back by, so it can be used again by its name). Gives: {"formats": [{name, says, builtin, added, used}]},
        or {"removed": bool, "why"}."""
        with self._db.write() as con:
            self._seed(con)
            if remove is not None:
                r = con.execute("SELECT builtin FROM cards_formats WHERE name=?", (_s(remove, 60),)).fetchone()
                if r is None or r["builtin"]:
                    return {"removed": False, "why": "That format is the assistant's own and stays." if r else "There is no such format."}
                con.execute("DELETE FROM cards_formats WHERE name=?", (_s(remove, 60),))
                return {"removed": True}
            rows = con.execute("SELECT * FROM cards_formats ORDER BY builtin DESC, added, name").fetchall()
        return {"formats": [{"name": r["name"], "says": r["says"], "builtin": bool(r["builtin"]), "added": r["added"], "used": r["used"],
                             **({"meant": r["meant"], "html": r["html"]} if full and not r["builtin"] else {})} for r in rows]}

    def interface_used(self, card, version, hand, input=None):  # noqa: A002 - the page's word
        """Decision 183, part 4: the user used the interface a card shows. Recorded on the card, with whether it was the use its helper meant (the
        hand-back's name is the one the helper gave its intended use); used as meant, it is saved to the format library under its name with its use
        line, once. Either way the input goes to the card's helper as its next turn, never as the user's own press or words: the frame's script
        could have sent it, so it carries no yes and closes or parks nothing by itself (decision 187). Takes: card, version (the one shown on the
        page), hand, input. Gives: {"queued": job, "saved": bool} or {"ok": False, "why"}."""
        hand, data = _s(hand, 40), input if isinstance(input, (dict, list, str, int, float, bool)) else None
        words = json.dumps(data, default=str)[:4000]
        with self._db.write() as con:
            c = self._get(con, card)
            if c is None or c["status"] == "closed":
                return {"ok": False, "why": "This card is closed." if c else "There is no such card."}
            x = self._content(con, c)
            iface = x.get("interface") if isinstance(x.get("interface"), dict) else None
            if iface is None or str(version) != str(c.get("shown")):
                return {"ok": False, "why": "This card shows no such interface now." if iface is None else "The card was written again; use it as shown now."}
            meant = bool(hand) and hand == iface["meant"]
            saved = False
            if meant:
                self._seed(con)
                saved = con.execute("INSERT OR IGNORE INTO cards_formats(name, says, builtin, added, used, meant, html) VALUES(?,?,0,?,1,?,?)",
                                    (iface["name"], iface["use"], _iso()[:10], iface["meant"], iface["html"])).rowcount == 1
            self._add(con, c["id"], "interface", None, None, version=version, hand=hand, input=data, as_meant=meant, saved=saved)
            message = (f"The user used this card's own interface, \"{iface['name']}\", which is meant to be used this way: {iface['use']}. "
                       f"It handed back {hand or 'nothing named'}" + (" (the use you meant)" if meant else " (not the use you meant)") +
                       f", with: {words}. Carry the matter forward from it. Anything that acts waits for the user's own press, Send or Allow.")
            turn = self._turn(con, c["id"], "words", yours=False, message=message)
        self._show(card, "working")
        return {**self._queued(turn), "saved": saved}

    def interface_act(self, card, version, tool, input=None, says=None):  # noqa: A002 - the page's word
        """Row 307: the card's own interface acts, under the gate: its exact call is kept by the gate as a waiting action on this card, whose Allow the
        assistant draws on the card, outside the interface; only the user's Allow there runs it, once. Takes: card, version (the one shown), tool (its
        full name), input (an object), says (one plain line). Gives: {"action"} or {"ok": False, "why"}."""
        with self._db.read() as con:
            c = self._get(con, card)
            x = self._content(con, c) if c else {}
        if c is None or c["status"] == "closed":
            return {"ok": False, "why": "This card is closed." if c else "There is no such card."}
        if not isinstance(x.get("interface"), dict) or str(version) != str(c.get("shown")):
            return {"ok": False, "why": "This card shows no such interface now."}
        if not isinstance(input, dict) or not str(tool or "").strip():
            return {"ok": False, "why": "An act names its tool and gives its input as an object."}
        m = re.fullmatch(r"mcp__(.+?)__.+", str(tool))
        got = line(self.desk, "gate.app_wait", lambda: self.desk.gate.app_wait(
            tool=str(tool), input=input, connector=m[1] if m else "", asker={"call": "cards.say", "args": {"card": str(card)}}, card=str(card),
            text=_s(says, 300) or "Do what this card's own form asks", kind=None, role="card", owner=c.get("owner"),
            files=os.path.join(self.desk.data_dir, "cards", str(c["id"]))), default={}) or {}      # row 310: a picked file is saved in the card's files
        if got.get("action") is None:
            return {"ok": False, "why": got.get("why") or "It could not be offered."}
        self._show(card)
        return {"action": got["action"]}

    # ----------------------------------------------------------------------------------------------------- add_file
    def add_file(self, card, source="email", mailbox=None, message_id=None, date=None, part=None, name=None, file=None):
        """Puts a file from an email, a text or this computer in the card's own files, where its helper may read it and a file view may show it;
        documents also as text.  Takes: card, source ("email": mailbox, message_id, date, part, name; "text": file, its id or name; "path": file,
        a full path on this computer that the door has let through, and name, what to call it on the card).
        Gives: {"file": path, "text": path or None, "name"} or {"ok": False, "why"}."""
        with self._db.read() as con:
            c = self._get(con, card)
        if c is None or c["status"] == "closed":
            return {"ok": False, "why": "this card is closed" if c else "no such card"}
        if source == "path":
            try:
                if os.path.getsize(str(file)) > 50_000_000:
                    return {"ok": False, "why": "that file is larger than 50 MB"}
                with open(str(file), "rb") as fh:
                    raw = fh.read()
            except (OSError, TypeError) as e:
                return {"ok": False, "why": f"that file could not be read ({type(e).__name__})"}
            f = {"name": str(name or "").strip() or os.path.basename(str(file)), "type": mimetypes.guess_type(str(file))[0],
                 "base64": base64.b64encode(raw).decode("ascii")}
        elif source == "text":
            got = None
            for m in reversed(self.desk.store.get(channel="text", thread=c["thread"].split(NOTE)[0]) or []) if c["thread"] else []:
                a = next((a for a in m["attachments"] if str(file) in (str(a["id"]), str(a["name"]))), None)
                if a:
                    got = self.desk.texts.file(text=m["id"], file=a["id"])
                    break
            if not (got or {}).get("ok"):
                return {"ok": False, "why": (got or {}).get("why") or "that file is not in this card's texts"}
            f = {"name": got["name"], "type": got.get("mime"), "base64": got["data_b64"]}
        else:
            f = self.desk.mailsvc.attachment(mailbox=mailbox, message_id=message_id, date=date, part=part, name=name) or {}
            if not f.get("base64"):
                return {"ok": False, "why": f.get("why") or "that file could not be read"}
        data = base64.b64decode(f["base64"])
        real = str(f.get("name") or name or "file")
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", dbx.safe(real)).strip(" .")[-120:] or "file"
        if re.match(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)", safe, re.I):
            safe = "_" + safe
        folder = os.path.join(self.desk.data_dir, "cards", str(c["id"]))
        os.makedirs(folder, exist_ok=True)
        stem, ext = os.path.splitext(safe)
        path, k = os.path.join(folder, safe), 1
        while os.path.exists(path):
            with open(path, "rb") as fh:
                if fh.read() == data:
                    break
            k += 1
            path = os.path.join(folder, f"{stem} ({k}){ext}")
        else:
            with open(path, "wb") as fh:
                fh.write(data)
        from assistant.tools import _as_text                               # the one place documents are turned to text
        words, text = _as_text({"name": real, "type": f.get("type"), "size": len(data), "base64": f["base64"]}).get("text"), None
        if words:
            text = path + ".txt"
            with open(text, "w", encoding="utf-8", errors="replace") as fh:
                fh.write(words)
        with self._db.write() as con:
            self._add(con, c["id"], "file", None, real, file=path)
        return {"file": path, "text": text, "name": real}

    # ------------------------------------------------------------------------------------------------------- record
    def record(self, card=None, query=None, for_card=None, role=None, page=None):
        """A card with its whole history, or a list of cards.  Takes: card; or query ({senders, domains, words, channel}, or plain words); or nothing: every
        open and waiting card and the newest 100 closed ones (page {"before": card id}: the 100 before that one). for_card, role: who asks.
        Gives: {"card", "history", "opened_days"}; {"cards": [card], "next"}."""
        if card is None and query in (None, "", {}):
            if role is None and page is None:
                with self._db.write() as con:                         # you have the page open today, which the junk card counts
                    for r in con.execute("SELECT id FROM cards WHERE status<>'closed' AND note_key='junk-offer'").fetchall():
                        c, today = self._get(con, r["id"]), dt.date.today().isoformat()
                        if today not in c.get("opened_days", []):
                            c["opened_days"] = c.get("opened_days", []) + [today]
                            self._put(con, c)
            acts, book = self._app_actions(), self._book()            # each read once per call (notes 49, 31)
            with self._db.read() as con:
                before = int((page or {}).get("before") or 1 << 60)
                closed = [r["id"] for r in con.execute("SELECT id FROM cards WHERE status='closed' AND listed=1 AND id<? ORDER BY id DESC LIMIT ?", (before, PAGE))]
                ids = [] if page else [r["id"] for r in con.execute("SELECT id FROM cards WHERE status<>'closed' AND listed=1")]
                cards = [self._record_shape(con, self._get(con, i), acts, book) for i in sorted(ids + ([] if role else closed), reverse=True)]
            return {"cards": cards, "next": str(closed[-1]) if len(closed) == PAGE else None}
        if card is None:
            return {"cards": self._past(query)}
        mine = role == "card" and str(for_card) == str(card)
        with self._db.read() as con:
            c = self._get(con, card)
            if c is None:
                return {"ok": False, "why": "There is no such card."}
            msgs = self._msgs(con, c["id"])
            hist = [{"time": r["time"], "kind": r["kind"], "who": r["who"], "words": r["words"], **json.loads(r["data"] or "{}")}
                    for r in con.execute("SELECT * FROM cards_history WHERE card=? ORDER BY id", (c["id"],))]
            vers = [{"version": r["n"], "state": r["state"], "time": r["time"], "card": json.loads(r["content"])}
                    for r in con.execute("SELECT * FROM cards_versions WHERE card=? ORDER BY n DESC LIMIT 3", (c["id"],))]
            shape = self._record_shape(con, c, self._app_actions(c["id"]), self._book())
        if role is None and c.get("due"):                             # the page asks because you opened it
            with self._db.write() as con:
                c = self._get(con, card)
                c["due"] = False
                self._put(con, c)
            shape["due"] = False
        out = {"card": shape, "history": hist, "opened_days": c.get("opened_days", []), "old_card": c.get("old_card"),
               **({"addition": c["addition"]} if c.get("addition") else {}),          # the add-on that made it (act attach checks it)
               **({"task": c["task"]} if c.get("task") else {})}                       # the scheduled task whose run it is (row 235)
        if mine:
            rows = self.desk.store.get(ids=[m["message"] for m in msgs]) if msgs else []
            seen = bool(c["listed"] and (c.get("shown") or c.get("program"))) and not self._unseen(msgs, c)
            out.update(messages=[self._mail(m) for m in rows or []], last_versions=vers,
                       seen={"shown": seen, "not_shown": [] if seen else [s["sub_card"] for s in c.get("subs") or []]})
        return out

    def _past(self, query):
        q = query if isinstance(query, dict) else {"words": query}
        senders = [str(s).lower() for s in _list(q.get("senders") or q.get("sender"))]
        senders += ["@" + str(d).lower().lstrip("@") for d in _list(q.get("domains") or q.get("domain"))]
        words = " ".join(str(w) for w in _list(q.get("words"))).lower().split()
        out = []
        with self._db.read() as con:
            for r in con.execute("SELECT id, channel, find FROM cards ORDER BY id DESC").fetchall():
                if q.get("channel") and r["channel"] != q["channel"]:
                    continue
                who = " ".join(str(m["who"]).lower() for m in self._msgs(con, r["id"])) if senders or words else ""
                if (senders and not any(s in who for s in senders)) or not all(w in f"{r['find']} {who}" for w in words):
                    continue
                out.append(self._shape(con, self._get(con, r["id"])))
                if len(out) >= PAGE:
                    break
        return out

    def _priority(self, msgs):
        """Is an email or a text on this card from one of his priority people (the priority senders setting, an address
        or a phone number kept by its last 10 digits)? Their cards come first in the list."""
        try:
            people = {str(a).lower() for a in self.desk.settings.get("priority_senders") or []}
        except Exception:  # noqa: BLE001 - no settings: no priority
            return False
        numbers = {n for n in map(_number, people) if n}

        def theirs(m):
            if m.get("kind") != "in":
                return False
            if m.get("channel") == "text":
                return _number(m.get("who")) in numbers
            return m.get("channel") in (None, "email") and email.utils.parseaddr(str(m.get("who") or ""))[1].lower() in people
        return bool(people) and any(theirs(m) for m in msgs)

    def _book(self):
        """The Rule book, read once per record call (note 31)."""
        if not self._has("rules"):
            return []
        got = line(self.desk, "rules.find", lambda: self.desk.rules.find(book=True), default={}) or {}
        return [r for r in got.get("rules") or [] if isinstance(r, dict)]

    def _rule_asks(self, con, c, book):
        """The rules this card proposed that still wait for his answer, each as the Rule book gives it, on a card not closed; never one whose own card
        rule-<n> is open, whose check failed, or a kind_press rule (notes 27, 31). On a rule's own card rule-<n>, that rule, marked own, with its question
        (decision 182): it is asked there and nowhere else."""
        if c["status"] == "closed":
            return []
        out = []
        for r in book:
            if r.get("state") != "proposed" or (r.get("check") or {}).get("state") == "failed":
                continue
            if str(c.get("note_key") or "") == f"rule-{r['rule']}":
                if r.get("question"):
                    out.append({**r, "own": True})
                continue
            if str(r.get("card")) != str(c["id"]) or r.get("kind_press"):
                continue
            if con.execute("SELECT 1 FROM cards WHERE status<>'closed' AND note_key=?", (f"rule-{r['rule']}",)).fetchone():
                continue
            out.append(r)
        return out

    def _record_shape(self, con, c, acts=(), book=()):
        """The card shape as record gives it, the list and one card alike, reached only from record: the shape plus hide_from, hide_subject and hide_kind,
        what each Hide these choice hides on this card (note 50), each empty with no received message; hide_kind always empty on a text card; top (an
        open_note card that comes first, decision 55); and each action of his Claude app's tools on this card (acts, from gate.app_waiting): a waiting one as
        a line in what with its Allow button, an allowed one as a line only (note 49)."""
        m, sender = self._hide_by(self._msgs(con, c["id"]))
        kind = _s(self._content(con, c).get("kind_of_mail"), 60) if m is not None and m["channel"] == "email" else ""
        shape = {**self._shape(con, c), "hide_from": sender, "hide_subject": _subject(m["subject"]) if m is not None else "", "hide_kind": kind,
                 "top": int(c.get("top") or 0), "rule_asks": self._rule_asks(con, c, book)}
        own = {str(r["rule"]) for r in shape["rule_asks"] if r.get("own")}
        rules = {str(r.get("rule")): r for r in book}
        asked = {str(r["rule"]) for r in shape["rule_asks"]}
        # decision 183: a placed rule is drawn as the Rule book has it now; one already asked on this card is drawn there once (decision 182)
        shape["views"] = [{**v, "rule_data": rules.get(str(v.get("rule")))} if v["kind"] == "rule" else v for v in shape["views"]
                          if not (v["kind"] == "rule" and (str(v.get("rule")) in asked or str(v.get("rule")) not in rules))]
        for a in shape["rules_applied"]:
            r = rules.get(str(a["rule"])) or {}
            a["title"] = _s(r.get("name"), 90) or (f"When {_s(r.get('when'), 200)}: {_s(r.get('do'), 200)}" if r else f"Rule {a['rule']}, no longer in the Rule book")
        if own:                                                       # decision 182: its Yes and No are under the rule drawn on it, not twice
            shape["buttons"] = [b for b in shape["buttons"] if not ((b.get("does") or {}).get("call") == "rules.confirm"
                                                                     and str(((b.get("does") or {}).get("args") or {}).get("rule")) in own)]
        from assistant.gate import shown_words
        mine = [a for a in acts if str(a.get("card")) == str(c["id"])]
        first = next((a for a in mine if a.get("state") == "waiting"), None) if c["status"] != "closed" else None
        for a in mine:
            line_ = shown_words(a.get("text"), none="An action waits for your Allow.")          # row 251: plain words only
            if a.get("state") == "waiting":
                shape["what"].append(("An action waits for your Allow: " if a is first else "Waits for your Allow after that one: ") + line_)
            elif a.get("state") == "allowed":
                shape["what"].append("Allowed; it runs now")
        if first is not None:                                         # rows 251, 254: exactly one Allow and one decline; the exact call collapsed
            given = first.get("input")
            code = str(given.get("command") or "") if isinstance(given, dict) and given.get("command") else json.dumps(given, ensure_ascii=False, default=str)
            # row 264: Allow leaves the card open (what it did shows there); Don't allow closes an Allow card of its own
            program = [{"button": f"allow-{first['id']}", "face": "Allow", "kind": "own", "hover": "Runs it once, exactly as shown.", "code": [code], "closes_card": False},
                       {"button": f"deny-{first['id']}", "face": "Don't allow", "kind": "own", "hover": "It is not done.",
                        "closes_card": c.get("note") == "allow" and sum(a.get("state") == "waiting" for a in mine) == 1}]
            rest = [] if c.get("note") == "allow" else shape["buttons"]
            shape["buttons"] = program + rest
        seen, kept = set(), []
        for b in shape["buttons"]:                                    # row 254: a card never shows two buttons with the same face
            face = re.sub(r"\W+", " ", str(b.get("face") or "")).strip().lower()
            if face and face in seen:
                continue
            seen.add(face)
            kept.append(b)
        shape["buttons"] = kept
        return shape

    def _shape_of(self, card):
        with self._db.read() as con:
            return self._shape(con, self._get(con, card))

    def _shape(self, con, c):
        """The one shape for the page, the helper and the record (stage2.md section 1)."""
        x = self._content(con, c)
        logs = {}
        for r in con.execute("SELECT * FROM cards_history WHERE card=? AND who IS NOT NULL ORDER BY id", (c["id"],)):
            d = json.loads(r["data"] or "{}")
            logs.setdefault(d.get("sub"), []).append({"who": r["who"], "words": r["words"], "time": r["time"], "draft": d.get("draft"), "undo": d.get("undo")})
        # row 263: a button whose press is still being worked on is marked pressed, so every open tab leaves it out until its work ends
        busy = {(d.get("sub"), d.get("button")) for d in (json.loads(t["data"]) for t in con.execute(
            "SELECT data FROM cards_turns WHERE card=? AND quiet=0 AND kind='button'", (c["id"],)))}
        mark = lambda some, sub=None: [{**b, "pressed": (sub, b.get("button")) in busy} for b in some]              # noqa: E731
        parts = [{**{k: s.get(k) for k in ("sub_card", "name", "question", "state", "line", "until", "whose", "draft", "answer", "event", "event_id")},
                  "buttons": mark(self._buttons(con, c, s["sub_card"]), s["sub_card"]), "log": logs.get(s["sub_card"], [])} for s in c.get("subs") or []]
        log = logs.get(None, [])
        working = con.execute("SELECT 1 FROM cards_turns WHERE card=? AND quiet=0 AND kind IN ('button','words','again','reopen','main_question')", (c["id"],)).fetchone()
        sender = c["sender"] if c.get("channel") in (None, "email") else x.get("sender") or c["sender"]
        msgs = self._msgs(con, c["id"])
        return {"priority": self._priority(msgs), "card": str(c["id"]), "status": c["status"], "tag": x.get("tag") or "", "tag_words": x.get("tag_words") or "", "area": x.get("area") or "", "sender": sender, "date": c["date"],
                "title": x.get("title") or c["title"], "what": list(x.get("what") or []), "about": c.get("about"), "background": x.get("background") or [],
                "could_not_confirm": x.get("could_not_confirm") or [], "buttons": mark(self._buttons(con, c)), "sub_cards": parts, "timing": x.get("timing") or "", "alert": bool(x.get("alert")),
                "due": bool(c.get("due")), "failed": c.get("failed"), "working": bool(working), "until": c["until"], "whose": c.get("whose"), "event": x.get("event"),
                "messages": [m["message"] for m in msgs], "covers": c["covers"], "log": log, "kind": c.get("note"), "ticks": c.get("ticks"), "lines": c.get("lines"),
                # decision 183: the views it places, its own interface (with the version it came in, which its hand-back names) and the rules that shaped it
                "views": [dict(v) for v in x.get("views") or []], "rules_applied": [dict(a) for a in x.get("rules_applied") or []],
                "interface": {**x["interface"], "version": c.get("shown") or 0} if isinstance(x.get("interface"), dict) else None}
