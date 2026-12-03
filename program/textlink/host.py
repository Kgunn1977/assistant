r"""The hidden helper process the desk's server starts for the text link. It runs the unchanged textlink.py (with the
stand-ins in shim\ on the path), which starts messages-link.exe. The server's commands arrive on this process's input,
one JSON line each ({"cmd": "pair"|"cancel_pair"|"kick"|"take_back"|"status", "rid": ..., ...}); answers go out as
{"type": "reply", "rid": ..., ...}. When the input closes, the link is stopped and this process ends.
Environment: DESK_TEXTS_URL, DESK_TEXTS_TOKEN, DESK_DATA_DIR. DESK_TEXTLINK_TEST_EXE (tests only): a Python script that plays
the exe; it is run with this Python in place of the exe."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "shim"))
sys.path.insert(1, HERE)

import textlink  # noqa: E402  (the unchanged file)

_test_exe = os.environ.get("DESK_TEXTLINK_TEST_EXE")
if _test_exe:
    _real = subprocess.Popen

    def _popen(cmd, *a, **k):
        return _real([sys.executable, _test_exe] + list(cmd)[1:], *a, **k)
    subprocess.Popen = _popen
    textlink.EXE = _test_exe


def _say(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    textlink.start()
    _say({"type": "ready"})
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        cmd, rid = msg.get("cmd"), msg.get("rid")
        try:
            if cmd == "pair":
                out = textlink.pair(msg.get("text") or "")
            elif cmd == "cancel_pair":
                out = textlink.cancel_pair()
            elif cmd == "take_back":
                out = textlink.take_back()
            elif cmd == "kick":
                textlink.kick()
                out = {"ok": True}
            elif cmd == "status":
                out = {"ok": True, "status": textlink.public()}
            else:
                out = {"ok": False, "error": "unknown command"}
        except Exception as e:  # noqa: BLE001
            out = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
        _say(dict(out, type="reply", rid=rid))
    textlink.stop()


if __name__ == "__main__":
    main()
