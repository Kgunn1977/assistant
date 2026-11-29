r"""What is already in this install's own places, before the assistant is set up: the setup interview's audit stage.

Read only, and only what belongs to this install: its folder (kept in step by a cloud service), its data place
(an earlier assistant's data already there), its page's spot (another program answering there; this install's own
page answering there is never flagged), and scheduled jobs that start something in its folder but are not the
ones it makes itself. Nothing else on the computer is looked at. Each finding is said in plain words: what it is,
how it is used, what would clash.

Nothing is changed here. A decision (keep, change, remove) is recorded by setup_home.py, which acts only on
the person's yes; removing deletes outright (a scheduled job is deleted from Windows' scheduled jobs).
"""
import json
import os
import re
import socket
import subprocess

NO_WINDOW = 0x08000000
WIN_PATH = re.compile(r"[A-Za-z]:\\[^\s`'\"<>|*?\r\n]+")


def _read(path, limit=200_000):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def _json(path):
    try:
        return json.loads(_read(path) or "null")
    except ValueError:
        return None


class Ctx:
    """Where to look. Every place can be pointed elsewhere for a test."""

    def __init__(self, root, home, own_jobs=(), port=47815):
        self.root, self.home, self.own_jobs, self.port = root, home, tuple(own_jobs), int(port)


def _names_root(ctx, text):
    """True when the text (a command line, a job's action) names a place inside this install's folder."""
    """The folder may be named with either slash, in any case, with or without a closing slash, quoted or bare (the last
    argument, for one); a longer folder name that only starts the same (<root>2) is not it."""
    root = os.path.abspath(ctx.root).replace("/", "\\").rstrip("\\").lower()
    text = str(text or "").replace("/", "\\").lower()
    return re.search(re.escape(root) + r"(?=[\\\s\"']|$)", text) is not None


# --- each place looked at: only what belongs to this install ----------------------------------------------
def list_jobs():
    """Every scheduled job on this computer: [{name, action, state, next_run}] (read only)."""
    r = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/V"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    import csv
    rows = list(csv.reader((r.stdout or "").splitlines()))
    if not rows:
        return []
    head = rows[0]
    idx = {k: head.index(k) for k in ("TaskName", "Task To Run", "Status", "Next Run Time") if k in head}
    out = []
    for row in rows[1:]:
        if len(row) < len(head) or row[0] == head[0]:
            continue
        out.append({"name": row[idx["TaskName"]].lstrip("\\"), "action": row[idx.get("Task To Run", 0)],
                    "state": row[idx.get("Status", 0)], "next_run": row[idx.get("Next Run Time", 0)]})
    return out


def jobs(ctx, listed=None):
    """Scheduled jobs that start something in this install's folder and are not the ones this install makes itself
    (left over from an earlier assistant laid down in the same place). Jobs anywhere else on the computer are not looked at."""
    out, seen = [], set()
    for j in (listed if listed is not None else list_jobs()):
        name = j["name"]
        if name in seen or name in ctx.own_jobs or not _names_root(ctx, j.get("action")):
            continue
        seen.add(name)
        action = j.get("action") or ""
        missing = [p for p in WIN_PATH.findall(action) if not os.path.exists(p.rstrip('".'))]
        clash = ("It points at something that is no longer in this folder, so it fails each time it starts."
                 if missing else "It starts part of an assistant in this folder on its own, beside the one this setup switches on, so the two get in each other's way.")
        out.append({"kind": "job", "where": name, "name": name,
                    "what": f"Something Windows starts by itself on a schedule, called \"{name}\", left from an earlier assistant in this folder.",
                    "used": f"It is {j.get('state', 'set').lower() or 'set'}; it next starts {j.get('next_run') or 'when nothing says'}.",
                    "clash": clash, "missing": missing[:5], "choices": ["keep", "remove"]})
    return out


def _listener(port):
    """The process id listening on the page's spot, or ""."""
    r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, creationflags=NO_WINDOW)
    return next((ln.split()[-1] for ln in (r.stdout or "").splitlines() if f":{port} " in ln and "LISTEN" in ln.upper()), "")


def _command_line(pid):
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
                        f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    return (r.stdout or "").strip()


def port_user(port, root=None):
    """(busy, program name) for the page's spot on this computer. This install's own page answering there (its
    program runs from this install's folder) is not another program: (False, "")."""
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return False, ""
        except OSError:
            pass
    pid = _listener(port)
    if pid and root and _names_root(Ctx(root, root), _command_line(pid)):
        return False, ""
    name = ""
    if pid:
        t = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, creationflags=NO_WINDOW)
        name = (t.stdout or "").split(",")[0].strip('"') if t.stdout and "," in t.stdout else ""
    return True, name or "another program"


def port(ctx, check=port_user):
    busy, who = check(ctx.port, ctx.root)
    if not busy:
        return []
    return [{"kind": "port", "where": str(ctx.port), "name": f"spot {ctx.port}",
             "what": f"Your page's spot on this computer (number {ctx.port}) is already used by {who}.",
             "used": f"{who} answers there now.",
             "clash": "Two things cannot answer in one spot; your page would not open.",
             "choices": ["change"]}]


def earlier_data(ctx):
    """An earlier assistant's data already in the place this install keeps its own."""
    me = _json(os.path.join(ctx.home, "personal", "personal.json")) or {}
    answered = (_json(os.path.join(ctx.home, "personal", "setup.json")) or {}).get("answers") or {}
    if not (me.get("owner") and me.get("owner") != "the owner" and "name" not in answered):
        return []
    return [{"kind": "home", "where": ctx.home, "name": "data",
             "what": "An assistant's data is already in the place this setup uses.",
             "used": "It came from an earlier assistant, not from this setup.",
             "clash": "This setup would write over parts of it.",
             "choices": ["keep", "remove"]}]


SYNC_NAMES = {"onedrive": "OneDrive", "dropbox": "Dropbox", "google drive": "Google Drive", "my drive": "Google Drive",
              "icloud drive": "iCloud", "iclouddrive": "iCloud"}
SYNC_MARKERS = {".dropbox": "Dropbox", ".dropbox.cache": "Dropbox", ".tmp.drivedownload": "Google Drive",
                ".tmp.driveupload": "Google Drive", ".icloud": "iCloud", ".odcontainer": "OneDrive"}


def _onedrive_roots():
    """Where OneDrive keeps its folders on this computer, from its own settings (read only)."""
    roots = [os.environ.get(k) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")]
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\OneDrive\Accounts") as acc:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(acc, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(acc, name) as k:
                        roots.append(winreg.QueryValueEx(k, "UserFolder")[0])
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    extra = os.environ.get("ASSISTANT_SYNC_ROOTS", "")              # for tests: folders to treat as synced
    roots += [p for p in extra.split(os.pathsep) if p]
    return [os.path.normcase(os.path.realpath(r)) for r in roots if r]


def documents_folder():
    """The real place of this person's Documents, after any OneDrive redirection (read only)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return os.path.realpath(os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0]))
    except (ImportError, OSError):
        return os.path.join(os.path.expanduser("~"), "Documents")


def synced(path):
    """(service name or "", plain why) when path is inside a folder a cloud service keeps uploading."""
    real = os.path.realpath(os.path.abspath(path))
    norm = os.path.normcase(real)
    for r in _onedrive_roots():
        if norm == r or norm.startswith(r.rstrip("\\/") + os.sep):
            return "OneDrive", "it is inside the folder OneDrive keeps uploading"
    for part in real.replace("/", "\\").split("\\"):
        low = part.lower()
        for word, name in SYNC_NAMES.items():
            if low == word or low.startswith(word + " -") or (word == "onedrive" and low.startswith("onedrive")):
                return name, f"it is inside a folder called \"{part}\""
    here = real
    while True:
        for marker, name in SYNC_MARKERS.items():
            if os.path.exists(os.path.join(here, marker)):
                return name, f"{name} has marked a folder it sits in"
        up = os.path.dirname(here)
        if up == here:
            break
        here = up
    return "", ""


SAFE_DEFAULT = r"C:\Assistant"


def sync_finding(ctx):
    name, why = synced(ctx.root)
    if not name:
        return []
    return [{"kind": "synced", "where": ctx.root, "name": name,
             "what": f"Your assistant's folder is kept in step with {name}: {why}.",
             "used": f"{name} uploads every file there and may lock, copy or bring back old versions of them.",
             "clash": "That gets in the way of Claude and your assistant changing their own files. A folder outside it, such as C:\\Assistant, avoids this.",
             "choices": ["keep"]}]


def scan(ctx, listed_jobs=None, port_check=port_user):
    found = sync_finding(ctx) + jobs(ctx, listed_jobs) + port(ctx, port_check) + earlier_data(ctx)
    for i, f in enumerate(found, 1):
        f["id"] = f"a{i}"
    return found


# --- acting on a decision (only after the person's yes) ------------------------------------------------
def remove_job(name):
    """Delete a scheduled job outright."""
    subprocess.run(["schtasks", "/End", "/TN", name], capture_output=True, text=True, creationflags=NO_WINDOW)
    r = subprocess.run(["schtasks", "/Delete", "/TN", name, "/F"], capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError(f"Windows would not delete \"{name}\".")
    return name
