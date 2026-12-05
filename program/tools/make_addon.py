"""Makes the add-on file: every file of New desk\\addon, plus link\\config.json (the link's address and token, the door's port and token, the build guard),
packed as a plain zip named tbtestkit4-<minor>.xpi in the given folder. The config is written only into the file, never into the addon folder.

  python tools\\make_addon.py --out <folder> [--ship | --public] [--tokens-file <file>] [--port 8770] [--door-port 48792] [--no-guard]

--ship packs the finished add-on, New desk\\addon-ship, instead: the build guard is always off and the file is assistant-for-thunderbird-<version>.xpi.
--public packs it the same way with no tokens in link\\config.json: the repository's copy (make_repo.py), which keeps using the tokens Thunderbird already holds.

The tokens never go on the command line: they come from the environment (DESK_LINK_TOKEN, DESK_DOOR_TOKEN) or from a JSON file
{"link_token": ..., "door_token": ...}.

The desk calls make() when it makes the add-on file at first run and after an update (same tokens)."""
import argparse
import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "addon")
SHIP = os.path.join(ROOT, "addon-ship")
SKIP = {"link/config.json", "link/token.json", "door/token.json"}
TOKEN = re.compile(r"^[\w-]{32,100}$")


def make(out_dir, link_token=None, door_token=None, port=8770, door_port=48792, build_guard=True, src=SRC, ship=False, public=False):
    """Writes the .xpi and returns {"path", "version", "files"}. Tokens: 32 to 100 letters, digits, _ or -. ship: the finished add-on, build guard off.
    public: the finished add-on with no tokens at all (the repository's copy, which Thunderbird updates to; it uses the tokens it already keeps)."""
    if ship or public:
        src, build_guard = SHIP, False
    if not public and (not TOKEN.match(str(link_token)) or not TOKEN.match(str(door_token))):
        raise ValueError("tokens must be 32 to 100 letters, digits, _ or -")
    for p in (port, door_port):
        if not (isinstance(p, int) and 1024 <= p <= 65535):
            raise ValueError("ports must be numbers from 1024 to 65535")
    with open(os.path.join(src, "manifest.json"), encoding="utf-8") as f:
        version = json.load(f)["version"]
    name = "assistant-for-thunderbird-%s.xpi" % version if ship or public else "tbtestkit4-%d.xpi" % int(version.split(".")[1])
    cfg = {"link_url": "http://127.0.0.1:%d/addon" % port, "link_token": link_token, "door_port": door_port, "door_token": door_token,
           "build_guard": bool(build_guard)}
    if public:
        del cfg["link_token"], cfg["door_token"]
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name)
    tmp = path + ".part"
    n = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for d, _dirs, files in os.walk(src):
            for name in sorted(files):
                full = os.path.join(d, name)
                rel = os.path.relpath(full, src).replace(os.sep, "/")
                if rel in SKIP:
                    continue
                z.write(full, rel)
                n += 1
        z.writestr("link/config.json", json.dumps(cfg, indent=1))
    os.replace(tmp, path)
    return {"path": path, "version": version, "files": n + 1}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tokens-file", help="a JSON file with link_token and door_token (else DESK_LINK_TOKEN and DESK_DOOR_TOKEN)")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--door-port", type=int, default=48792)
    ap.add_argument("--no-guard", action="store_true")
    ap.add_argument("--ship", action="store_true", help="pack the finished add-on, addon-ship, with the build guard off")
    ap.add_argument("--public", action="store_true", help="pack the finished add-on with no tokens, for the public repository")
    a = ap.parse_args()
    try:
        tok = {"link_token": os.environ.get("DESK_LINK_TOKEN"), "door_token": os.environ.get("DESK_DOOR_TOKEN")}
        if a.tokens_file:
            with open(a.tokens_file, encoding="utf-8") as f:
                tok = json.load(f)
        if a.public:
            tok = {}
        r = make(a.out, tok.get("link_token"), tok.get("door_token"), a.port, a.door_port, not a.no_guard, ship=a.ship, public=a.public)
    except (OSError, ValueError) as e:
        sys.exit(str(e))
    print("made", r["path"], "version", r["version"], "files", r["files"])


if __name__ == "__main__":
    main()
