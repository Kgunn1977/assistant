"""The one database file every part keeps its own tables in, opened only by the desk's own process.

Not a part of the map: a small shared helper. Each part makes its own tables with `ensure` and reads and writes them through
`read` and `write`. There is one write lock; a write made while a page press is being handled (`page_turn`) goes before
waiting background writes. The log is checkpointed on its own connection, outside the write lock (the fix proven in P20).

    db = dbx.open(data_dir)
    db.ensure("CREATE TABLE IF NOT EXISTS ...")
    with db.write() as con: con.execute(...)
    with db.read() as con: con.execute(...).fetchall()
"""
import builtins
import contextlib
import os
import queue
import sqlite3
import threading

try:
    import msvcrt
except ImportError:  # pragma: no cover - the desk runs on Windows
    msvcrt = None

FILE = "assistant.db"
_dbs = {}
_dbs_lock = threading.Lock()
_local = threading.local()


class Busy(RuntimeError):
    """Another process holds this data folder's database."""


def safe(v):
    """A value SQLite can keep: words with half an emoji (mail cut by length) get a mark in its place, anything but words, numbers and bytes is
    kept as its text. Without it one such message stopped a whole look (fault 2)."""
    if v is None or isinstance(v, (bytes, float)):
        return v
    if isinstance(v, int):
        return v if -(1 << 63) <= v < (1 << 63) else str(v)
    return str(v).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


@contextlib.contextmanager
def page_turn():
    """Marks the current thread as handling a page press: its writes go before background writes."""
    before = getattr(_local, "page", False)
    _local.page = True
    try:
        yield
    finally:
        _local.page = before


def open(data_dir):  # noqa: A001
    """The one Db for this data folder (made once per process).  Takes: data folder.  Gives: Db."""
    path = os.path.abspath(os.path.join(data_dir, FILE))
    with _dbs_lock:
        db = _dbs.get(path)
        if db is None or db.closed:
            db = _dbs[path] = Db(path)
        return db


def close_all():
    """Closes every open Db of this process (on stop, and between tests)."""
    with _dbs_lock:
        for db in list(_dbs.values()):
            db.close()
        _dbs.clear()


class Db:
    def __init__(self, path):
        self.path = path
        self.closed = False
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._lockfile = None
        if msvcrt is not None:  # only this process may open it
            self._lockfile = builtins.open(path + ".lock", "a+")
            try:
                self._lockfile.seek(0)
                msvcrt.locking(self._lockfile.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                self._lockfile.close()
                raise Busy(f"another assistant process holds {path}")
        self._w = self._connect()
        self._w.execute("PRAGMA journal_mode=WAL")
        self._w.execute("PRAGMA wal_autocheckpoint=0")   # checkpoints run on their own connection, outside the lock
        self._cond = threading.Condition()
        self._held = False
        self._page_waiting = 0
        self._writes = 0
        self._idle = queue.LifoQueue()

    def _connect(self):
        con = sqlite3.connect(self.path, timeout=30, check_same_thread=False, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def ensure(self, script):
        """Makes a part's tables if they are missing.  Takes: SQL script.  Gives: nothing."""
        with self.write() as con:
            for stmt in [s for s in script.split(";") if s.strip()]:
                con.execute(stmt)

    @contextlib.contextmanager
    def write(self, page=None, durable=False):
        """The one write lock, as a transaction; page writes go first.  Takes: page (default: this thread's mark),
        durable (True: this one commit is synced to disk before it returns, so a power cut cannot roll it back; the
        safety gate's "not known" write before a hand-over).  Gives: connection."""
        page = getattr(_local, "page", False) if page is None else page
        with self._cond:
            if page:
                self._page_waiting += 1
            try:
                while self._held or (not page and self._page_waiting):
                    self._cond.wait()
            finally:
                if page:
                    self._page_waiting -= 1
            if self.closed:
                raise sqlite3.OperationalError("the assistant is stopping: its database is closed")
            self._held = True
        try:
            if durable:
                self._w.execute("PRAGMA synchronous=FULL")
            try:
                self._w.execute("BEGIN IMMEDIATE")
                try:
                    yield self._w
                    self._w.execute("COMMIT")
                except BaseException:
                    self._w.execute("ROLLBACK")
                    raise
            finally:
                if durable:
                    self._w.execute("PRAGMA synchronous=NORMAL")
        finally:
            with self._cond:
                self._held = False
                self._writes += 1
                due = self._writes % 200 == 0
                self._cond.notify_all()
        if due:
            self.checkpoint()

    @contextlib.contextmanager
    def read(self):
        """A read connection from a small pool.  Gives: connection."""
        try:
            con = self._idle.get_nowait()
        except queue.Empty:
            con = self._connect()
        try:
            yield con
        finally:
            if self.closed or self._idle.qsize() >= 8:
                con.close()
            else:
                self._idle.put(con)

    def checkpoint(self):
        """Moves the log into the file, on its own connection, never inside the write lock."""
        con = self._connect()
        try:
            con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        finally:
            con.close()

    def close(self):
        with self._cond:
            if self.closed:
                return
            self.closed = True                       # no new write begins; one under way (a look still running at a stop) ends first
            self._cond.notify_all()
            self._cond.wait_for(lambda: not self._held, timeout=5)
        try:
            self.checkpoint()
        except sqlite3.Error:
            pass
        while True:
            try:
                self._idle.get_nowait().close()
            except queue.Empty:
                break
        self._w.close()
        if self._lockfile is not None:
            try:
                self._lockfile.seek(0)
                msvcrt.locking(self._lockfile.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self._lockfile.close()
