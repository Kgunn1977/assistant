"""The older-mail fill, as a program of its own (owner, 2026-11-30): the check starts it, hidden, when older mail is left;
it stores a week at a time in every mailbox until the catalog's start is reached, then ends. It holds no check lock, so no
check waits for it or is skipped; it holds the database only for each small write. No AI.

    start()             from the check: start it unless it runs already or nothing is left
    python fill.py run
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

LOG = os.path.join(common.LOGS, "fill.log")
LOCK = os.path.join(common.paths.STATE, "fill.lock")


STALE = 15 * 60     # a running fill touches its lock at every portion; one untouched this long is gone (its number may be reused)


def _running():
    import gather
    pid = (common.read_json(LOCK, {}) or {}).get("pid")
    try:
        fresh = time.time() - os.path.getmtime(LOCK) < STALE
    except OSError:
        return False
    return fresh and bool(pid) and gather._alive(pid)


def start():
    """A plain line when it was started, else ""."""
    import catalog
    import replay_guard
    if _running() or replay_guard.home_running() or not catalog.fill_waiting():
        return ""
    import answers
    if not answers.start_hidden([sys.executable, os.path.abspath(__file__), "run"]):
        raise RuntimeError("Windows would not start it")
    return "history fill: started"


def run():
    try:
        if os.path.exists(LOCK) and not _running():
            os.remove(LOCK)         # left by one that was ended
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return                      # one is running already
    os.write(fd, json.dumps({"pid": os.getpid(), "at": time.time()}).encode())
    os.close(fd)
    import catalog
    import replay_guard
    mine = os.path.getmtime(catalog.__file__)   # an update replaces the program: this one ends, the next check starts anew

    def go_on():
        try:
            os.utime(LOCK)
            return os.path.getmtime(catalog.__file__) == mine and not replay_guard.home_running()
        except OSError:
            return False
    try:
        common.log_line(LOG, "started")
        said = catalog.backfill(float("inf"), go_on)
        common.log_line(LOG, said or "ended: nothing more to do")
        if "PROBLEM" in said:
            common.log_line(os.path.join(common.LOGS, "errors.log"), said)
    except Exception as e:  # noqa: BLE001
        common.log_line(os.path.join(common.LOGS, "errors.log"), f"the history fill failed: {type(e).__name__}: {e}"[:400])
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


if __name__ == "__main__" and sys.argv[1:] == ["run"]:
    run()
