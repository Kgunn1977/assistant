"""Stand-in for the old desk's common: the folders, the clock, small JSON files and log lines. Files live under the desk's data folder."""
import datetime as dt
import json
import os
import types

_root = os.path.join(os.environ.get("DESK_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")), "texts")
paths = types.SimpleNamespace(PERSONAL=os.path.join(_root, "personal"), STATE=os.path.join(_root, "state"))
LOGS = os.path.join(_root, "logs")
for _d in (paths.PERSONAL, paths.STATE, LOGS):
    os.makedirs(_d, exist_ok=True)


def now():
    return dt.datetime.now()


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def log_line(path, line):
    """The texts log goes to the desk (texts.log); any other log is a local file."""
    if os.path.basename(path) == "texts.log" and os.environ.get("DESK_TEXTS_URL"):
        try:
            from _assistant import call
            call("log", {"entry": str(line)}, timeout=5)
            return
        except Exception:  # noqa: BLE001  fall back to the local file
            pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(now().isoformat(timespec="seconds") + " " + str(line) + "\n")
