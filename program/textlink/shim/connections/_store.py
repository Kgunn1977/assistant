"""Stand-in for the old desk's text store (connections/_store.py): what textlink.py uses of it, forwarded to the desk's store."""
import base64
import re

from _assistant import call

NO_TEXT = "(a picture or file)"
filled = [0]                  # textlink.py's log counts late pictures with these two; the desk's store fills pictures in and swaps in
upgraded = [0, 0, 0]          # full-size ones, but does not count them, so both stay 0


class Deferred(Exception):
    """The old store raised this when the database was busy. The new desk's one server never defers: kept so the name imports."""
    def __init__(self, counts=(0, 0, 0), rest=()):
        super().__init__("deferred")
        self.counts, self.rest = counts, list(rest)


def phone_key(number):
    """A phone number as its last ten digits."""
    d = re.sub(r"\D", "", str(number or ""))
    return d[-10:] if d else None


def text_messages(rows):
    """Stores rows once each. Returns (written, already held, queued). textlink.py names a text's own id and time by the old
    store's words; they are handed to the desk under the map's names (message_id, date), so the desk itself never uses the old ones."""
    out = []
    for r in rows:
        r = dict(r)
        r["message_id"] = r.pop("provider_id", None)
        r["date"] = r.pop("ts").isoformat()
        r["media"] = [{"ext": e, "name": n, "data": base64.b64encode(d).decode("ascii"), "image": bool(i)} for e, n, d, i in r.get("media") or []]
        out.append(r)
    got = call("receive", {"rows": out}, timeout=120)
    return int(got.get("written") or 0), int(got.get("held") or 0), 0
