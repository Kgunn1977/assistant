"""The one Desk object: holds every built part by its map id, plus data_dir and log.

A part not built yet is simply absent (getattr(desk, "cards", None) is None). Parts are made in the order below, each as
Part(desk); a part reaches another only as self.desk.<part>.<function>(...).

Entry: python -m assistant --data <dir> --port 8770 (see __main__.py).
"""
import importlib
import importlib.util
import json
import logging
import logging.handlers
import os
import re

# map id -> module file in assistant\ (the map's "calendar" is assistant\cal.py, attribute desk.cal)
PARTS = ["accounts", "settings", "store", "gate", "tools", "web", "mailsvc", "cal", "contacts", "texts", "collect",
         "index", "sort", "rules", "cards", "runner", "main", "notify", "changes", "tasks", "clock", "setup"]
HERE = os.path.dirname(os.path.abspath(__file__))
BUILD_ROOT = os.path.dirname(HERE)
DEV_DATA = os.path.join(BUILD_ROOT, "devdata")


def not_built(part):
    """The plain answer for a line to a part that is not built yet."""
    return {"ok": False, "not_built": part, "why": f"{part} is not built yet"}


def _class_of(module, part):
    want = {part.lower(), "calendar"} if part == "cal" else {part.lower()}
    for name in dir(module):
        obj = getattr(module, name)
        if isinstance(obj, type) and name.lower() in want and obj.__module__ == module.__name__:
            return obj
    return None


# ------------------------------------------------------------------------------------------------ the log (note 51)
KEEP_DAYS = 90
# a tool with one of these words in its name needs his Allow (note 49); a field so named is never written (note 51)
WITHHELD = ("cred", "creds", "credential", "credentials", "secret", "secrets", "token", "tokens", "password", "passwords", "passcode", "pin", "key",
            "keys", "apikey", "cvv", "cvc", "otp", "auth", "oauth", "login")
SECRET_NAMES = frozenset(WITHHELD) | {"pass", "cookie", "authorization", "signin", "expiration", "exp", "expiry", "cvv2"}
PEOPLE_FIELDS = frozenset({"from_key", "to_keys", "cc_keys", "bcc_keys"})
PAGING_PARTS = frozenset({"next", "prev", "previous", "page", "cursor", "pagination", "token"})
KEPT_TOP = ("tokens", "note_key")                  # the one exception: a record line's own top-level fields
LENGTH_ONLY = ("body", "html", "content", "data")
_CARD = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")
_BEARER = re.compile(r"(Bearer\s+)([^\s\"',;]+)")
_NAMED = re.compile(r"""(?P<q>["']?)(?P<name>[A-Za-z][A-Za-z0-9_\-]*)(?P=q)(?P<sep>\s*[:=]\s*)(?P<val>"(?:[^"\\]|\\.)*"|'[^']*'|[^\s,;&}\]]+)""")
_LONG = re.compile(r"(?<![\w.\-@])[A-Za-z0-9_.\-]{24,}(?![\w.\-@])")


def _parts(name):
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name)).lower()
    return name, [p for p in re.split(r"[_\-\s.]+", name) if p]


def secret_name(name):
    """True when a field or key name is, or holds as a part split on _ and -, a secret name."""
    whole, parts = _parts(name)
    if whole in PEOPLE_FIELDS:                         # the message store's own fields for who sent and who got it, never a secret (decision 165)
        return False
    if parts and set(parts) <= PAGING_PARTS and {"page", "cursor", "pagination"} & set(parts):    # a next-page marker, such as next_cursor or
        return False                                                                          # nextPageToken, is a place in a list (decision 167)
    return whole in SECRET_NAMES or whole == "security_code" or any(p in SECRET_NAMES for p in parts) or {"card", "number"} <= set(parts)


def _luhn(digits):
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def redact(value, long_words=True):
    """Secrets inside words hidden.  Takes: value (text; anything else is given back as it is), long_words (False: long words are kept whole, for an
    Allow's text, so the ids he approves show).  Gives: the text with a card number as its last four, a Bearer value and the value after a secret name
    (name=value, name: value, a quoted JSON key) as their length, and a word of 24 or more letters and digits (not an email address or Message-ID) as
    its length."""
    if not isinstance(value, str):
        return value

    def card(m):
        digits = re.sub(r"\D", "", m[0])
        return "****" + digits[-4:] if _luhn(digits) else m[0]

    def named(m):
        if not secret_name(m["name"]):
            return m[0]
        v = m["val"]
        q = v[0] if v[:1] in "\"'" and len(v) > 1 and v[-1] == v[0] else ""
        inner = v[1:-1] if q else v
        return f"{m['q']}{m['name']}{m['q']}{m['sep']}{q}[{len(inner)} characters]{q}"

    text = _CARD.sub(card, value)
    text = _BEARER.sub(lambda m: f"{m[1]}[{len(m[2])} characters]", text)
    text = _NAMED.sub(named, text)
    if long_words:
        text = _LONG.sub(lambda m: f"[{len(m[0])} characters]" if re.search(r"[A-Za-z]", m[0]) and re.search(r"\d", m[0]) else m[0], text)
    return text


def _clean(value, top=False):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            name = str(k)
            if top and name in KEPT_TOP:
                out[name] = _clean(v)
            elif secret_name(name):
                continue
            elif name.lower() in LENGTH_ONLY:
                out[name] = f"{len(v) if hasattr(v, '__len__') else len(str(v))} characters"
            else:
                out[name] = _clean(v)
        return out
    if isinstance(value, (list, tuple, set)):
        return [_clean(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(str(value))[:200]


class _Records(logging.Filter):
    """A `record <kind> <fields>` line: its fields cleaned and written as JSON, so no caller can skip the hiding."""

    def filter(self, record):
        if isinstance(record.msg, str) and record.msg.startswith("record ") and isinstance(record.args, tuple) and len(record.args) == 2:
            kind, fields = record.args
            record.args = (kind, json.dumps(_clean(fields, top=True), ensure_ascii=False, default=str))
        return True


class _OneLine(logging.Formatter):
    def format(self, record):
        return re.sub(r"\r?\n", " | ", super().format(record))


class _DayLog(logging.handlers.TimedRotatingFileHandler):
    """Rolls at midnight into log\\<date>.log beside it and keeps the newest KEEP_DAYS days there."""

    def getFilesToDelete(self):
        folder = os.path.join(os.path.dirname(self.baseFilename), "log")
        try:
            days = sorted(n for n in os.listdir(folder) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.log", n))
        except OSError:
            return []
        return [os.path.join(folder, n) for n in days[:-self.backupCount]] if len(days) > self.backupCount else []


class Desk:
    def __init__(self, data_dir=None, port=8770, parts=None, load=True, links=True):
        """Takes: data folder, page server port, parts (a dict of ready-made parts, for tests), load (find built parts),
        links (False: the server does not start the text link's helper; for tests)."""
        self.links = links
        self.data_dir = os.path.abspath(data_dir or DEV_DATA)
        os.makedirs(self.data_dir, exist_ok=True)
        self.port = int(port)
        self.log = logging.getLogger("assistant." + str(id(self)))
        self.log.setLevel(logging.INFO)
        self.log.propagate = False
        os.makedirs(os.path.join(self.data_dir, "log"), exist_ok=True)          # the roll's rename needs it
        if not self.log.handlers:
            h = _DayLog(os.path.join(self.data_dir, "assistant.log"), when="midnight", backupCount=KEEP_DAYS, encoding="utf-8")
            h.namer = lambda name: os.path.join(self.data_dir, "log", name.rsplit(".", 1)[-1] + ".log")
            h.setFormatter(_OneLine("%(asctime)s %(levelname)s %(message)s"))
            h.addFilter(_Records())
            self.log.addHandler(h)
        for pid, part in (parts or {}).items():
            setattr(self, pid, part)
        if load:
            for pid in PARTS:
                if getattr(self, pid, None) is not None:
                    continue
                if importlib.util.find_spec(f"assistant.{pid}") is None:
                    continue                       # not built yet: absent
                module = importlib.import_module(f"assistant.{pid}")
                cls = _class_of(module, pid)
                if cls is None:
                    self.log.warning("assistant.%s has no part class yet", pid)
                    continue
                setattr(self, pid, cls(self))

    def built(self):
        """The map ids of the parts present."""
        return [p for p in PARTS if getattr(self, p, None) is not None]

    def stop(self):
        """Stops every part that has a _stop (the runner first, while the tool door still answers its runs, so a run cut off never takes a closed door for
        an answer; then a look under way, so the engine's tick can end; then the engine, the server and the rest), and closes the database once a write
        under way has ended. What is asked of the runner after its stop is saved in the queue, for the next start."""
        self.stopping = True                                     # the page's presses are refused from here on
        for pid in sorted(PARTS, key=lambda p: {"runner": 0, "collect": 1, "clock": 2, "web": 3}.get(p, 4)):
            end = getattr(getattr(self, pid, None), "_stop", None)
            if not callable(end):
                continue
            try:
                end()
            except Exception as e:  # noqa: BLE001 - one part that will not stop must not keep the others running
                self.log.error("%s did not stop cleanly: %s: %s", pid, type(e).__name__, e)
        from assistant import dbx
        dbx.close_all()
        for h in list(self.log.handlers):
            h.close()
            self.log.removeHandler(h)
