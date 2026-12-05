"""The starter both shortcuts run: pythonw.exe "<folder>\\Assistant.pyw" [--open]. It lies in the folder itself, beside the program, never in it, so
putting an older copy back leaves it in place. It starts the program package found beside it, assistant or, after an older copy was put back, desk,
passing its arguments on, as a process of its own with this folder as its working folder. No window opens; a start that cannot happen says so in a box.

Note 24: before anything else it moves its own working folder to the folder above, so no starter ever holds this folder. When a move to the new name
left its trace (moving.json here, or moving.py beside this folder), it starts no program: while the move's moving.lock is held it only says the move
is under way; otherwise it starts the recovery (the installer named in moving.json, else moving.py), hidden, waits for it up to 10 minutes and says
how it ended. Test-only: ASSISTANT_MOVE_FAST=<folder> makes that wait 30 seconds and writes each box's words into a file there instead."""
import ctypes
import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
UP = os.path.dirname(HERE)
PACKAGES = ("assistant", "desk")
FAST = os.environ.get("ASSISTANT_MOVE_FAST") or ""
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SETUP = os.path.join(UP, "Files", "Assistant setup.md")


def _box(words, icon=0x10):
    """A box he reads; with the test-only setting, its words in a file instead, staying as long as an open box would."""
    if FAST:
        with open(os.path.join(FAST, "box.txt"), "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%H:%M:%S} {os.getpid()} {words}\n")
        time.sleep(5)
        return
    ctypes.windll.user32.MessageBoxW(None, words, "Assistant", icon)


def _held(path):
    import msvcrt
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


def _pythonw():
    q = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return q if os.path.isfile(q) else sys.executable


def _last_line():
    for c in (HERE + " copies", os.path.join(UP, "Assistant copies"), os.path.join(UP, "Desk copies")):
        try:
            with open(os.path.join(c, "install.log"), encoding="utf-8") as f:
                lines = f.read().strip().splitlines()
            return lines[-1][20:] if lines else ""
        except OSError:
            continue
    return ""


def _recover():
    """A move to the new name was cut off: the recovery, never the program."""
    lock = os.path.join(UP, "moving.lock")
    if os.path.exists(lock) and _held(lock):
        _box("The move to the new name is under way. The assistant's page opens when it is done.", 0x40)
        return 0
    try:
        with open(os.path.join(HERE, "moving.json"), encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    installer = state.get("installer") if isinstance(state, dict) else None
    if not (installer and os.path.isfile(installer)):
        installer = os.path.join(UP, "moving.py")
    if not os.path.isfile(installer):
        _box(f"A move to the new name was cut off, and what puts it back is missing. Drag {SETUP} into your Assistant session in the Claude app.")
        return 1
    p = subprocess.Popen([_pythonw(), installer, "--recover", "--to", HERE, *(["--open"] if "--open" in sys.argv[1:] else [])], cwd=UP,
                         creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    threading.Thread(target=_box, args=("A move to the new name was cut off and is being put back. This takes a few minutes.", 0x40), daemon=True).start()
    try:
        code = p.wait(30 if FAST else 600)
    except subprocess.TimeoutExpired:
        _box("The putting back has not ended yet and goes on by itself. The assistant's page opens once it has; if it has not opened, drag "
             f"{SETUP} into your Assistant session in the Claude app.", 0x30)
        return 1
    if code in (0, 2):
        _box("The assistant is back and its page opens.", 0x40)
        return 0
    _box(f"The putting back did not finish: {_last_line()} Drag {SETUP} into your Assistant session in the Claude app.")
    return 1


def main():
    os.chdir(UP)                                                   # first: no starter holds the folder (note 24)
    if os.path.exists(os.path.join(HERE, "moving.json")) or os.path.exists(os.path.join(UP, "moving.py")):
        return _recover()
    pkg = next((p for p in PACKAGES if os.path.isfile(os.path.join(HERE, p, "__main__.py"))), None)
    if pkg is None:
        _box(f"The program is not in {HERE}.")
        return 1
    subprocess.Popen([_pythonw(), "-m", pkg, *sys.argv[1:]], cwd=HERE, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
