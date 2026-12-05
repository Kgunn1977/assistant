"""The hook (map part "appmail", function "ask"): PreToolUse on the mail_send tool. It always answers "ask", so the Claude app asks the owner
before every send, even after "always allow" and in automatic mode (P25). It also leaves the assistant a one-time mark through the assistant's tool
door, with the connector's pass: the session id, the permission mode and a fingerprint (hash) of the exact email about to be sent. The
send needs that mark; the hook never sends. With the assistant off the mark cannot be left, the answer is still "ask", and the send will be
refused for want of a mark. Whatever goes wrong here, and however long the assistant takes, the answer is "ask", well inside the 30 seconds hooks.json
gives this script.

Input (stdin, JSON in UTF-8 from the app): {session_id, permission_mode, tool_name, tool_input, ...}. Output (stdout): the "ask" decision.
"""
import json
import os
import sys
import threading

WAIT = 15           # seconds for the assistant to take the mark; then the app is told "ask" without it
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    from lib import deskmail as dm  # noqa: E402
except Exception:  # noqa: BLE001 - without it no mark can be left; the answer is still "ask"
    dm = None


def _ask(note=""):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                   "permissionDecisionReason": "The assistant asks you before every email it sends for Claude." + note}}


def decide(data, cfg=None):
    """Leaves the mark and gives the hook's output dict."""
    email = data.get("tool_input") or {}
    mark = dm.desk_door({"tool": "app", "args": {"op": "mark", "session": data.get("session_id"), "mode": data.get("permission_mode"),
                                                 "fingerprint": dm.fingerprint(email)}}, cfg, timeout=WAIT)
    return _ask("" if mark.get("kept") else " (The assistant did not take the mark: %s This send will be refused.)" % (mark.get("why") or "no reason given."))


def main():
    out = [_ask(" (The assistant did not answer about the mark in time, so this send may be refused.)")]

    def work():
        try:
            out[0] = decide(json.loads(sys.stdin.buffer.read().decode("utf-8-sig") or "{}"))     # the app writes UTF-8, whatever this computer's code page
        except Exception as e:  # noqa: BLE001
            out[0] = _ask(" (No mark could be left for this email: %s. This send will be refused.)" % type(e).__name__)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(WAIT + 3)
    sys.stdout.write(json.dumps(out[0]))
    sys.stdout.flush()
    os._exit(0)         # an assistant that still has not answered is not waited for


if __name__ == "__main__":
    main()
