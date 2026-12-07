"""First run and update (map part "setup"): the steps he meets first, one at a time, each kept as done only with a proof that it worked.

What is done is in setup_state.json in the data folder (step names, proofs and times; never a key), so a restart carries on. The desk's first start, and
every later one, calls first_run() once, which takes up the fetch of the past week if a stop cut it off.
update and restore start tools\\install_assistant.py as a process of its own; what an update leaves to do (your additions, the cards written again) is looked at
once at each start.
"""
import datetime as dt
import email.utils
import glob
import importlib.util
import itertools
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

from assistant.app import BUILD_ROOT, not_built
from assistant.index import line

WEEK_S = 7 * 86400
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FUNNEL_PORT = 10000                        # the public port of the phone address; 443 and 8443 belong to the old desk and another page
ADDON_CARD = "thunderbird-addon"            # the card asking to update the mail add-on in Thunderbird (decision 193)
STEPS = (("password", "Choose the page password", False), ("claude", "Sign in to Claude", False), ("addon", "Put the mail add-on in Thunderbird", False),
         ("mailboxes", "Your mailboxes", False), ("texts", "Link your phone for texts", True), ("you", "Getting to know you", False),
         ("calendar", "Where new events go", True), ("windows", "Start with Windows", True), ("backup", "Nightly backup", True),
         ("address", "The address for your phone", True), ("begin", "Fetch the past week and start", False))         # name, title, may be skipped
STEPS_010 = ("password", "claude", "addon", "mailboxes", "you", "texts", "calendar", "windows", "address", "begin")    # what a state without "steps" held
INSTALLERS = ("install_assistant.py", "install_desk.py")      # the installer, and its old name in a copy put back (note 24)
OLD_LINK = "Desk.lnk"                                          # the old shortcut's name, replaced by Assistant.lnk
BACKUP_TASK = "Assistant Backup"
BACKUP_OK = (0, 267011, 267009)            # the task's last result: done well, not run yet, running now
_TASK = ("$t=Get-ScheduledTask | Where-Object TaskName -eq $env:DESK_TASK | Select-Object -First 1;if($t){$i=$t | Get-ScheduledTaskInfo;"
         "@{State=[string]$t.State;LastTaskResult=[int64]$i.LastTaskResult} | ConvertTo-Json -Compress}else{'{}'}")
STAGES = ("contacts", "mailboxes", "week", "index", "style", "junk", "sorter")
SAID = {"contacts": "Copying your contacts.", "mailboxes": "Starting each mailbox a week back.", "week": "Fetching the past week.",
        "index": "Filling the search.",
        "style": "Reading how you write.", "junk": "Looking for mailing lists.", "sorter": "Starting the cards."}
GITHUB_FILE = "https://raw.githubusercontent.com/{repo}/{ref}/.claude-plugin/marketplace.json"     # the plugin's newest released version
FETCH_S, ASK_S, FAIL_CARD_S = 300, 20, 86400   # each claude plugin command's time limit; GitHub's; how long fetching fails before its card
STYLE_MAILS, STYLE_S = 40, 45             # how many sent emails the style run gets, and how long reading them may take
_QUOTED = re.compile(r"^\s*(?:On .{5,200}wrote:|-{2,} ?(?:Original|Forwarded) [Mm]essage|_{20,}|From: .+)\s*$", re.M)     # an older email starts there
_SHORTCUT = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DESK_LNK);$s.TargetPath=$env:DESK_TARGET;$s.Arguments=$env:DESK_ARGS;"
             "$s.WorkingDirectory=$env:DESK_CWD;$s.Description='Your assistant';if($env:DESK_ICON){$s.IconLocation=$env:DESK_ICON+',0'};$s.Save();"
             "(New-Object -ComObject WScript.Shell).CreateShortcut($env:DESK_LNK).TargetPath")


# ------------------------------------------------------------------------------------------------------ Windows helpers (also used by the installer)
def _quiet(args, env=None, timeout=60, **more):
    """Runs a program with no window. Gives (exit code, what it said)."""
    p = subprocess.run(args, env=env, timeout=timeout, creationflags=NO_WINDOW, stdin=None if "input" in more else subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", **more)
    return p.returncode, (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")


def _folder(which):
    """A Windows folder of his as Windows has it (Desktop, Startup)."""
    code, said = _quiet(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"[Environment]::GetFolderPath('{which}')"])
    if code or not said.strip():
        raise OSError(f"Windows did not say where the {which} folder is")
    return said.strip().splitlines()[0]


def _shortcut(path, target, args, cwd, icon=""):
    """Makes a shortcut (with icon: that .ico's first image) and reads it back from disk. Gives its path."""
    env = dict(os.environ, DESK_LNK=path, DESK_TARGET=target, DESK_ARGS=args, DESK_CWD=cwd, DESK_ICON=icon or "")
    code, said = _quiet(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SHORTCUT], env=env)
    if code or not os.path.isfile(path) or target.lower() not in said.lower():
        raise OSError("Windows did not make the shortcut")
    return path


def _pythonw():
    q = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return q if os.path.isfile(q) else sys.executable


def _starter(root, more=""):
    """What a shortcut runs: (pythonw.exe, its arguments, the folder's own icon). The starter and the .ico lie in the folder itself, beside the program."""
    return _pythonw(), f'"{os.path.join(root, "Assistant.pyw")}"' + more, os.path.join(root, "Assistant.ico")


def desktop_icon(root, folder=None):
    """The icon on his desktop: opens the page, starting the desk first when it is not running. Gives its path."""
    exe, args, icon = _starter(root, " --open")
    return _shortcut(os.path.join(folder or _folder("Desktop"), "Assistant.lnk"), exe, args, root, icon)


def _boxed():
    """Was this started from inside a packaged app (the Claude app)? Windows then puts what it writes under AppData, the Startup folder too, in that app's
    private storage, where Windows itself never looks. Found by trying: a small file, looked for there, and removed."""
    name = "assistant-" + secrets.token_hex(8) + ".tmp"
    path = os.path.join(os.environ["APPDATA"], name)
    with open(path, "w"):
        pass
    try:
        return bool(glob.glob(os.path.join(glob.escape(os.environ["LOCALAPPDATA"]), "Packages", "*", "LocalCache", "Roaming", name)))
    finally:
        os.remove(path)


def _number(v):
    """A version as numbers, so 0.1.10 is after 0.1.9."""
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "")))


def _quiet_files(args, env=None, timeout=60, cwd=None):
    """Runs a program with no window and an absolute time limit: what it says goes to a file, not a pipe a child of it could hold open, and at the
    limit its whole process tree is ended. Gives (exit code, what it said); raises TimeoutError at the limit."""
    import tempfile
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=30)
            p.kill()
            p.wait(10)
            raise TimeoutError(f"stopped after {timeout} seconds") from None
        out.seek(0)
        return code, out.read().decode("utf-8", "replace")


def _ask_github(url):
    """The text of one public file on GitHub."""
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "assistant"}), timeout=ASK_S) as r:
        return r.read().decode("utf-8")


def _when(t):
    """A time in plain words: 3:05 PM on Dec 6."""
    d = dt.datetime.fromtimestamp(t)
    return f"{d.hour % 12 or 12}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'} on {d.strftime('%b')} {d.day}"


def _many(v):
    return [x for x in (re.split(r"[\s,;]+", v) if isinstance(v, str) else [str(i) for i in v or []]) if x]


_NONE = {"no", "none", "nobody", "no one", "noone", "nope", "n/a", "na", "not really", "-"}
_ADDR = re.compile(r"^[^@\s<>]{1,64}@[^@\s<>]+\.[a-z]{2,63}$", re.I)
_PHONE = re.compile(r"^\+?[\d\s().-]+$")


def _reach(v):
    """A person's email address in small letters, or a phone number (10 or more digits) by its last 10 digits, as sort.sender_key reads it; "" when
    it is neither (note 10)."""
    v = str(v or "").strip().lower()
    if _ADDR.match(v):
        return v
    digits = re.sub(r"\D", "", v)
    return digits[-10:] if _PHONE.match(v) and len(digits) >= 10 else ""


def _names(v, split_and=False):
    """Names typed in one box: commas, semicolons or new lines between them (and "and" between people). "No" and the like give none."""
    parts = re.split(r"\s*(?:[,;\n]|\s&\s|\band\b)\s*" if split_and else r"\s*[,;\n]\s*", str(v or "").strip(), flags=re.I)
    out = []
    for p in parts:
        p = p.strip(" .")
        if p and p.casefold() not in _NONE and p.casefold() not in (x.casefold() for x in out):
            out.append(p)
    return out


def _people_text(people):
    """People as one line for a box: Dana Example <dana@example.test>, Sam Sample."""
    return ", ".join(p["name"] + (f" <{p['address']}>" if p.get("address") and p["address"] != p["name"] else "") for p in people or [])


def _people(v):
    """people_text read back: [{"name", "address"}]."""
    out = []
    for p in re.split(r"\s*[,;\n]\s*", str(v or "").strip()):
        m = re.fullmatch(r"(.*?)\s*<\s*([^<>\s]+)\s*>", p.strip())
        name, address = (m[1].strip(), _reach(m[2]) or m[2].lower()) if m else (p.strip(), "")
        if not m and _reach(name):
            address = _reach(name)
        if name or address:
            out.append({"name": name or address, "address": address})
    return out


class Setup:
    def __init__(self, desk, root=None):
        self.desk = desk
        self._root = root or BUILD_ROOT
        self._file = os.path.join(desk.data_dir, "setup_state.json")
        self._lock = threading.RLock()
        self._run = _quiet                  # tests put a stand-in here, and for the three below
        self._link = _shortcut
        self._where = _folder
        self._packaged = _boxed
        self._claude = None
        self._outside = None                # and here, for the installer's own process
        self._looked = False
        self._testing = None
        self._thread = None
        self._halt = threading.Event()
        self._wait_s = 10
        self._github = _ask_github          # tests put a stand-in here, and for the one below
        self._background = lambda job: threading.Thread(target=job, name="assistant-fetch", daemon=True).start()
        self._fetching = threading.Lock()   # never two fetches at once
        self._fetch_s = FETCH_S
        try:
            with open(self._file, encoding="utf-8") as f:
                self._st = json.load(f)
        except (OSError, ValueError):
            self._st = {}
        self._st = {"done": {}, "stage": None, "why": "", **self._st}

    def _save(self):
        with self._lock:
            with open(self._file + ".part", "w", encoding="utf-8") as f:
                json.dump(self._st, f, indent=1)
            os.replace(self._file + ".part", self._file)

    def _stop(self):
        self._halt.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(5)

    # --------------------------------------------------------------------------------------------------- first_run
    def first_run(self, step=None, given=None, named=None, done=None):
        """Sets up the desk as for a new user, one step at a time. With nothing: where it is (and a fetch that a stop cut off is taken up again).
        Takes: step (the one shown), given (what its card's fields and the pressed button hold; {"skip": True} skips one that may be skipped,
        {"back": True} with a skipped step's name shows that one again).
        Gives: {"step": name or None, "card": {"step", "title", "says": [lines], "commands": [{"for", "text"}], "fields": [{"name", "label", "kind"
        (password, text, long, choice, tick), "value", "options": [{"value", "label"}]}], "buttons": [{"face", "given"}], "optional", "why" (what went
        wrong, or empty), "emoji"}, "steps": [{"step", "title", "state" (done, skipped, now, next), "proof"}], "waiting": words (what the fetch is at, or
        empty), "finished": time or ""}. Press: the fields' values and the button's given together, as given. All of it only on this computer until a
        page password is kept; a kept password is never changed here.
        Internal: named {"area", "at"} and done (the area_name run's answer, note 16): gives {"named": the new name, or ""}."""
        why, extra = "", {}
        if named is not None:
            with self._lock:
                return self._named(named, done)
        with self._lock:
            self._added()
            now = self._now()
            if step is not None:
                if (given or {}).get("back") and (self._st["done"].get(step) or {}).get("skipped"):
                    del self._st["done"][step]                          # a skipped step is shown again, also after setup has finished
                    self._save()
                elif step != now:
                    why = "" if step in self._st["done"] else "Another step comes first."
                else:
                    try:
                        why, extra = self._do(step, dict(given or {}))
                    except Exception as e:  # noqa: BLE001 - the step stays, and says why
                        self.desk.log.warning("setup step %s: %s", step, type(e).__name__)
                        why = self._plain(e)
            self._look_once()
            self._resume()
            return self._show(why, extra)

    def _now(self):
        return next((s for s, _, _ in STEPS if s not in self._st["done"]), None)

    def _added(self):
        """A step this state never held, once setup has finished, is saved as done; then every step is saved as held, so one put back is never filled."""
        held, names = self._st.get("steps") or list(STEPS_010), [s for s, _, _ in STEPS]
        if held == names:
            return
        if self.desk.settings.get("setup_finished"):
            for s in names:
                if s not in held and s not in self._st["done"]:
                    self._st["done"][s] = {"proof": "Added after setup finished", "skipped": False, "at": dt.datetime.now().isoformat(timespec="seconds")}
        self._st["steps"] = names
        self._save()

    def _done(self, step, proof, skipped=False):
        self._st["done"][step] = {"proof": proof, "skipped": skipped, "at": dt.datetime.now().isoformat(timespec="seconds")}
        self._save()

    @staticmethod
    def _plain(e):
        return str(e).strip() or type(e).__name__

    def _do(self, step, g):
        """One press on the step shown. Gives (why it is not done, or ""; more for its card)."""
        if g.get("skip"):
            if not next(o for s, _, o in STEPS if s == step):
                return "This step cannot be skipped.", {}
            if step == "backup" and not self._backup_skipped():
                return "Choose to skip the backup with Claude in the chat first.", {}
            self._done(step, "Skipped. You can do it later.", skipped=True)
            return "", {}
        got = getattr(self, "_do_" + step)(g)
        return got if isinstance(got, tuple) else (got, {})

    # ---- each step: "" when done, else why not
    def _do_password(self, g):
        if self.desk.accounts.secret(name="page password"):
            return "A password is already kept."
        one, two = g.get("password"), g.get("again")
        if not isinstance(one, str) or len(one) < 8:
            return "At least 8 letters, please: the page can be reached from your phone."
        if one != two:
            return "The two are not the same."
        self.desk.accounts.secret(name="page password", keep=one)
        if self.desk.accounts.secret(name="page password") != one:
            return "It was not kept. Press again."
        alerts = self.desk.accounts.secret(name="push key") and self.desk.accounts.secret(name="push public key")      # made by notify when the desk starts
        self._done("password", "Kept, locked to your Windows account, and read back. " + (
            "The keys for phone alerts are there." if alerts else "Phone alerts are off: their keys are not made, and everything else works."))
        return ""

    def _do_claude(self, g):
        token = re.sub(r"\s+", "", str(g.get("code") or ""))             # a command window breaks a long code over lines
        if not re.fullmatch(r"[\w.-]{40,400}", token):
            return "That is not the whole code. It is one long line that starts with sk-ant-oat."
        program = self._claude or shutil.which("claude")
        if not program:
            return "The claude program is not on this computer."
        model = self.desk.settings.get("ai_model") or "opus"
        config = os.path.join(self.desk.data_dir, "claude")
        os.makedirs(config, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not re.match(r"CLAUDE|ANTHROPIC", k, re.I)}
        env.update(CLAUDE_CODE_OAUTH_TOKEN=token, CLAUDE_CONFIG_DIR=config)
        empty = os.path.join(self.desk.data_dir, "runs", "empty", "setup")
        os.makedirs(empty, exist_ok=True)
        code, said = self._run([program, "-p", "--model", model, "--output-format", "json", "--tools", "", "--mcp-config", '{"mcpServers":{}}',
                                "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence"],
                               env=env, timeout=180, cwd=empty, input="Answer with the one word: ready")
        try:
            got = json.loads(next(x for x in said.splitlines() if x.lstrip().startswith("{")))
        except (StopIteration, ValueError):
            got = {}
        if code or got.get("is_error") or not got.get("result"):
            return "Claude did not take the code: " + (str(got.get("result") or said).replace(token, "[removed]").strip()[:300] or "it said nothing")
        self.desk.accounts.secret(name="claude signin", keep=token)
        if getattr(self.desk, "tools", None) is not None and not self.desk.accounts.secret(name="connector pass"):      # for the plugin's mail connector
            self.desk.accounts.secret(name="connector pass", keep=self.desk.tools.issue_pass(role="app")["pass"])
        self._done("claude", f"Claude ({model}) answered a test question with this sign-in.")
        return ""

    def _addon(self):
        """The add-on's file, made here with the link's and the door's own tokens and the build guard off. Gives {"path", "version"}."""
        tok = {}
        for name in ("link token", "door token"):
            tok[name] = self.desk.accounts.secret(name=name)
            if not tok[name]:
                tok[name] = secrets.token_urlsafe(32)
                self.desk.accounts.secret(name=name, keep=tok[name])
        spec = importlib.util.spec_from_file_location("assistant_make_addon", os.path.join(self._root, "tools", "make_addon.py"))
        maker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(maker)
        folder = os.path.join(self.desk.data_dir, "Thunderbird add-on")
        made = maker.make(folder, tok["link token"], tok["door token"], port=int(self.desk.port), ship=True)
        for old in glob.glob(os.path.join(glob.escape(folder), "*.xpi")):                  # an older file under the old name (note 24): its own output
            if os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(made["path"])):
                os.remove(old)
        return made

    def _do_addon(self, g):
        want = self._addon()["version"]
        link = self.desk.mailsvc.listen()
        if not link.get("linked"):
            return "The add-on has not answered yet. Is Thunderbird open, and the add-on put in from the file? It can take half a minute."
        if link.get("build_guard") is not False:
            return "The test version of the add-on answers, not this one. Put it in from the file above."
        if link.get("version") != want:
            return f"Version {link.get('version')} of the add-on answers; the file holds {want}. Put it in from the file above."
        self._done("addon", f"The add-on, version {want}, answers from Thunderbird.")
        return ""

    def _boxes(self, whole=False):
        got = self.desk.mailsvc.accounts() or {}
        boxes = [b for b in got.get("mailboxes") or [] if b.get("mailbox")]
        return (boxes, got.get("folder_step")) if whole else boxes

    def _do_mailboxes(self, g):
        boxes, step = self._boxes(whole=True)
        if not boxes:
            return "Thunderbird has no mailbox yet. Add yours there, then press Look again."
        if not g.get("right"):
            return ""
        # decision 171: a Microsoft mailbox must show every folder in Thunderbird, not only subscribed ones; the add-on switches it with each list of
        # mailboxes and reads the setting back, so this step passes only on what Thunderbird says now
        if not (isinstance(step, dict) and step.get("ok")):      # an older add-on, or its folder step failed: nothing is known of any mailbox
            return ("The mail add-on could not read whether Thunderbird shows every folder of your mailboxes: " +
                    (str(step.get("why")) if isinstance(step, dict) and step.get("why") else "this add-on does not say; it may be an older one") +
                    ". Close Thunderbird and open it again so the add-on starts afresh, then press These are right again.")
        some = [b for b in boxes if b.get("microsoft") and b.get("all_folders") is not True]      # microsoft: an IMAP mailbox on a Microsoft host only
        if some:
            return ("Thunderbird still shows only some folders of " + ", ".join(b["mailbox"] for b in some) + ": " +
                    "; ".join(b.get("folders_why") or ("its setting could not be read" if b.get("all_folders") is None else "the setting did not change") for b in some) +
                    ". In Thunderbird, right-click that mailbox, choose Settings, then Server Settings, Advanced, untick Show only subscribed folders, press OK, "
                    "then press These are right again.")
        self._done("mailboxes", f"Thunderbird gave {len(boxes)}: " + ", ".join(b["mailbox"] for b in boxes)
                   + ("; every folder shows for " + ", ".join(b["mailbox"] for b in boxes if b.get("microsoft")) if any(b.get("microsoft") for b in boxes) else ""))
        return ""

    # ---- getting to know you: one question at a time; where it is is kept in setup_state.json under "interview", so a restart carries on
    def _talk(self):
        t = self._st.get("interview")
        if not isinstance(t, dict):
            t = self._st["interview"] = {"first": "", "last": "", "named": False, "boxes": None, "asked": [], "areas": [], "todo": [], "more": False}
        if t["boxes"] is None and t["named"]:
            t["boxes"] = [b["mailbox"] for b in self._boxes()]            # the desk's own list, as Thunderbird gave it; kept for the rest of the talk
        return t

    @staticmethod
    def _area(t, name):
        return next((a for a in t["areas"] if a["name"].casefold() == name.casefold()), None)

    def _question(self, t):
        """The question now: {"q": its key, ...}."""
        if not t["named"]:
            return {"q": "name"}
        if t["todo"]:
            return dict(t["todo"][0], q=":".join([t["todo"][0]["ask"], t["todo"][0]["area"], t["todo"][0].get("person") or ""]))
        box = next((b for b in t["boxes"] or [] if b not in t["asked"]), None)
        if box:
            return {"q": "box:" + box, "box": box}
        return {"q": "more"} if not t["more"] else {"q": "review"}

    def _new_areas(self, t, names, box=None):
        """Areas named in an answer: one already given only gets the mailbox; a new one gets its three questions. A name longer than four words
        (note 16) is named by its first four at once, the sentence kept as its notes, and a short run asked for a shorter name (_named takes it)."""
        for name in names:
            long, notes = len(name.split()) > 4, ""
            if long:
                name, notes = " ".join(name.split()[:4]), name[:2000]
            a = self._area(t, name[:60])
            if a is None:
                a = {"name": name[:60], "role": "", "people": [], "notes": notes, "mailboxes": []}
                t["areas"].append(a)
                t["todo"] += [{"ask": k, "area": a["name"]} for k in ("role", "people", "notes")]
                if long:
                    self._ask_name(a["name"], notes)
            if box and box not in a["mailboxes"]:
                a["mailboxes"].append(box)

    def _ask_name(self, name, sentence):
        """One short run (brief area_name) for an area's short name; the press never waits on it."""
        if getattr(self.desk, "runner", None) is None:
            return
        try:
            self.desk.runner.once(brief="area_name", input=sentence, asker={"call": "setup.first_run", "args": {"named": {"area": name, "at": time.time()}}})
        except Exception as e:  # noqa: BLE001 - the first four words stay
            self.desk.log.warning("area name run: %s", type(e).__name__)

    def _named(self, named, done):
        """The area_name run's answer: it replaces the four-word name if it came within 60 seconds and before the review card was pressed."""
        t, words = self._st.get("interview"), str((done or {}).get("words") or "").strip().splitlines()
        short = " ".join(re.sub(r"[^\w&' -]", " ", words[0] if words else "").split()[:3])[:60] if (done or {}).get("ok") else ""
        if not short or "you" in self._st["done"] or not isinstance(t, dict) or time.time() - float(named.get("at") or 0) > 60:
            return {"named": ""}
        a, old = self._area(t, str(named.get("area") or "")), str(named.get("area") or "")
        if a is None or (self._area(t, short) not in (None, a)):
            return {"named": ""}
        a["name"] = short
        for q in t["todo"]:
            if q.get("area") == old:
                q["area"] = short
        self._save()
        return {"named": short}

    def _find(self, name, boxes):
        """An address for someone named in the interview: his contacts first, then his mail in Thunderbird. Gives (address or "", where it was found)."""
        want = name.casefold()
        try:
            for c in (self.desk.contacts.lookup(name=name) or {}).get("contacts") or []:
                if want in str(c.get("name") or "").casefold() and c.get("emails"):
                    return str(c["emails"][0]).lower(), "your contacts"
                if want in str(c.get("name") or "").casefold() and _reach(next(iter(c.get("phones") or []), "")):
                    return _reach(c["phones"][0]), "your contacts"                # a contact with no email: its phone number (note 10)
        except Exception as e:  # noqa: BLE001 - not found then; he may type it
            self.desk.log.warning("interview lookup in contacts: %s", type(e).__name__)
        seen = {}
        for box in boxes or []:
            try:
                for m in (self.desk.mailsvc.search(mailbox=box, sender=name, cap=20) or {}).get("messages") or []:
                    shown, address = email.utils.parseaddr(str(m.get("from") or ""))
                    if address and want in shown.casefold():
                        seen[address.lower()] = seen.get(address.lower(), 0) + 1
            except Exception as e:  # noqa: BLE001
                self.desk.log.warning("interview lookup in mail: %s", type(e).__name__)
        return (max(seen, key=seen.get), "your mail") if seen else ("", "")

    def _do_you(self, g):
        """Back (note 14) puts the interview as it was before the last answer, that answer filled in; any other answer taken is kept on that list first."""
        t = self._talk()
        if g.get("previous"):
            if g.get("q") == self._question(t)["q"] and t.get("back"):
                was = t["back"].pop()
                self._st["interview"] = {**was["state"], "back": t["back"], "filled": was["given"]}
                self._save()
            return ""
        before = json.loads(json.dumps({k: v for k, v in t.items() if k not in ("back", "filled")}))
        why = self._answer(g)
        t = self._st.get("interview")
        if not why and isinstance(t, dict) and json.dumps(before, sort_keys=True) != json.dumps({k: v for k, v in t.items() if k not in ("back", "filled")}, sort_keys=True):
            t["back"] = (t.get("back") or [])[-29:] + [{"state": before, "given": {k: v for k, v in g.items() if k != "q"}}]
            t.pop("filled", None)
            self._save()
        return why

    def _answer(self, g):
        t = self._talk()
        now = self._question(t)
        if g.get("q") != now["q"]:
            return ""                                                     # a press on a question already answered: show the one now
        q = now["q"]
        if q == "name":
            first, last = str(g.get("first_name") or "").strip(), str(g.get("last_name") or "").strip()
            if not first:
                return "Your first name is needed."
            if len(first) > 60 or len(last) > 60:
                return "At most 60 letters each."
            t.update(first=first, last=last, named=True)
            self._talk()
        elif q.startswith("box:"):
            if not _names(g.get("answer")):
                return "Name at least one area for this address."
            self._new_areas(t, _names(g.get("answer")), now["box"])
            t["asked"].append(now["box"])
        elif q == "more":
            names = [] if g.get("no") else _names(g.get("answer"))
            if names:
                self._new_areas(t, names)
            else:
                t["more"] = True
        elif q == "review":
            return self._finish_you(t, g)
        else:
            a, ask = self._area(t, now["area"]), now["ask"]
            if ask == "address":
                address = "" if g.get("skip_person") else str(g.get("address") or "").strip().lower()
                if address and not _reach(address):
                    return "That is not an email address or phone number. Correct it, or press Skip this person."
                address = _reach(address) if address else ""
                for p in (a or {}).get("people") or []:
                    if p["name"] == now["person"]:
                        p["address"] = address
            t["todo"].pop(0)
            if a is not None and ask in ("role", "notes"):
                a[ask] = str(g.get("answer") or "").strip()[:2000 if ask == "notes" else 300]
            elif a is not None and ask == "people":
                ahead = []                                                # each person's address is asked next, before the area's last question
                for who in _names(g.get("answer"), split_and=True)[:50]:
                    if any(p["name"].casefold() == who.casefold() for p in a["people"]):
                        continue
                    a["people"].append({"name": who[:100], "address": ""})
                    found, where = self._find(who, t["boxes"])
                    ahead.append({"ask": "address", "area": a["name"], "person": who[:100], "found": found, "where": where})
                t["todo"] = ahead + t["todo"]
        self._save()
        return ""

    def _finish_you(self, t, g):
        """The areas as corrected on the last card, saved with the name; the people's confirmed addresses become priority senders."""
        areas = []
        for i in range(len(t["areas"])):
            name = str(g.get(f"area{i}_name") or "").strip()
            if name:                                                      # an emptied name takes the area out
                areas.append({"name": name, "role": str(g.get(f"area{i}_role") or ""), "people": _people(g.get(f"area{i}_people")),
                              "notes": str(g.get(f"area{i}_notes") or ""), "mailboxes": _many(g.get(f"area{i}_mailboxes"))})
        first = str(g.get("first_name") or t["first"]).strip()
        if not first:
            return "Your first name is needed."
        mine = [p["address"] for a in areas for p in a["people"] if p["address"]]
        senders = list(dict.fromkeys((self.desk.settings.get("priority_senders") or []) + mine))
        for name, value in (("first_name", first), ("last_name", str(g.get("last_name", t["last"]) or "").strip()), ("areas", areas),
                            ("priority_senders", senders)):
            got = self.desk.settings.set(name, value, by="page")
            if not got.get("saved"):
                return {"areas": "Your areas: ", "priority_senders": "Priority people: "}.get(name, "") + str(got.get("why"))
        self._done("you", f"Saved: {first}, {len(areas)} area{'s' if len(areas) != 1 else ''}, {len(mine)} priority "
                          f"{'person' if len(mine) == 1 else 'people'} with an address.")
        return ""

    def _do_texts(self, g):
        if g.get("request"):
            got = self.desk.texts.pair(request=g["request"])
            if not got.get("ok"):
                return got.get("error") or "The sign-in did not work."
            return "", {"emoji": got.get("emoji") or ""}
        st = self.desk.texts.status()
        if not st.get("ok"):
            return st.get("say") or "Your phone is not linked yet."
        self._done("texts", "Google Messages is connected.")
        return ""

    def _calendars(self):
        return [c for c in (self.desk.cal.calendars() or {}).get("calendars") or [] if c.get("writable")]

    def _do_calendar(self, g):
        pick = next((c for c in self._calendars() if str(c["id"]) == str(g.get("calendar"))), None)
        if pick is None:
            return "Pick one from the list."
        got = self.desk.settings.set("new_event_calendar", str(pick["id"]), by="page")
        if not got.get("saved"):
            return str(got.get("why"))
        self._done("calendar", f"New events go on {pick.get('name')}.")
        return ""

    def _do_windows(self, g):
        if self._packaged():
            return "The assistant was started from inside another app, and Windows would hide this from itself. Close it, start it from its icon, then press again."
        if not os.path.isfile(os.path.join(self._root, "installed.json")):
            return "This is the build's own copy, not an installed assistant."
        folder = self._where("Startup")
        exe, args, icon = _starter(self._root)
        self._link(os.path.join(folder, "Assistant.lnk"), exe, args, self._root, icon)
        old = os.path.join(folder, OLD_LINK)
        if os.path.isfile(old):                                                     # the old one, once the new one is read back
            os.remove(old)
        proof = "Windows starts the assistant, hidden, when you sign in: the shortcut is in your Startup folder"
        if g.get("thunderbird"):
            exe = next((p for p in (os.path.join(os.environ.get(v) or "", "Mozilla Thunderbird", "thunderbird.exe")
                                    for v in ("ProgramFiles", "ProgramFiles(x86)")) if os.path.isfile(p)), None)
            if not exe:
                return "The assistant's start is made. Thunderbird's program was not found, so untick it and press again."
            self._link(os.path.join(folder, "Thunderbird.lnk"), exe, "", os.path.dirname(exe))
            proof += ", and Thunderbird's too"
        self._done("windows", proof + ". Seen working only at your next sign-in.")
        return ""

    def _progress(self):
        """The setup chat's progress note beside the program, as lines; None when there is none."""
        try:
            with open(os.path.join(os.path.dirname(self._root.rstrip("\\/")), "Setup progress.txt"), encoding="utf-8", errors="replace") as f:
                return [x.strip() for x in f.read().splitlines()]
        except OSError:
            return None

    def _step23(self, lines):
        """The index of the progress note's last line starting Step 23, or None."""
        return next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("Step 23")), None)

    def _backup_skipped(self):
        lines = self._progress()
        if lines is None:
            return True                                                   # installed by the setup command alone: no chat to make the task
        i = self._step23(lines)
        return i is not None and i + 1 < len(lines) and lines[i + 1] == "Backup: skipped"

    def _do_backup(self, g):
        code, said = self._run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _TASK], env=dict(os.environ, DESK_TASK=BACKUP_TASK), timeout=60)
        try:
            task = json.loads(said[said.index("{"):said.rindex("}") + 1]) if not code and "{" in said else {}
        except ValueError:
            task = {}
        if task.get("State") and task["State"] != "Disabled" and task.get("LastTaskResult") in BACKUP_OK:
            self._done("backup", f"The scheduled task {BACKUP_TASK} is there and on; its last result is {task['LastTaskResult']}.")
            return ""
        lines = self._progress() or []
        i = self._step23(lines)
        if i is not None and lines[i].startswith("Step 23 skipped: already backed up by"):
            self._done("backup", lines[i])
            return ""
        if not task.get("State"):
            return f"The nightly backup is not made yet: there is no scheduled task named {BACKUP_TASK}. Make it with Claude in the chat, then press Check."
        if task["State"] == "Disabled":
            return f"The scheduled task {BACKUP_TASK} is turned off."
        return f"The scheduled task {BACKUP_TASK} last ended with {task.get('LastTaskResult')}, not a good result. Look at it with Claude in the chat."

    def _do_address(self, g):
        program = shutil.which("tailscale") or os.path.join(os.environ.get("ProgramFiles") or "", "Tailscale", "tailscale.exe")
        code, said = self._run([program, "funnel", "status", "--json"], timeout=30)          # only reads; he runs the one that changes
        got = json.loads(said[said.index("{"):said.rindex("}") + 1]) if not code and "{" in said else {}
        for host, site in (got.get("Web") or {}).items():
            to = ((site.get("Handlers") or {}).get("/") or {}).get("Proxy") or ""
            if to.rstrip("/").endswith(f":{self.desk.port}") and (got.get("AllowFunnel") or {}).get(host):
                self._done("address", f"Tailscale sends https://{host}/ to this assistant. Open it on your phone and sign in with the page password.")
                return ""
        return "Tailscale does not send any address to this assistant yet."

    def _do_begin(self, g):
        if not self.desk.mailsvc.listen().get("linked"):
            return "Thunderbird is closed or its add-on does not answer. Open it, then press again."
        self._st.update(stage=STAGES[0], why="")
        self._done("begin", "Started. The work goes on by itself: the bar at the top of the page says where it is, and your first cards come after it.")
        return ""

    # ---------------------------------------------------------------------------------------------------- what the page shows
    def _show(self, why, extra):
        now = self._now()
        steps = [{"step": s, "title": t, "state": ("skipped" if self._st["done"][s]["skipped"] else "done") if s in self._st["done"]
                  else "now" if s == now else "next", "proof": (self._st["done"].get(s) or {}).get("proof") or ""} for s, t, _ in STEPS]
        card = None
        if now is not None:
            title, optional = next((t, o) for s, t, o in STEPS if s == now)
            card = {"step": now, "title": title, "says": [], "commands": [], "fields": [], "buttons": [], "optional": optional, "why": why, "emoji": "", **extra}
            try:
                card.update(getattr(self, "_card_" + now)(card))
            except Exception as e:  # noqa: BLE001 - the card still shows, with why
                card["why"] = why or self._plain(e)
                card["buttons"] = [{"face": "Look again", "given": {}}]
            if optional:
                card["buttons"] = card["buttons"] + [{"face": "Skip for now", "given": {"skip": True}}]
        stage = self._st["stage"]
        waiting = "" if stage in (None, "done") else SAID[stage] + (" " + self._st["why"] if self._st["why"] else "") + " Your first cards come after this."
        return {"step": now, "card": card, "steps": steps, "waiting": waiting, "finished": self.desk.settings.get("setup_finished") or ""}

    @staticmethod
    def _field(name, label, kind="text", value="", options=None):
        return {"name": name, "label": label, "kind": kind, "value": value, "options": options or []}

    def _card_password(self, c):
        return {"says": ["You sign in to this page with it, here and on your phone."],
                "fields": [self._field("password", "Password, at least 8 letters", "password"), self._field("again", "The same again", "password")],
                "buttons": [{"face": "Keep it", "given": {}}]}

    def _card_claude(self, c):
        return {"says": ["If the setup opened a black window asking you to sign in, use it. If not: press the Windows key, type cmd, press Enter, type the line below and press Enter.",
                         "Your browser opens: sign in and allow it.",
                         "The black window then shows one long code. Select it, press Enter to copy it, and paste it here with Ctrl+V.",
                         "The assistant tries it with one short question."],
                "commands": [{"for": "In the black window", "text": "claude setup-token"}],
                "fields": [self._field("code", "The code", "password")], "buttons": [{"face": "Try it and keep it", "given": {}}]}

    def _card_addon(self, c):
        made = self._addon()
        return {"says": ["The file is made. Open Thunderbird. In its menu (the three lines at the top right), choose Add-ons and Themes.",
                         "Press the gear there, then Install Add-on From File. Paste the line below as the file name and press Open, then Add. If Thunderbird calls it unverified, that is expected. It takes the place of an older one.",
                         "Then press Check."],
                "commands": [{"for": f"The file, version {made['version']}", "text": made["path"]}], "buttons": [{"face": "Check", "given": {}}]}

    def _card_mailboxes(self, c):
        boxes = self._boxes()
        return {"says": ["Thunderbird gave these:" if boxes else "Thunderbird has no mailbox yet. Add yours there, then press Look again."] + [b["mailbox"] for b in boxes],
                "buttons": ([{"face": "These are right", "given": {"right": True}}] if boxes else []) + [{"face": "Look again", "given": {}}]}

    def _card_you(self, c):
        """The question now; after the first it has Back, and one Back returned to shows the answer it had."""
        card, t = self._card_question(c), self._talk()
        filled, q = t.get("filled") or {}, self._question(t)["q"]
        for fld in card.get("fields") or []:
            if fld["name"] in filled:
                fld["value"] = filled[fld["name"]]
        if t.get("back"):
            card["buttons"] = card.get("buttons", []) + [{"face": "Back", "given": {"q": q, "previous": True}}]
        return card

    def _card_question(self, c):
        t = self._talk()
        now = self._question(t)
        q, f, go = now["q"], self._field, lambda face, **more: {"face": face, "given": {"q": now["q"], **more}}
        if q == "name":
            return {"title": "What is your name?",
                    "says": ["A few questions, one at a time. Each email and task is put in one of the areas of your life you name here, and your role "
                             "in each tells me what needs you and what is someone else's. Only your name and an area for each address are needed; the rest may stay empty.",
                             "Your name: I write your cards and drafts with it, and know you when an email names you."],
                    "fields": [f("first_name", "First name"), f("last_name", "Last name")], "buttons": [go("Next")]}
        if q.startswith("box:"):
            return {"title": f"I see this email address: {now['box']}. What area(s) of your life do you use this for?",
                    "says": ["Mail that comes to this address goes in that area, unless it plainly belongs to another. Name it short, for example: Work, "
                             "Family, Church; one to three words. For more than one, put a comma between them. An area you already named is not asked about again."],
                    "fields": [f("answer", "Area(s)")], "buttons": [go("Next")]}
        if q == "more":
            return {"title": "Are there any other areas that you want me to keep track of?",
                    "says": ["Areas so far: " + (", ".join(a["name"] for a in t["areas"]) or "none") + ".",
                             "Name another in one to three words (for example: Garden, Church), and I ask the same questions about it. When there are no more, press No."],
                    "fields": [f("answer", "Another area")], "buttons": [go("Add this area"), go("No", no=True)]}
        if q == "review":
            fields = [f("first_name", "First name", value=t["first"]), f("last_name", "Last name", value=t["last"])]
            for i, a in enumerate(t["areas"]):
                n = f"Area {i + 1}"
                fields += [f(f"area{i}_name", f"{n}: name (empty it to take the area out)", value=a["name"]), f(f"area{i}_role", f"{n}: your role", value=a["role"]),
                           f(f"area{i}_people", f"{n}: people you work closely with, as Name <address>, with commas between", "long", _people_text(a["people"])),
                           f(f"area{i}_notes", f"{n}: anything else to know", "long", a["notes"]),
                           f(f"area{i}_mailboxes", f"{n}: its email addresses, with a space between", value=" ".join(a["mailboxes"]))]
            return {"title": "Here is what I have. Is it right?",
                    "says": ["Correct anything here, then press These are right. You can change all of it later in Settings, where the priority people are listed too."]
                    + ([] if t["areas"] else ["No areas yet: cards then name their own area in a word or two."]),
                    "fields": fields, "buttons": [go("These are right")]}
        area = now["area"]
        if now["ask"] == "address":
            where = f"I found {now['found']} in {now['where']}. Correct it if it is wrong." if now["found"] else \
                f"I found no address or number for {now['person']} in your contacts or your mail. Type one, or skip this person."
            return {"title": f"{now['person']}'s email address or phone number",
                    "says": [where, "With an address or number, their mail and texts are never hidden by themselves and their cards come first when you sort your list by Importance."],
                    "fields": [f("address", "Email address or phone number", value=now["found"])], "buttons": [go("This is right"), go("Skip this person", skip_person=True)]}
        return {"role": {"title": f"{area}: what is your role in that area of life?",
                         "says": ["Your role tells me what needs you in this area and what is someone else's. It may stay empty."],
                         "fields": [f("answer", "Your role")]},
                "people": {"title": f"{area}: is there anyone in particular that you work closely with in that area?",
                           "says": ["They become your priority people: their mail is never hidden by itself, and their cards come first when you sort your list by Importance. "
                                    "Name them with commas between, or leave it empty. I look for each one's address next."],
                           "fields": [f("answer", "Their names", "long")]},
                "notes": {"title": f"{area}: is there anything else you want me to know about that area?",
                          "says": ["I keep it in mind when I write this area's cards and drafts. It may stay empty."],
                          "fields": [f("answer", "Anything else", "long", (self._area(t, area) or {}).get("notes") or "")]}}[now["ask"]] | {"buttons": [go("Next")]}

    def _card_texts(self, c):
        if c["emoji"]:
            return {"says": ["Google Messages on your phone now shows a few emoji. Tap the one below, then press Check."], "buttons": [{"face": "Check", "given": {}}]}
        return {"says": ["Open Firefox and press Ctrl+Shift+P. A private window opens. Type the address below in it and press Enter.",
                         "Sign in with the Google account Google Messages on your phone uses. A page of text opens; that is right.",
                         "Press F12, click Network, then press F5. Right-click the line named config, choose Copy Value, then Copy as cURL (POSIX).",
                         "Paste it here and press Hand over the sign-in. It can take 2 minutes. Then close the private window with its X; do not sign out there."],
                "commands": [{"for": "The address", "text": "accounts.google.com/AccountChooser?continue=https://messages.google.com/web/config"}],
                "fields": [self._field("request", "What you copied", "long")],
                "buttons": [{"face": "Hand over the sign-in", "given": {}}, {"face": "Check", "given": {"request": ""}}]}

    def _card_calendar(self, c):
        cals = self._calendars()
        return {"says": ["Which calendar do new events go on? You can pick another for each event."] if cals else
                ["Thunderbird holds no Google calendar the assistant can write to. Turn on calendar sync there and press Look again, or skip this."],
                "fields": [self._field("calendar", "Calendar", "choice", self.desk.settings.get("new_event_calendar"),
                                       [{"value": str(x["id"]), "label": x.get("name") or str(x["id"])} for x in cals])] if cals else [],
                "buttons": [{"face": "Use this one" if cals else "Look again", "given": {}}]}

    def _card_windows(self, c):
        return {"says": ["The assistant starts by itself, hidden, each time you sign in to Windows. Without it, use the Assistant icon."],
                "fields": [self._field("thunderbird", "Start Thunderbird too (mail comes in only while it runs)", "tick", True)],
                "buttons": [{"face": "Yes, start with Windows", "given": {}}]}

    def _card_backup(self, c):
        return {"says": ["The nightly backup is made with Claude in the chat, in the setup's backup step. It copies the assistant's folder each night.",
                         "When the chat says it is done, press Check."],
                "buttons": [{"face": "Check", "given": {}}]}

    def _card_address(self, c):
        return {"says": ["This lets your phone reach the page from anywhere, behind your page password.",
                         "Claude runs the line below for you in the chat. To run it yourself: press the Windows key, type cmd and press Enter, type the line "
                         "and press Enter.",
                         "The line it shows that starts https:// and ends in .ts.net:10000 is your phone address. There is nothing to open for it on this "
                         "computer; press Check.",
                         "Only if it says Funnel is not on yet and shows a login.tailscale.com link: open that link, allow it, and run the line again."],
                "commands": [{"for": "In the black window", "text": f"tailscale funnel --bg --https={FUNNEL_PORT} http://127.0.0.1:{self.desk.port}"}],
                "buttons": [{"face": "Check", "given": {}}]}

    def _card_begin(self, c):
        return {"says": ["Go back to the Assistant session in Claude now, after you press Start. Setup is not finished on this page: the phone and the first card "
                         "are still done there, in the chat.",
                         "Your contacts are copied and the past week of mail is fetched; then the cards come, newest first.",
                         "The whole week can take a while. From then on only new mail is sorted."],
                "buttons": [{"face": "Start", "given": {}}]}

    # ----------------------------------------------------------------------------------------------------- the past week
    def _resume(self):
        if self._st["stage"] in (None, "done") or self._halt.is_set() or (self._thread is not None and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._fetch, name="assistant-first-run", daemon=True)
        self._thread.start()

    def _fetch(self):
        """The stages in order, each tried again until it works; the one it is at is on disk."""
        while not self._halt.is_set() and self._st["stage"] != "done":
            stage = self._st["stage"]
            try:
                why = getattr(self, "_stage_" + stage)()
            except Exception as e:  # noqa: BLE001 - said on the page, and tried again
                self.desk.log.warning("first run, %s: %s: %s", stage, type(e).__name__, e)
                why = self._plain(e) + " It is tried again by itself."
            if self._halt.is_set():
                return
            if why:
                self._st["why"] = why
            else:
                self._st.update(stage="done" if stage == STAGES[-1] else STAGES[STAGES.index(stage) + 1], why="")
            self._save()
            line(self.desk, "web.refresh", lambda: self.desk.web.refresh(change={"setup": True}))
            if why:
                self._halt.wait(self._wait_s)

    def _stage_contacts(self):
        self.desk.contacts.copy()

    def _stage_mailboxes(self):
        boxes = self._boxes()
        if not boxes:
            return "Thunderbird gave no mailbox."
        for b in boxes:
            self.desk.collect.add_mailbox(mailbox=b["mailbox"])
        self._st["boxes"] = [str(b["mailbox"]).lower() for b in boxes]

    def _stage_week(self):
        self.desk.collect.check_new()                        # a look already running gives nothing; what is stored says whether the week is here
        held = {m["mailbox"] for m in self._emails()}
        empty = [b for b in self._st.get("boxes") or [] if b not in held]
        self._st["looks"] = self._st.get("looks", 0) + 1
        if empty and self._st["looks"] < 3:                  # a mailbox may simply have had no mail
            return "Nothing yet from " + ", ".join(empty) + "; looking again."

    def _stage_index(self):
        got = self.desk.index.build(mailboxes=self._st.get("boxes"))
        back = (time.time() - 86400 * int(self.desk.settings.get("look_back_days"))) * 1000
        if got.get("done") or (got.get("oldest_ms") is not None and got["oldest_ms"] <= back):
            return
        return f"{got.get('weeks_done') or 0} weeks done. " + str(got.get("waiting") or "")

    def _stage_style(self):
        """Waits for the note, 10 minutes at most, so the first drafts can follow it; without one they stay short and plain."""
        if self.desk.settings.get("style_note"):
            return None
        if not self._st.get("style_asked"):
            if "queued" not in (self.style() or {}):
                return None
            self._st["style_asked"] = time.time()
        return "It takes a minute or two (estimate)." if time.time() < self._st["style_asked"] + 600 else None

    def _stage_junk(self):
        line(self.desk, "sort.junk_offer", lambda: self.desk.sort.junk_offer())       # fails: no junk card and nothing held, everything goes to the sorter

    def _stage_sorter(self):
        if getattr(self.desk, "sort", None) is None:
            return "The sorter is not built yet."
        rows, week = self._emails(state="new"), dt.datetime.fromtimestamp(time.time() - WEEK_S - 86400).isoformat(sep=" ")      # a day to spare for time zones
        old = {m["id"] for m in rows if str(m.get("date") or "").replace("T", " ") < week}
        if old:
            self.desk.store.mark(ids=sorted(old), state="sorted")
        if not self.desk.settings.get("setup_finished"):
            got = self.desk.settings.set("setup_finished", dt.datetime.now().isoformat(timespec="seconds"), by="setup")
            if not got.get("saved"):
                return str(got.get("why"))
        ids = [m["id"] for m in reversed(rows) if m["id"] not in old]                  # newest first
        if ids:
            self.desk.sort.new_mail(ids=ids)

    def _emails(self, state=None):
        return self.desk.store.get(channel="email", state=state) or []

    # ------------------------------------------------------------------------------------------------------- your writing style
    def style(self, done=None):
        """Learns how you write from your own sent mail, found in the index and read in Thunderbird; one run writes the note drafts follow.
        Takes: nothing. Internal: done (the run's answer).  Gives: {"queued": job} or {"ok": False, "why"}; by done: {"style_note": text}, or
        {"ok": False, "why"} and the old note stays (the runner's card offers Try again)."""
        if done is not None:
            words = str(done.get("words") or "").strip()
            if not done.get("ok") or not words:
                return {"ok": False, "why": done.get("why") or "the run gave no note"}
            got = self.desk.settings.set("style_note", words[:8000], by="setup")
            if not got.get("saved"):
                raise RuntimeError(str(got.get("why")))
            return {"style_note": got["value"]}
        if getattr(self.desk, "runner", None) is None:
            return not_built("setup.style")
        mails = self._sent_words()
        if not mails:
            return {"ok": False, "why": "No mail you sent could be read. Is Thunderbird open, and the search filled?"}
        return self.desk.runner.once(brief="style", input={"emails you sent": mails}, asker={"call": "setup.style", "args": {}})

    def _sent_words(self):
        found, seen = [], set()
        for b in self._boxes():
            heads = []
            for a in dict.fromkeys(str(x).lower() for x in [b["mailbox"], *(b.get("identities") or [])]):
                got = self.desk.index.search(sender=a, mailbox=b["mailbox"], channel="mail", page={"n": 200}) or {}
                for h in got.get("headers") or []:
                    if h.get("sent") and h.get("message_id") not in seen:
                        seen.add(h.get("message_id"))
                        heads.append(h)
            found.append(heads[::max(1, len(heads) // STYLE_MAILS)])           # spread over the newest ones, not all from one week
        picked = [h for row in itertools.zip_longest(*found) for h in row if h is not None]             # the mailboxes in turn
        out, end = [], time.monotonic() + STYLE_S
        for h in picked:
            if len(out) >= STYLE_MAILS or time.monotonic() > end:
                break
            try:
                m = self.desk.mailsvc.read(mailbox=h["mailbox"], message_id=h["message_id"], date=h["date"])
            except Exception as e:  # noqa: BLE001 - the others still count
                self.desk.log.info("writing style: one sent email could not be read: %s", type(e).__name__)
                continue
            words = _QUOTED.split(str((m or {}).get("text") or ""), maxsplit=1)[0]
            words = "\n".join(x for x in words.splitlines() if not x.lstrip().startswith(">")).strip()[:1500]
            if words:
                out.append({"to": str(h.get("to") or "")[:200], "words": words})
        return out

    # ------------------------------------------------------------------------------------------------------- the add-on's tests
    def retest(self, send=False, press=None):
        """Reruns the add-on's tests on your mailboxes, one function at a time; the results come on one card. By itself (nothing passed) it only reads.
        The card's button goes on with the tests that send or make something: each press does the one the button names, through the safety gate (a
        Desk test email from one mailbox to your own addresses; last, a made-up event).  Takes: send, press (your press, needed for send).
        Gives: {"started": True}; {"started": False, "ok": False, "why"}. Raises when the add-on is not linked, so the engine tries again."""
        if send and not (press or {}).get("id"):
            return {"started": False, "ok": False, "why": "The tests that send need your press."}
        if not self.desk.mailsvc.listen().get("linked"):
            raise RuntimeError("Thunderbird is closed or its add-on does not answer.")
        with self._lock:
            if self._testing is not None and self._testing.is_alive():
                return {"started": False, "ok": False, "why": "The tests are running already."}
            self._testing = threading.Thread(target=self._tests, args=(dict(press) if send else None,), name="assistant-retest", daemon=True)
            self._testing.start()
        return {"started": True}

    def _tests(self, press):
        rows = []

        def one(name, call):
            try:
                said = call()
                rows.append((True, f"{name}: passed." + (f" {said}" if isinstance(said, str) and said else "")))
                return said
            except Exception as e:  # noqa: BLE001 - that function's result
                rows.append((False, f"{name}: FAILED. {self._plain(e)}"))
                return None
        try:
            boxes = [b["mailbox"] for b in self._boxes()]
            button = None
            if press is None:
                self._reading(one, boxes)
                at = 0
            else:
                at = int(self._st.get("retest_at") or 0)
                if at < len(boxes):
                    one(f"Sending from {boxes[at]}", lambda: self._send_test(boxes, at, press))
                else:
                    entry = one("A made-up event", lambda: self._event_test(press))
                    if isinstance(entry, dict) and entry.get("undo") is not None:
                        button = {"face": "Take the made-up event off", "hover": "Removes the Assistant test event from your calendar.",
                                  "does": {"call": "gate.undo", "args": {"entry": entry["undo"]}}}
                at += 1
            self._st["retest_at"] = at if at <= len(boxes) else 0
            self._save()
            if at <= len(boxes):
                what = (f"sends one Assistant test email from {boxes[at]} to your own addresses" if at < len(boxes) else
                        "makes one made-up event, with no guests, on the calendar new events go on")
                button = {"face": "Also run the tests that send" if press is None else "Next test", "hover": f"It {what}. Nothing else.",
                          "does": {"call": "setup.retest", "args": {"send": True}}}
                rows.append((True, f"The button {what}."))
        except Exception as e:  # noqa: BLE001 - said on the card
            rows.append((False, f"The tests stopped: {self._plain(e)}"))
            button = None
        bad = sum(not ok for ok, _ in rows)
        line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
            "kind": "problem" if bad else "result", "key": f"retest-{time.time_ns()}",       # a card of its own: the one pressed on closes
            "title": f"The add-on's tests: {bad} failed" if bad else "The add-on's tests passed", "text": "\n".join(t for _, t in rows),
            "buttons": [button] if button else []}))

    def _reading(self, one, boxes):
        day = 86400000
        now = int(time.time() * 1000)

        def ask(op, mailbox=None, **args):
            return self.desk.mailsvc.listen(op=op, args=args, lane="bg", mailbox=mailbox)

        def opened(box):
            got = ask("search", box, folder="inbox", **{"from": now - 30 * day, "to": now + day}, cap=200)
            m = next(iter((got or {}).get("messages") or []), None)
            if m is None:
                return "No mail in the last 30 days to open."
            mail = ask("read", box, message_id=str(m["message_id"]).strip("<> "), date=m["date"], pictures=False)
            if "text" not in (mail or {}):
                raise RuntimeError("the email came without its text")
            small = next((a for a in mail.get("attachments") or [] if a.get("part") and (a.get("size") or 0) < 2_000_000), None)
            if small and not (ask("attachment", box, message_id=str(m["message_id"]).strip("<> "), date=m["date"], part=small["part"], name=None) or {}).get("base64"):
                raise RuntimeError("an attached file did not open")
            return "With an attached file." if small else ""
        one("Its version", lambda: f"Version {ask('version')['version']}.")
        one("The mailboxes and their folders", lambda: f"{len(ask('accounts')['mailboxes'])} mailboxes.")
        for box in boxes:
            one(f"{box}, new mail", lambda: f"{len(ask('fetch_new', box, point=None, days=1, start=None)['messages'])} in the last day.")    # noqa: B023
            one(f"{box}, mail between two dates", lambda: f"{len(ask('fetch_range', box, **{'from': now - day, 'to': now})['messages'])} in the last day.")    # noqa: B023
            one(f"{box}, finding and opening an email", lambda: opened(box))    # noqa: B023
        one("The calendars (the part that also sends)", lambda: f"{len(ask('cal_calendars')['calendars'])} calendars.")
        one("A week of events", lambda: f"{len(ask('cal_events', **{'from': now, 'to': now + 7 * day}, calendars=None)['events'])} events.")
        one("The contacts", lambda: f"{len(ask('contacts_all')['contacts'])} contacts.")
        one("Finding a contact", lambda: f"{len(ask('contacts_search', query='a')['contacts'])} found.")

    def _send_test(self, boxes, at, press):
        to = [b for b in boxes if b != boxes[at]] or [boxes[at]]
        d = self.desk.gate.draft(draft={"kind": "email", "mailbox": boxes[at], "to": to, "subject": "Assistant test", "source": "page",
                                        "body": "This is a test of the assistant's sending. Nothing needs doing."})
        if not d.get("drafted"):
            raise RuntimeError(str(d.get("why")))
        got = self.desk.gate.approve_send(draft={"id": d["drafted"], "fingerprint": d["fingerprint"]}, press=press)
        if got.get("sent") is not True:
            raise RuntimeError(str(got.get("why") or "It is not known whether it was sent."))
        return "Sent to " + ", ".join(to) + "."

    def _event_test(self, press):
        eid = "assistant-test-" + secrets.token_hex(8)
        start = int((dt.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)).timestamp() * 1000)
        got = self.desk.gate.act(action={"type": "event_add", "items": [eid], "calendar": self.desk.settings.get("new_event_calendar"),
                                         "event": {"id": eid, "title": "Assistant test event", "start": start, "end": start + 900000}},
                                 authority={"by": "press", "press": {"id": press["id"], "type": "event_add", "items": [eid]}})
        if not got.get("done"):
            raise RuntimeError(str(got.get("why") or got.get("ask") or "it was not made"))
        return got

    # ------------------------------------------------------------------------------------------------------- update, restore
    def _installed(self):
        try:
            with open(os.path.join(self._root, "installed.json"), encoding="utf-8") as f:
                got = json.load(f)
            return got if isinstance(got, dict) else {}
        except (OSError, ValueError):
            return {}

    def _newer(self, here):
        """The newest program of the installed plugin that is newer than this desk: {"version", "plugin", "program"} or None. Claude Code keeps each
        version of a plugin in a folder of its own, beside the one this desk came from."""
        found = []
        if os.path.basename(here.get("source") or "") != "program":
            return None
        beside = os.path.dirname(os.path.dirname(here["source"]))
        for name in os.listdir(beside) if os.path.isdir(beside) else []:
            plugin = os.path.join(beside, name)
            try:
                with open(os.path.join(plugin, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            program = os.path.join(plugin, "program")
            if f"install_{m.get('name')}.py" in INSTALLERS and _number(m.get("version")) > _number(here.get("version")) and \
                    os.path.isfile(os.path.join(program, "tools", f"install_{m['name']}.py")):
                found.append({"version": m["version"], "plugin": plugin, "program": program})
        return max(found, key=lambda x: _number(x["version"]), default=None)

    @staticmethod
    def _place(here):
        """Where Claude Code keeps this plugin: {"beside" (its version folders), "home" (Claude Code's own folder), "market", "plugin", "source"
        (the marketplace's record)} or None when this desk did not come from Claude Code's plugin folder."""
        if os.path.basename(here.get("source") or "") != "program":
            return None
        beside = os.path.dirname(os.path.dirname(here["source"]))       # ...\plugins\cache\<market>\<plugin>
        plugins = os.path.dirname(os.path.dirname(os.path.dirname(beside)))
        market = os.path.basename(os.path.dirname(beside))
        try:
            with open(os.path.join(plugins, "known_marketplaces.json"), encoding="utf-8") as f:
                source = (json.load(f).get(market) or {}).get("source") or {}
        except (OSError, ValueError, AttributeError):
            return None
        return {"beside": beside, "home": os.path.dirname(plugins), "market": market, "plugin": os.path.basename(beside), "source": source}

    @staticmethod
    def _repo(source):
        """The GitHub repository and branch a marketplace record names: (repo, ref) or None."""
        if source.get("source") == "github" and source.get("repo"):
            return source["repo"], source.get("ref") or "HEAD"
        m = re.search(r"github\.com[/:]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", str(source.get("url") or ""))
        return (m.group(1), source.get("ref") or "HEAD") if m else None

    def _look_github(self, here):
        """Once per look: asks GitHub, in the background, for the newest released version; one newer than this desk and every version Claude Code
        has already is fetched by Claude Code. Never two at once. Gives True when the look started, False when one is running or there is nothing to ask."""
        if not here:
            return False
        place = self._place(here)
        repo = self._repo(place["source"]) if place else None
        if repo is None:
            self._fetch_failed("record", "Claude Code has no record that the assistant plugin comes from GitHub")
            return False
        if not self._fetching.acquire(blocking=False):
            return False
        def job():
            try:
                self._fetch_new(here, place, repo)
            except Exception as e:  # noqa: BLE001 - the look goes on either way
                self._fetch_failed("error", f"{type(e).__name__}: {e}")
            finally:
                self._fetching.release()
        try:
            self._background(job)
        except Exception:
            self._fetching.release()
            raise
        return True

    def _fetch_new(self, here, place, repo):
        try:
            got = json.loads(self._github(GITHUB_FILE.format(repo=repo[0], ref=repo[1])))
            newest = next(p.get("version") for p in got.get("plugins") or [] if p.get("name") == place["plugin"])
        except (StopIteration, ValueError, AttributeError) as e:
            return self._fetch_failed("answer", f"GitHub's answer did not name a version ({type(e).__name__})")
        except Exception as e:  # noqa: BLE001 - offline, refused, timed out
            return self._fetch_failed("offline", f"GitHub could not be reached ({type(e).__name__})")
        with self._lock:
            self._st["github"] = {"version": str(newest), "at": time.time()}
            self._save()
        have = [_number(here.get("version"))]
        for name in os.listdir(place["beside"]) if os.path.isdir(place["beside"]) else []:
            try:
                with open(os.path.join(place["beside"], name, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
                    have.append(_number(json.load(f).get("version")))
            except (OSError, ValueError, AttributeError):
                continue
        if _number(newest) <= max(have):
            return self._fetch_worked()
        program = self._claude or shutil.which("claude")
        if not program:
            return self._fetch_failed("claude", "the claude program is not on this computer")
        env = {k: v for k, v in os.environ.items() if not re.match(r"CLAUDE|ANTHROPIC", k, re.I)}
        default = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), ".claude")
        if os.path.normcase(os.path.abspath(place["home"])) != os.path.normcase(os.path.abspath(default)):
            env["CLAUDE_CONFIG_DIR"] = place["home"]                     # a Claude Code of its own folder; the usual one finds its own files unset
        for args in (["plugin", "marketplace", "update", place["market"]], ["plugin", "update", f"{place['plugin']}@{place['market']}"]):
            try:
                code, said = _quiet_files([program, *args], env=env, timeout=self._fetch_s, cwd=place["home"])
            except Exception as e:  # noqa: BLE001 - timed out, or could not start
                code, said = 1, f"{type(e).__name__}: {e}"
            if code:
                return self._fetch_failed("command", f"claude {' '.join(args)} did not finish: {said.strip()[:200] or 'it said nothing'}")
        if self._newer(here) is None:
            return self._fetch_failed("command", f"Claude Code fetched, but version {newest} is not in its plugin folder")
        self._fetch_worked()
        self._ready_card(here)

    def _fetch_failed(self, kind, why):
        """Logged once per kind until it works again; after a whole day of failing, one problem card in plain words."""
        with self._lock:
            f = self._st.get("fetch_failed") or {"since": time.time(), "kinds": [], "carded": False}
            if kind not in f["kinds"]:
                f["kinds"].append(kind)
                self.desk.log.warning("new versions not fetched (%s): %s; tried again at the next look", kind, why)
            f["why"] = why
            card = not f["carded"] and time.time() - f["since"] >= FAIL_CARD_S
            f["carded"] = f["carded"] or card
            self._st["fetch_failed"] = f
            self._save()
        if card:
            self._note("update-fetch", "New versions of your assistant cannot be fetched",
                       f"For a day now no new version could be fetched from GitHub: {why}. It is tried again every 15 minutes, and this card closes "
                       "itself once it works.")

    def _fetch_worked(self):
        with self._lock:
            f = self._st.pop("fetch_failed", None)
            if f is not None:
                self._save()
        if f and f.get("carded"):
            line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(
                key="update-fetch", reason="New versions can be fetched again.", evidence="GitHub answered"))

    def _installer(self, program, *args):
        """Starts the installer as a process of its own, hidden: it stops this program, does its work and starts it again. A copy put back has the
        installer under its old name."""
        script = next((p for p in (os.path.join(program, "tools", n) for n in INSTALLERS) if os.path.isfile(p)), os.path.join(program, "tools", INSTALLERS[0]))
        if self._outside is not None:
            return self._outside([script, *args])
        spec = importlib.util.spec_from_file_location("assistant_install", script)
        inst = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(inst)
        inst._Outside([inst.quiet_python(), script, *args], os.path.dirname(self._root))
        return None

    def update(self, version=None):
        """Your press on Update. A new version comes from GitHub with the plugin; one that is on this computer already is put in: the desk is stopped, its
        whole folder copied, the program changed and the desk started again (one that does not start is taken out again).  Takes: version (none: the newest).
        Gives: {"updating": True, "version"}, or {"updating": False, "why"} with what to do."""
        here = self._installed()
        if not here:
            return {"updating": False, "why": "This is the build's own copy, not an installed assistant."}
        new = self._newer(here)
        if new is None or version not in (None, new["version"]):
            asked = self._look_github(here) if new is None else False
            gh, failed = self._st.get("github") or {}, self._st.get("fetch_failed") or {}
            if gh and _number(gh.get("version")) > _number(here.get("version")):
                why = f"Version {gh['version']} is on GitHub and is not on this computer yet."
            elif gh:
                why = f"Version {here.get('version')} is the newest there is, checked on GitHub at {_when(gh['at'])}."
            else:
                why = "GitHub has not been asked yet."
            if failed:
                why += f" The last try to fetch from GitHub failed: {failed.get('why')}."
            return {"updating": False, "why": why + (" Asking GitHub again now: a newer version, once it is in, comes as a card at the top." if asked else "")}
        self._st["updating"] = new["version"]
        self._save()
        try:
            self._installer(new["program"], "--to", self._root, "--plugin", new["plugin"], "--no-icon")
        except Exception:
            self._st["updating"] = ""
            self._save()
            raise
        return {"updating": True, "version": new["version"]}

    def restore(self, by="press"):
        """Puts the version before the last update back, from the copy kept then, and starts it as a new process.  Takes: by ("press": the program, and your
        additions as they were fitted before, the data stays as it is now; "start": an update that did not start, the program and the saved data).
        Gives: {"restored": True, "data_too": bool}, or by press {"restored": False, "why"}; by start it raises when it cannot."""
        here, marker = self._installed(), os.path.join(self.desk.data_dir, "update_pending.json")
        copy = here.get("copy")
        if by == "start":
            try:
                with open(marker, encoding="utf-8") as f:
                    copy = json.load(f).get("copy") or copy
            except (OSError, ValueError, AttributeError):
                pass
        why = ("This is the build's own copy, not an installed assistant." if not here else
               "The version before is back already." if by == "press" and here.get("restored_from") else
               "No copy of a version before is kept." if not copy or not os.path.isfile(os.path.join(copy, "installed.json")) else "")
        if why:
            if by == "start":
                raise RuntimeError(why)
            return {"restored": False, "why": why}
        if os.path.exists(marker):
            os.remove(marker)                                     # first, so it can never go round
        if by == "press" and here.get("version"):
            got = line(self.desk, "changes.undo", lambda: self.desk.changes.undo(fitted_before=here["version"], at=here.get("at"))) or {}
            if not got.get("undone"):
                self.desk.log.info("additions left as they are: %s", got.get("why"))
        self._installer(self._root, "--to", self._root, "--restore", copy, *(["--with-data"] if by == "start" else []))
        return {"restored": True, "data_too": by == "start"}

    def _look_once(self):
        """Once each time an installed desk starts: what an update or a restore leaves to do."""
        if not self._looked:
            self._looked = True
            here = self._installed()
            if here:
                threading.Thread(target=self._after_start, args=(here,), name="assistant-after-start", daemon=True).start()

    def _after_start(self, here):
        try:
            now, was, asked = here.get("version") or "", self._st.get("version"), self._st.get("updating")
            at, was_at = here.get("at") or "", self._st.get("at") or ""
            if asked and asked != now:
                self._note("update-failed", "The update was not put in", f"Version {asked} was not put in, and version {now or 'before'} runs. "
                           f"The reason is in install.log in the folder {self._root} copies.")
            if now and was and was != now and not here.get("restored_from"):
                self._changelog(was, now, here.get("copy"))
            if now and was and (was != now or at != was_at) and not here.get("restored_from"):     # a new install, even of the same version (note 24)
                got = line(self.desk, "changes.reapply", lambda: self.desk.changes.reapply(version=now, at=at), default={})
                if got.get("ok") is False:
                    now, at = was, was_at                         # asked again at the next start
            self._st.update(version=now, at=at, updating="")
            self._save()
            if now:                                               # decision 101: once per new version, the open and waiting cards written again
                line(self.desk, "cards.rebuild", lambda: self.desk.cards.rebuild(version=now))
            self.ready()                                          # the ready card closes once its version is in, or one comes for a newer one
        except Exception as e:  # noqa: BLE001 - the desk runs either way
            self.desk.log.error("after the start: %s: %s", type(e).__name__, e)

    def ready(self, addon=None):
        """At every 15-minute look and at each start: GitHub is asked for the newest released version, and Claude Code fetches one newer than any
        here (in the background, never two at once). A newer version on this computer gets one card at the top saying it is ready, with Update; the
        card closes itself once no newer version is waiting (it was put in). addon: the add-on version Thunderbird's link reports, when linked; once
        it is the one an update brought, the card asking to update it in Thunderbird closes itself (decision 193).
        Gives: {"ready": version} or {"ready": None}."""
        here = self._installed()
        self._look_github(here)
        self._addon_in(addon)
        return self._ready_card(here)

    def _addon_in(self, addon):
        with self._lock:
            w = self._st.get("addon_wait")
            if not w or not addon or _number(addon) < _number(w.get("version")):
                return
            line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(
                key=ADDON_CARD, reason="Thunderbird runs the new mail add-on.", evidence=f"add-on version {addon}"))
            self._st.pop("addon_wait", None)
            self._save()

    def _ready_card(self, here):
        with self._lock:
            return self._ready_card_held(here)

    def _ready_card_held(self, here):
        new = self._newer(here) if here else None
        if new is None:
            if self._st.get("ready_for"):
                line(self.desk, "cards.close_note", lambda: self.desk.cards.close_note(
                    key="update-ready", reason="The update is in.", evidence="version " + str(here.get("version") if here else "")))
                self._st["ready_for"] = ""
                self._save()
            return {"ready": None}
        if self._st.get("ready_for") != new["version"]:                # one card per version, written once; Not now closes it until a newer one comes
            lines = self._lines(os.path.join(new.get("program") or "", "assistant", "CHANGES.md"), here.get("version"), new["version"])
            line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={
                "kind": "question", "key": "update-ready", "top": True, "as_is": True, "title": f"Version {new['version']} of your assistant is ready",
                "text": f"Version {new['version']} is on this computer. This assistant runs version {here.get('version')}. Update puts it in; the page reloads by itself."
                        + (" What it changes:" if lines else ""),
                "lines": lines, "views": [{"kind": "updates"}],                                  # the Settings Updates view (decision 190)
                "buttons": [{"face": "Update", "hover": f"Puts in version {new['version']}. The assistant restarts and the page reloads.",
                             "does": {"call": "setup.update", "args": {}}}],
                "close_face": "Not now", "close_hover": "Closes this card without updating. Update in Settings puts it in later."}))
            self._st["ready_for"] = new["version"]
            self._save()
        return {"ready": new["version"]}

    def _changelog(self, was, now, copy=None):
        """After an update: one card, just below the rebuild countdown, with what changed in every version after the one you had, up to this one,
        from CHANGES.md beside the program. It stays until you press Got it. When the Thunderbird add-on's code differs from the one in the copy kept
        before the update, a card of its own at the top asks to update it in Thunderbird, with the steps, written by its helper like every card; it
        closes itself once Thunderbird runs the new add-on (decision 193). What's new says nothing of Thunderbird."""
        lines = self._lines(os.path.join(os.path.dirname(os.path.abspath(__file__)), "CHANGES.md"), was, now)
        addon = self._addon_changed(copy)
        if addon:
            with self._lock:
                self._st["addon_wait"] = {"version": addon}
                self._save()
            line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content=self._addon_card(addon)))
        if lines:
            line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content=self._changes_content({"was": was, "now": now, "lines": lines})))

    @staticmethod
    def _changes_content(w):
        """The What's new card: its change lines only (decision 193)."""
        return {"kind": "summary", "key": f"changes-{w['now']}", "top": True, "as_is": True, "title": f"What's new in version {w['now']}",
                "text": f"You had version {w['was']}. What changed since then:", "lines": list(w["lines"]), "views": [{"kind": "updates"}]}     # decision 190

    @staticmethod
    def _addon_card(version):
        """The card asking the user to update the mail add-on in Thunderbird, at the top like every update card (decision 102), its matter written up
        by the card's helper (decision 193)."""
        return {"kind": "question", "key": ADDON_CARD, "top": True, "title": "Update the mail add-on in Thunderbird",
                "text": f"This update changes the mail add-on in Thunderbird (version {version}). Update it there now.",
                "lines": ["In Thunderbird, press the menu button (three lines, top right), then Add-ons and Themes.",
                          "Press the gear button (Tools for all add-ons), then Check for Updates.",
                          "If Thunderbird says the add-on will be updated when it restarts, close Thunderbird and open it again.",
                          "This card closes itself once Thunderbird runs the new add-on."],
                "views": [{"kind": "updates"}]}

    def _addon_changed(self, copy):
        """The add-on version this program ships when its code differs from the add-on in copy (the program kept before the update); None when the
        same, or when there is no copy to compare with. The manifest's version line is left out: every release numbers the add-on anew (decision 100)."""
        if not copy:
            return None
        here, before = (self._addon_print(os.path.join(f, "addon-ship")) for f in (self._root, copy))
        if not here or not before or here[0] == before[0]:
            return None
        return here[1]

    @staticmethod
    def _addon_print(folder):
        """(what the add-on's files hold, with the version line left out, and its version), or None when it is not there."""
        import hashlib
        if not os.path.isfile(os.path.join(folder, "manifest.json")):
            return None
        h, version = hashlib.sha256(), ""
        for top, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                path = os.path.join(top, name)
                with open(path, "rb") as f:
                    data = f.read()
                rel = os.path.relpath(path, folder).replace(os.sep, "/")
                if rel == "manifest.json":
                    version = (re.search(rb'"version":\s*"([^"]*)"', data) or [b"", b""])[1].decode()
                    data = re.sub(rb'^(\s*"version":\s*)"[^"]*"', rb'\1""', data, count=1, flags=re.M)
                h.update(rel.encode() + b"\0" + data.replace(b"\r\n", b"\n") + b"\0")
        return h.hexdigest(), version

    def versions(self):
        """For Settings, Updates: the version this assistant runs, the newer one waiting if any, and the change log from CHANGES.md,
        newest first. Reads only.  Gives: {"version", "waiting" (a version or None), "log": [{"version", "lines": [...]}], "fetching" (a newer version
        GitHub has that is not here yet, or None), "checked" (when GitHub last said this is the newest, in plain words, or ""), "failed" (why the last
        try to fetch failed, or "" once it works)}."""
        here = self._installed() or {}
        new = self._newer(here) if here else None
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "CHANGES.md"), encoding="utf-8") as f:
                parts = re.split(r"^## +", f.read(), flags=re.M)[1:]
        except OSError:
            parts = []
        log = []
        for part in parts:
            head, _, body = part.partition("\n")
            log.append({"version": head.strip(), "lines": [x[2:].strip() for x in body.splitlines() if x.startswith("- ")]})
        gh = self._st.get("github") or {}
        ahead = bool(gh) and _number(gh.get("version")) > _number(here.get("version"))
        failed = (self._st.get("fetch_failed") or {}).get("why") or ""
        return {"version": here.get("version") or "", "waiting": new["version"] if new else None, "log": log, "failed": failed,
                "fetching": gh["version"] if ahead and not failed else None, "checked": _when(gh["at"]) if gh and not ahead and not failed else ""}

    @staticmethod
    def _lines(path, was, now):
        """The change lines of every version after was, up to now, from a CHANGES.md: ["0.1.16: ...", ...]; [] when the file cannot be read."""
        try:
            with open(path, encoding="utf-8") as f:
                parts = re.split(r"^## +", f.read(), flags=re.M)[1:]
        except OSError:
            return []
        lines = []
        for part in parts:
            head, _, body = part.partition("\n")
            v = head.strip()
            if _number(was) < _number(v) <= _number(now):
                lines += [f"{v}: " + x[2:].strip() for x in body.splitlines() if x.startswith("- ")]
        return lines

    def _note(self, key, title, text):
        """A card about an update, opened at the top (decision 102). A new add-on version makes none: Thunderbird updates the add-on itself."""
        line(self.desk, "cards.open_note", lambda: self.desk.cards.open_note(content={"kind": "problem", "key": key, "title": title, "text": text, "top": True,
                                                                                     "views": [{"kind": "updates"}]}))     # its fitting view (decision 190)
