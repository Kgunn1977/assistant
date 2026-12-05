"""Stand-in for the old desk's db. textlink.py opens it only to ask two questions of the messages table (the newest text
from the link, and the oldest picture placeholder still waiting). A connection here answers exactly those two, from the desk.
Any other question raises: it is not something textlink.py asks."""
import datetime as dt

from _assistant import call


class _Result:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _Con:
    def execute(self, sql, params=None):
        s = " ".join(str(sql).split()).lower()
        if "max(ts) from messages" in s and "channel='sms'" in s:
            got = call("newest").get("newest")
            return _Result((dt.datetime.fromisoformat(got) if got else None,))
        if "min(m.ts) from messages m" in s and "attachments" in s:
            got = call("bare", {"no_text": (params or [None])[0], "since": (params or [None, None])[1].isoformat()}).get("bare")
            return _Result((dt.datetime.fromisoformat(got) if got else None,))
        raise NotImplementedError("the assistant answers only the two questions textlink.py asks")

    def close(self):
        return None


def try_connect(read_only=False):
    return _Con()
