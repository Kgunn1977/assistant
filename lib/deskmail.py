"""The Claude app mail connector's shared code (map part "appmail"): where its settings come from, how it reads the keys the assistant
locked away at first run, how it asks the add-on's door and the assistant's tool door, and how it opens the search index read-only.

Settings, each from the environment, else plugin\\config.json, else the build default:
  DESK_DATA       the assistant's data folder                      (default: ..\\devdata beside this plugin)
  DESK_HOME       the folder that holds the assistant package      (default: the folder above this plugin)
  DESK_DOOR       the assistant's tool door                        (default: http://127.0.0.1:8770/door)
  DESK_ADDON_DOOR the add-on's read-only door                 (default: http://127.0.0.1:48792)

Keys: the assistant writes them once, at first run, into <data>\\secrets.dpapi: a JSON file of name -> DPAPI blob (the same file Secrets
keeps, locked to this Windows account). The connector reads two names from it and never prints, logs or returns either:
  "door token"      sent to the add-on's door in the header X-Desk-Token
  "connector pass"  sent to the assistant's tool door in the header X-Desk-Pass (role "app": leave the one-time mark, send)
"""
import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import importlib
import json
import os
import queue
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_ROOT = os.path.dirname(PLUGIN)
SECRETS_FILE = "secrets.dpapi"
_ENTROPY = b"new-desk/accounts/v1"                   # the same entropy assistant\accounts.py locks with
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # loopback goes direct, never via a proxy


def config():
    cfg = {}
    try:
        with open(os.path.join(PLUGIN, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        pass
    pick = lambda env, key, default: os.environ.get(env) or cfg.get(key) or default      # noqa: E731
    return {"data_dir": pick("DESK_DATA", "data_dir", os.path.join(BUILD_ROOT, "devdata")),
            "desk_home": pick("DESK_HOME", "desk_home", BUILD_ROOT),
            "desk_door": pick("DESK_DOOR", "desk_door", "http://127.0.0.1:8770/door"),
            "addon_door": pick("DESK_ADDON_DOOR", "addon_door", "http://127.0.0.1:48792")}


# ------------------------------------------------------------------------------------------------------------ keys
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def secret(name, data_dir=None):
    """A key from the locked file, or None when the assistant has not written it (or this account cannot open it). Never printed."""
    path = os.path.join(data_dir or config()["data_dir"], SECRETS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            blob = json.load(f).get(name)
        if not blob:
            return None
        src, _k1 = _blob(base64.b64decode(blob))
        ent, _k2 = _blob(_ENTROPY)
        out = _Blob()
        if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)):
            return None
        try:
            return ctypes.string_at(out.pbData, out.cbData).decode("utf-8")
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
    except (OSError, ValueError, AttributeError):
        return None


def fingerprint(obj):
    """The same print the assistant's gate makes of an email: sha256 of the canonical JSON."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


# ----------------------------------------------------------------------------------------------- the assistant's tool door
def desk_door(body, cfg=None, timeout=120):
    """POST to the assistant's tool door with the connector's pass. Gives the assistant's answer; {"ok": False, "desk_off": True, "why"} when nothing
    took the request; {"ok": False, "no_answer": True, "why"} when no answer came that can be read (what it did, if anything, is not known)."""
    cfg = cfg or config()
    key = secret("connector pass", cfg["data_dir"])
    if not key:
        return {"ok": False, "refused": True, "why": "The connector's pass is not there: the assistant has not been set up on this computer yet."}
    req = urllib.request.Request(cfg["desk_door"], data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Desk-Pass": key})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read() or b"{}")
        except ValueError:
            return {"ok": False, "why": "The assistant answered HTTP %s." % e.code}
    except (urllib.error.URLError, OSError, ValueError) as e:
        if isinstance(getattr(e, "reason", e), ConnectionRefusedError):
            return {"ok": False, "desk_off": True, "why": "The assistant is not running, so this needs it. Start the assistant and ask again."}
        return {"ok": False, "no_answer": True, "why": "The assistant did not answer (%s)." % type(getattr(e, "reason", e)).__name__}


# ------------------------------------------------------------------------------------------------ the add-on's door
def addon_door(path, params=None, cfg=None, timeout=60):
    """GET from the add-on's read-only door (works with the assistant off). Gives the answer's JSON, or {"ok": False, "why"}."""
    cfg = cfg or config()
    token = secret("door token", cfg["data_dir"])
    if not token:
        return {"ok": False, "why": "The door's token is not there: the assistant has not been set up on this computer yet."}
    q = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")})
    req = urllib.request.Request(cfg["addon_door"].rstrip("/") + path + ("?" + q if q else ""), method="GET", headers={"X-Desk-Token": token})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return {"ok": False, "why": "The mail add-on's door refused this (HTTP %s)." % e.code}
    except (urllib.error.URLError, OSError, ValueError):
        return {"ok": False, "why": "The mail add-on's door does not answer. Thunderbird must be running with the add-on."}


# ------------------------------------------------------------------------------------------------------ the index
def _index_class(home):
    """The index code of the program in `home`: from its package `assistant`, else from its package `desk` (a copy not yet moved)."""
    if home not in sys.path:
        sys.path.insert(0, home)
    for name in ("assistant", "desk"):
        if os.path.isfile(os.path.join(home, name, "index.py")):
            return importlib.import_module(name + ".index").Index
    raise FileNotFoundError("The search index code is not in the folder that holds the program.")


def open_index(cfg=None):
    """The assistant's search index file, opened read-only (never through Thunderbird, never the store), for this one call: every
    connection it makes is closed as soon as it is used, and none is kept waiting. Gives the index's own search and list, on a copy of
    the class that cannot write. Raises FileNotFoundError when there is no index file yet."""
    cfg = cfg or config()
    path = os.path.join(cfg["data_dir"], "index.db")
    if not os.path.isfile(path):
        raise FileNotFoundError("The search index does not exist yet (it is made by the assistant).")
    Index = _index_class(cfg["desk_home"])

    class ReadOnlyIndex(Index):
        def __init__(self, p):                       # no schema, no write connection, no threads
            self.desk, self.path, self._idle, self._closed = None, p, queue.LifoQueue(), True   # closed: each read closes its connection

        def _open(self):
            c = sqlite3.connect(Path(self.path).as_uri() + "?mode=ro", uri=True, isolation_level=None, check_same_thread=False, timeout=30)
            c.row_factory = sqlite3.Row
            for p in ("cache_size=-32000", "mmap_size=0", "temp_store=MEMORY", "busy_timeout=30000"):
                c.execute("PRAGMA " + p)
            return c

        def newest_mail(self):
            """The date (ms) of the newest mail held. Mail dated later than the file was last written is wrongly dated (junk does this) and
            does not count: with it, everything that came since would never be asked for."""
            last = os.path.getmtime(self.path)
            try:
                wal = os.stat(self.path + "-wal")
                last = max(last, wal.st_mtime) if wal.st_size else last
            except OSError:
                pass                                 # no such file: the index was closed
            with self._read() as c:
                r = c.execute("SELECT max(date) FROM msgs WHERE channel='mail' AND date<=?", (int(min(last, time.time()) * 1000),)).fetchone()
            return int(r[0]) if r and r[0] else 0

    return ReadOnlyIndex(path)
