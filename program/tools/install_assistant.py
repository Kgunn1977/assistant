"""Puts the assistant into a folder of its own, updates it there, puts an earlier copy back, or moves an old Desk folder to the new name (note 24).
The plugin's /assistant:setup runs it.

  python tools\\install_assistant.py [--to <folder>] [--port 8770] [--plugin <the plugin's folder>] [--open] [--no-icon] [--no-start]

With no --to: the install the plugin's config.json names, else Assistant\\Assistant in the user's own folder (outside OneDrive). --plugin: the mail connector there is told where the program is (config.json, no
keys in it). The folder then holds the program (assistant, addon-ship, textlink, tools), the starter and its icon, installed.json and data\\. Nothing of
the build goes with it: no build guard, no data, no tests. Over an old install: the program there is stopped, the whole folder (program and data) is
copied to "<folder> copies\\<time>" and the copy is compared with it, only then is the program changed; the data stays. The new one is started; when it
does not come up, the copy is put back and started. It never touches a folder that holds something else. In data\\Mods (every add-on, one folder
each) it replaces only the official add-on folders the program lists, each by its full path (put_official).

The program itself starts this file, as a process of its own: for Update (the same line), and for Restore:
  --restore <copy> [--with-data]
The move from the old name (the setup file's section "Moving from the desk"): --to "<ASSISTANT>\\Assistant" with an old install in the Desk folder
beside it moves it; --check-move only looks; --config-only writes the plugin's config.json for the install in --to; --end-old-connectors ends the old
plugin's mail connectors; --recover finishes or puts back a move that was cut off. Every run first looks for a cut-off move and recovers it, only in a
window started by Windows. A move or a recovery ends with one of the four lines in LAST. The move, the rollback and the recovery import nothing from
the program, so a byte copy of this file beside the folder (moving.py) recovers the same way.
Test-only, each doing nothing when not set: ASSISTANT_MOVE_HALT=<point> ends this at that point as a kill does; ASSISTANT_MOVE_FAST=<folder> makes
every wait short.
Everything it does is also written to install.log in the copies folder. Standard library only; no window opens except the page, when asked with --open."""
import argparse
import ctypes
import datetime as dt
import json
import os
import re
import secrets
import glob
import shutil
import subprocess
import sys
import time
import urllib.request
from ctypes import wintypes

try:
    import msvcrt
except ImportError:  # pragma: no cover - the program runs on Windows
    msvcrt = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CODE = ("assistant", "desk")                                       # the code folder: the new name, and the old one of a copy put back (note 24)
PROGRAM = CODE + ("addon-ship", "textlink", "tools")               # the mail connector stays in the Claude Code plugin
TOOLS = ("install_assistant.py", "install_desk.py", "make_addon.py")   # of tools\ only these are the program's; the rest is the build's
BESIDE = ("Assistant.pyw", "Assistant.ico")                         # the starter and the shortcuts' icon: written when the source has them, never removed
NEVER = {"build_guard.json", "__pycache__", "config.json", "token.json"}
MARK = "installed.json"
PENDING = "update_pending.json"                                    # the engine's marker: an update that has not come up yet
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
START_MORE = []                                                    # tests: ["--no-links"], so no text link is started
LINKS = ("Desk.lnk", "Assistant.lnk")                              # the shortcuts it replaces: the old name and the new
PLACES = None                                                      # tests: {"Desktop": folder, "Startup": folder, "boxed": bool}
# the data files' old and new names, one table (note 24): a program gets the names it expects before it starts
DATA_NAMES = (("desk.db", "assistant.db"), ("desk.db-wal", "assistant.db-wal"), ("desk.db-shm", "assistant.db-shm"),
              ("desk.db.lock", "assistant.db.lock"), ("desk.log", "assistant.log"), ("desk.stop", "assistant.stop"),
              (os.path.join("texts", "state", "desk_queue.json"), os.path.join("texts", "state", "assistant_queue.json")))
MODS = "Mods"                                                      # every add-on, one folder each, in the data folder (12/6)
OFFICIAL = os.path.join("assistant", "mods")                       # the official add-ons in the program, with official.json, their full name list
OFFICIAL_NAME = re.compile(r"^AS-[A-Za-z0-9][A-Za-z0-9-]{0,39}$")
LOCKS = ("desk.db.lock", "assistant.db.lock")
STOPS = ("desk.stop", "assistant.stop")
OLD, NEW = "Desk", "Assistant"                                     # the move's folders, side by side, each with "<name> copies" beside it
OLD_CONNECTOR = re.compile(r"[\\/]+".join(re.escape(p) for p in (".claude", "plugins", "cache", "desk", "desk")) + r"[\\/]+.*serve\.py", re.I)
LAST = {"done": "Finished: you can close this window.",
        "stopped": "Stopped before anything changed: {}. You can close this window.",
        "back": "Put back as it was: {}. You can close this window.",
        "left": "Not finished: {}. You can close this window; tell Claude in your Assistant session."}
CODES = {"done": 0, "stopped": 1, "back": 2, "left": 3}            # the exit code of each last line (the starter reads it)
MOVING = []                                                        # not empty while a move, a rollback or a recovery runs
FAST = os.environ.get("ASSISTANT_MOVE_FAST") or ""                 # test-only: short waits


def _limit(normal, fast):
    return fast if FAST else normal


def _halt(point):
    """Test-only: ASSISTANT_MOVE_HALT=<point> ends this process at once at that point, as a kill does."""
    if os.environ.get("ASSISTANT_MOVE_HALT") == point:
        os._exit(9)


def copies_of(to):
    return to.rstrip("\\/") + " copies"


def _log_dir(to):
    """The copies folder that exists: the folder's own, else the move's (Assistant copies, then Desk copies) beside it."""
    up = os.path.dirname(os.path.abspath(to))
    return next((d for d in (copies_of(to), os.path.join(up, NEW + " copies"), os.path.join(up, OLD + " copies")) if os.path.isdir(d)), None)


def say(to, words):
    """Prints it and writes it in install.log. A copies folder is made only for a fresh install, never in a move, a rollback or a recovery."""
    if sys.stdout is not None:
        try:
            print(words, flush=True)
        except OSError:
            pass
    where = _log_dir(to)
    if where is None:
        if MOVING:
            return
        where = copies_of(to)
        os.makedirs(where, exist_ok=True)
    with open(os.path.join(where, "install.log"), "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {words}\n")


def _end(to, kind, why=""):
    """One of the four last lines, written last; gives its exit code."""
    say(to, LAST[kind].format(str(why).rstrip(". ")))
    return CODES[kind]


def installed(to):
    """What installed.json says, or None when no desk is in that folder."""
    try:
        with open(os.path.join(to, MARK), encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def version_of(src):
    """The version of the plugin this program lies in, or "" when it lies in none."""
    try:
        with open(os.path.join(os.path.dirname(src), ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            got = json.load(f)
        return str(got.get("version") or "") if got.get("name") in CODE else ""
    except (OSError, ValueError):
        return ""


def code_of(folder):
    """The code folder of the program in that folder: "assistant", "desk" (a copy put back), or None."""
    return next((c for c in CODE if os.path.isfile(os.path.join(folder, c, "__main__.py"))), None)


def data_names(data, code):
    """With the program stopped: gives the data folder the names the program it is about to start expects (new for an assistant\\ program, old for a
    desk\\ one), by the one table. A pair is renamed only when its name now is there and the other is not, so it is safe both ways. Gives how many."""
    if code not in CODE or not os.path.isdir(data):
        return 0
    n = 0
    for old, new in DATA_NAMES:
        a, b = (old, new) if code == CODE[0] else (new, old)
        if os.path.exists(os.path.join(data, a)) and not os.path.exists(os.path.join(data, b)):
            os.replace(os.path.join(data, a), os.path.join(data, b))
            n += 1
    return n


def _names_left(data, code):
    """The data files still under the other program's names."""
    other = [o if code == CODE[0] else n for o, n in DATA_NAMES]
    return [x for x in other if os.path.exists(os.path.join(data, x))]


def alerts(run=subprocess.run):
    """Phone alerts need the package cryptography: it is installed when missing. Gives what to say, or "" when it is there. All else works without it."""
    quiet = {"capture_output": True, "text": True, "creationflags": NO_WINDOW, "stdin": subprocess.DEVNULL}
    try:
        if run([sys.executable, "-c", "import cryptography"], timeout=30, **quiet).returncode == 0:
            return ""
        run([sys.executable, "-m", "pip", "install", "--only-binary", ":all:", "--disable-pip-version-check", "cryptography"], timeout=100, **quiet)
        if run([sys.executable, "-c", "import cryptography"], timeout=30, **quiet).returncode == 0:
            return "cryptography is installed, for phone alerts"
    except (OSError, subprocess.SubprocessError):
        pass
    return "phone alerts are off: the package cryptography could not be installed. Everything else works. Send /assistant:setup again to try once more"


def package(src):
    """Every file of the program, as paths under src, with the starter and the .ico, which lie in the folder itself (never in PROGRAM)."""
    out = [name for name in BESIDE if os.path.isfile(os.path.join(src, name))]
    for top in PROGRAM:
        for d, dirs, files in os.walk(os.path.join(src, top)):
            dirs[:] = sorted(x for x in dirs if x not in NEVER)
            for name in sorted(files):
                rel = os.path.relpath(os.path.join(d, name), src)
                if name in NEVER or name.endswith((".pyc", ".log")) or (top == "tools" and name not in TOOLS):
                    continue
                out.append(rel)
    return out


def _listing(root):
    out = {}
    for d, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(d, name)
            out[os.path.relpath(p, root)] = os.path.getsize(p)
    return out


# ------------------------------------------------------------------------------------------------------ stopping and starting
def _held(path):
    """Is that lock file held by a process?"""
    if msvcrt is None or not os.path.exists(path):
        return False
    try:
        f = open(path, "a+")
    except OSError:
        return True
    with f:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            return False
        except OSError:
            return True


def running(data):
    """Does a program process hold this data folder (by either data name)?"""
    return any(_held(os.path.join(data, n)) for n in LOCKS)


def stop(data, seconds=90):
    """Asks the program there to stop (by either data name) and waits until it has. Gives True when none is running any more."""
    end, ran = time.monotonic() + seconds, False
    while running(data):
        ran = True
        if time.monotonic() > end:
            return False
        for n in STOPS:
            if not os.path.exists(os.path.join(data, n)):
                open(os.path.join(data, n), "w").close()
        time.sleep(0.5)
    if ran:
        time.sleep(1)
    for n in STOPS:
        if os.path.exists(os.path.join(data, n)):
            os.remove(os.path.join(data, n))
    return True


def quiet_python():
    """The Python that opens no window."""
    q = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return q if os.path.isfile(q) else sys.executable


class _Outside:
    """A program started hidden by Windows' own process service, so it is no child of the Claude session: it outlives it, and what it writes under AppData
    is really there. (A child of the Claude app has its AppData writes put in that app's private storage.)"""

    def __init__(self, args, cwd):
        env = dict(os.environ, DESK_LINE=subprocess.list2cmdline(args), DESK_CWD=cwd)
        ps = ("$s=New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0};"
              "(Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$env:DESK_LINE;CurrentDirectory=$env:DESK_CWD;"
              "ProcessStartupInformation=$s}).ProcessId")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, capture_output=True, text=True, timeout=60,
                           creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        if r.returncode or not r.stdout.strip().isdigit():
            raise OSError("Windows did not start the program: " + (r.stderr.strip()[:200] or "no reason given"))
        self.pid = int(r.stdout)
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        self._h = ctypes.c_void_p(k.OpenProcess(0x00100000 | 0x1000 | 0x0001, False, self.pid))       # wait, look, end

    def poll(self):
        """Its exit code, or None while it runs (-1 when it was gone before it could be looked at)."""
        if not self._h:
            return -1
        if ctypes.windll.kernel32.WaitForSingleObject(self._h, 0) == 0x102:
            return None
        code = ctypes.c_uint32(0)
        ctypes.windll.kernel32.GetExitCodeProcess(self._h, ctypes.byref(code))
        return code.value

    def kill(self):
        if self._h:
            ctypes.windll.kernel32.TerminateProcess(self._h, 1)
            ctypes.windll.kernel32.WaitForSingleObject(self._h, 10000)


def start(to, port, data, seconds=None, header=CODE):
    """Starts the program there (its own code folder), hidden, and waits until its page answers with one of these Server headers and the engine has
    taken the update's marker away. Gives "" or why it did not come up."""
    seconds = seconds or _limit(120, 3)
    p = _Outside([quiet_python(), "-m", code_of(to) or CODE[0], "--data", data, "--port", str(port), *START_MORE], to)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if p.poll() is not None:
            return f"it ended by itself ({p.poll()}); the log in its data folder says more"
        if answers(port, header) and not os.path.exists(os.path.join(data, PENDING)):
            return ""
        time.sleep(0.5)
    stop(data, _limit(30, 3))
    if p.poll() is None:
        p.kill()
    return f"its page did not answer in {seconds} seconds"


def answers(port, header=CODE):
    """Is the program's page answering on that port? Its Server header starts with assistant, or desk for a copy put back."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
            return str(r.headers.get("Server") or "").startswith(tuple(header))
    except OSError:
        return False


# ------------------------------------------------------------------------------------------------------ copying
def keep_copy(to):
    """Copies the whole folder beside it and compares the two, file by file and size by size. Gives the copy's path."""
    copy = os.path.join(copies_of(to), f"{dt.datetime.now():%Y-%m-%d %H%M%S}")
    shutil.copytree(to, copy, ignore=shutil.ignore_patterns("__pycache__", *STOPS))
    a = {k: v for k, v in _listing(to).items() if "__pycache__" not in k and os.path.basename(k) not in STOPS}
    if a != _listing(copy):
        raise RuntimeError("the copy is not the same as the folder; nothing was changed")
    return copy


REPLACE_WAIT = 10.0                  # seconds a refused rename in put_program is tried again: a file held a moment (Assistant.ico on the move of 12/5)


def _replace(a, b):
    """os.replace, tried again for up to REPLACE_WAIT seconds while Windows refuses it; still refused, the error names what holds either side."""
    end = time.monotonic() + REPLACE_WAIT
    while True:
        try:
            os.replace(a, b)
            return
        except PermissionError as e:
            if time.monotonic() < end:
                time.sleep(0.25)
                continue
            held = []
            for p in (a, b):
                if os.path.isdir(p):
                    held += holders(p)
                elif os.path.exists(p):
                    held += [{"pid": pid, "name": name, "file": p} for pid, name in _rm_list([p]) if pid != os.getpid()]
            raise PermissionError(f"{e}; what holds it: {_told(held) or 'nothing found'}") from e


def put_program(src, to):
    """Writes the program files of src into the folder: all of them beside the old ones first, then swapped in. The starter and the .ico are
    written when src has them and never removed. Every code folder name found (assistant, desk) is removed first, so only the source's is left."""
    new = os.path.join(to, ".new")
    shutil.rmtree(new, ignore_errors=True)
    files = package(src)
    if not any(os.path.join(c, "__main__.py") in files for c in CODE):
        raise RuntimeError(f"there is no program in {src}")
    for rel in files:
        os.makedirs(os.path.dirname(os.path.join(new, rel)), exist_ok=True)
        shutil.copy2(os.path.join(src, rel), os.path.join(new, rel))
    for top in PROGRAM:
        if os.path.isdir(os.path.join(to, top)):
            shutil.rmtree(os.path.join(to, top))
    _halt("put_program")
    for top in PROGRAM:
        if os.path.isdir(os.path.join(new, top)):
            _replace(os.path.join(new, top), os.path.join(to, top))
    for name in BESIDE:                                            # only when the source has one: a copy without them leaves the folder's own
        if os.path.isfile(os.path.join(new, name)):
            _replace(os.path.join(new, name), os.path.join(to, name))
    shutil.rmtree(new, ignore_errors=True)
    return len(files)


def _places():
    """His Desktop and Startup folders, and whether this runs boxed inside the Claude app (its Startup writes would then never reach Windows).
    Tests give made-up folders in PLACES, or as JSON in DESK_TEST_PLACES for a process of its own."""
    if PLACES is not None:
        return PLACES
    if os.environ.get("DESK_TEST_PLACES"):
        return json.loads(os.environ["DESK_TEST_PLACES"])
    out = {"boxed": _boxed()}
    for where in ("Desktop", "Startup"):
        try:
            out[where] = _folder(where)
        except OSError:
            out[where] = None
    return out


# ------------------------------------------------------------------------------------------------------ Windows helpers of its own (note 24: the
# recovery needs nothing but this file, so these are not imported from the program)
_SHORTCUT = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:SC_PATH);$s.TargetPath=$env:SC_TARGET;$s.Arguments=$env:SC_ARGS;"
             "$s.WorkingDirectory=$env:SC_CWD;$s.Description='Your assistant';if($env:SC_ICON){$s.IconLocation=$env:SC_ICON+',0'};$s.Save();"
             "(New-Object -ComObject WScript.Shell).CreateShortcut($env:SC_PATH).TargetPath")
_READ = ("$w=New-Object -ComObject WScript.Shell;$o=@();foreach($p in ($env:SC_PATHS | ConvertFrom-Json)){if(Test-Path -LiteralPath $p){"
         "$s=$w.CreateShortcut($p);$o+=@{path=$p;target=$s.TargetPath;args=$s.Arguments;cwd=$s.WorkingDirectory;icon=$s.IconLocation}}};"
         "ConvertTo-Json -Compress -InputObject @($o)")


def _quiet(args, env=None, timeout=60):
    """Runs a program with no window. Gives (exit code, what it said)."""
    p = subprocess.run(args, env=env, timeout=timeout, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")


def _ps(script, **env):
    return _quiet(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=dict(os.environ, **env))


def _folder(which):
    """A Windows folder of his as Windows has it."""
    code, said = _ps(f"[Environment]::GetFolderPath('{which}')")
    if code or not said.strip():
        raise OSError(f"Windows did not say where the {which} folder is")
    return said.strip().splitlines()[0]


def _shortcut(path, target, args, cwd, icon=""):
    """Makes a shortcut (with icon: that .ico's first image) and reads it back from disk. Gives its path."""
    code, said = _ps(_SHORTCUT, SC_PATH=path, SC_TARGET=target, SC_ARGS=args, SC_CWD=cwd, SC_ICON=icon or "")
    if code or not os.path.isfile(path) or target.lower() not in said.lower():
        raise OSError("Windows did not make the shortcut")
    return path


def read_links(paths):
    """Every shortcut named, read back in one hidden PowerShell call: {path: {"target", "args", "cwd", "icon"}} for those that exist."""
    code, said = _ps(_READ, SC_PATHS=json.dumps(list(paths)))
    try:
        got = json.loads(said.strip().splitlines()[0]) if said.strip() else []
    except (ValueError, IndexError):
        return {}
    return {os.path.normcase(g["path"]): g for g in (got if isinstance(got, list) else [got]) if isinstance(g, dict)}


def _starter(root, more=""):
    """What a shortcut runs: (pythonw.exe, its arguments, the folder's own icon)."""
    return quiet_python(), f'"{os.path.join(root, "Assistant.pyw")}"' + more, os.path.join(root, "Assistant.ico")


def _boxed():
    """Was this started from inside a packaged app (the Claude app)? Windows then puts what it writes under AppData, the Startup folder too, in that
    app's private storage. Found by trying: a small file, looked for there, and removed."""
    name = "assistant-" + secrets.token_hex(8) + ".tmp"
    path = os.path.join(os.environ["APPDATA"], name)
    with open(path, "w"):
        pass
    try:
        return bool(glob.glob(os.path.join(glob.escape(os.environ["LOCALAPPDATA"]), "Packages", "*", "LocalCache", "Roaming", name)))
    finally:
        os.remove(path)


def _found(folder):
    return [n for n in LINKS if folder and os.path.isfile(os.path.join(folder, n))]


def shortcut_block(to, places):
    """Before anything changes: an old-shape program (a desk\\ code folder) whose Startup shortcut cannot be replaced, which would stop working once the
    code folder is renamed. Gives why, or ""."""
    startup = places.get("Startup")
    if installed(to) is None or not os.path.isdir(os.path.join(to, "desk")) or not _found(startup):
        return ""
    if places.get("boxed"):
        return "the Startup shortcut cannot be replaced from inside the Claude app; run the setup again from outside it. Nothing was changed"
    probe = os.path.join(startup, f"assistant-{os.getpid()}.tmp")
    try:
        open(probe, "w").close()
        os.remove(probe)
    except OSError as e:
        return f"Windows refuses a write to the Startup folder ({type(e).__name__}); nothing was changed"
    return ""


def shortcuts(to, places, no_icon=False):
    """On every install and update: a desktop Desk.lnk or Assistant.lnk found is replaced by Assistant.lnk running the starter with the folder's
    own icon (one is made where there was none unless no_icon); a Startup one found is replaced only when not boxed. The new one is read back before
    the old is removed."""
    for where, more in (("Desktop", " --open"), ("Startup", "")):
        folder, found = places.get(where), _found(places.get(where))
        if not folder or (not found and (where == "Startup" or no_icon)):
            continue
        if where == "Startup" and places.get("boxed"):
            say(to, "the Startup shortcut was left as it is: this runs inside the Claude app; the page's Start with Windows step makes it")
            continue
        try:
            exe, args, icon = _starter(to, more)
            say(to, f"shortcut in {where}: " + _shortcut(os.path.join(folder, "Assistant.lnk"), exe, args, to, icon))
            for name in found:
                if name != "Assistant.lnk":
                    os.remove(os.path.join(folder, name))
        except Exception as e:  # noqa: BLE001 - the program is there either way
            say(to, f"the {where} shortcut was not made: {e}")


def _write(path, obj):
    """Whole to a .part file, forced to disk, then renamed over the old one: a power loss leaves the old file or the new, never an empty one."""
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".part", path)


# ------------------------------------------------------------------------------------------------------ install, restore
RENAMED = "~renamed.json"                                          # in Mods: user add-ons moved aside by an update, for the program to rename their records


def _make_room(to, mods, name):
    """An update never deletes or overwrites a user's add-on: a folder whose name matches an official one's only by letter case (Windows sees them as
    one, e.g. a user's as-ramp of before 12/6 and AS-Ramp) is moved to a free name that does not start AS- (ramp-mine), and noted in ~renamed.json."""
    have = os.listdir(mods) if os.path.isdir(mods) else []
    for e in [e for e in have if e.lower() == name.lower() and e != name]:
        base = re.sub(r"[^a-z0-9-]", "-", re.sub(r"^(as-)+", "", e.lower())).strip("-") or "addon"
        base = base if base[0].isalpha() else "a" + base
        taken = {x.lower() for x in have}
        new = next(c for c in (f"{base[:30]}-mine" + (f"-{i}" if i > 1 else "") for i in range(1, 1000)) if c not in taken)
        os.rename(os.path.join(mods, e), os.path.join(mods, new))
        try:
            with open(os.path.join(mods, RENAMED), encoding="utf-8") as f:
                moved = json.load(f)
        except (OSError, ValueError):
            moved = []
        _write(os.path.join(mods, RENAMED), [*moved, {"from": e, "to": new}])
        say(to, f"your add-on {e} was moved to {new}: the official add-on {name} takes that name")
        have = os.listdir(mods)


def put_official(to, data):
    """The official add-ons: each folder named in the program's official.json is copied from the program into <data>\\Mods, replacing that folder by its
    full path. No other folder in Mods is ever touched. Gives the names put in."""
    try:
        with open(os.path.join(to, OFFICIAL, "official.json"), encoding="utf-8") as f:
            names = json.load(f)
    except (OSError, ValueError):
        return []                                                  # a program from before 12/6 carries none
    done = []
    for name in names if isinstance(names, list) else []:
        if not isinstance(name, str) or not OFFICIAL_NAME.match(name):
            continue
        src, dst = os.path.join(to, OFFICIAL, name), os.path.join(data, MODS, name)
        if not os.path.isdir(src):
            say(to, f"official add-on {name} is listed but not in the program")
            continue
        _make_room(to, os.path.join(data, MODS), name)
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        elif os.path.exists(dst):
            os.remove(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
        done.append(name)
    return done


def install(to, src=ROOT, port=None, begin=True):
    """Installs or updates.  Gives {"installed": True, "copy", "files"} or {"installed": False, "why", "put_back"}."""
    to, src = os.path.abspath(to), os.path.abspath(src)
    old = installed(to)
    a, b = (os.path.join(os.path.normcase(x), "") for x in (to, src))
    if a.startswith(b) or b.startswith(a):
        return {"installed": False, "why": "the folder may not be inside the one it comes from, or hold it"}
    if old is None and os.path.isdir(to) and os.listdir(to):
        return {"installed": False, "why": f"{to} holds something that is not this program; pick an empty or new folder"}
    if code_of(src) is None:
        return {"installed": False, "why": f"there is no program in {src}"}
    data = (old or {}).get("data") or os.path.join(to, "data")
    port = int(port or (old or {}).get("port") or 8770)
    copy = None
    os.makedirs(to, exist_ok=True)
    if old is not None:
        if not stop(data):
            return {"installed": False, "why": "the program there did not stop, so nothing was changed"}
        try:
            copy = keep_copy(to)
        except Exception as e:  # noqa: BLE001 - nothing was changed: the old one goes on
            if begin:
                start(to, port, data)
            return {"installed": False, "why": f"the copy could not be made ({type(e).__name__}: {str(e)[:200]}); nothing was changed"}
        say(to, f"copy kept: {copy}")
    elif begin and answers(port):
        return {"installed": False, "why": f"port {port} is taken by another copy of the program"}
    try:
        _write(os.path.join(to, MARK), {"data": data, "port": port, "source": src, "version": version_of(src), "at": dt.datetime.now().isoformat(timespec="seconds"), "copy": copy})
        n = put_program(src, to)
        os.makedirs(data, exist_ok=True)
        data_names(data, code_of(to))                              # the names this program expects (note 24)
        put_official(to, data)
        if os.path.exists(os.path.join(data, "build_guard.json")) or os.path.exists(os.path.join(to, "build_guard.json")):
            raise RuntimeError("a build guard is in the folder")
        if copy:
            _write(os.path.join(data, PENDING), {"copy": copy})
        why = start(to, port, data) if begin else ""
    except Exception as e:  # noqa: BLE001 - half changed: the copy goes back
        why = f"{type(e).__name__}: {e}"
    if not why:
        say(to, f"installed: {n} files, data in {data}" + (f", running on http://127.0.0.1:{port}/" if begin else ""))
        return {"installed": True, "copy": copy, "files": n, "port": port, "data": data}
    say(to, f"the new version did not start: {why}")
    back = restore(to, copy, with_data=True, begin=begin) if copy else {"restored": False}
    return {"installed": False, "why": why, "put_back": back["restored"]}


def restore(to, copy, with_data=False, begin=True):
    """Puts the program of a kept copy back; with_data also its data (today's is set aside beside it, never deleted)."""
    to = os.path.abspath(to)
    was, now = installed(copy), installed(to)
    if was is None:
        return {"restored": False, "why": "that copy holds no program"}
    now = now or was
    data = now["data"]
    if not stop(data):
        return {"restored": False, "why": "the program did not stop, so nothing was changed"}
    put_program(copy, to)
    inside = os.path.relpath(data, to)
    if with_data and not inside.startswith("..") and os.path.isdir(os.path.join(copy, inside)):
        if os.path.isdir(data):
            os.replace(data, os.path.join(copies_of(to), f"data set aside {dt.datetime.now():%Y-%m-%d %H%M%S}"))
        shutil.copytree(os.path.join(copy, inside), data)
    data_names(data, code_of(to))                                  # a desk\ copy gets its old data names back (note 24)
    put_official(to, data)                                         # the official add-ons as that program carries them
    marker = os.path.join(data, PENDING)
    if os.path.exists(marker):
        os.remove(marker)                                          # so it can never go round
    _write(os.path.join(to, MARK), dict(was, data=data, port=now["port"], source=now.get("source"), restored_from=copy))
    why = start(to, now["port"], data) if begin else ""
    say(to, f"put back from {copy}, {'program and data' if with_data else 'the program only'}" + (f"; it did not start: {why}" if why else ""))
    return {"restored": not why, "why": why}




# ------------------------------------------------------------------------------------------------------ what holds a folder (note 24)
class _Unique(ctypes.Structure):
    _fields_ = [("pid", wintypes.DWORD), ("started", wintypes.FILETIME)]


class _RmInfo(ctypes.Structure):
    _fields_ = [("process", _Unique), ("app", ctypes.c_wchar * 256), ("service", ctypes.c_wchar * 64), ("kind", ctypes.c_int),
                ("status", wintypes.ULONG), ("session", wintypes.DWORD), ("restartable", wintypes.BOOL)]


def _rm_list(files):
    """Windows' own Restart Manager: [(pid, program name)] of every process holding one of these files open."""
    if not files or os.name != "nt":
        return []
    rm = ctypes.WinDLL("rstrtmgr")
    session, key = wintypes.DWORD(0), ctypes.create_unicode_buffer(64)
    if rm.RmStartSession(ctypes.byref(session), 0, key):
        return []
    try:
        names = (ctypes.c_wchar_p * len(files))(*files)
        if rm.RmRegisterResources(session, len(files), names, 0, None, 0, None):
            return []
        need, have, why = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
        r = rm.RmGetList(session, ctypes.byref(need), ctypes.byref(have), None, ctypes.byref(why))
        if r == 234 and need.value:                                  # more data: the list's length is known now
            info, have = (_RmInfo * need.value)(), wintypes.UINT(need.value)
            if rm.RmGetList(session, ctypes.byref(need), ctypes.byref(have), info, ctypes.byref(why)) == 0:
                return [(info[i].process.pid, info[i].app) for i in range(have.value)]
        return []
    finally:
        rm.RmEndSession(session)


def _processes():
    """Every process from Windows' own list: [{"pid", "exe", "line"}], read by a hidden PowerShell."""
    code, said = _ps("Get-CimInstance Win32_Process | Select-Object ProcessId,ExecutablePath,CommandLine | ConvertTo-Json -Compress")
    try:
        got = json.loads(said.strip().splitlines()[0])
    except (ValueError, IndexError):
        return []
    return [{"pid": int(p.get("ProcessId") or 0), "exe": p.get("ExecutablePath") or "", "line": p.get("CommandLine") or ""}
            for p in (got if isinstance(got, list) else [got]) if isinstance(p, dict)]


def _norm(path):
    return os.path.normcase(str(path or "")).replace("/", "\\")


def _under(text, folder):
    """Does the path or command line name something under the folder?"""
    return _norm(os.path.join(folder, "")) in _norm(text)


def _files_under(folder, most=20000):
    out = []
    for d, _dirs, files in os.walk(folder):
        out += [os.path.join(d, f) for f in files]
        if len(out) >= most:
            break
    return out[:most]


def holders(folder, procs=None):
    """What holds anything in the folder: the Restart Manager over every file under it, and every process whose program or command line lies under
    it, leaving out this process and every starter (a process running Assistant.pyw, which never holds the folder). Gives [{"pid", "name", "file"}]."""
    procs = _processes() if procs is None else procs
    own, starters = os.getpid(), {p["pid"] for p in procs if "assistant.pyw" in p["line"].lower()}
    out = {}
    for p in procs:
        if p["pid"] != own and p["pid"] not in starters and (_under(p["exe"], folder) or _under(p["line"], folder)):
            out[p["pid"]] = {"pid": p["pid"], "name": os.path.basename(p["exe"]) or p["line"][:80],
                             "file": p["exe"] if _under(p["exe"], folder) else p["line"][:300]}
    files = _files_under(folder)
    found = dict((pid, name) for pid, name in _rm_list(files) if pid != own and pid not in starters and pid not in out)
    if found:
        for f in files[:3000]:                                     # which file each holds, one file at a time
            for pid, name in _rm_list([f]):
                if pid in found and pid not in out:
                    out[pid] = {"pid": pid, "name": name, "file": f}
        for pid, name in found.items():
            out.setdefault(pid, {"pid": pid, "name": name, "file": "a file in " + folder})
    return list(out.values())


def _told(held):
    return "; ".join(f"{h['name']} (process {h['pid']}) holds {h['file']}" for h in held)


def _wait_free(folder, seconds):
    """Waits until nothing holds the folder, up to that long. Gives what still holds it."""
    end = time.monotonic() + seconds
    while True:
        held = holders(folder)
        if not held or time.monotonic() >= end:
            return held
        time.sleep(0.5)


def _kill(pid):
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x0001 | 0x00100000, False, pid)
    if h:
        k.TerminateProcess(ctypes.c_void_p(h), 1)
        k.WaitForSingleObject(ctypes.c_void_p(h), 10000)
        k.CloseHandle(ctypes.c_void_p(h))


def _end_text_link(to, folder):
    """The old program's own text link (its messages-link.exe and host.py, under textlink\\) is left its wait to end by itself, then ended."""
    link = os.path.join(folder, "textlink")
    end = time.monotonic() + _limit(15, 2)
    while True:
        left = [p for p in _processes() if p["pid"] != os.getpid() and (_under(p["exe"], link) or _under(p["line"], link))]
        if not left or time.monotonic() >= end:
            break
        time.sleep(0.5)
    for p in left:
        _kill(p["pid"])
        say(to, f"ended the text link's process {p['pid']}, which had not ended by itself")


def _rename(to, a, b):
    """A folder rename, tried again every half second for up to 10 seconds before it counts as refused (a virus scan or Explorer may hold it a moment)."""
    end, tries = time.monotonic() + _limit(10, 3), 0
    while True:
        try:
            os.rename(a, b)
            if tries:
                say(to, f"{os.path.basename(a)} was renamed to {os.path.basename(b)} after {tries} refusals")
            return
        except OSError:
            tries += 1
            if time.monotonic() >= end:
                raise
            time.sleep(0.5)


class _Lock:
    """moving.lock, held while a move or a recovery runs."""

    def __init__(self, path):
        self.path, self.f = path, None

    def take(self):
        f = open(self.path, "a+")
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            f.close()
            return False
        self.f = f
        return True

    def free(self):
        if self.f is not None:
            try:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.f.close()
            self.f = None


# ------------------------------------------------------------------------------------------------------ the move (note 24)
def _where(to):
    """The move's places, beside each other in the folder above --to."""
    up = os.path.dirname(os.path.abspath(to))
    return {"up": up, "old": os.path.join(up, OLD), "new": os.path.join(up, NEW), "old_copies": os.path.join(up, OLD + " copies"),
            "new_copies": os.path.join(up, NEW + " copies"), "py": os.path.join(up, "moving.py"), "lock": os.path.join(up, "moving.lock")}


def _kept_copies(w):
    """The kept copies holding move copy.json, in whichever copies folder exists."""
    for c in (w["new_copies"], w["old_copies"]):
        for name in sorted(os.listdir(c)) if os.path.isdir(c) else []:
            if os.path.isfile(os.path.join(c, name, "move copy.json")):
                yield os.path.join(c, name)


def trace(to):
    """A move's trace: moving.json in Desk or Assistant, moving.py or moving.lock beside them, or a kept copy holding move copy.json."""
    w = _where(to)
    found = [p for p in (os.path.join(w["old"], "moving.json"), os.path.join(w["new"], "moving.json"), w["py"], w["lock"]) if os.path.exists(p)]
    return found + list(_kept_copies(w))


def _map(path, a, b):
    """A path under folder a, as the same path under folder b; others as they are."""
    if path and _norm(path) == _norm(a):
        return b
    if path and _norm(path).startswith(_norm(os.path.join(a, ""))):
        return os.path.join(b, os.path.relpath(path, a))
    return path


def _claude_name(path):
    """The name Claude Code gives a folder of its own for a path (every sign that is not a letter or digit becomes -)."""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(path))


def _projects(data, a, b):
    """Renames each folder in data\\claude\\projects named from path a to the same name from path b (the cards' sessions); others are left."""
    top, was, now = os.path.join(data, "claude", "projects"), _claude_name(a), _claude_name(b)
    for name in sorted(os.listdir(top)) if os.path.isdir(top) else []:
        if (name == was or name.startswith(was + "-")) and not os.path.exists(os.path.join(top, now + name[len(was):])):
            os.rename(os.path.join(top, name), os.path.join(top, now + name[len(was):]))


def _projects_left(data, a):
    top, was = os.path.join(data, "claude", "projects"), _claude_name(a)
    return [n for n in (os.listdir(top) if os.path.isdir(top) else []) if n == was or n.startswith(was + "-")]


def _config(plugin, home, data, port):
    """The plugin's config.json for the install in home, read back. Gives True when written (no plugin: nothing to write)."""
    if not plugin or not os.path.isdir(os.path.join(plugin, ".claude-plugin")):
        return True
    want = {"data_dir": data, "desk_home": home, "desk_door": f"http://127.0.0.1:{port}/door"}
    _write(os.path.join(plugin, "config.json"), want)
    return _json(os.path.join(plugin, "config.json")) == want


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def check_move(to, places, look=True):
    """Step 2's checks (and 4a's), nothing changed: an old install in Desk; nothing named Assistant or Assistant copies; the Startup folder writable
    from here; and, with look, what holds anything in Desk. Each finding goes to install.log. Gives why it may not go on, or ""."""
    w, bad = _where(to), []
    there = installed(w["old"]) is not None
    say(to, "an old install in Desk: " + ("yes" if there else "no"))
    if not there:
        bad.append("there is no old install in the Desk folder")
    named = [os.path.basename(w[k]) for k in ("new", "new_copies") if os.path.exists(w[k])]
    say(to, "named Assistant or Assistant copies already: " + (", ".join(named) or "nothing"))
    if named:
        bad.append(" and ".join(named) + " is there already")
    writable = False
    if places.get("boxed"):
        bad.append("this runs inside the Claude app, where Windows keeps the Startup folder's writes to itself; run it in a window started by Windows")
    elif places.get("Startup"):
        probe = os.path.join(places["Startup"], f"assistant-{os.getpid()}.tmp")
        try:
            with open(probe, "w") as f:
                f.write("probe")
            with open(probe) as f:
                writable = f.read() == "probe"
            os.remove(probe)
        except OSError:
            writable = False
        if not writable:
            bad.append("Windows refuses a write to the Startup folder")
    say(to, "the Startup folder can be written from here: " + ("yes" if writable else "no"))
    if look and os.path.isdir(w["old"]):
        say(to, "what holds anything in Desk: " + (_told(holders(w["old"])) or "nothing"))
    return "; ".join(bad)


def _state(folder, state, step):
    state["step"] = step
    _write(os.path.join(folder, "moving.json"), state)


def move(to, src, plugin, places, port=None, open_=False):
    """Step 4: the old install in Desk beside --to becomes the new program in Assistant, its data kept. Gives the exit code of its last line."""
    MOVING.append(True)
    w = _where(to)
    old, new = w["old"], w["new"]
    why = check_move(to, places, look=False)                                       # a
    if why:
        return _end(to, "stopped", why)
    was = installed(old)
    data, port = was.get("data") or os.path.join(old, "data"), int(port or was.get("port") or 8770)
    if not stop(data):                                                             # b
        return _end(to, "stopped", "the program in Desk did not stop")
    _end_text_link(to, old)
    held = _wait_free(old, _limit(60, 3))
    if held:
        say(to, "still held: " + _told(held))
        again = start(old, port, data)
        return _end(to, "stopped", f"another program holds files in Desk ({_told(held)}); the program in Desk was started again"
                    + (f", but it did not come up: {again}" if again else ""))
    try:                                                                           # c
        copy = keep_copy(old)
    except Exception as e:  # noqa: BLE001 - nothing was changed
        start(old, port, data)
        return _end(to, "stopped", f"the copy could not be made ({type(e).__name__}: {e})")
    say(to, f"copy kept: {copy}")
    links = {}
    for where in ("Desktop", "Startup"):
        folder, kept = places.get(where), None
        if folder and os.path.isfile(os.path.join(folder, LINKS[0])):
            kept = f"{where} {LINKS[0]}"
            shutil.copy2(os.path.join(folder, LINKS[0]), os.path.join(copy, kept))
        links[where] = {"folder": folder, "kept": kept}
    folders = {"old": OLD, "new": NEW}
    _write(os.path.join(copy, "move copy.json"), {"move_copy": True, "shortcuts": links, "plugin": plugin, "folders": folders, "port": port})
    state = {"copy": os.path.basename(copy), "shortcuts": links, "plugin": plugin, "installer": os.path.abspath(__file__), "folders": folders,
             "port": port, "open": bool(open_), "step": "keep"}
    shutil.copyfile(os.path.abspath(__file__), w["py"])
    lock = _Lock(w["lock"])
    lock.take()
    _state(old, state, "starter")
    _halt("moving_json")
    try:
        for name in BESIDE:                                                        # d
            if os.path.isfile(os.path.join(src, name)):
                shutil.copy2(os.path.join(src, name), os.path.join(old, name))
        for where, more in (("Desktop", " --open"), ("Startup", "")):
            if links[where]["folder"]:
                exe, args, icon = _starter(new, more)
                _shortcut(os.path.join(links[where]["folder"], LINKS[1]), exe, args, new, icon)
        _state(old, state, "rename")
    except Exception as e:  # noqa: BLE001 - nothing renamed yet: the rollback works from the folder as it is
        return rollback(to, f"the new shortcuts could not be made ({type(e).__name__}: {e})", lock=lock)
    try:
        _rename(to, old, new)
    except OSError as e:
        held = holders(old)
        say(to, f"Windows refused to rename Desk ({e}); " + ("what holds it: " + _told(held) if held else
                                                              "no holder can be seen: a window or a program may have its working folder inside it"))
        for where in ("Desktop", "Startup"):
            if links[where]["folder"] and os.path.isfile(os.path.join(links[where]["folder"], LINKS[1])):
                os.remove(os.path.join(links[where]["folder"], LINKS[1]))
        for p in [os.path.join(old, n) for n in BESIDE if not os.path.exists(os.path.join(copy, n))] + \
                 [os.path.join(copy, "move copy.json"), w["py"], os.path.join(old, "moving.json")]:
            if os.path.exists(p):
                os.remove(p)
        lock.free()
        os.remove(w["lock"])
        with open(os.path.join(old, MARK), "wb") as f:
            f.write(_read(os.path.join(copy, MARK)))
        again = start(old, port, data)
        return _end(to, "back", "Windows refused to rename the Desk folder (close any window open on it); the program in Desk runs as before"
                    + (f", but it did not come up: {again}" if again else ""))
    _halt("renamed")
    try:
        for where in ("Desktop", "Startup"):
            if links[where]["kept"]:
                os.remove(os.path.join(links[where]["folder"], LINKS[0]))
        _state(new, state, "copies")                                               # e
        _rename(to, w["old_copies"], w["new_copies"])
        _halt("copies_renamed")
        new_data = _map(data, old, new)                                            # f
        _state(new, state, "projects")
        _projects(new_data, old, new)
        _state(new, state, "program")
        _write(os.path.join(new, MARK), {"data": new_data, "port": port, "source": os.path.abspath(src), "version": version_of(src),
                                         "at": dt.datetime.now().isoformat(timespec="seconds"),
                                         "copy": os.path.join(w["new_copies"], os.path.basename(copy))})
        put_program(src, new)
        data_names(new_data, code_of(new))
        if not _config(plugin, new, new_data, port):
            raise RuntimeError("the plugin's config.json did not read back")
        _state(new, state, "start")
        why = start(new, port, new_data)
    except Exception as e:  # noqa: BLE001 - a step refused: the rollback
        why = f"{type(e).__name__}: {e}"
    if why:
        say(to, f"the move did not finish: {why}")
        return rollback(to, why, lock=lock)
    _state(new, state, "started")
    _halt("started")
    _clean(w, os.path.join(w["new_copies"], os.path.basename(copy)), lock)
    say(to, f"moved: the program runs from {new} on http://127.0.0.1:{port}/")
    if open_:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{port}/")
    return _end(to, "done")


def _clean(w, copy, lock=None):
    """The move's marks, in this order: move copy.json, moving.py, moving.json, moving.lock."""
    marks = ([os.path.join(copy, "move copy.json")] if copy else []) + [w["py"], os.path.join(w["new"], "moving.json"), os.path.join(w["old"], "moving.json")]
    for p in marks:
        for q in (p, p + ".part"):
            if os.path.exists(q):
                os.remove(q)
    if lock is not None:
        lock.free()
    if os.path.exists(w["lock"]):
        os.remove(w["lock"])


def _info(w):
    """What the rollback needs, from moving.json, else from the kept copy holding move copy.json: {"copy", "shortcuts", "plugin", "port", "step",
    "state"}; None when neither can be found."""
    state = None
    for folder in (w["new"], w["old"]):
        if os.path.exists(os.path.join(folder, "moving.json")):
            state = _json(os.path.join(folder, "moving.json")) or None
            break
    copy = None
    if state and state.get("copy"):
        copy = next((os.path.join(c, state["copy"]) for c in (w["new_copies"], w["old_copies"]) if os.path.isfile(os.path.join(c, state["copy"], MARK))), None)
    if copy is None:
        copy = next(_kept_copies(w), None)
        if copy is None:
            return None
        state = dict(_json(os.path.join(copy, "move copy.json")), step=(state or {}).get("step"), copy=os.path.basename(copy))
    return {"copy": copy, "shortcuts": state.get("shortcuts") or {}, "plugin": state.get("plugin"), "port": state.get("port"), "step": state.get("step"),
            "state": state}


def _now_copy(w, copy):
    """The kept copy in whichever copies folder exists now."""
    name = os.path.basename(copy)
    return next((os.path.join(c, name) for c in (w["new_copies"], w["old_copies"]) if os.path.isdir(os.path.join(c, name))), copy)


def _link_ok(path):
    """A shortcut that reads back and resolves: its program exists, and the file it runs (or its working folder's program) is there."""
    got = read_links([path]).get(os.path.normcase(path))
    if not got or not os.path.isfile(got["target"]) or not os.path.isdir(got["cwd"]):
        return False
    m = re.search(r'"([^"]+\.pyw)"', got["args"])
    return os.path.isfile(m.group(1)) if m else code_of(got["cwd"]) is not None


def rollback(to, why, lock=None):
    """Puts the folder back as it was before the move, from what is on disk, so a rollback cut off itself can run again. Never calls restore(). When it
    cannot end whole, every mark stays and moving.json says where it stopped. Gives the exit code of its last line."""
    MOVING.append(True)
    w = _where(to)
    info = _info(w)
    if info is None:
        return _end(to, "left", "the kept copy of the move was not found, so nothing was put back")
    if lock is None:
        lock = _Lock(w["lock"])
        if not lock.take():
            return _end(to, "stopped", "a move to the new name is under way in another window")
    copy, links, plugin = info["copy"], info["shortcuts"], info["plugin"]
    original = _read(os.path.join(copy, MARK))
    was = json.loads(original)
    port = int(info.get("port") or was.get("port") or 8770)
    cur = w["new"] if os.path.isdir(w["new"]) else w["old"]
    data = _map(was.get("data") or os.path.join(w["old"], "data"), w["old"], cur)
    say(to, f"putting the folder back as it was, from {copy}: {why}")
    first, told = None, ""
    stop(data, _limit(90, 3))                                                      # (1)
    held = _wait_free(cur, _limit(60, 3))
    if held:
        first, told = 1, _told(held)
        say(to, f"rollback step 1 did not read back whole: {told}")
    else:
        steps = []

        def step(n, fn):
            try:
                ok = fn()
            except Exception as e:  # noqa: BLE001 - written down; the rest go on where they can
                say(to, f"rollback step {n} failed: {type(e).__name__}: {e}")
                ok = False
            steps.append((n, ok))
            if not ok:
                say(to, f"rollback step {n} did not read back whole")

        def program():                                                             # (2)
            def pick(root):
                return {k: v for k, v in _listing(root).items() if k.split(os.sep)[0] in PROGRAM and "__pycache__" not in k}
            if pick(cur) != pick(copy):
                put_program(copy, cur)
            return pick(cur) == pick(copy)

        def names():                                                               # (3)
            data_names(data, CODE[1])
            return not _names_left(data, CODE[1])

        def projects():                                                            # (4)
            _projects(data, w["new"], w["old"])
            return not _projects_left(data, w["new"])

        def mark():                                                                # (5)
            with open(os.path.join(cur, MARK + ".part"), "wb") as f:
                f.write(original)
                f.flush()
                os.fsync(f.fileno())
            _halt("rollback5")
            os.replace(os.path.join(cur, MARK + ".part"), os.path.join(cur, MARK))
            return _read(os.path.join(cur, MARK)) == original

        step(2, program)
        step(3, names)
        step(4, projects)
        step(5, mark)
        step(6, lambda: _config(plugin, w["old"], was.get("data"), port))
        first = next((n for n, ok in steps if not ok), None)
        if os.path.isdir(w["new_copies"]) and not os.path.isdir(w["old_copies"]):  # (7)
            try:
                _rename(to, w["new_copies"], w["old_copies"])
            except OSError as e:
                say(to, f"rollback step 7 failed: Assistant copies was not renamed back ({e})")
                first = first or 7
        if first is None:                                                          # (8)
            added = []
            if cur == w["new"]:
                for v in links.values():
                    if v.get("folder") and v.get("kept") and not os.path.isfile(os.path.join(v["folder"], LINKS[0])):
                        shutil.copy2(os.path.join(_now_copy(w, copy), v["kept"]), os.path.join(v["folder"], LINKS[0]))
                        added.append(os.path.join(v["folder"], LINKS[0]))
                try:
                    _rename(to, w["new"], w["old"])
                    cur = w["old"]
                    _halt("rollback8")
                except OSError as e:
                    for p in added:
                        os.remove(p)
                    told = _told(holders(w["new"])) or "no holder can be seen: a window or a program may have its working folder inside the Assistant folder"
                    say(to, f"rollback step 8 failed: Windows refused to rename Assistant back to Desk ({e}); {told}")
                    first = 8
            if first is None:
                for v in links.values():
                    if v.get("folder") and v.get("kept") and not os.path.isfile(os.path.join(v["folder"], LINKS[0])):
                        shutil.copy2(os.path.join(_now_copy(w, copy), v["kept"]), os.path.join(v["folder"], LINKS[0]))
                    if v.get("folder") and os.path.isfile(os.path.join(v["folder"], LINKS[1])):
                        os.remove(os.path.join(v["folder"], LINKS[1]))
    copy = _now_copy(w, copy)
    if first is None:                                                              # (9)
        good = os.path.isdir(w["old"]) and not os.path.isdir(w["new"]) and not os.path.isdir(w["new_copies"]) and \
            _read(os.path.join(w["old"], MARK)) == original and \
            all(_link_ok(os.path.join(v["folder"], LINKS[0])) and not os.path.exists(os.path.join(v["folder"], LINKS[1]))
                for v in links.values() if v.get("folder") and v.get("kept"))
        if not good:
            first, told = 9, "the folder did not read back as it was"
    if first is not None:
        try:
            _write(os.path.join(cur, "moving.json"), dict(info["state"], step=f"rollback stopped at step {first}", why=told or why))
        except OSError as e:
            say(to, f"moving.json could not be written: {e}")
        lock.free()
        left = {1: "something still holds the Assistant folder", 8: "Windows refused to rename the Assistant folder back"}.get(
            first, f"step {first} of putting it back did not finish")
        return _end(to, "left", f"{left} ({told or why}); close any window open on the Assistant folder, then start the assistant again")
    for p in [os.path.join(w["old"], n) for n in BESIDE if not os.path.exists(os.path.join(copy, n))]:
        if os.path.exists(p):
            os.remove(p)
    _clean(w, copy, lock)
    again = start(w["old"], port, was.get("data"), header=(CODE[1],))              # (10)
    return _end(to, "back", f"the move did not finish ({why})" + (f"; the program in Desk did not come up: {again}" if again else "; the program in Desk runs"))


def _done_state(w):
    """The move is done: Assistant holds an assistant\\ program whose installed.json names a data folder inside it that exists, and no Desk is left."""
    got = installed(w["new"]) or {}
    return not os.path.isdir(w["old"]) and code_of(w["new"]) == CODE[0] and _under(got.get("data"), w["new"]) and os.path.isdir(got.get("data") or "")


def _start_found(to, folder, open_):
    got = installed(folder) or {}
    port = int(got.get("port") or 8770)
    if not answers(port):
        why = start(folder, port, got.get("data"))
        if why:
            say(to, f"the program did not come up: {why}")
    if open_:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{port}/")


def recover(to, open_=False):
    """A cut-off move: forward when moving.json says started, else the rollback from what is on disk. Gives the exit code of its last line."""
    MOVING.append(True)
    w = _where(to)
    if _held(w["lock"]):
        return _end(to, "stopped", "a move to the new name is under way in another window")
    lock = _Lock(w["lock"])
    lock.take()
    info = _info(w)
    if info is None:                                                               # no kept copy: only a clean-up of a whole state
        if _done_state(w):
            _clean(w, None, lock)
            _start_found(to, w["new"], open_)
            return _end(to, "done")
        if os.path.isdir(w["old"]) and not os.path.isdir(w["new"]) and code_of(w["old"]) == CODE[1]:
            for p in [os.path.join(w["old"], n) for n in BESIDE]:
                if os.path.exists(p):
                    os.remove(p)
            _clean(w, None, lock)
            _start_found(to, w["old"], open_)
            return _end(to, "back", "the move had been put back already")
        lock.free()
        return _end(to, "left", "the folders are in a state that cannot be worked out: " + ", ".join(trace(to)))
    if info["step"] == "started":
        _clean(w, _now_copy(w, info["copy"]), lock)
        if not _done_state(w):
            return _end(to, "left", "the move's marks are removed, but the Assistant folder does not hold the new program")
        _start_found(to, w["new"], open_)
        return _end(to, "done")
    code = rollback(to, "a move to the new name was cut off", lock=lock)
    if code == CODES["back"] and open_:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{(installed(w['old']) or {}).get('port') or 8770}/")
    return code


def end_old_connectors(to):
    """Ends only the old plugin's mail connectors (serve.py run from .claude\\plugins\\cache\\<old>\\<old>\\, either slash). Gives how many."""
    ended = [p for p in _processes() if p["pid"] != os.getpid() and OLD_CONNECTOR.search(p["line"])]
    for p in ended:
        _kill(p["pid"])
    say(to, f"ended {len(ended)} of the old plugin's mail connectors")
    return len(ended)


def _same_program(src, to):
    """Is this very program in the folder already (the same source, every file the same size)?"""
    if _norm((installed(to) or {}).get("source")) != _norm(os.path.abspath(src)):
        return False
    return all(os.path.isfile(os.path.join(to, r)) and os.path.getsize(os.path.join(to, r)) == os.path.getsize(os.path.join(src, r)) for r in package(src))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", help="the folder to install into")
    ap.add_argument("--plugin", help="the Claude Code plugin's folder")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-icon", action="store_true", help="no icon on the desktop")
    ap.add_argument("--no-start", action="store_true")
    ap.add_argument("--open", action="store_true", help="open the page when it is up")
    ap.add_argument("--restore", help="put this kept copy back")
    ap.add_argument("--with-data", action="store_true")
    ap.add_argument("--no-links", action="store_true", help="start it without the text link (tests)")
    ap.add_argument("--check-move", action="store_true", help="the move's checks; nothing changed")
    ap.add_argument("--config-only", action="store_true", help="write the plugin's config.json for the install in --to")
    ap.add_argument("--end-old-connectors", action="store_true", help="end the old plugin's mail connectors")
    ap.add_argument("--recover", action="store_true", help="finish or put back a move that was cut off")
    a = ap.parse_args(argv)
    if a.no_links:
        START_MORE[:] = ["--no-links"]
    if not a.to:                                                                   # the install there is, else the user's own folder: OneDrive may hold Documents
        a.to = _json(os.path.join(a.plugin, "config.json")).get("desk_home") if a.plugin else None
        a.to = a.to or os.path.join(os.path.expanduser("~"), NEW, NEW)
    to = os.path.abspath(a.to)
    try:
        if trace(to):                                                              # every mode looks first
            MOVING.append(True)
            if _held(_where(to)["lock"]):
                return _end(to, "stopped", "a move to the new name is under way in another window")
            if _places().get("boxed"):
                return _end(to, "stopped", "a cut-off move must be put back in a window started by Windows, not from inside the Claude app")
            got = recover(to, open_=a.open)
            if a.recover or got not in (CODES["done"], CODES["back"]):
                return got
            MOVING.clear()
        elif a.recover:
            MOVING.append(True)
            return _end(to, "stopped", "there is no cut-off move here")
        if a.check_move:
            MOVING.append(True)
            why = check_move(to, _places())
            say(to, "the move may go on" if not why else "the move may not go on: " + why)
            return 1 if why else 0
        if a.config_only:
            got = installed(to)
            if got is None:
                say(to, f"there is no install in {to}")
                return 1
            ok = _config(a.plugin, to, got.get("data"), got.get("port") or 8770)
            say(to, f"config.json written for {to}" if ok else "config.json did not read back")
            return 0 if ok else 1
        if a.end_old_connectors:
            end_old_connectors(to)
            return 0
        if a.restore:
            got = restore(to, os.path.abspath(a.restore), with_data=a.with_data, begin=not a.no_start)
            if not got["restored"]:
                say(to, "not put back: " + got["why"])
                return 1
            return 0
        places = _places()
        w = _where(to)
        if installed(to) is None and _norm(to) == _norm(w["new"]) and installed(w["old"]) is not None:
            return move(to, ROOT, a.plugin, places, port=a.port, open_=a.open and not a.no_start)
        if _norm(to) == _norm(w["new"]) and _done_state(w) and _same_program(ROOT, to):
            MOVING.append(True)
            say(to, f"the move is done and this program is already in {to}; nothing was changed")
            return _end(to, "done")
        blocked = shortcut_block(to, places)
        if blocked:
            say(to, "not installed: " + blocked)
            return 1
        told = alerts()                                            # before the program starts: it makes the alerts' keys then
        got = install(to, port=a.port, begin=not a.no_start)
        if not got["installed"]:
            say(to, "not installed: " + got["why"] + (" The version before is back." if got.get("put_back") else ""))
            return 1
        if told:
            say(to, told)
        _config(a.plugin, to, got["data"], got["port"])
        shortcuts(to, places, no_icon=a.no_icon)
        if a.open and not a.no_start:
            import webbrowser
            webbrowser.open(f"http://127.0.0.1:{got['port']}/")
        return 0
    except Exception as e:  # noqa: BLE001 - run without a window: the log must say it
        say(to, f"failed: {type(e).__name__}: {e}")
        if MOVING:
            return _end(to, "left", f"it failed ({type(e).__name__}: {e})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
