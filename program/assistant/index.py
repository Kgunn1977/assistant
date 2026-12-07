"""Search index (map part "index"): the desk's own fast search over all mail and stored texts. Its own file (index.db) in the data folder, apart from
the store; the Claude app's connector opens it read-only, so the file is kept in WAL mode and the log is moved into the file by the filling thread on
its own connection, outside the write lock (the fix proven in P20 and P34). Built from DeskIndex and PrioLock of the TB test kit's link_server.py.

Message as add() takes it (any of these shapes; keys not given are left as they were):
  mail, as mailsvc.fetch_range / fetch_new give it plus "mailbox": {"mailbox", "message_id", "date" (ms), "from", "to", "cc", "bcc", "subject", "size",
      "words", "read", "flagged", "sent", "folders": [{"path", "role"}], "in_reply_to", "references", "list_unsubscribe", "list_unsubscribe_post"}
  a change:  {"mailbox", "message_id", "folders": [paths or {"path","role"}], "read", "flagged"}  (no "date": only a message already held is changed;
      an empty "folders" list means no counted folder holds it any more)
  gone:      {"mailbox", "message_id", "gone": True}
  a whole message (it has a sender, a subject or a "date" key) with no date that can be read counts as come when received ("received", or the store's
      "ingested_at"), else now
  any of these with "if_missing": True: left alone when that mailbox's copy is already held
  as the store holds it (gate and texts): {"channel": "email" | "text", "mailbox", "message_id", "thread", "folder", "date" (iso), "direction", "from_key", "to_keys", "subject", "body", "in_reply_to", "refs"}; an add-on's ("addition:<name>") is kept as a text is; any other channel is skipped.
Header as search and list give it: {"id", "channel" ("mail" or "text"), "mailbox", "message_id", "thread", "date" (ms), "from", "to", "subject", "sent",
  "read", "flagged", "folders": [paths], "words_wanted" (True while only the header is held)}.
"""
import contextlib
import datetime as dt
import hashlib
import json
import os
import queue
import re
import sqlite3
import threading
import time

from assistant import dbx

WEEK = 7 * 86400 * 1000
DAY = 86400 * 1000
CHUNK = 25                 # messages per transaction: the longest a page press can wait for the write lock is one of these
TEXT_FOLDER, ALL, SENT, FIRST_FOLDER = 0, 1, 2, 10      # copies.folder: texts, "every listed copy", "sent by you", then real folders
EMPTY_WEEKS = 52           # after this many weeks with no mail at all the fill asks for several weeks at once, each time more, down to 1970
ASIDE_S = 600              # a week (or a mailbox) that keeps failing is left this long, then tried again
SCHEMA = """
CREATE TABLE IF NOT EXISTS msgs(id INTEGER PRIMARY KEY, key BLOB NOT NULL UNIQUE, mid TEXT, channel TEXT, date INT, sender TEXT, recips TEXT,
  subject TEXT, size INT, state INT, sent INT, shown INT, thread TEXT, in_reply_to TEXT, refs TEXT, unsub TEXT, unsub_post TEXT);
CREATE INDEX IF NOT EXISTS msgs_mid ON msgs(mid);
CREATE INDEX IF NOT EXISTS msgs_thread ON msgs(thread, id);
CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY, acct TEXT, path TEXT, role TEXT, UNIQUE(acct, path));
CREATE TABLE IF NOT EXISTS copies(acct TEXT, folder INT, msg INT, read INT, flag INT, PRIMARY KEY(acct, folder, msg)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS copies_msg ON copies(msg);
CREATE TABLE IF NOT EXISTS points(acct TEXT, week INT, at INT, n INT, PRIMARY KEY(acct, week)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v) WITHOUT ROWID;
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(sender, recips, subject, words, content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 2')
"""


def line(desk, name, call, default=None, raises=False):
    """The one place a line to a part that may not be built yet is skipped. name: "part.function"; call: a function making the call (so the call itself
    stays written as self.desk.<part>.<function>(...) where the map shows it). An absent part: the line is skipped with a log entry and `default` is
    given. With raises=False an error in the call is logged and `default` given; with raises=True it goes on up."""
    if getattr(desk, name.split(".")[0], None) is None:
        desk.log.info("skipped %s: %s is not built yet", name, name.split(".")[0])
        return default
    if raises:
        return call()
    try:
        return call()
    except Exception as e:  # noqa: BLE001 - one failing line must not stop the lines after it
        desk.log.error("%s failed: %s: %s", name, type(e).__name__, e)
        return default


class _Lock:
    """The index's one write lock. A page press goes before a waiting batch."""

    def __init__(self):
        self.c = threading.Condition()
        self.busy = False
        self.pressing = 0

    def take(self, press):
        with self.c:
            if press:
                self.pressing += 1
            while self.busy or (not press and self.pressing):
                self.c.wait()
            self.busy = True
            if press:
                self.pressing -= 1

    def drop(self):
        with self.c:
            self.busy = False
            self.c.notify_all()


def _bare(v):
    return str(v or "").strip().strip("<>")


def _ms(v):
    if v is None or v == "":
        return None
    try:
        if isinstance(v, (int, float)):
            n = int(v) if abs(v) > 1e11 else int(v * 1000)
            return n if abs(n) < 1 << 53 else None
        return int(dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None


def _day(v, name):
    """A date asked for in a search or a list: ms, the text of a number, or an ISO date. One that cannot be read is refused, never left out."""
    if v is None or v == "":
        return None
    ms = _ms(float(v)) if isinstance(v, str) and re.fullmatch(r"\s*\d{9,}(\.\d+)?\s*", v) else _ms(v.strip() if isinstance(v, str) else v)
    if ms is None:
        raise ValueError("%s is not a date that can be read: give it as 2026-12-01" % name)
    return ms


def _span(date_from, date_to, before):
    """(lowest id, id to stop before) for a span of dates."""
    lo, hi = _day(date_from, "date_from"), _day(date_to, "date_to")
    return (max(lo or 0, 0) // 1000) << 8, before if hi is None else min((max(hi, 0) // 1000) << 8, before)


def _list(v):
    if not v:
        return []
    return [str(v)] if isinstance(v, str) else [str(x) for x in v]


def _ids(v):
    s = str(v or "")
    found = re.findall(r"<([^<>\s]+)>", s)
    return found or [t for t in s.split() if t]


def _role_of(path):
    n = str(path).replace("\\", "/").split("/")[-1].strip().lower()
    return "sent" if n in ("sent", "sent mail", "sent items", "sent messages") else "inbox" if n == "inbox" else "other"


def _hidden(role, path):
    """Archive, every folder under it, and Gmail's All Mail are not shown on the page."""
    return role == "archive" or any(n.strip().lower() in ("archive", "archives", "all mail") for n in str(path).replace("\\", "/").split("/"))


def _key(channel, mailbox, mid, sender, date, subject):
    if channel == "text":
        s = "text|%s|%s" % (mailbox, mid)
    elif channel.startswith("addition:"):                  # an add-on's messages, kept as texts are (decision 165)
        s = "%s|%s|%s" % (channel, mailbox, mid)
    else:
        s = "mail|" + mid if mid else "|".join(("none", sender, str(date), subject))
    return hashlib.sha1(s.encode("utf-8", "replace")).digest()[:16]


def _norm(m):
    """One message in any shape add() takes -> the one shape the index keeps; None when it cannot be used."""
    ch = m.get("channel")
    channel = "text" if ch == "text" else "mail" if ch in (None, "", "email", "mail") else ch if str(ch).startswith("addition:") else None
    if channel is None:
        return None
    mailbox = str(m.get("mailbox") or "")
    mid = _bare(m.get("message_id"))
    if channel == "mail":
        mailbox = mailbox.lower()
    if not mid and not m.get("gone") and not m.get("subject"):
        return None
    sender = str(m.get("from") if m.get("from") is not None else m.get("from_key") or "")
    recips = _list(m.get("to") if m.get("to") is not None else m.get("to_keys")) + _list(m.get("cc")) + _list(m.get("bcc"))
    date = _ms(m.get("date"))
    refs = str(m.get("references") if m.get("references") is not None else m.get("refs") or "")
    irt = str(m.get("in_reply_to") or "")
    if channel != "mail":
        thread = str(m.get("thread") or mid)
    else:
        thread = (_ids(refs) or _ids(irt) or [_bare(m.get("thread")) or mid])[0]
    folders = None
    if "folders" in m and m["folders"] is not None:
        folders = [(_bare_path(f), f.get("role") if isinstance(f, dict) else None) for f in m["folders"]]
    elif m.get("folder"):
        folders = [(str(m["folder"]), None)]
    if folders is not None:
        folders = [(p, r or _role_of(p)) for p, r in folders]
    words = m.get("words") if m.get("words") is not None else m.get("body")
    sent = m.get("sent")
    if sent is None and m.get("direction"):
        sent = m.get("direction") == "out"
    sub = str(m.get("subject") or "")
    s, size = dbx.safe, m.get("size")
    key = _key(channel, mailbox, mid, sender, date, sub)
    if date is None and (sender or sub or "date" in m) and not m.get("gone"):      # a whole message, not a change of a held one: never left out over its date
        date = _ms(m.get("received")) or _ms(m.get("ingested_at")) or int(time.time() * 1000)
    return {"key": key, "channel": channel, "mailbox": s(mailbox), "mid": s(mid), "date": date, "sender": s(sender),
            "recips": s(", ".join(recips)), "subject": s(sub), "size": size if isinstance(size, int) and 0 <= size < 1 << 53 else 0,
            "words": None if words is None else s(str(words)), "if_missing": bool(m.get("if_missing")),
            "sent": None if sent is None else int(bool(sent)), "thread": s(thread), "in_reply_to": s(irt), "refs": s(refs),
            "unsub": s(str(m.get("list_unsubscribe") or "")), "unsub_post": s(str(m.get("list_unsubscribe_post") or "")),
            "folders": folders if folders is None else [(s(p), s(r)) for p, r in folders],
            "read": None if m.get("read") is None and m.get("is_read") is None else int(bool(m.get("read", m.get("is_read")))),
            "flag": None if m.get("flagged") is None else int(bool(m.get("flagged"))), "gone": bool(m.get("gone"))}


def _bare_path(f):
    return str(f.get("path") if isinstance(f, dict) else f)


def _fts_phrase(text, column=None):
    """Words -> an FTS5 query that cannot be misread as operators: every word quoted, all of them needed (in the column, if one is named)."""
    toks = re.findall(r"[^\W_]+", str(text or ""), re.U)
    if not toks:
        return None
    q = " ".join('"%s"' % t for t in toks)
    return "%s : (%s)" % (column, q) if column else q


class Index:
    """build, add, search, list over the desk's own index file."""
    FOLD_AT = 8 << 20          # the filling thread moves the log into the file when it is longer than this
    pause = 0.05               # between weeks of the build
    empty_weeks = EMPTY_WEEKS

    def __init__(self, desk, now=None):
        self.desk = desk
        self._now = now or time.time
        self.path = os.path.join(desk.data_dir, "index.db")
        self._lock = _Lock()
        self._idle = queue.LifoQueue()
        self._closed = False
        self._w = self._open()
        self._w.execute("PRAGMA journal_mode=WAL")
        for stmt in [s for s in SCHEMA.split(";") if s.strip()]:
            self._w.execute(stmt)
        self._w.execute("INSERT INTO fts(fts, rank) VALUES('automerge', 0)")       # merging is done here, in small steps between batches
        self._w.execute("INSERT INTO fts(fts, rank) VALUES('crisismerge', 200)")
        self._ck, self._ck_lock = self._open(), threading.Lock()
        self._chunks = 0
        self._fcache = {}
        self._bt = None                                   # the build thread
        self._bl = threading.Lock()
        self._wake, self._halt = threading.Event(), threading.Event()
        self._look_on = None                              # since when a look is running (believed for half an hour at most)
        self._look_at = 0.0                               # when another thread last added mail
        self._status = {"running": False, "done": False, "waiting": "", "gaps": [], "again": []}

    # ---------------------------------------------------------------------------------------------- connections
    def _open(self):
        c = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=30)
        c.row_factory = sqlite3.Row
        for p in ("synchronous=NORMAL", "cache_size=-32000", "mmap_size=0", "temp_store=MEMORY", "wal_autocheckpoint=0", "busy_timeout=30000"):
            c.execute("PRAGMA " + p)
        return c

    @contextlib.contextmanager
    def _read(self):
        try:
            c = self._idle.get_nowait()
        except queue.Empty:
            c = self._open()
        try:
            yield c
        finally:
            if self._closed or self._idle.qsize() >= 8:
                c.close()
            else:
                self._idle.put(c)

    @staticmethod
    def _pressing():
        try:
            return bool(getattr(dbx._local, "page", False))       # dbx.page_turn() marks a thread that is handling a page press
        except AttributeError:
            return False

    def _write(self, fn, press=None):
        press = self._pressing() if press is None else press
        self._lock.take(press)
        try:
            self._w.execute("BEGIN IMMEDIATE")
            try:
                r = fn(self._w)
                self._w.execute("COMMIT")
                return r
            except BaseException:
                self._w.execute("ROLLBACK")
                self._fcache.clear()
                raise
        finally:
            self._lock.drop()

    def _fold(self):
        """Moves the write-ahead log into the file from the filling thread, on its own connection and outside the write lock (P20: left to SQLite it
        happened inside a commit and held one press up for 2.2 s)."""
        try:
            big = os.path.getsize(self.path + "-wal") > self.FOLD_AT
        except OSError:
            return
        if big and self._ck_lock.acquire(blocking=False):
            try:
                for _ in range(2):      # the second, short pass takes what presses wrote meanwhile, so the log starts over
                    self._ck.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchall()
            finally:
                self._ck_lock.release()

    def _stop(self):
        """Stops the build thread and closes the files (the server's stop, and tests)."""
        self._halt.set()
        self._wake.set()
        t = self._bt
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(10)
        self._closed = True
        for c in (self._ck, self._w):
            try:
                if c is self._w:
                    c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                c.close()
            except sqlite3.Error:
                pass
        while True:
            try:
                self._idle.get_nowait().close()
            except queue.Empty:
                break

    # ---------------------------------------------------------------------------------------------------- add
    def add(self, messages=None, changes=None):
        """Adds or updates messages once each (by Message-ID; a text by its account and own id): sender, recipients, subject, date, folders, flags and
        words, with reply lines and unsubscribe lines; takes out messages that are gone or no longer in a folder that counts. Small batches; a page
        press writes first. The shapes of a message are in the module text.
        Takes: messages (list of dicts); changes (what gate.act did to mail, or took back: {"type": mark_read, mark_unread, flag, unflag, archive, trash,
        delete_forever, move, take_back, or "undo:" and one of these; "items": [{"mailbox", "message_id"}]; "folder"}; or the daily compare's
        {"type": "here", "mailbox", "since", "until" (ms), "items": [every message that mailbox still has between them]}: the others of it are taken
        out), or {"type": "look", "on": bool}: a look begins or has ended, the fill gives way to it. One message the index cannot take is skipped and logged, the rest go in. Gives: {"added": n, "updated": n, "removed": n, "skipped": n}."""
        if changes and changes.get("type") == "look":
            self._look_on = time.monotonic() if changes.get("on") else None
            return {"added": 0, "updated": 0, "removed": 0, "skipped": 0}
        if threading.current_thread() is not self._bt:
            self._look_at = time.monotonic()
        rows, skipped = [], 0
        messages = list(messages or []) + self._from_changes(changes)
        if changes and changes.get("type") == "here":
            rows += self._not_here(changes)
        for m in messages:
            try:
                n = _norm(m) if isinstance(m, dict) else None
            except (ValueError, TypeError, AttributeError, OverflowError) as e:
                self.desk.log.error("index: one message is not readable and was skipped: %s: %s", type(e).__name__, e)
                n = None
            if n is None:
                skipped += 1
            else:
                rows.append(n)
        rows.sort(key=lambda m: m["date"] or 0)     # oldest first inside a batch: FTS5 keeps a batch in one piece only when ids rise
        out = {"added": 0, "updated": 0, "removed": 0, "skipped": skipped}
        for k in range(0, len(rows), CHUNK):
            part = rows[k:k + CHUNK]
            for what in self._put_all(part):
                out[what] += 1
            self._chunks += 1
            if self._chunks % 4 == 0:
                self._write(lambda c: c.execute("INSERT INTO fts(fts, rank) VALUES('merge', 300)"))
            self._fold()
        return out

    def _put_all(self, part):
        """One batch; when a message in it cannot be written, each on its own, and only that one is skipped. A fault of the file itself goes up."""
        try:
            return self._write(lambda c: [self._put(c, m) for m in part])
        except sqlite3.OperationalError:
            raise
        except Exception as e:  # noqa: BLE001
            if self._closed or isinstance(e, sqlite3.DatabaseError) and not isinstance(e, (sqlite3.ProgrammingError, sqlite3.DataError, sqlite3.IntegrityError)):
                raise
            if len(part) > 1:
                return [w for m in part for w in self._put_all([m])]
            self.desk.log.error("index: one message could not be kept and was skipped: %s: %s", type(e).__name__, e)
            return ["skipped"]

    def _not_here(self, ch):
        """The daily compare: the held mail of one mailbox in a span that Thunderbird no longer lists, as _put takes a message that is gone."""
        acct, (lo, hi) = str(ch.get("mailbox") or "").lower(), _span(ch.get("since"), ch.get("until"), 1 << 62)
        here = {n["key"] for n in (_norm(dict(i, mailbox=acct)) for i in ch.get("items") or []) if n}
        if not here:
            return []                                # an empty list is no proof that all is gone
        with self._read() as c:
            held = c.execute("SELECT DISTINCT m.id, m.key FROM copies c JOIN msgs m ON m.id=c.msg WHERE c.acct=? AND c.msg>=? AND c.msg<? "
                             "AND m.channel='mail'", (acct, lo, hi)).fetchall()
        return [{"key": r["key"], "mailbox": acct, "gone": True, "date": None} for r in held if r["key"] not in here]

    _INVERSE = {"mark_read": "mark_unread", "mark_unread": "mark_read", "flag": "unflag", "unflag": "flag"}

    @classmethod
    def _from_changes(cls, ch):
        """What gate.act did, as updates of held messages."""
        if not ch:
            return []
        t, folder = str(ch.get("type") or ""), ch.get("folder")
        if t.startswith("undo:"):
            t = t[5:]
            t = cls._INVERSE.get(t) or ("take_back" if t in ("archive", "trash", "move") else t)
            folder = folder or "inbox"
        out = []
        for i in ch.get("items") or []:
            u = {"mailbox": i.get("mailbox"), "message_id": i.get("message_id")}
            if t in ("mark_read", "mark_unread"):
                u["read"] = t == "mark_read"
            elif t in ("flag", "unflag"):
                u["flagged"] = t == "flag"
            elif t in ("trash", "delete_forever"):
                u["folders"] = []
            elif t == "archive":
                u["folders"] = [{"path": "Archive", "role": "archive"}]
            elif t in ("move", "take_back"):
                u["folders"] = [{"path": str(folder or "inbox"), "role": None}]
            else:
                continue
            out.append(u)
        return out

    def _folder_id(self, c, acct, path, role):
        if path.lower() in ("inbox", "sent", "archive") and c.execute("SELECT 1 FROM folders WHERE acct=? AND path=?", (acct, path)).fetchone() is None:
            same = c.execute("SELECT path FROM folders WHERE acct=? AND lower(role)=? LIMIT 1", (acct, path.lower())).fetchone()
            path = same[0] if same else path
        k = (acct, path)
        if k not in self._fcache:
            r = c.execute("SELECT id FROM folders WHERE acct=? AND path=?", k).fetchone()
            if r is None:
                top = c.execute("SELECT max(id) FROM folders").fetchone()[0]
                c.execute("INSERT INTO folders(id, acct, path, role) VALUES(?,?,?,?)", (max(FIRST_FOLDER, (top or 0) + 1), acct, path, role))
                r = c.execute("SELECT id FROM folders WHERE acct=? AND path=?", k).fetchone()
            self._fcache[k] = r[0]
        return self._fcache[k]

    @staticmethod
    def _under_archive(c, acct, path):
        """A folder under the mailbox's Archive, whatever that one is named (its role says so)."""
        return c.execute("SELECT 1 FROM folders WHERE acct=? AND role='archive' AND path<>'' AND substr(?, 1, length(path)+1)=path||'/' LIMIT 1",
                         (acct, path)).fetchone() is not None

    def _put(self, c, m):
        """One message into the open transaction. Gives "added", "updated", "removed" or "skipped"."""
        row = c.execute("SELECT id, state, sent FROM msgs WHERE key=?", (m["key"],)).fetchone()
        acct = m["mailbox"]
        if m["gone"] or (row is not None and m["folders"] is not None and not m["folders"]):
            return self._take_out(c, row, acct)
        if m["if_missing"] and row is not None and c.execute("SELECT 1 FROM copies WHERE acct=? AND msg=? LIMIT 1", (acct, row["id"])).fetchone():
            return "skipped"
        kind = "updated"
        if row is None:
            if m["date"] is None or m["folders"] == []:
                return "skipped"
            i = max(0, min(m["date"] // 1000, 1 << 33)) << 8
            while c.execute("SELECT 1 FROM msgs WHERE id=?", (i,)).fetchone():
                i += 1
            state = 0 if (m["words"] or m["channel"] != "mail") else 1
            c.execute("INSERT INTO msgs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (i, m["key"], m["mid"], m["channel"], m["date"], m["sender"], m["recips"], m["subject"], m["size"], state, m["sent"] or 0, 0,
                       m["thread"], m["in_reply_to"], m["refs"], m["unsub"], m["unsub_post"]))
            c.execute("INSERT INTO fts(rowid, sender, recips, subject, words) VALUES(?,?,?,?,?)", (i, m["sender"], m["recips"], m["subject"], m["words"] or ""))
            kind, sent = "added", m["sent"] or 0
        else:
            i, sent = row["id"], row["sent"]
            if m["channel"].startswith("addition:"):            # an add-on's message comes again as it is now: all of it (decision 168)
                c.execute("DELETE FROM fts WHERE rowid=?", (i,))
                c.execute("INSERT INTO fts(rowid, sender, recips, subject, words) VALUES(?,?,?,?,?)",
                          (i, m["sender"] or "", m["recips"] or "", m["subject"] or "", m["words"] or ""))
                c.execute("UPDATE msgs SET state=0, sender=?, recips=?, subject=?, thread=? WHERE id=?", (m["sender"], m["recips"], m["subject"], m["thread"], i))
            elif m["words"] and (row["state"] == 1 or m["channel"] != "mail"):     # the header (or a text's placeholder) came first; the words arrive later
                c.execute("DELETE FROM fts WHERE rowid=?", (i,))
                c.execute("INSERT INTO fts(rowid, sender, recips, subject, words) VALUES(?,?,?,?,?)",
                          (i, m["sender"] or "", m["recips"] or "", m["subject"] or "", m["words"]))
                c.execute("UPDATE msgs SET state=0 WHERE id=?", (i,))
            if m["sent"] and not sent:
                c.execute("UPDATE msgs SET sent=1 WHERE id=?", (i,))
                sent = 1
        old = c.execute("SELECT read, flag FROM copies WHERE acct=? AND msg=? LIMIT 1", (acct, i)).fetchone()
        rd = m["read"] if m["read"] is not None else (old["read"] if old else 0)
        fl = m["flag"] if m["flag"] is not None else (old["flag"] if old else 0)
        if m["channel"] != "mail":                              # a text, or an add-on's message: one copy, under its own account
            c.execute("INSERT OR REPLACE INTO copies VALUES(?,?,?,?,?)", (acct, TEXT_FOLDER, i, rd, fl))
        elif m["folders"] is not None:
            c.execute("DELETE FROM copies WHERE acct=? AND msg=?", (acct, i))
            listed = False
            for path, role in m["folders"]:
                c.execute("INSERT OR REPLACE INTO copies VALUES(?,?,?,?,?)", (acct, self._folder_id(c, acct, path, role), i, rd, fl))
                listed = listed or not (_hidden(role, path) or self._under_archive(c, acct, path))
            if listed:
                c.execute("INSERT OR REPLACE INTO copies VALUES(?,?,?,?,?)", (acct, ALL, i, rd, fl))
                if sent:
                    c.execute("INSERT OR REPLACE INTO copies VALUES(?,?,?,?,?)", (acct, SENT, i, rd, fl))
        elif m["read"] is not None or m["flag"] is not None:
            c.execute("UPDATE copies SET read=?, flag=? WHERE acct=? AND msg=?", (rd, fl, acct, i))
        if m["channel"] == "mail":
            c.execute("UPDATE msgs SET shown=EXISTS(SELECT 1 FROM copies WHERE msg=? AND folder=?) WHERE id=?", (i, ALL, i))
        return kind

    def _take_out(self, c, row, acct):
        if row is None:
            return "skipped"
        i = row["id"]
        c.execute("DELETE FROM copies WHERE acct=? AND msg=?", (acct, i))
        if c.execute("SELECT 1 FROM copies WHERE msg=? LIMIT 1", (i,)).fetchone() is None:
            c.execute("DELETE FROM msgs WHERE id=?", (i,))
            c.execute("DELETE FROM fts WHERE rowid=?", (i,))
        else:
            c.execute("UPDATE msgs SET shown=EXISTS(SELECT 1 FROM copies WHERE msg=? AND folder=?) WHERE id=?", (i, ALL, i))
        return "removed"

    # -------------------------------------------------------------------------------------------------- reading
    def _headers(self, c, rows, acct=None):
        out = []
        for r in rows:
            cps = c.execute("SELECT c.acct, c.folder, c.read, c.flag, f.path FROM copies c LEFT JOIN folders f ON f.id=c.folder WHERE c.msg=?", (r["id"],)).fetchall()
            mine = [x for x in cps if acct is None or x["acct"] == acct] or cps
            out.append({"id": r["id"], "channel": r["channel"], "mailbox": mine[0]["acct"] if mine else "", "message_id": r["mid"], "thread": r["thread"],
                        "date": r["date"], "from": r["sender"], "to": r["recips"], "subject": r["subject"], "sent": bool(r["sent"]),
                        "read": all(x["read"] for x in mine) if mine else False, "flagged": any(x["flag"] for x in mine),
                        "folders": sorted({x["path"] for x in mine if x["path"]}), "words_wanted": bool(r["state"])})
        return out

    @staticmethod
    def _page(page):
        p = page if isinstance(page, dict) else {}
        return int(p.get("before") or (1 << 62)), max(1, min(int(p.get("n") or 50), 500))

    def search(self, words=None, who=None, sender=None, recipient=None, subject=None, date_from=None, date_to=None, mailbox=None, message_id=None,
               thread=None, channel=None, page=None):
        """Fast search over mail and stored texts. words: full text (every word needed); who: a name or address in the sender or the recipients (or
        sender / recipient / subject on their own); date_from, date_to: ms or ISO date (to is exclusive); mailbox: an address, or a text account;
        channel: "mail" or "text"; message_id: one message; thread: a Message-ID of the thread, or a text conversation; page: {"before": cursor, "n": 50}.
        Words with no letter or number in them find nothing; a date that cannot be read is refused (ValueError).
        Gives: {"headers": [header, newest first], "next": cursor or None}."""
        before, n = self._page(page)
        mailbox = str(mailbox).lower() if mailbox and channel != "text" else mailbox or None
        channel = {"email": "mail", "": None}.get(channel, channel)
        lo, hi = _span(date_from, date_to, before)
        asked = [(words, None), (who, "{sender recips}"), (sender, "sender"), (recipient, "recips"), (subject, "subject")]
        parts = [_fts_phrase(t, col) for t, col in asked if t not in (None, "")]
        if None in parts or any(v and not _bare(v) for v in (message_id, thread)):
            return {"headers": [], "next": None}                  # asked for something with nothing in it to look for: nothing has it
        with self._read() as c:
            def keep(r):
                return (channel is None or r["channel"] == channel) and (
                    mailbox is None or c.execute("SELECT 1 FROM copies WHERE msg=? AND acct=? LIMIT 1", (r["id"], mailbox)).fetchone() is not None)
            got, q = [], " AND ".join("(%s)" % p for p in parts)      # a column's words cannot simply follow others in FTS5
            if message_id or thread:
                if message_id:
                    rows = c.execute("SELECT * FROM msgs WHERE mid=? AND id>=? AND id<? ORDER BY id DESC", (_bare(message_id), lo, hi)).fetchall()
                else:
                    t = _bare(thread)
                    own = c.execute("SELECT thread FROM msgs WHERE mid=? LIMIT 1", (t,)).fetchone()
                    rows = c.execute("SELECT * FROM msgs WHERE thread=? AND id>=? AND id<? ORDER BY id DESC", (own["thread"] if own else t, lo, hi)).fetchall()
                got = [r for r in rows if keep(r) and (not q or c.execute("SELECT 1 FROM fts WHERE fts MATCH ? AND rowid=?", (q, r["id"])).fetchone())]
            elif parts:
                last, scanned = hi, 0
                while len(got) <= n and scanned < 40000:
                    size = max(4 * n, 200)
                    rows = c.execute("SELECT m.* FROM (SELECT rowid r FROM fts WHERE fts MATCH ? AND rowid>=? AND rowid<? ORDER BY rowid DESC LIMIT ?) "
                                     "JOIN msgs m ON m.id=r", (q, lo, last, size)).fetchall()
                    scanned += len(rows)
                    got += [r for r in rows if keep(r)]
                    if len(rows) < size:
                        break
                    last = rows[-1]["id"]
            else:
                last = hi
                while len(got) <= n:
                    size = max(4 * n, 200)
                    rows = c.execute("SELECT * FROM msgs WHERE id>=? AND id<? ORDER BY id DESC LIMIT ?", (lo, last, size)).fetchall()
                    got += [r for r in rows if keep(r)]
                    if len(rows) < size:
                        break
                    last = rows[-1]["id"]
            more = len(got) > n
            return {"headers": self._headers(c, got[:n], mailbox), "next": got[n - 1]["id"] if more else None}

    def list(self, mailbox=None, folder=None, date_from=None, date_to=None, page=None):
        """A folder or a span of dates for the page, newest first, each message once, from the ready-made list kept current as mail is added. Sent is
        every message whose From is yours. A folder named Archive, and Gmail's All Mail, are not listed (they are found by search); a message
        archived elsewhere is no longer in the Inbox list.
        Takes: mailbox (address; none = all mailboxes), folder (a role: inbox, sent; or a folder path; none = every listed folder), date_from, date_to
        (ms or ISO date; to exclusive), page {"before": cursor, "n": 50}. Gives: {"headers": [header], "next": cursor or None}."""
        before, n = self._page(page)
        mailbox = str(mailbox).lower() if mailbox else None
        lo, hi = _span(date_from, date_to, before)
        want = str(folder or "").strip().lower()
        with self._read() as c:
            accts = [mailbox] if mailbox else [r[0] for r in c.execute("SELECT DISTINCT acct FROM copies WHERE folder=?", (ALL,))]
            found = {}
            for a in accts:
                if want in ("", "all"):
                    fids = [ALL]
                elif want == "sent":
                    fids = [SENT]
                else:
                    fids = [r["id"] for r in c.execute("SELECT id, role, path FROM folders WHERE acct=? AND (lower(role)=? OR lower(path)=?)", (a, want, want))
                            if not (_hidden(r["role"], r["path"]) or self._under_archive(c, a, r["path"]))]
                for f in fids:
                    for r in c.execute("SELECT msg, read, flag FROM copies WHERE acct=? AND folder=? AND msg>=? AND msg<? ORDER BY msg DESC LIMIT ?",
                                       (a, f, lo, hi, n + 1)):
                        found.setdefault(r["msg"], a)
            ids = sorted(found, reverse=True)[:n + 1]
            rows = [c.execute("SELECT * FROM msgs WHERE id=?", (i,)).fetchone() for i in ids]
            heads = [h for r in rows if r for h in self._headers(c, [r], found[r["id"]])]
            more = len(heads) > n
            return {"headers": heads[:n], "next": heads[n - 1]["id"] if more else None}

    # ----------------------------------------------------------------------------------------------------- build
    def build(self, mailboxes=None, folders=None):
        """Runs on its own inside the server, always: one week at a time on all mailboxes together, starting at the present and working back through
        all the back mail. Empty weeks never end it: past the look-back span, after a year without mail, it asks for several weeks at once, more each
        time, down to 1970, so the oldest is known to be in. A mailbox's week counts as done only when everything of it is in the index; a stop loses
        nothing, and the next start takes up where it was. Thunderbird away is waited for; a week that keeps failing is left and tried again every 10
        minutes. Gives way to the 15-minute look (it waits while another thread is adding mail), never makes cards, and waits while checking is off.
        Called again it only reports.
        Decision 172: folders ({mailbox: [the folder paths Thunderbird shows]}): a mailbox showing a folder the index has not read before has all of
        its back mail read again, as at the start, so that folder's mail is found too; never a card. The folders it was read with are kept (meta
        folders:<mailbox>); with none kept yet, the folders it holds mail in stand for them.
        Takes: mailboxes (optional: addresses to add to the ones kept; the first call, or a new mailbox, starts or restarts the work), folders (optional).
        Gives: {"running", "done" (the oldest mail is reached), "weeks_done", "oldest_ms" (how far back it has got), "mailboxes", "waiting" (why it
        waits, or empty), "gaps" (mailbox and week that could not be read yet), "again" (mailboxes being read again for new folders, with the weeks
        read so far)}."""
        with self._bl:
            for acct, paths in (folders or {}).items():
                self._new_folders(str(acct).lower(), sorted({str(x) for x in paths or [] if x}))
            if mailboxes:
                have = self._boxes()
                new = sorted(set(have) | {str(m).lower() for m in mailboxes if m})
                if new != have:
                    self._write(lambda c: c.execute("INSERT OR REPLACE INTO meta VALUES('mailboxes', ?)", (",".join(new),)), press=False)
                    self._status["done"] = False
            if self._bt is None or not self._bt.is_alive():
                if not self._halt.is_set():
                    self._bt = threading.Thread(target=self._run, name="index-build", daemon=True)
                    self._status["running"] = True
                    self._bt.start()
            else:
                self._wake.set()
        return self._progress()

    def _new_folders(self, acct, paths):
        if not acct or not paths:
            return
        with self._read() as c:
            r = c.execute("SELECT v FROM meta WHERE k=?", ("folders:" + acct,)).fetchone()
            known = set(json.loads(r[0])) if r else {x[0] for x in c.execute("SELECT path FROM folders WHERE acct=?", (acct,))}
            read = c.execute("SELECT 1 FROM points WHERE acct=? LIMIT 1", (acct,)).fetchone() is not None
        new = [x for x in paths if x not in known]
        if not new and r:
            return
        keep = json.dumps(sorted(known | set(paths)))
        def go(c):
            c.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", ("folders:" + acct, keep))
            if new and read:
                c.execute("DELETE FROM points WHERE acct=?", (acct,))
        self._write(go, press=False)
        if new and read:
            self.desk.log.info("index: %s shows %d folders not read before (%s); all of its back mail is read again", acct, len(new), ", ".join(new)[:500])
            if acct not in self._status["again"]:
                self._status["again"].append(acct)
            self._status["done"] = False
            self._wake.set()

    def _boxes(self):
        with self._read() as c:
            r = c.execute("SELECT v FROM meta WHERE k='mailboxes'").fetchone()
        return [x for x in (r[0].split(",") if r else []) if x]

    def _progress(self):
        with self._read() as c:
            done = c.execute("SELECT count(*) FROM (SELECT week FROM points GROUP BY week)").fetchone()[0]
            low = c.execute("SELECT min(week) FROM points WHERE at>0").fetchone()[0]
            again = {a: c.execute("SELECT count(*) FROM points WHERE acct=?", (a,)).fetchone()[0] for a in self._status["again"]}
        s = self._status
        return {"running": bool(self._bt and self._bt.is_alive()), "done": s["done"], "weeks_done": done, "oldest_ms": None if low is None else low * WEEK,
                "mailboxes": self._boxes(), "waiting": s["waiting"], "gaps": list(s["gaps"]), "again": [{"mailbox": a, "weeks_read": n} for a, n in again.items()]}

    def _wait(self, seconds, why=""):
        if self._halt.is_set():
            return
        self._status["waiting"] = why
        self._wake.wait(seconds)
        self._wake.clear()
        self._status["waiting"] = ""

    def _run(self):
        self._tries, self._aside, self._row = {}, {}, {}     # (mailbox, week) -> fails; (mailbox, week or None) -> left until; weeks failed in a row
        try:
            while not self._halt.is_set():
                try:
                    self._step()
                except Exception as e:  # noqa: BLE001 - whatever went wrong, the fill goes on later: it never ends by itself
                    if self._halt.is_set() or self._closed:
                        break
                    self.desk.log.exception("index build: %s; it goes on in 30 seconds", e)
                    self._wait(30, "something went wrong; trying again")
        finally:
            self._status["running"] = False

    def _step(self):
        if not line(self.desk, "settings.get", lambda: self.desk.settings.get("checking"), True):
            return self._wait(30, "checking is off")
        on, now = self._look_on, time.monotonic()
        if (on is not None and now - on < 1800) or now - self._look_at < 1:
            return self._wait(1, "giving way to the look")
        self._aside = {k: t for k, t in self._aside.items() if t > time.monotonic()}
        boxes = self._boxes()
        work = self._next_week([a for a in boxes if (a, None) not in self._aside])
        self._status["gaps"] = sorted([a, w] for a, w in self._aside if w is not None)
        if work is None:
            self._status["done"] = bool(boxes) and not self._aside
            if self._status["done"] and self._status["again"]:
                self.desk.log.info("index: all back mail read again for %s", ", ".join(self._status["again"]))
                self._status["again"] = []
            return self._wait(600 if self._status["done"] else 30, "" if self._status["done"] else "a mailbox did not answer; trying again" if boxes else "no mailbox yet")
        oldest, week, accts = work
        self._status["done"] = False
        failed, away = self._weeks(oldest, week, accts)
        for a in accts:
            if a not in failed:
                self._row[a] = 0
                self._tries.pop((a, week), None)
        if away:
            return self._wait(30, "Thunderbird is not linked")               # nobody's fault: the week stays next
        for a in failed:
            n = self._tries[(a, week)] = self._tries.get((a, week), 0) + 1
            if n >= 5:                                                       # left for now, so the others are not held up
                self._aside[(a, week)] = time.monotonic() + ASIDE_S
                self._row[a] = self._row.get(a, 0) + 1
                if self._row[a] >= 3:
                    self._aside[(a, None)] = time.monotonic() + ASIDE_S
        if failed:
            self._wait(5 if self._aside else 30, "a mailbox did not answer; trying again")
        elif self.pause:
            self._halt.wait(self.pause)

    def _next_week(self, boxes):
        """(oldest week, newest week, mailboxes still to read there) for the newest week not finished, or None when all is read down to 1970. A week is
        finished for a mailbox when it was read whole and, if it was still running then, read once more when it has been over for a day (new mail
        comes from the look with its words; that one reading only catches what a look could not read). More than one week at a time only after a long
        stretch without mail, and never when that failed before."""
        now = int(self._now() * 1000)
        top = now // WEEK
        look = int(line(self.desk, "settings.get", lambda: self.desk.settings.get("look_back_days"), 365) or 365) // 7 + 1
        with self._read() as c:
            pts = {(r["acct"], r["week"]): r for r in c.execute("SELECT * FROM points")}
        empty = 0
        for w in range(top, -1, -1):
            todo, total = [], 0
            for a in boxes:
                p = pts.get((a, w))
                total += p["n"] if p else 0
                over = (w + 1) * WEEK + DAY
                if (a, w) not in self._aside and (p is None or (p["at"] < over <= now)):
                    todo.append(a)
            if todo:
                low = w
                if top - w >= look and empty >= self.empty_weeks and not any(self._tries.get((a, w)) for a in todo):
                    while low > 0 and w - low + 1 < empty // 4 and all((a, low - 1) not in self._aside and ((a, low - 1) not in pts) == (a in todo) for a in boxes):
                        low -= 1
                return low, w, todo
            empty = 0 if total else empty + 1
        return None

    def _weeks(self, oldest, week, accts):
        """Reads the weeks oldest..week from the given mailboxes and adds them. Gives (mailboxes whose weeks are not in the index, True when
        Thunderbird is simply not linked)."""
        try:
            got = line(self.desk, "mailsvc.fetch_range", lambda: self.desk.mailsvc.fetch_range(mailboxes=accts, from_ms=oldest * WEEK, to_ms=(week + 1) * WEEK),
                       raises=True)
        except Exception as e:  # noqa: BLE001 - the link may fail; the week is tried again
            self.desk.log.error("index build: week %d not read: %s: %s", week, type(e).__name__, e)
            return list(accts), "not linked" in str(e)
        if got is None or self._halt.is_set():
            return list(accts), True
        errors = got.get("errors") or {}
        failed = [a for a in accts if a in errors]
        msgs = got.get("messages") or []
        self.add(messages=msgs)
        counts = {}
        for m in msgs:
            k = (str(m.get("mailbox", "")).lower(), min(max((_ms(m.get("date")) or 0) // WEEK, oldest), week))
            counts[k] = counts.get(k, 0) + 1
        at = int(self._now() * 1000)
        self._write(lambda c: [c.execute("INSERT OR REPLACE INTO points VALUES(?,?,?,?)", (a, w, at, counts.get((a, w), 0)))
                               for a in accts if a not in errors for w in range(oldest, week + 1)], press=False)
        return failed, len(failed) == len(accts) and all("not linked" in str(errors[a]) for a in failed)
