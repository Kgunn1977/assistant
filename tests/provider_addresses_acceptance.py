"""Every address each email provider builds for catalog and gathering is one Python will send.

    python tests/provider_addresses_acceptance.py

No network and no model: the request is only put together (http.client refuses spaces and control characters), a made-up
reply stands in for the service, and the data home is a scratch folder removed at the end."""
import datetime as dt
import http.client
import os
import sys
import tempfile
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import _cleanup  # noqa: E402


def checks():
    import connections
    from connections import _http, run
    asked = []
    def opened(req, tries=3):
        asked.append(req.full_url)
        http.client.HTTPSConnection(urllib.parse.urlsplit(req.full_url).netloc).putrequest(req.get_method(), req.selector)
        req.selector.encode("ascii")
        return 200, b'{"value": [], "id": "zz-folder"}'
    _http._open = opened
    bad = 0
    for kind in ("google_mail", "microsoft_mail"):
        m = connections.module(kind)
        for name in ("_token", "token_for"):
            if hasattr(m, name):
                setattr(m, name, lambda conn: "made-up-token")
        conn = {"id": "zz-" + kind, "type": kind, "address": "me@work.example", "label": "made up"}
        for what, call in (("catalog", lambda: m.envelopes(conn, dt.date(2026, 1, 1), None, time.time() + 30)),
                           ("gathering", lambda: m.gather(conn, run.Ctx("check", True, 5)))):
            del asked[:]
            try:
                call()
                said = "" if asked else "no request was built"
            except Exception as e:
                said = f"{type(e).__name__}: {str(e)[:200]}"
            bad += bool(said)
            print(("FAIL " if said else "ok   ") + f"2.2 {kind} {what}: {len(asked)} address(es) {said}")
    return bad


def main():
    top = tempfile.mkdtemp(prefix="provider-addresses-")
    os.environ.update(ASSISTANT_LIVE_HOME=os.path.join(top, "Assistant", "Live"), LOCALAPPDATA=top)
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "engine", "System", "live"))
    try:
        import db
        os.makedirs(os.path.dirname(db.paths.DB), exist_ok=True)
        db.init_schema()          # an empty database, as a new home has
        bad = checks()
    finally:
        _cleanup.remove(top)
    print("FAIL" if bad else "PASS")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
