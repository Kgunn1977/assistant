"""The shim's one way to the desk: loopback HTTP to the desk's server, with a token from the environment.
DESK_TEXTS_URL (e.g. http://127.0.0.1:8770), DESK_TEXTS_TOKEN, DESK_DATA_DIR are set by assistant\texts.py when it starts the host."""
import json
import os
import urllib.request

PREFIX = "/textlink/"


def call(name, body=None, timeout=30):
    req = urllib.request.Request(os.environ["DESK_TEXTS_URL"].rstrip("/") + PREFIX + name,
                                 data=json.dumps(body or {}).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "X-Desk-Token": os.environ.get("DESK_TEXTS_TOKEN", "")})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")
