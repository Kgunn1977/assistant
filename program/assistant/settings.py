"""Settings (map part "settings"): about 20 choices, no more (SETTINGS in build.py).

Choices kept elsewhere (the hide list by the sorter, mailboxes by Thunderbird, the password by Secrets, learning the writing
style again by Setup, the Rule book by Rules) are named here so the page can find them, but are not stored here.
Two choices are set by the desk itself, never from the page: when setup finished, and when this desk's text link first
connected (once only).
"""
import datetime as dt
import json
import re

from assistant import dbx

# the page's looks, by the names page\cards.js uses; each has its one theme, in its own file page\looks\<name>.css (decision 232)
LOOKS = ("glass", "broadsheet", "retro", "starship", "greenscreen")
# name: (kind, default, extra)
CHOICES = {
    "first_name": ("text", "", 60),
    "last_name": ("text", "", 60),
    "about_me": ("text", "", 4000),
    "areas": ("areas", [], 50),                                      # the areas of his life: name, role, people, notes, mailboxes
    "email_domains": ("domains", [], None),
    "priority_senders": ("addresses", [], None),                     # email addresses or phone numbers (a number by its last 10 digits)
    "contacts_go_to": ("book", "assistant", None),                   # where people added by themselves go: assistant, or book:<id> (note 47)
    "hide_list": ("elsewhere", "sort", None),
    "mailboxes": ("elsewhere", "Thunderbird", None),
    "calendars_to_show": ("list", [], None),
    "calendars_in_today": ("list", [], None),
    "new_event_calendar": ("text", "", 300),
    "sending_on": ("bool", True, None),
    "password": ("elsewhere", "accounts", None),
    "checking": ("bool", True, None),
    "daily_session": ("bool", True, None),                           # a new chat session every day (decision 173)
    "daily_ai_limit": ("int", 0, (0, 1_000_000_000)),                # 0: no limit
    "rule_send_cap": ("int", 20, (0, 1000)),
    "report_back": ("bool", False, None),
    "phone_alerts": ("bool", False, None),
    "quiet_hours": ("hours", "", None),
    "style": ("choice", "glass", LOOKS),
    "text_size": ("choice", "normal", ("small", "normal", "large", "larger")),
    "load_email_pictures": ("bool", False, None),
    "mark_read_when_opened": ("bool", False, None),
    "ai_model": ("text", "opus", 60),
    "connector_model": ("text", "haiku", 60),        # a connector run reads one app and calls one tool: the small model (decision 163)
    "card_button": ("bool", True, None),
    "look_back_days": ("int", 365, (1, 36500)),
    "texts_take_back": ("text", "", 200),
    "style_note": ("text", "", 8000),
    "learn_style_again": ("elsewhere", "setup", None),
    "rule_book": ("elsewhere", "rules", None),
    "setup_finished": ("system", "", None),
    "text_link_first_connected": ("system_once", "", None),
}
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")
_ADDRESS = re.compile(r"^[^@\s]{1,64}@([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")
_HOURS = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
_PHONE = re.compile(r"^\+?[\d\s().-]+$")
_BOOK = re.compile(r"^book:\S{1,200}$")


def _person_key(v):
    """A person's email address in small letters, or a phone number (10 or more digits) by its last 10 digits, as sort.sender_key reads it; "" when
    it is neither."""
    v = str(v or "").strip().lower()
    if _ADDRESS.match(v):
        return v
    digits = re.sub(r"\D", "", v)
    return digits[-10:] if _PHONE.match(v) and len(digits) >= 10 else ""


class Settings:
    def __init__(self, desk):
        self.desk = desk
        self._db = dbx.open(desk.data_dir)
        self._db.ensure("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL, changed TEXT)")

    def get(self, name):
        """Reads one choice.  Takes: name.  Gives: its value (the default when never set); for a choice kept elsewhere,
        {"elsewhere": part}."""
        kind, default, extra = self._choice(name)
        if kind == "elsewhere":
            return {"elsewhere": default}
        with self._db.read() as con:
            row = con.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        value = json.loads(row["value"]) if row else default
        return default if kind == "choice" and value not in extra else value       # a choice since taken away (a look pulled) reads as the default

    def set(self, name, value, by=None):
        """Checks and saves one choice from the page. Turning sending off also withdraws every send not yet taken.
        Takes: name, value, by ("page" when it comes from the page; otherwise a part of the desk).  Gives: {"saved": name, "value": v} or
        {"saved": False, "why": ...}; turning sending off adds "withdrawn" with what each part said."""
        try:
            kind, default, extra = self._choice(name)
            if kind == "elsewhere":
                return {"saved": False, "why": f"{name} is kept by {default}, not in settings"}
            if kind.startswith("system") and by == "page":
                return {"saved": False, "why": f"{name} is set by the assistant itself"}
            value = self._check(kind, extra, value)
        except ValueError as e:
            return {"saved": False, "why": str(e)}
        with self._db.write() as con:
            if kind == "system_once" and con.execute("SELECT 1 FROM settings WHERE name=?", (name,)).fetchone():
                return {"saved": False, "why": f"{name} is set once only and already is"}
            con.execute("INSERT INTO settings(name, value, changed) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET "
                        "value=excluded.value, changed=excluded.changed",
                        (name, json.dumps(value), dt.datetime.now().isoformat(timespec="seconds")))
        out = {"saved": name, "value": value}
        self.desk.log.info("setting %s set by %s", name, by or "the assistant")
        if name == "sending_on" and value is False:
            out["withdrawn"] = self._withdraw()
        return out

    def _withdraw(self):
        said = {}
        if getattr(self.desk, "texts", None) is None:
            said["texts"] = "not built yet"
        else:
            try:
                said["texts"] = self.desk.texts.withdraw()
            except Exception as e:  # noqa: BLE001 - the switch is saved either way; say what failed
                said["texts"] = f"failed: {type(e).__name__}: {e}"
        if getattr(self.desk, "mailsvc", None) is None:
            said["mailsvc"] = "not built yet"
        else:
            try:
                said["mailsvc"] = self.desk.mailsvc.listen(withdraw_sends=True)
            except Exception as e:  # noqa: BLE001
                said["mailsvc"] = f"failed: {type(e).__name__}: {e}"
        for part, what in said.items():
            if isinstance(what, str) and what.startswith("failed"):
                self.desk.log.error("withdraw on sending off: %s %s", part, what)
        return said

    @staticmethod
    def _choice(name):
        if name not in CHOICES:
            raise ValueError(f"no such setting: {name}")
        return CHOICES[name]

    @staticmethod
    def _check(kind, extra, v):
        if kind == "bool":
            if not isinstance(v, bool):
                raise ValueError("on or off")
            return v
        if kind == "int":
            if isinstance(v, bool) or not isinstance(v, int) or not extra[0] <= v <= extra[1]:
                raise ValueError(f"a whole number from {extra[0]:,} to {extra[1]:,}")
            return v
        if kind in ("text", "system", "system_once"):
            if not isinstance(v, str) or (extra and len(v) > extra):
                raise ValueError(f"text of at most {extra} letters" if extra else "text")
            return v.strip()
        if kind == "choice":
            if v not in extra:
                raise ValueError("one of: " + ", ".join(extra))
            return v
        if kind == "hours":
            if not isinstance(v, str) or (v and not _HOURS.match(v)):
                raise ValueError("hours as 22:00-07:00, or empty")
            return v
        if kind in ("list", "domains", "addresses"):
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or len(v) > 500:
                raise ValueError("a list of words")
            v = [x.strip().lower() if kind != "list" else x.strip() for x in v if x.strip()]
            pat = {"domains": _DOMAIN}.get(kind)
            bad = [x for x in v if (pat and not pat.match(x)) or (kind == "addresses" and not _person_key(x))]
            if bad:
                raise ValueError("not right: " + ", ".join(bad[:3]))
            return list(dict.fromkeys(_person_key(x) if kind == "addresses" else x for x in v))
        if kind == "book":
            if v != "assistant" and not (isinstance(v, str) and _BOOK.match(v)):
                raise ValueError("assistant, or book: and the id of one of your Google address books")
            return v
        if kind == "areas":
            return _areas(v, extra)
        raise ValueError("unknown kind")


def _text(v, most, what):
    if not isinstance(v, str) or len(v.strip()) > most:
        raise ValueError(f"{what}: text of at most {most} letters")
    return v.strip()


def _areas(v, most):
    """The areas list, checked: [{"name", "role", "people": [{"name", "address"}], "notes", "mailboxes": [address]}]. A person may come as a name alone;
    a person's address is an email address or a phone number, kept by its last 10 digits."""
    if not isinstance(v, list) or len(v) > most or not all(isinstance(a, dict) for a in v):
        raise ValueError(f"a list of at most {most} areas")
    out, names = [], set()
    for a in v:
        name = _text(a.get("name", ""), 60, "an area's name")
        if not name:
            raise ValueError("each area needs a name")
        if name.casefold() in names:
            raise ValueError(f"the area {name} is there twice")
        names.add(name.casefold())
        people = a.get("people") or []
        if not isinstance(people, list) or len(people) > 50:
            raise ValueError(f"{name}: at most 50 people")
        kept = []
        for p in people:
            p = {"name": p, "address": ""} if isinstance(p, str) else p
            if not isinstance(p, dict):
                raise ValueError(f"{name}: a person is a name and an address")
            who, address = _text(p.get("name") or "", 100, "a name"), _text(p.get("address") or "", 254, "an address").lower()
            if address and not _person_key(address):
                raise ValueError(f"{name}: not an email address or phone number: {address}")
            address = _person_key(address) if address else ""
            if who or address:
                kept.append({"name": who or address, "address": address})
        boxes = a.get("mailboxes") or []
        if not isinstance(boxes, list) or not all(isinstance(b, str) for b in boxes):
            raise ValueError(f"{name}: mailboxes are a list of addresses")
        boxes = list(dict.fromkeys(b.strip().lower() for b in boxes if b.strip()))
        bad = [b for b in boxes if not _ADDRESS.match(b)]
        if bad:
            raise ValueError(f"{name}: not an email address: {bad[0]}")
        out.append({"name": name, "role": _text(a.get("role") or "", 300, "a role"), "people": kept, "notes": _text(a.get("notes") or "", 2000, "notes"),
                    "mailboxes": boxes})
    return out
