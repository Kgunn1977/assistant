"""Texts: the desk's side of the text connection.

The unchanged textlink.py (with messages-link.exe) runs in a small hidden helper process (textlink\\host.py) that this part
starts. The helper reaches this part over loopback HTTP, with a token this part makes, under the paths routes() returns.
The store is opened only by the server process; the helper never touches it.

Item handed to the link: {"id", "text", "gl" (the link's conversation id or ""), "phone"}.
Result of send_raw: {"result": "sent" | "not sent" | "not known", "why": plain words}.
"""
import datetime as dt
import hmac
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
import time

from assistant.gate import is_gate_key

TAKE_SECONDS = 60          # a queued text not taken by the link in this long is withdrawn as not sent
REPORT_SECONDS = 150       # a taken text with no report in this long is not known (the link itself waits 120 s for the exe)
FRESH_SECONDS = 300        # the link's heartbeat older than this: it is not running (textlink.py's own limit)
AGAIN_FIRST = 10           # a helper that ended by itself is started again after this long (its messages-link.exe needs up to 8 s to end) ...
AGAIN_MAX = 300            # ... each wait twice the last, never longer than this
AGAIN_SAY = 3              # after this many starts in a row that did not last, status says so
SETTLED_SECONDS = 60       # a helper started again counts as back once it has run this long ...
GOOD_SECONDS = 600         # ... and after this long its earlier endings are forgotten
UNSURE = "it is not known whether"
NO_TEXT = "(a picture or file)"
MAILBOX = "texts"          # the mailbox name of every text in the store and the index
SENDING = "sending_on"                          # settings name read by next_send
FIRST_CONNECTED = "text_link_first_connected"   # settings name saved once by status
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "textlink", "host.py")


STOP_SECONDS = 12          # the stop waits this long for the helper and what it started, then ends what still runs


def _children(pid):
    """Every process started by pid, and by those in turn (Windows' process list). An empty set elsewhere or on any error."""
    if os.name != "nt":
        return set()
    import ctypes
    import ctypes.wintypes as wt

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wt.HANDLE
    snap = k.CreateToolhelp32Snapshot(0x2, 0)                 # TH32CS_SNAPPROCESS
    if not snap or snap == wt.HANDLE(-1).value:
        return set()
    parent = {}
    try:
        e = Entry()
        e.dwSize = ctypes.sizeof(Entry)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            parent[e.th32ProcessID] = e.th32ParentProcessID
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    found, todo = set(), [pid]
    while todo:
        p = todo.pop()
        for c, pp in parent.items():
            if pp == p and c not in found and c != pid:
                found.add(c)
                todo.append(c)
    return found


def _wait_end(pid, seconds):
    """True when the process has ended (or cannot be seen) within seconds."""
    if os.name != "nt":
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k.OpenProcess(0x00100000, False, pid)                  # SYNCHRONIZE
    if not h:
        return True
    try:
        return k.WaitForSingleObject(h, int(seconds * 1000)) == 0
    finally:
        k.CloseHandle(h)


def _end(pid):
    if os.name != "nt":
        return
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k.OpenProcess(0x0001 | 0x00100000, False, pid)         # PROCESS_TERMINATE, SYNCHRONIZE
    if h:
        try:
            k.TerminateProcess(h, 1)
            k.WaitForSingleObject(h, 5000)
        finally:
            k.CloseHandle(h)


def _on(v):
    return v is True or str(v).strip().lower() in ("on", "true", "yes", "1")


def _mime(m):
    """A received file's type, from its name or ending; "image" when the link only says it is a picture."""
    ext = str(m.get("ext") or "").lstrip(".")
    return mimetypes.guess_type("x." + ext if ext else str(m.get("name") or ""))[0] or ("image" if m.get("image") else None)


class Texts:
    def __init__(self, desk, now=None):
        self.desk = desk
        self._now = now or time.time
        self._cv = threading.Condition()
        self._q = {}                       # id -> entry
        self._n = 0
        self._token = secrets.token_hex(16)
        self._proc = None
        self._life = threading.RLock()     # starting, starting again and stopping the helper: one at a time
        self._stopping = threading.Event()
        self._down = False                 # it ended by itself and is waiting to be started again
        self._tries = 0                    # starts again in a row since it last ran well
        self._spawned = 0.0
        self._env = None
        self._replies = {}
        self._rid = 0
        self._root = os.path.join(desk.data_dir, "texts")
        self._state_file = os.path.join(self._root, "state", "messages_link.json")
        os.makedirs(os.path.join(self._root, "state"), exist_ok=True)
        os.makedirs(os.path.join(self._root, "logs"), exist_ok=True)
        self._queue_file = os.path.join(self._root, "state", "assistant_queue.json")

    # ------------------------------------------------------------------ the helper process
    def start(self, url="http://127.0.0.1:8770", test_exe=None):
        """Starts the helper process, hidden, and withdraws texts left queued from before. A helper that ends by itself is started again,
        waiting longer each time (at most 5 minutes), until the server stops. Args: url of the page server (loopback), test_exe (tests only).
        Result: {"running": bool, "why": words}."""
        with self._life:
            if self._down:
                return {"running": False, "why": "The texts helper ended by itself and is about to be started again."}
            if self._proc is not None:
                return {"running": True, "why": ""}
            self._withdraw_before()
            if not os.path.isfile(HOST):
                return {"running": False, "why": "The text link's files are missing from this computer."}
            self._env = dict(os.environ, DESK_TEXTS_URL=url, DESK_TEXTS_TOKEN=self._token, DESK_DATA_DIR=self.desk.data_dir)
            if test_exe:
                self._env["DESK_TEXTLINK_TEST_EXE"] = test_exe
            self._stopping, self._tries = threading.Event(), 0
            try:
                self._spawn()
            except OSError as e:
                self._down = True
                threading.Thread(target=self._again, args=(None, self._stopping), daemon=True).start()
                return {"running": False, "why": f"The texts helper could not be started ({type(e).__name__}); it is being tried again."}
        return {"running": True, "why": ""}

    def _spawn(self):                           # caller holds _life
        self._proc = subprocess.Popen([sys.executable, HOST], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self._env,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), cwd=os.path.dirname(HOST))
        self._down, self._spawned = False, self._now()
        threading.Thread(target=self._watch, args=(self._proc, self._stopping), daemon=True).start()
        self.log("helper process started")

    def _watch(self, p, stopping):
        """Reads the helper until it ends. Ended by itself, not by _stop: it is started again."""
        try:
            self._read_helper(p)
        except (OSError, ValueError):           # its output was closed by _stop
            pass
        with self._life:
            if stopping.is_set() or self._proc is not p:
                return
            self._down = True                   # from here on no text is queued for it; one already queued waits its 60 seconds for the next helper
        try:
            p.wait(timeout=12)
        except subprocess.TimeoutExpired:       # it closed its output and hangs: two helpers must never run at once
            p.kill()
            p.wait()
        for box in list(self._replies.values()):
            box[0].set()                        # nobody waits for an answer that cannot come
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except (OSError, ValueError):
                pass
        self.log(f"helper process ended by itself (exit {p.poll()})")
        if self._now() - self._spawned >= GOOD_SECONDS:
            self._tries = 0
        self._again(p, stopping)

    def _again(self, p, stopping):
        """Starts the helper again, waiting longer each time. p: the one that ended (None: the first never started)."""
        while True:
            wait = min(AGAIN_FIRST * 2 ** min(self._tries, 20), AGAIN_MAX)
            self.log(f"helper process: started again in {wait} seconds")
            if stopping.wait(wait):
                return
            with self._life:
                if stopping.is_set() or self._proc is not p:
                    return
                self._tries += 1
                try:
                    self._spawn()
                    return
                except OSError as e:
                    self.log(f"helper process could not be started ({type(e).__name__})")

    def _stop(self):
        with self._life:
            self._stopping.set()
            self._down = False
            p, self._proc = self._proc, None
        if p is None:
            return
        end = time.monotonic() + STOP_SECONDS
        started = _children(p.pid)                  # what it started (messages-link.exe): ended too, so nothing holds a file in its folder
        try:
            p.stdin.close()
            p.wait(timeout=STOP_SECONDS)
        except Exception:  # noqa: BLE001
            p.kill()
        try:
            p.stdout.close()
        except OSError:
            pass
        started |= _children(p.pid)
        for pid in started:
            if not _wait_end(pid, max(0.0, end - time.monotonic())):
                _end(pid)
                self.log(f"a process the helper started was still running at the stop and was ended ({pid})")

    def _read_helper(self, p):
        for line in p.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("type") == "reply":
                box = self._replies.get(msg.get("rid"))
                if box:
                    box[1] = msg
                    box[0].set()

    def _ask(self, cmd, timeout=30, **fields):
        p = self._proc
        if p is None or p.poll() is not None:
            return None
        with self._cv:
            self._rid += 1
            rid = str(self._rid)
        box = [threading.Event(), None]
        self._replies[rid] = box
        try:
            p.stdin.write((json.dumps(dict(fields, cmd=cmd, rid=rid)) + "\n").encode("utf-8"))
            p.stdin.flush()
        except OSError:
            self._replies.pop(rid, None)
            return None
        box[0].wait(timeout)
        self._replies.pop(rid, None)
        return box[1]

    def pair(self, request):
        """Links the phone. Arg: the pasted sign-in request (goes only to the helper, then the link). Result: {"ok", "emoji"} or {"ok": False, "error"}."""
        got = self._ask("pair", timeout=130, text=str(request or ""))
        if got is None:
            return {"ok": False, "error": "The texts link is not running on this computer, so it cannot sign in now."}
        return {k: v for k, v in got.items() if k in ("ok", "emoji", "error")}

    # ------------------------------------------------------------------ received texts
    def receive(self, rows):
        """Stores texts the link handed in, once each. A text that comes again with its picture or file, after its placeholder or in its full
        size, is filled in by the store; so every row goes to it, also one that comes twice in the same hand-over.
        Arg: rows as the shim hands them on from textlink.py ({message_id, thread, date (iso), direction, key, name, subject, text,
        media [{ext, name, data (base64), image}]}).
        Result: {"written": n new, "held": n already held, "ids": [new store ids]}."""
        msgs = [{"channel": "text", "mailbox": MAILBOX, "message_id": r["message_id"], "thread": r.get("thread"), "date": r.get("date"),
                 "direction": r.get("direction") or "in", "from_key": r.get("key"), "subject": r.get("subject"),
                 "body": r.get("text") or NO_TEXT,
                 "attachments": [{"name": f.get("name") or ("file." + str(f["ext"]).lstrip(".") if f.get("ext") else None),
                                  "mime": _mime(f), "data_b64": f.get("data")} for f in r.get("media") or []]}
                for r in rows or [] if r.get("message_id")]
        if not msgs:
            return {"written": 0, "held": 0, "ids": []}
        got = self.desk.store.save(messages=msgs) or {}
        new = list(got.get("new") or [])
        return {"written": len(new), "held": len(msgs) - len(new), "ids": new}

    # ------------------------------------------------------------------ sending
    def send_raw(self, number, words, conversation="", message_id="", _key=None):
        """Queues a text for the link and waits for its ending. Only the safety gate calls this (its own key, _key); otherwise it is
        refused as not sent. Args: number, words, conversation (a thread as the store names it, "gl:<the link's id>"), message_id (the
        gate's own id of this hand-over, kept with the queued text so a restart can report it).
        Result: {"result": "sent" | "not sent" | "not known", "why": words}."""
        if not is_gate_key(self.desk, _key):
            return {"result": "not sent", "why": "refused: only the safety gate sends"}
        link = self.status()
        if not link["ok"] or self._down:
            return {"result": "not sent", "why": "The texts link is not connected, so the text was not sent. " +
                    (link["say"] or "Its helper ended by itself and is being started again.")}
        with self._cv:
            self._n += 1
            e = {"id": f"t{self._n}", "text": str(words), "gl": str(conversation or "").removeprefix("gl:"),      # the link knows it without "gl:"
                 "phone": str(number or ""), "state": "queued", "message_id": str(message_id or ""),
                 "queued": self._now(), "taken": None, "result": None, "why": ""}
            self._q[e["id"]] = e
            self._save_queue()
        self._ask_nowait({"cmd": "kick"})
        with self._cv:
            while e["result"] is None:
                self._expire()
                if e["result"] is None:
                    self._cv.wait(0.1)
            self._q.pop(e["id"], None)
            self._save_queue()
        return {"result": e["result"], "why": e["why"]}

    def _ask_nowait(self, obj):
        p = self._proc
        try:
            if p is not None and p.poll() is None:
                p.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
                p.stdin.flush()
        except OSError:
            pass

    def _finish(self, e, result, why):          # caller holds the lock
        if e["result"] is None:
            e["state"], e["result"], e["why"] = "done", result, why
            self._cv.notify_all()

    def _expire(self):                          # caller holds the lock
        now = self._now()
        for e in list(self._q.values()):
            if e["state"] == "queued" and now - e["queued"] >= TAKE_SECONDS:
                self._finish(e, "not sent", "The texts link did not take the text within 60 seconds, so it was not sent.")
            elif e["state"] == "taken" and now - e["taken"] >= REPORT_SECONDS:
                self._finish(e, "not known", "The texts link took the text but did not say how it ended, so it is not known whether it went. "
                                             "Look on your phone before you send it again.")

    def next_send(self, for_link=True):
        """What the link asks for the next text. Result: one item {"id","text","gl","phone"}, or None (sending off, or nothing queued)."""
        sending = _on(self.desk.settings.get(SENDING))
        with self._cv:
            if not sending:
                self._withdraw_locked("Sending is turned off, so the text was not sent.")
                return None
            self._expire()
            for e in sorted(self._q.values(), key=lambda x: x["queued"]):
                if e["state"] == "queued":
                    e["state"], e["taken"] = "taken", self._now()
                    if not self._save_queue():      # not on disk that it was taken: a restart would call it never taken, so it is not given out
                        self._finish(e, "not sent", "The assistant could not save that the text was being sent, so it was not sent.")
                        continue
                    return {"id": e["id"], "text": e["text"], "gl": e["gl"], "phone": e["phone"]}
        return None

    def report(self, item_id, ok, words=""):
        """The link's word on a text it took. report(False) whose words contain 'it is not known whether' is not known; any other
        report(False) is not sent, with its words. Result: {"ok": bool} (False when the text is not one being waited on)."""
        words = str(words or "")
        with self._cv:
            e = self._q.get(item_id)
            if not e or e["state"] != "taken":
                return {"ok": False}
            if ok:
                self._finish(e, "sent", "")
            elif UNSURE in words.lower():
                self._finish(e, "not known", words)
            else:
                self._finish(e, "not sent", words or "The texts link could not send the text.")
        return {"ok": True}

    def withdraw(self, why="Sending was turned off."):
        """Takes back every queued text the link has not taken, as not sent. Result: {"withdrawn": n}."""
        with self._cv:
            return {"withdrawn": self._withdraw_locked(why)}

    def _withdraw_locked(self, why):
        n = 0
        for e in self._q.values():
            if e["state"] == "queued":
                self._finish(e, "not sent", str(why))
                n += 1
        return n

    def _withdraw_before(self):
        """At start: texts the file says were still queued are not sent, and the gate is told so, by the id of its hand-over; any that were
        taken stay not known. Logged; their callers are gone."""
        try:
            with open(self._queue_file, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = []
        for e in old:
            self.log("at start: a queued text from before is withdrawn as not sent" if e.get("state") == "queued"
                     else "at start: a text taken by the link before has no report: not known")
            if e.get("state") == "queued" and e.get("message_id") and getattr(self.desk, "gate", None) is not None:
                self.desk.gate.check_sent(message_id=e["message_id"], withdrawn=True)
        if old:
            with self._cv:
                self._q = {k: v for k, v in self._q.items() if v["result"] is None}
                self._withdraw_locked("The assistant restarted before the link took the text, so it was not sent.")
            self._write(self._queue_file, [])

    def _save_queue(self):
        return self._write(self._queue_file, [{"id": e["id"], "state": e["state"], "message_id": e["message_id"]}
                                              for e in self._q.values() if e["result"] is None])

    @staticmethod
    def _write(path, obj):
        """Writes a small file whole, synced to disk. Result: whether it is there."""
        try:
            with open(path + ".new", "w", encoding="utf-8") as f:
                json.dump(obj, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(path + ".new", path)
            return True
        except OSError:
            return False

    # ------------------------------------------------------------------ status, list, file
    def link_report(self):
        """The text link's state and log, for a card helper or the main session (look, op text_link). Result: what status says, plus from the link's
        state file its state, since when, its last check-in and its newest text, and the last 40 lines of each of the two text logs."""
        try:
            with open(self._state_file, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
        st = st if isinstance(st, dict) else {}
        logs = {}
        for name in ("texts.log", "messages_link.log"):
            try:
                with open(os.path.join(self._root, "logs", name), encoding="utf-8", errors="replace") as f:
                    logs[name] = [x.rstrip("\n") for x in f.readlines()[-40:]]
            except OSError:
                logs[name] = []
        return {**self.status(), "state": st.get("state") or "", "since": st.get("state_since") or "", "checked_in": st.get("beat") or "",
                "newest_text": st.get("last_text") or "", "logs": logs}

    def status(self):
        """Whether the link is healthy. Result: {"ok": bool, "say": plain words (empty when ok), "since" (when connected: since when)}. The first time it is seen connected,
        saves that time once (settings.set). A helper that does not last after 3 starts in a row is said before anything else: what the link
        last wrote about itself is then old."""
        if self._tries >= AGAIN_SAY and (self._down or self._now() - self._spawned < SETTLED_SECONDS):
            return {"ok": False, "say": f"Google Messages: the texts helper on this computer keeps ending by itself. I started it again {self._tries} "
                                        "times and it did not last, so texts are not arriving. I keep trying, at most 5 minutes apart."}
        try:
            with open(self._state_file, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            return {"ok": False, "say": "Google Messages is not linked on this computer yet. Press Link your phone in the Texts section."}
        try:
            beat = dt.datetime.fromisoformat(st.get("beat")).timestamp()
        except (TypeError, ValueError):
            beat = 0
        state = st.get("state")
        if not beat or self._now() - beat >= FRESH_SECONDS:
            return {"ok": False, "say": "Google Messages: the texts link on this computer has not checked in for a while, so texts are not arriving."}
        if state == "connected":
            self._first_connected()
            return {"ok": True, "say": "", "since": st.get("state_since") or ""}
        if state in ("signed_out_by_google", "unpaired", "signed_out"):
            return {"ok": False, "say": "Google Messages: texts are disconnected. Press Link your phone in the Texts section to sign in again."}
        if state == "phone_not_responding":
            return {"ok": False, "say": "Google Messages: your phone is not answering. Check that it is on and has signal or Wi-Fi."}
        return {"ok": False, "say": "Google Messages: texts are not connected right now."}

    def _first_connected(self):
        marker = os.path.join(self._root, "state", "first_connected.json")
        if os.path.exists(marker):
            return
        when = dt.datetime.fromtimestamp(self._now()).isoformat(timespec="seconds")
        self.desk.settings.set(FIRST_CONNECTED, when)
        self._write(marker, {"at": when})

    def list(self, conversation=None):
        """Your text conversations, or one conversation's texts, from the store. Arg: conversation (a thread id), or None.
        Result: with a conversation, its texts, oldest first; without, the conversations, newest first: [{"conversation", "people" (numbers),
        "subject" (the name the link gives it), "last" (its newest text), "texts" (how many)}]."""
        if conversation:
            return list(self.desk.store.get(thread=conversation, channel="text") or [])
        convs = {}
        for m in self._stored():                                  # oldest first
            c = convs.setdefault(m["thread"], {"conversation": m["thread"], "people": [], "subject": "", "last": None, "texts": 0})
            if m.get("from_key") and m["from_key"] not in c["people"]:
                c["people"].append(m["from_key"])
            c["subject"] = m.get("subject") or c["subject"]
            c["last"], c["texts"] = m, c["texts"] + 1
        return sorted(convs.values(), key=lambda c: c["last"]["date"], reverse=True)

    def file(self, text, file):
        """A picture or file that came with a text. Args: text (its store id), file (its name, or its own id as the text lists it).
        Result: {"ok": True, "name", "mime", "data_b64"} or {"ok": False, "why"}."""
        for msg in self.desk.store.get(ids=[text], channel="text", files=True) or []:
            for a in msg.get("attachments") or []:
                if file in (a.get("name"), a.get("id")) and a.get("data_b64"):
                    return {"ok": True, "name": a["name"], "mime": a.get("mime"), "data_b64": a["data_b64"]}
        return {"ok": False, "why": "that file is not stored"}

    # ------------------------------------------------------------------ what textlink.py asks of the old texts module
    def link_match(self, convs):
        """The old desk matched conversations stored before the link to the link's ids. This desk starts with nothing before the link:
        nothing to match. Returns the counts textlink.py logs."""
        convs = [c for c in convs or [] if isinstance(c, dict)]
        groups = sum(1 for c in convs if c.get("group"))
        numbered = sum(1 for c in convs if not c.get("group") and any((o or {}).get("number") for o in c.get("others") or []))
        return {"matched": 0, "unmatched": 0, "kinds": {},
                "listed": {"one-to-one": len(convs) - groups, "with a number": numbered, "groups": groups}}

    def remove_duplicates(self):
        """Texts stored twice before the link: none here (the store keeps each once). Result: 0 removed."""
        return 0

    def log(self, entry):
        """Appends one plain line to the texts log. Result: saved."""
        try:
            with open(os.path.join(self._root, "logs", "texts.log"), "a", encoding="utf-8") as f:
                f.write(dt.datetime.fromtimestamp(self._now()).isoformat(timespec="seconds") + " " + str(entry) + "\n")
        except OSError:
            return {"ok": False}
        return {"ok": True}

    # ------------------------------------------------------------------ the loopback door for the helper
    def _stored(self):
        return self.desk.store.get(channel="text") or []

    def _newest(self, body):
        dates = [m["date"] for m in self._stored() if m.get("date")]
        return {"newest": max(dates) if dates else None}

    def _bare(self, body):
        no_text, since = body.get("no_text"), body.get("since") or ""
        dates = [m["date"] for m in self._stored() if str(m.get("message_id") or "").startswith("gl:") and m.get("body") == no_text
                 and not m.get("attachments") and (m.get("date") or "") >= since]
        return {"bare": min(dates) if dates else None}

    def routes(self):
        """Paths for the page server to mount, each {path: handler(request_dict) -> response_dict}. request_dict has "body" (parsed JSON)
        and "token" (the X-Desk-Token header). A wrong token gets {"error": "refused"}."""
        table = {"next_send": lambda b: {"item": self.next_send(for_link=bool(b.get("for_link", True)))},
                 "report": lambda b: self.report(b.get("id"), b.get("ok"), b.get("words")),
                 "link_match": lambda b: self.link_match(b.get("convs")),
                 "remove_duplicates": lambda b: {"removed": self.remove_duplicates()},
                 "receive": lambda b: self.receive(b.get("rows")),
                 "newest": self._newest, "bare": self._bare,
                 "log": lambda b: self.log(b.get("entry"))}

        def make(fn):
            def handler(request):
                if not hmac.compare_digest(str(request.get("token") or ""), self._token):
                    return {"error": "refused"}
                return fn(request.get("body") or {})
            return handler
        return {"/textlink/" + name: make(fn) for name, fn in table.items()}


def routes(desk):
    """Module-level form: the routes of the desk's texts part."""
    return desk.texts.routes()
