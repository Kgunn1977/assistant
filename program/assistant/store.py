"""Store (map part "store"): mail since you started, texts, hidden mail and card messages (the Message record).

Owns the tables messages and attachments in the desk's one database. Texts are channel "text".
A message is named as the map names it: mailbox, message_id (the Message-ID without angle brackets; for a text or an
addition's message its own id) and date. As handed back: {"id" (the store's own number), "channel" ("email", "text",
"addition:<name>", "card"), "mailbox" (an address; "texts" for texts), "message_id", "thread", "folder", "date" (iso),
"direction", "from_key", "to_keys", "subject", "body", reply and unsubscribe lines, "state", "why", "is_read", "flagged",
"archived", "card", "attachments": [{"id", "name", "mime", "size", "saved_path"; with get(..., files=True) also "data_b64"}]}.
A message is once per (channel, mailbox, message_id). The whole email stays in Thunderbird; only clean words are kept.
The same email in two of his mailboxes is one message: both are kept, only the first is handed on to a card or the sorter, the other is marked
sorted at once, and each names every place in "places": [{"mailbox", "folder"}]. "gone": True when Thunderbird no longer has it in a folder that counts.
A message that has to be handed on (texts, and mail saved with hand_on) says so in the database in the same step as it is stored, until it is handed
on, so a stop in between loses nothing: save(messages=[]) gives what is left, and left-over texts go to the clock again at a later save.
"""
import base64
import datetime as dt
import html
import json
import re
import threading
import time

from assistant import dbx

STATES = ("new", "held", "sorted", "hidden", "handled")
MARKS = {"read": ("is_read", 1), "unread": ("is_read", 0), "flagged": ("flagged", 1), "unflagged": ("flagged", 0),
         "archived": ("archived", 1), "unarchived": ("archived", 0), "gone": ("gone", 1), "back": ("gone", 0), "handed": ("hand_on", 0)}
LEFT_AGAIN_S = 60             # texts whose handing on failed are tried again at most this often by saves that bring no text
SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  channel TEXT NOT NULL,
  mailbox TEXT NOT NULL,
  message_id TEXT NOT NULL,
  thread TEXT,
  folder TEXT,
  date TEXT NOT NULL,
  direction TEXT NOT NULL DEFAULT 'in',
  from_key TEXT,
  to_keys TEXT,
  subject TEXT,
  body TEXT,
  in_reply_to TEXT,
  refs TEXT,
  list_unsubscribe TEXT,
  list_unsubscribe_post TEXT,
  state TEXT NOT NULL DEFAULT 'new',
  why TEXT,
  state_at TEXT,
  is_read INTEGER NOT NULL DEFAULT 0,
  flagged INTEGER NOT NULL DEFAULT 0,
  archived INTEGER NOT NULL DEFAULT 0,
  card TEXT,
  ingested_at TEXT NOT NULL,
  UNIQUE (channel, mailbox, message_id));
CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread, date);
CREATE INDEX IF NOT EXISTS messages_date ON messages(channel, date);
CREATE INDEX IF NOT EXISTS messages_state ON messages(state, state_at);
CREATE INDEX IF NOT EXISTS messages_mid ON messages(message_id);
CREATE TABLE IF NOT EXISTS attachments (
  id INTEGER PRIMARY KEY,
  msg INTEGER REFERENCES messages(id),
  original_filename TEXT,
  saved_filename TEXT,
  saved_path TEXT,
  mime TEXT,
  size INTEGER,
  data BLOB,
  saved_at TEXT);
CREATE INDEX IF NOT EXISTS attachments_message ON attachments(msg)
"""
# a frame goes whole, with the page written inside it (srcdoc), whose own tags would otherwise seem to end it
_FRAME = re.compile(r"<iframe\b(?>=\s*\"[^\"]*\"|=\s*'[^']*'|[^>])*+>(?:(?:(?!<iframe\b).)*?</iframe\s*>)?", re.S | re.I)
_TAG = re.compile(r"<(script|style)\b.*?</\1\s*>|<[^>]+>", re.S | re.I)
_SPACE = re.compile(r"[ \t\r\f\v]+")
_LINES = re.compile(r"\n\s*\n\s*\n+")


def _clean(words):
    if not words:
        return ""
    s = words
    if "<" in s and ">" in s:
        s = _FRAME.sub(" ", s)
        s = re.sub(r"<br\s*/?>|</p\s*>|</div\s*>", "\n", s, flags=re.I)
        s = _TAG.sub(" ", s)
    s = html.unescape(s).replace("​", "").replace("\xa0", " ")
    s = "\n".join(_SPACE.sub(" ", line).strip() for line in s.split("\n"))
    return _LINES.sub("\n\n", s).strip()


def _ts(v):
    if isinstance(v, (int, float)):
        return dt.datetime.fromtimestamp(v / 1000 if v > 1e11 else v).isoformat(sep="T")
    if isinstance(v, dt.datetime):
        return v.replace(tzinfo=None).isoformat(sep="T")
    if isinstance(v, str) and v:
        return dt.datetime.fromisoformat(v.replace("Z", "+00:00")).replace(tzinfo=None).isoformat(sep="T")
    raise ValueError("a message needs its date")


def _row(r):
    d = dict(r)
    d["to_keys"] = json.loads(d["to_keys"] or "[]")
    for k in ("is_read", "flagged", "archived", "gone", "hand_on"):
        d[k] = bool(d[k])
    return d


def _date(v):
    """A message's date as the store keeps it; one that cannot be read becomes the time it came, so the message is never lost over it."""
    try:
        return _ts(v)
    except (ValueError, TypeError, OverflowError, OSError):
        return _ts(dt.datetime.now())


def _same_email(a, b):
    """Two stored emails with one Message-ID in two mailboxes: the same email? (Some senders use one Message-ID again for another email.)"""
    near = abs(dt.datetime.fromisoformat(a["date"]) - dt.datetime.fromisoformat(b["date"])) <= dt.timedelta(days=1)
    return near and (a["from_key"], a["subject"], a["direction"]) == (b["from_key"], b["subject"], b["direction"])


class Store:
    def __init__(self, desk):
        self.desk = desk
        self._db = dbx.open(desk.data_dir)
        self._db.ensure(SCHEMA)
        with self._db.write() as con:                  # columns added since the first version; an update may only add
            have = {r["name"] for r in con.execute("PRAGMA table_info(messages)")}
            for col in ("gone", "hand_on"):
                if col not in have:
                    con.execute(f"ALTER TABLE messages ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
            con.execute("CREATE INDEX IF NOT EXISTS messages_hand_on ON messages(id) WHERE hand_on=1")
        self._handing, self._handing_lock, self._left_at = set(), threading.Lock(), None

    def save(self, messages, update=False):
        """Stores messages once each, with their words stripped clean; new texts go on to the clock.
        Takes: messages, a list of {channel ("email" when not given, "text", "addition:<name>", "card"), mailbox,
        message_id (the Message-ID, or the text's or addition's own id), thread, folder, date (ms or iso; unreadable: now), direction
        ("in"/"out"), from_key, to_keys (list), subject, body (words, html allowed), in_reply_to, refs, list_unsubscribe,
        list_unsubscribe_post, state, card, hand_on (mail: True keeps it on the list of what is left to hand on, until marked
        "handed"), filed (mail stored "handled" as filed by the daily compare: it never stands in for a copy of the same email in another
        mailbox, decision 172), attachments [{name, mime, size, saved_path, data_b64}]}. A text already held takes the pictures and files
        that came later. update (True: an add-on's message that comes again different is updated; only what an add-on brings in). An
        empty list only asks what is left.
        Gives: {"new": [ids stored now], "known": [ids already stored]}, and "held": {id: words} for what an addition's channel held already,
        "changed": [ids] for an addition's message whose words, thread, people or subject came again different and were updated; for an empty list also "left": [messages saved with hand_on, state
        still new, not yet handed on], oldest first."""
        now = dt.datetime.now().isoformat(sep=" ", timespec="seconds")
        new, known, held, texts, reworded, changed = [], [], {}, False, [], []
        with self._db.write() as con:
            for m in messages:
                key = (dbx.safe(m.get("channel") or "email"), dbx.safe(str(m.get("mailbox") or "").lower()),
                       dbx.safe(str(m.get("message_id") or "").strip().strip("<>")))
                if not key[2]:
                    raise ValueError("a message needs its own id")
                texts = texts or key[0] == "text"
                old = con.execute("SELECT id, body, thread, from_key, to_keys, subject FROM messages WHERE channel=? AND mailbox=? AND message_id=?",
                                  key).fetchone()
                if old:
                    known.append(old["id"])
                    if key[0].startswith("addition:"):
                        held[old["id"]] = old["body"]
                        now_is = (_clean(dbx.safe(m.get("body"))), dbx.safe(m.get("thread") or key[2]), dbx.safe(m.get("from_key")),
                                  json.dumps([dbx.safe(t) for t in m.get("to_keys") or []]), dbx.safe(m.get("subject")))
                        as_text = tuple(None if v is None else str(v) for v in now_is)                # as the columns keep them
                        was = tuple(None if v is None else str(v) for v in (old["body"], old["thread"], old["from_key"], old["to_keys"], old["subject"]))
                        if update and as_text != was:                   # edited in its app, or
                            con.execute("UPDATE messages SET body=?, thread=?, from_key=?, to_keys=?, subject=? WHERE id=?",   # read better (decision 168)
                                        (*now_is, old["id"]))
                            changed.append(old["id"])
                    if key[0] == "text" and m.get("attachments") and self._late_files(con, old, m, now):
                        reworded.append(old["id"])
                    continue
                state = m.get("state") or "new"
                if state not in STATES:
                    raise ValueError(f"no such state: {state}")
                row = {"date": _date(m.get("date")), "from_key": dbx.safe(m.get("from_key")), "subject": dbx.safe(m.get("subject")),
                       "direction": m.get("direction") or "in"}
                hand_on = state == "new" and (key[0] == "text" or bool(m.get("hand_on")))
                if key[0] == "email" and hand_on and any(_same_email(row, r) for r in con.execute(
                        "SELECT date, from_key, subject, direction FROM messages WHERE message_id=? AND channel='email' AND mailbox<>?"
                        " AND coalesce(why, '')<>'filed'",                # a copy kept as filed (decision 172) was never handed on
                        (key[2], key[1])).fetchall()):
                    state, hand_on = "sorted", False          # the same email in another of his mailboxes: that one is handed on
                cur = con.execute(
                    "INSERT INTO messages(channel, mailbox, message_id, thread, folder, date, direction, from_key, to_keys,"
                    " subject, body, in_reply_to, refs, list_unsubscribe, list_unsubscribe_post, state, state_at, card,"
                    " ingested_at, hand_on, why) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (*key, dbx.safe(m.get("thread") or key[2]), dbx.safe(m.get("folder")), row["date"],
                     row["direction"], row["from_key"],
                     json.dumps([dbx.safe(t) for t in m.get("to_keys") or []]), row["subject"], _clean(dbx.safe(m.get("body"))),
                     dbx.safe(m.get("in_reply_to")), dbx.safe(m.get("refs")), dbx.safe(m.get("list_unsubscribe")),
                     dbx.safe(m.get("list_unsubscribe_post")), state, now, m.get("card"), now, int(hand_on),
                     "filed" if m.get("filed") and state == "handled" else None))
                for a in m.get("attachments") or []:
                    self._add_file(con, cur.lastrowid, a, now)
                new.append(cur.lastrowid)
        self._hand_texts(texts, reworded)
        out = {"new": new, "known": known, **({"held": held} if held else {}), **({"changed": changed} if changed else {})}
        if not messages:
            out["left"] = sorted(self._rows("hand_on=1 AND state='new' AND channel<>'text'", ()), key=lambda m: m["id"])
        return out

    @staticmethod
    def _add_file(con, msg, a, now):
        data = base64.b64decode(a["data_b64"]) if a.get("data_b64") else None
        con.execute("INSERT INTO attachments(msg, original_filename, saved_filename, saved_path, mime,"
                    " size, data, saved_at) VALUES(?,?,?,?,?,?,?,?)",
                    (msg, dbx.safe(a.get("name")), dbx.safe(a.get("saved_filename")), dbx.safe(a.get("saved_path")), dbx.safe(a.get("mime")),
                     a.get("size") or (len(data) if data is not None else None), data, now))

    def _late_files(self, con, old, m, now):
        """A text held already comes again with its pictures or files: the ones it lacks are added, a larger copy of one (the full size) takes its
        place, and the words that came with them replace those of a text that had only its placeholder. True when the words changed."""
        held = con.execute("SELECT id, original_filename, size, data FROM attachments WHERE msg=?", (old["id"],)).fetchall()
        words = _clean(dbx.safe(m.get("body")))
        changed = not held and bool(words) and words != old["body"]
        if changed:
            con.execute("UPDATE messages SET body=? WHERE id=?", (words, old["id"]))
        for a in m["attachments"]:
            data = base64.b64decode(a["data_b64"]) if a.get("data_b64") else None
            if data is None or any(h["data"] == data for h in held):
                continue
            same = [h for h in held if a.get("name") and h["original_filename"] == dbx.safe(a.get("name"))]
            if same and (same[0]["size"] or 0) >= len(data):
                continue                                  # a smaller copy of one it has
            if same:
                con.execute("UPDATE attachments SET data=?, size=?, mime=?, saved_at=? WHERE id=?",
                            (data, len(data), dbx.safe(a.get("mime")), now, same[0]["id"]))
            else:
                self._add_file(con, old["id"], a, now)
        return changed

    def _hand_texts(self, now_texts, reworded):
        """Texts not handed on yet go to the clock: the ones stored now, and any left by a stop or a failure. A text stays on the list until the
        clock has taken it (the clock names the ones it could not take in "failed")."""
        if not now_texts and self._left_at is not None and time.monotonic() - self._left_at < LEFT_AGAIN_S:
            return
        self._left_at = time.monotonic()
        with self._handing_lock, self._db.read() as con:         # read and claimed in one step, so no text is handed on twice
            ids = [r["id"] for r in con.execute("SELECT id FROM messages WHERE hand_on=1 AND state='new' AND channel='text' ORDER BY id")]
            ids = [i for i in ids + [i for i in reworded if i not in ids] if i not in self._handing]      # a reworded one only for the index
            self._handing.update(ids)
        if not ids:
            return
        try:
            if getattr(self.desk, "clock", None) is None:
                self.desk.log.info("new texts stored, clock not built yet: %s", ids)
                return
            for k in range(0, len(ids), 500):
                got = self.desk.clock.arrived(ids=ids[k:k + 500])
                failed = set(got.get("failed") or []) if isinstance(got, dict) else set()
                with self._db.write() as con:
                    con.executemany("UPDATE messages SET hand_on=0 WHERE id=?", [(i,) for i in ids[k:k + 500] if i not in failed])
        except Exception as e:  # noqa: BLE001 - they are stored and stay on the list; whoever saved must not fail over them
            self.desk.log.error("texts %s not handed on, tried again: %s: %s", ids, type(e).__name__, e)
        finally:
            with self._handing_lock:
                self._handing.difference_update(ids)

    def get(self, ids=None, thread=None, mailbox=None, message_id=None, channel=None, since=None, until=None,
            direction=None, state=None, limit=None, files=False):
        """One message or one whole conversation the desk holds, or a span of them.
        Takes: ids (store numbers), or thread (with channel), or mailbox + message_id; or since/until (dates) with
        channel, direction, state; limit (none: all); files (True: each attachment with its data_b64).
        Gives: a list of messages, oldest first (see the top of this file)."""
        where, args = [], []
        if ids:
            where.append(f"id IN ({','.join('?' * len(ids))})"); args += [int(i) for i in ids]
        if thread is not None:
            where.append("thread=?"); args.append(str(thread))
        if message_id is not None:
            where.append("message_id=?"); args.append(str(message_id).strip().strip("<>"))
        if mailbox is not None:
            where.append("mailbox=?"); args.append(str(mailbox).lower())
        if channel is not None:
            where.append("channel=?"); args.append(channel)
        if direction is not None:
            where.append("direction=?"); args.append(direction)
        if state is not None:
            where.append("state=?"); args.append(state)
        if since is not None:
            where.append("date>=?"); args.append(_ts(since))
        if until is not None:
            where.append("date<?"); args.append(_ts(until))
        if not where:
            raise ValueError("say which messages")
        return self._rows(" AND ".join(where), args, limit, files)

    def _rows(self, where, args, limit=None, files=False):
        sql = f"SELECT * FROM messages WHERE {where} ORDER BY date, id LIMIT ?"
        limit = -1 if limit is None else int(limit)
        with self._db.read() as con:
            rows = [_row(r) for r in con.execute(sql, (*args, limit)).fetchall()]
            for r in rows:
                r["attachments"] = []
                for a in con.execute("SELECT id, original_filename, saved_path, mime, size, data FROM attachments "
                                     "WHERE msg=?", (r["id"],)).fetchall():
                    one = {"id": a["id"], "name": a["original_filename"], "mime": a["mime"], "size": a["size"],
                           "saved_path": a["saved_path"]}
                    if files and a["data"] is not None:
                        one["data_b64"] = base64.b64encode(a["data"]).decode("ascii")
                    r["attachments"].append(one)
                if r["channel"] == "email":
                    r["places"] = [{"mailbox": p["mailbox"], "folder": p["folder"]} for p in con.execute(
                        "SELECT mailbox, folder, date, from_key, subject, direction FROM messages WHERE message_id=? AND channel='email' ORDER BY id",
                        (r["message_id"],)).fetchall() if p["mailbox"] == r["mailbox"] or _same_email(p, r)]
        return rows

    def mark(self, ids, state, why=None, folder=None, mailbox=None, since=None, until=None):
        """Records read, flagged, archived, hidden, handled, sorted, held for the junk card.
        Takes: ids (store numbers, or {mailbox, message_id[, channel]} dicts), state (one of new, held, sorted, hidden,
        handled, read, unread, flagged, unflagged, archived, unarchived, unhidden, gone, back, handed (given to its card or the
        sorter), or "folder" with folder), why (for hidden). Or state "here" with mailbox, since and until (dates): ids are all the emails
        that mailbox still has between them; every other one held there is marked gone, never deleted, and those named are marked back.
        An empty list for "here" is no proof that all is gone: nothing is marked, and "held" says how many are held there.
        Gives: {"saved": how many changed}."""
        now = dt.datetime.now().isoformat(sep=" ", timespec="seconds")
        if state == "here":
            return self._here(ids, mailbox, since, until)
        if state in MARKS:
            col, val = MARKS[state]
            sql, extra = f"UPDATE messages SET {col}=? WHERE id=?", (val,)
        elif state in STATES:
            sql, extra = ("UPDATE messages SET state=?, why=CASE WHEN ?=0 AND why='filed' THEN why ELSE ? END, state_at=? WHERE id=?",   # a filed copy
                          (state, int(state == "hidden"), why if state == "hidden" else None, now))                            # stays filed (decision 172)
        elif state == "unhidden":
            sql, extra = "UPDATE messages SET state='sorted', why=NULL, state_at=? WHERE id=? AND state='hidden'", (now,)
        elif state == "folder" and folder:
            sql, extra = "UPDATE messages SET folder=? WHERE id=?", (folder,)
        else:
            raise ValueError(f"no such state: {state}")
        n = 0
        with self._db.write() as con:
            for i in ids or []:
                if isinstance(i, dict):
                    r = con.execute("SELECT id FROM messages WHERE mailbox=? AND message_id=? AND channel=?",
                                    (str(i.get("mailbox") or "").lower(),
                                     str(i.get("message_id") or "").strip().strip("<>"),
                                     i.get("channel") or "email")).fetchone()
                    if not r:
                        continue
                    i = r["id"]
                n += con.execute(sql, (*extra, int(i))).rowcount
        return {"saved": n}

    def _here(self, ids, mailbox, since, until):
        here = {str(i.get("message_id") or "").strip().strip("<>") for i in ids or []} - {""}
        n = 0
        if not here:
            with self._db.read() as con:
                return {"saved": 0, "held": con.execute("SELECT count(*) FROM messages WHERE channel='email' AND mailbox=? AND date>=? AND date<? AND gone=0",
                                                        (str(mailbox or "").lower(), _ts(since), _ts(until))).fetchone()[0]}
        with self._db.write() as con:
            for r in con.execute("SELECT id, message_id, gone, date FROM messages WHERE channel='email' AND mailbox=? AND date>=?",
                                 (str(mailbox or "").lower(), _ts(since))).fetchall():
                gone = r["message_id"] not in here
                if bool(r["gone"]) != gone and (not gone or r["date"] < _ts(until)):
                    n += con.execute("UPDATE messages SET gone=? WHERE id=?", (int(gone), r["id"])).rowcount
        return {"saved": n}

    def hidden(self, day):
        """What was hidden, by day, with why.  Takes: day ("YYYY-MM-DD").  Gives: a list of messages, each with its "why"."""
        d = dt.date.fromisoformat(day)
        with self._db.read() as con:
            rows = con.execute("SELECT * FROM messages WHERE state='hidden' AND state_at>=? AND state_at<? ORDER BY state_at",
                               (d.isoformat(), (d + dt.timedelta(days=1)).isoformat())).fetchall()
        return [_row(r) for r in rows]
