"""The one gate check of every run (0.1.35 design 4.1): Claude Code runs this before and after each tool call of every run the runner starts.

    pythonw -I gate_hook.py <pass file> <door address>

It reads the tool's name and input from Claude Code on standard input, the run's pass from the file runs\\pass-<job> (never from the
environment), and asks the assistant's door (apptools, op check) whether this tool with this input may run. Only a plain allow from the door
lets the call through; anything else (a deny, a wait for the user's Allow, no door, a broken or late answer, input it cannot read, any error) is
Claude Code's deny answer and exit code 2, with the gate's words. It waits for the door's answer as long as the check is working (a judge
reading a script takes minutes, row 279); the run's settings give the hook its outer limit, with "onFailure": "block", so a crash or a stall
blocks the call too. After a call (PostToolUse) it hands the call's result to the gate (the addresses it holds count as
seen; a pressed upload's address is bound), and never blocks. Standard library only; it imports nothing of the assistant.
"""
import json
import sys
import urllib.request

WAIT_S = None                                    # it waits for the door as long as the check works (row 283); the hook's own limit is the run's
AFTER_S = 35                                     # after a call: handing the result over never holds the run longer than this
RESULT_MOST = 200_000                            # letters of a result handed to the gate after a call


def _answer(decision, why, given=None):
    """Claude Code's PreToolUse answer; given: the input the call runs with instead (a search narrowed by the gate)."""
    out = {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": why}
    if isinstance(given, dict):
        out["updatedInput"] = given
    return json.dumps({"hookSpecificOutput": out})


def _after(argv, ask):
    """PostToolUse: the result to the gate; whatever happens, the call stands (exit 0, nothing said)."""
    try:
        with open(argv[0], encoding="utf-8") as f:
            given = f.read().strip()
        said = ask.get("tool_response")
        said = said if isinstance(said, str) else json.dumps(said, default=str)
        body = json.dumps({"tool": "apptools", "args": {"op": "check", "event": "post", "tool": ask.get("tool_name"), "input": ask.get("tool_input"),
                                                        "result": said[:RESULT_MOST]}}).encode()
        req = urllib.request.Request(argv[1], data=body, method="POST", headers={"Content-Type": "application/json", "X-Desk-Pass": given})
        urllib.request.urlopen(req, timeout=AFTER_S).read()                 # noqa: S310 - the assistant's own door on this computer
    except Exception:  # noqa: BLE001 - after the call nothing is refused
        pass
    return 0, ""


def main(argv, stdin):
    """Takes: argv [pass file, door address], stdin (Claude Code's hook input).  Gives: (exit code, what goes on standard output)."""
    try:
        ask = json.loads(stdin)
        if not isinstance(ask, dict) or not isinstance(ask.get("tool_name"), str):
            raise ValueError("no tool named")
        if ask.get("hook_event_name") == "PostToolUse":
            return _after(argv, ask)
        with open(argv[0], encoding="utf-8") as f:
            given = f.read().strip()
        body = json.dumps({"tool": "apptools", "args": {"op": "check", "tool": ask["tool_name"], "input": ask.get("tool_input")}}).encode()
        req = urllib.request.Request(argv[1], data=body, method="POST", headers={"Content-Type": "application/json", "X-Desk-Pass": given})
        with urllib.request.urlopen(req, timeout=WAIT_S) as r:              # noqa: S310 - the assistant's own door on this computer
            said = json.loads(r.read().decode("utf-8"))
        if isinstance(said, dict) and said.get("allow") is True:                # the door's apptools check: {"allow": true} only
            return 0, _answer("allow", "allowed by the assistant's check", said.get("input"))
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
