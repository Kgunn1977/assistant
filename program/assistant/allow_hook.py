"""The Allow check of a connector run (note 49): Claude Code runs this before each tool call of a run started by runner.apprun.

    pythonw -I allow_hook.py <pass file> <door address>

It reads the tool's name and input from Claude Code on standard input, the run's pass from the file runs\\pass-<job> (never from the
environment), and asks the assistant's door (apptools, op check) whether this tool with this input may run. Only a plain allow from the door
lets the call through; anything else (a deny, no door, a broken or late answer, input it cannot read, any error) is Claude Code's deny answer
and exit code 2. Its entry in the run's settings has "onFailure": "block" and a 20-second limit, so a crash or a stall blocks the call too.
Standard library only; it imports nothing of the assistant.
"""
import json
import sys
import urllib.request

WAIT_S = 10                                      # seconds it waits for the door; no answer by then is a deny


def _answer(decision, why):
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": why}})


def main(argv, stdin):
    """Takes: argv [pass file, door address], stdin (Claude Code's hook input).  Gives: (exit code, what goes on standard output)."""
    try:
        ask = json.loads(stdin)
        if not isinstance(ask, dict) or not isinstance(ask.get("tool_name"), str):
            raise ValueError("no tool named")
        with open(argv[0], encoding="utf-8") as f:
            given = f.read().strip()
        body = json.dumps({"tool": "apptools", "args": {"op": "check", "tool": ask["tool_name"], "input": ask.get("tool_input")}}).encode()
        req = urllib.request.Request(argv[1], data=body, method="POST", headers={"Content-Type": "application/json", "X-Desk-Pass": given})
        with urllib.request.urlopen(req, timeout=WAIT_S) as r:              # noqa: S310 - the assistant's own door on this computer
            said = json.loads(r.read().decode("utf-8"))
        if isinstance(said, dict) and said.get("allow") is True:                # the door's apptools check: {"allow": true} only
            return 0, _answer("allow", "allowed by the assistant's check")
        why = said.get("why") if isinstance(said, dict) else None
        return 2, _answer("deny", str(why or "the assistant's check did not allow this call"))
    except Exception as e:  # noqa: BLE001 - fails closed: any error is a deny
        return 2, _answer("deny", f"the assistant's check could not be made ({type(e).__name__}), so the call is refused")


if __name__ == "__main__":
    try:
        code, out = main(sys.argv[1:], sys.stdin.read())
    except BaseException:  # noqa: BLE001
        code, out = 2, _answer("deny", "the assistant's check failed, so the call is refused")
    sys.stdout.write(out + "\n")
    if code:
        sys.stderr.write(json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] + "\n")
    sys.exit(code)
