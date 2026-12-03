"""Puts the desk into a folder of its own, updates it there, or puts an earlier copy back. The plugin's /desk:setup runs it.

  python tools\\install_desk.py [--to <folder>] [--port 8770] [--plugin <the plugin's folder>] [--open] [--no-icon] [--no-start]

With no --to: ClaudeOS\\Desk in the Documents folder. --plugin: the mail connector there is told where this desk is (config.json, no keys in it).
The folder then holds the program (desk, addon-ship, textlink, tools), installed.json and data\\. Nothing of the build goes with it: no build guard, no
data, no tests. Over an old install: the desk there is stopped, the whole folder (program and data) is copied to "<folder> copies\\<time>" and the copy is
compared with it, only then is the program changed; the data stays. The new one is started; when it does not come up, the copy is put back and started.
It never touches a folder that holds something else.

The desk itself starts this file, as a process of its own: for Update (the same line), and for Restore:
  --restore <copy> [--with-data]
Everything it does is also written to "<folder> copies\\install.log". Standard library only; no window opens except the page, when asked with --open."""
import argparse
import ctypes
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

try:
    import msvcrt
except ImportError:  # pragma: no cover - the desk runs on Windows
    msvcrt = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PROGRAM = ("desk", "addon-ship", "textlink", "tools")              # the mail connector stays in the Claude Code plugin
TOOLS = ("install_desk.py", "make_addon.py")                       # of tools\ only these are the desk's; the rest is the build's
NEVER = {"build_guard.json", "__pycache__", "config.json", "token.json"}
MARK = "installed.json"
PENDING = "update_pending.json"                                    # the engine's marker: an update that has not come up yet
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
START_MORE = []                                                    # tests: ["--no-links"], so no text link is started


def copies_of(to):
    return to.rstrip("\\/") + " copies"


def say(to, words):
    if sys.stdout is not None:
        print(words, flush=True)
    os.makedirs(copies_of(to), exist_ok=True)
    with open(os.path.join(copies_of(to), "install.log"), "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {words}\n")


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
        return str(got.get("version") or "") if got.get("name") == "desk" else ""
    except (OSError, ValueError):
        return ""


def alerts(run=subprocess.run):
    """The desk's phone alerts need the package cryptography: it is installed when missing. Gives what to say, or "" when it is there. The desk works without it."""
    quiet = {"capture_output": True, "text": True, "creationflags": NO_WINDOW, "stdin": subprocess.DEVNULL}
    try:
        if run([sys.executable, "-c", "import cryptography"], timeout=30, **quiet).returncode == 0:
            return ""
        run([sys.executable, "-m", "pip", "install", "--only-binary", ":all:", "--disable-pip-version-check", "cryptography"], timeout=100, **quiet)
        if run([sys.executable, "-c", "import cryptography"], timeout=30, **quiet).returncode == 0:
            return "cryptography is installed, for phone alerts"
    except (OSError, subprocess.SubprocessError):
        pass
    return "phone alerts are off: the package cryptography could not be installed. Everything else works. Send /desk:setup again to try once more"


def package(src):
    """Every file of the program, as paths under src."""
    out = []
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
def running(data):
    """Does a desk process hold this data folder?"""
    path = os.path.join(data, "desk.db.lock")
    if msvcrt is None or not os.path.exists(path):
        return False
    with open(path, "a+") as f:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            return False
        except OSError:
            return True


def stop(data, seconds=90):
    """Asks the desk there to stop and waits until it has. Gives True when none is running any more."""
    flag, end = os.path.join(data, "desk.stop"), time.monotonic() + seconds
    while running(data):
        if time.monotonic() > end:
            return False
        if not os.path.exists(flag):
            open(flag, "w").close()
        time.sleep(0.5)
    time.sleep(1)
    if os.path.exists(flag):
        os.remove(flag)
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
            raise OSError("Windows did not start the desk: " + (r.stderr.strip()[:200] or "no reason given"))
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


def start(to, port, data, seconds=120):
    """Starts the desk there, hidden, and waits until its page answers and the engine has taken the update's marker away.
    Gives "" or why it did not come up."""
    p = _Outside([quiet_python(), "-m", "desk", "--data", data, "--port", str(port), *START_MORE], to)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if p.poll() is not None:
            return f"it ended by itself ({p.poll()}); desk.log in its data folder says more"
        if answers(port) and not os.path.exists(os.path.join(data, PENDING)):
            return ""
        time.sleep(0.5)
    stop(data, 30)
    if p.poll() is None:
        p.kill()
    return f"its page did not answer in {seconds} seconds"


def answers(port):
    """Is a desk's page answering on that port?"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
            return str(r.headers.get("Server") or "").startswith("desk")
    except OSError:
        return False


# ------------------------------------------------------------------------------------------------------ copying
def keep_copy(to):
    """Copies the whole folder beside it and compares the two, file by file and size by size. Gives the copy's path."""
    copy = os.path.join(copies_of(to), f"{dt.datetime.now():%Y-%m-%d %H%M%S}")
    shutil.copytree(to, copy, ignore=shutil.ignore_patterns("__pycache__", "desk.stop"))
    a = {k: v for k, v in _listing(to).items() if "__pycache__" not in k and os.path.basename(k) != "desk.stop"}
    if a != _listing(copy):
        raise RuntimeError("the copy is not the same as the folder; nothing was changed")
    return copy


def put_program(src, to):
    """Writes the program files of src into the folder: all of them beside the old ones first, then swapped in."""
    new = os.path.join(to, ".new")
    shutil.rmtree(new, ignore_errors=True)
    files = package(src)
    if os.path.join("desk", "__main__.py") not in files:
        raise RuntimeError(f"there is no desk in {src}")
    for rel in files:
        os.makedirs(os.path.dirname(os.path.join(new, rel)), exist_ok=True)
        shutil.copy2(os.path.join(src, rel), os.path.join(new, rel))
    for top in PROGRAM:
        if os.path.isdir(os.path.join(to, top)):
            shutil.rmtree(os.path.join(to, top))
        if os.path.isdir(os.path.join(new, top)):
            os.replace(os.path.join(new, top), os.path.join(to, top))
    shutil.rmtree(new, ignore_errors=True)
    return len(files)


def _write(path, obj):
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(path + ".part", path)


# ------------------------------------------------------------------------------------------------------ install, restore
def install(to, src=ROOT, port=None, begin=True):
    """Installs or updates.  Gives {"installed": True, "copy", "files"} or {"installed": False, "why", "put_back"}."""
    to, src = os.path.abspath(to), os.path.abspath(src)
    old = installed(to)
    a, b = (os.path.join(os.path.normcase(x), "") for x in (to, src))
    if a.startswith(b) or b.startswith(a):
        return {"installed": False, "why": "the folder may not be inside the one it comes from, or hold it"}
    if old is None and os.path.isdir(to) and os.listdir(to):
        return {"installed": False, "why": f"{to} holds something that is not this desk; pick an empty or new folder"}
    if not os.path.isfile(os.path.join(src, "desk", "__main__.py")):
        return {"installed": False, "why": f"there is no desk in {src}"}
    data = (old or {}).get("data") or os.path.join(to, "data")
    port = int(port or (old or {}).get("port") or 8770)
    copy = None
    os.makedirs(to, exist_ok=True)
    if old is not None:
        if not stop(data):
            return {"installed": False, "why": "the desk there did not stop, so nothing was changed"}
        try:
            copy = keep_copy(to)
        except Exception as e:  # noqa: BLE001 - nothing was changed: the old one goes on
            if begin:
                start(to, port, data)
            return {"installed": False, "why": f"the copy could not be made ({type(e).__name__}: {str(e)[:200]}); nothing was changed"}
        say(to, f"copy kept: {copy}")
    elif begin and answers(port):
        return {"installed": False, "why": f"port {port} is taken by another desk"}
    try:
        _write(os.path.join(to, MARK), {"data": data, "port": port, "source": src, "version": version_of(src), "at": dt.datetime.now().isoformat(timespec="seconds"), "copy": copy})
        n = put_program(src, to)
        os.makedirs(data, exist_ok=True)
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
        return {"restored": False, "why": "that copy holds no desk"}
    now = now or was
    data = now["data"]
    if not stop(data):
        return {"restored": False, "why": "the desk did not stop, so nothing was changed"}
    put_program(copy, to)
    inside = os.path.relpath(data, to)
    if with_data and not inside.startswith("..") and os.path.isdir(os.path.join(copy, inside)):
        if os.path.isdir(data):
            os.replace(data, os.path.join(copies_of(to), f"data set aside {dt.datetime.now():%Y-%m-%d %H%M%S}"))
        shutil.copytree(os.path.join(copy, inside), data)
    marker = os.path.join(data, PENDING)
    if os.path.exists(marker):
        os.remove(marker)                                          # so it can never go round
    _write(os.path.join(to, MARK), dict(was, data=data, port=now["port"], source=now.get("source"), restored_from=copy))
    why = start(to, now["port"], data) if begin else ""
    say(to, f"put back from {copy}, {'program and data' if with_data else 'the program only'}" + (f"; it did not start: {why}" if why else ""))
    return {"restored": not why, "why": why}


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
    a = ap.parse_args(argv)
    if a.no_links:
        START_MORE[:] = ["--no-links"]
    if not a.to:
        from desk.setup import _folder
        a.to = os.path.join(_folder("MyDocuments"), "ClaudeOS", "Desk")
    to = os.path.abspath(a.to)
    try:
        if a.restore:
            got = restore(to, os.path.abspath(a.restore), with_data=a.with_data, begin=not a.no_start)
            if not got["restored"]:
                say(to, "not put back: " + got["why"])
                return 1
            return 0
        fresh = installed(to) is None
        told = alerts()                                            # before the desk starts: it makes the alerts' keys then
        got = install(to, port=a.port, begin=not a.no_start)
        if not got["installed"]:
            say(to, "not installed: " + got["why"] + (" The version before is back." if got.get("put_back") else ""))
            return 1
        if told:
            say(to, told)
        if a.plugin and os.path.isdir(os.path.join(a.plugin, ".claude-plugin")):
            _write(os.path.join(a.plugin, "config.json"), {"data_dir": got["data"], "desk_home": to, "desk_door": f"http://127.0.0.1:{got['port']}/door"})
        if fresh and not a.no_icon:
            from desk.setup import desktop_icon
            try:
                say(to, "icon on the desktop: " + desktop_icon(to))
            except Exception as e:  # noqa: BLE001 - the desk is there either way
                say(to, f"the desktop icon was not made: {e}")
        if a.open and not a.no_start:
            import webbrowser
            webbrowser.open(f"http://127.0.0.1:{got['port']}/")
        return 0
    except Exception as e:  # noqa: BLE001 - run without a window: the log must say it
        say(to, f"failed: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
