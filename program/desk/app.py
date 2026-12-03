"""The one Desk object: holds every built part by its map id, plus data_dir and log.

A part not built yet is simply absent (getattr(desk, "cards", None) is None). Parts are made in the order below, each as
Part(desk); a part reaches another only as self.desk.<part>.<function>(...).

Entry: python -m desk --data <dir> --port 8770 (see __main__.py).
"""
import importlib
import importlib.util
import logging
import os

# map id -> module file in desk\ (the map's "calendar" is desk\cal.py, attribute desk.cal)
PARTS = ["accounts", "settings", "store", "gate", "tools", "web", "mailsvc", "cal", "contacts", "texts", "collect",
         "index", "sort", "rules", "cards", "runner", "main", "notify", "changes", "clock", "setup"]
HERE = os.path.dirname(os.path.abspath(__file__))
BUILD_ROOT = os.path.dirname(HERE)
DEV_DATA = os.path.join(BUILD_ROOT, "devdata")


def not_built(part):
    """The plain answer for a line to a part that is not built yet."""
    return {"ok": False, "not_built": part, "why": f"{part} is not built yet"}


def _class_of(module, part):
    want = {part.lower(), "calendar"} if part == "cal" else {part.lower()}
    for name in dir(module):
        obj = getattr(module, name)
        if isinstance(obj, type) and name.lower() in want and obj.__module__ == module.__name__:
            return obj
    return None


class Desk:
    def __init__(self, data_dir=None, port=8770, parts=None, load=True, links=True):
        """Takes: data folder, page server port, parts (a dict of ready-made parts, for tests), load (find built parts),
        links (False: the server does not start the text link's helper; for tests)."""
        self.links = links
        self.data_dir = os.path.abspath(data_dir or DEV_DATA)
        os.makedirs(self.data_dir, exist_ok=True)
        self.port = int(port)
        self.log = logging.getLogger("desk." + str(id(self)))
        self.log.setLevel(logging.INFO)
        self.log.propagate = False
        if not self.log.handlers:
            h = logging.FileHandler(os.path.join(self.data_dir, "desk.log"), encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            self.log.addHandler(h)
        for pid, part in (parts or {}).items():
            setattr(self, pid, part)
        if load:
            for pid in PARTS:
                if getattr(self, pid, None) is not None:
                    continue
                if importlib.util.find_spec(f"desk.{pid}") is None:
                    continue                       # not built yet: absent
                module = importlib.import_module(f"desk.{pid}")
                cls = _class_of(module, pid)
                if cls is None:
                    self.log.warning("desk.%s has no part class yet", pid)
                    continue
                setattr(self, pid, cls(self))

    def built(self):
        """The map ids of the parts present."""
        return [p for p in PARTS if getattr(self, p, None) is not None]

    def stop(self):
        """Stops every part that has a _stop (the runner first, while the tool door still answers its runs, so a run cut off never takes a closed door for
        an answer; then a look under way, so the engine's tick can end; then the engine, the server and the rest), and closes the database once a write
        under way has ended. What is asked of the runner after its stop is saved in the queue, for the next start."""
        self.stopping = True                                     # the page's presses are refused from here on
        for pid in sorted(PARTS, key=lambda p: {"runner": 0, "collect": 1, "clock": 2, "web": 3}.get(p, 4)):
            end = getattr(getattr(self, pid, None), "_stop", None)
            if not callable(end):
                continue
            try:
                end()
            except Exception as e:  # noqa: BLE001 - one part that will not stop must not keep the others running
                self.log.error("%s did not stop cleanly: %s: %s", pid, type(e).__name__, e)
        from desk import dbx
        dbx.close_all()
        for h in list(self.log.handlers):
            h.close()
            self.log.removeHandler(h)
