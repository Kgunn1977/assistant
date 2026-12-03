"""python -m desk --data <dir> --port 8770

Starts the engine (the one server, the 15-minute tick, the index's fill) and runs until stopped. --no-engine starts only the server: no look, no
fill, no nightly work (tests and the live check). Ends with 3 when it did not start. Needs no console: nothing is printed when there is none (pythonw, or a
process started hidden), everything goes to <data>\\desk.log. Stops cleanly on Ctrl+C or Ctrl+Break, or when a file named
desk.stop appears in the data folder (removed on stop). --no-links leaves the text link's helper unstarted (tests).
An installed desk (installed.json beside the program) has its data folder and port from there. --open, what the desktop icon uses, also opens the
page; when the desk is running already it only opens the page.
"""
import argparse
import json
import os
import signal
import sys
import threading
import time
import urllib.request
import webbrowser

from desk import dbx
from desk.app import BUILD_ROOT, Desk, DEV_DATA

STOP_FILE = "desk.stop"


def _installed():
    try:
        with open(os.path.join(BUILD_ROOT, "installed.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _answers(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
            return str(r.headers.get("Server") or "").startswith("desk")
    except OSError:
        return False


def _tell(words):
    """The icon opens no window, so a start that fails says so in a box."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, words, "Your desk", 0x30)


def main(argv=None):
    here = _installed()
    ap = argparse.ArgumentParser(prog="desk")
    ap.add_argument("--data", default=here.get("data") or DEV_DATA)
    ap.add_argument("--port", type=int, default=here.get("port") or 8770)
    ap.add_argument("--no-links", action="store_true", help="do not start the text link's helper (tests)")
    ap.add_argument("--no-engine", action="store_true", help="start only the server: no look, no index fill (tests, the live check)")
    ap.add_argument("--open", action="store_true", help="open the page; start the desk first when it is not running")
    a = ap.parse_args(argv)
    page = f"http://127.0.0.1:{a.port}/"
    if not a.open:
        return _serve(a)
    if _answers(a.port):
        webbrowser.open(page)
        return 0
    try:
        code = _serve(a, opened=lambda: webbrowser.open(page))
    except dbx.Busy:                                    # another start is under way: its page is the one
        for _ in range(60):
            if _answers(a.port):
                webbrowser.open(page)
                return 0
            time.sleep(0.5)
        code = 3
    except Exception as e:  # noqa: BLE001 - said in the box, or nobody would see it
        _tell(f"The desk did not start ({type(e).__name__}: {e}).")
        return 3
    if code:
        _tell(f"The desk did not start. Its log says why: {os.path.join(a.data, 'desk.log')}")
    return code


def _serve(a, opened=None):
    desk = Desk(a.data, port=a.port, links=not a.no_links)
    stop = threading.Event()
    for sig in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), lambda *_: stop.set())
    stop_file = os.path.join(desk.data_dir, STOP_FILE)
    if os.path.exists(stop_file):
        os.remove(stop_file)
    try:
        if getattr(desk, "web", None) is None:
            desk.log.error("the page server is not built; nothing to run")
            return 2
        r = desk.web.start() if a.no_engine else desk.clock.start()
        if r.get("restored"):                           # the old version is put back and starts by itself
            desk.log.info("ending: %s", r)
            return 0
        if not r.get("running"):
            desk.log.error("not started: %s", r)
            return 3
        desk.log.info("started: %s", r)
        if sys.stdout is not None:
            try:
                print(f"desk running on http://127.0.0.1:{desk.port}/", flush=True)
            except OSError:
                pass
        if not a.no_engine and getattr(desk, "setup", None) is not None:
            try:
                desk.setup.first_run()                  # takes up first run where it was
            except Exception as e:  # noqa: BLE001 - the desk runs; the page asks again
                desk.log.error("first run was not taken up: %s: %s", type(e).__name__, e)
        if opened:
            opened()
        while not stop.wait(0.5):
            if os.path.exists(stop_file):
                break
        desk.log.info("stopping")
        return 0
    finally:
        desk.stop()
        if os.path.exists(stop_file):
            try:
                os.remove(stop_file)
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
