"""Alerts: one alert system, with quiet hours, sent by the desk's own server as web push.

Secrets (through accounts.secret): "push key" (the private key), "push public key" (the page needs it to turn alerts on), "phone address" (a list: every
phone or browser where you turned them on). Table notify_held: the alerts quiet hours hold.
Web push: VAPID (RFC 8292) and aes128gcm (RFC 8188, 8291), with `cryptography`."""
import base64
import datetime as dt
import json
import os
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from assistant import dbx
from assistant.index import line

ABOUT = "mailto:assistant@example.com"  # a push service wants a contact in the pass; the assistant gives none of yours
KEEP_S = 24 * 3600                      # how long the push service keeps an alert for a phone that is off


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _raw(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _new_keys():
    """(private, public), both as base64url words."""
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)
    return _b64(key.private_numbers().private_value.to_bytes(32, "big")), _b64(public)


def _seal(words, p256dh, auth):
    """The alert, locked so only that browser can read it (one aes128gcm record)."""
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def derive(secret, salt, info, n):
        return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(secret)
    theirs, mine, salt = _raw(p256dh), ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
    public = mine.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)
    shared = mine.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    ikm = derive(shared, _raw(auth), b"WebPush: info\0" + theirs + public, 32)
    key, nonce = derive(ikm, salt, b"Content-Encoding: aes128gcm\0", 16), derive(ikm, salt, b"Content-Encoding: nonce\0", 12)
    return salt + struct.pack("!IB", 4096, len(public)) + public + AESGCM(key).encrypt(nonce, words + b"\x02", None)


def _vapid(endpoint, private, public):
    """The Authorization header: the desk's signed pass for that push service."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    u = urllib.parse.urlsplit(endpoint)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": ABOUT}
    body = ".".join(_b64(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    key = ec.derive_private_key(int.from_bytes(_raw(private), "big"), ec.SECP256R1())
    r, s = decode_dss_signature(key.sign(body.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={body}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public}"


class Notify:
    def __init__(self, desk):
        self.desk = desk
        self._lock = threading.Lock()
        self._db = dbx.open(desk.data_dir)
        self._db.ensure("CREATE TABLE IF NOT EXISTS notify_held(card TEXT PRIMARY KEY, title TEXT, line TEXT, at TEXT)")
        try:                                                # the page needs the public key before the first phone can be turned on
            self._keys()
        except Exception as e:  # noqa: BLE001 - without alerts the desk still starts
            desk.log.error("phone alerts are not ready: %s: %s", type(e).__name__, e)

    def _keys(self):
        with self._lock:
            private, public = self.desk.accounts.secret(name="push key"), self.desk.accounts.secret(name="push public key")
            if not (private and public):
                private, public = _new_keys()
                self.desk.accounts.secret(name="push key", keep=private)
                self.desk.accounts.secret(name="push public key", keep=public)
            return private, public

    def _phones(self):
        return json.loads(self.desk.accounts.secret(name="phone address") or "[]")

    # ---------------------------------------------------------------------------------------------------- subscribe
    def subscribe(self, address):
        """You turned on notifications on this phone or browser: its address is kept locked, beside the others.
        Takes: address, the browser's own {endpoint, keys: {p256dh, auth}}.  Gives: {"on": True} or {"on": False, "why"}."""
        try:
            one = {"endpoint": str(address["endpoint"]), "keys": {k: str(address["keys"][k]) for k in ("p256dh", "auth")}}
            if urllib.parse.urlsplit(one["endpoint"]).scheme != "https" or len(one["endpoint"]) > 2000:
                raise ValueError("not a push address")
            _seal(b"{}", **one["keys"])                     # keys that cannot lock an alert are refused now, not at the first alert
        except ImportError:
            return {"on": False, "why": "The part that sends alerts (cryptography) is not installed."}
        except Exception:  # noqa: BLE001
            return {"on": False, "why": "That is not a notification address this assistant can use."}
        with self._lock:
            kept = [p for p in self._phones() if p["endpoint"] != one["endpoint"]] + [one]
            self.desk.accounts.secret(name="phone address", keep=json.dumps(kept))
        return {"on": True}

    # ----------------------------------------------------------------------------------------------------- consider
    def consider(self, card=None):
        """Alerts every phone for a card whose record says alert yes, or for a problem; in quiet hours it is held. From the engine, with no card: what was
        held goes out as one alert once quiet hours have ended, for cards still open. Sending runs aside.
        Takes: card {card, title, line (or what: its bullets), alert, kind}, or nothing.  Gives: {"sent": bool, "why"}; held ones also "held": True.
        Never raises."""
        try:
            return self._consider(card)
        except Exception as e:  # noqa: BLE001 - writing a card never fails because of its alert
            self.desk.log.error("an alert failed: %s: %s", type(e).__name__, e)
            return {"sent": False, "why": "the alert could not be made"}

    def _consider(self, card):
        if card is not None and not (card.get("alert") or card.get("kind") == "problem"):
            return {"sent": False, "why": "this card needs no alert"}
        if not self.desk.settings.get("phone_alerts"):
            if card is None:
                self._take_held()                           # turned off meanwhile: what was held is dropped
            return {"sent": False, "why": "phone alerts are off"}
        quiet = self._quiet(self.desk.settings.get("quiet_hours"))
        if card is not None:
            what = card.get("line") or next(iter(card.get("what") or []), "")
            one = {"card": str(card["card"]), "title": str(card.get("title") or "Your assistant")[:150], "line": str(what)[:400]}
            if quiet:
                with self._db.write() as con:
                    con.execute("INSERT OR REPLACE INTO notify_held(card, title, line, at) VALUES(?,?,?,?)",
                                (one["card"], dbx.safe(one["title"]), dbx.safe(one["line"]), dt.datetime.now().isoformat(timespec="seconds")))
                return {"sent": False, "held": True, "why": "held until quiet hours end"}
            return self._send(one)
        if quiet:
            return {"sent": False, "why": "quiet hours"}
        held = [h for h in self._take_held() if self._open(h["card"])]
        if not held:
            return {"sent": False, "why": "nothing is held"}
        if len(held) == 1:
            return self._send(held[0])
        return self._send({"card": None, "title": f"{len(held)} cards came in quiet hours", "line": "; ".join(h["title"] for h in held)[:400]})

    def _take_held(self):
        with self._db.read() as con:                        # nothing held is the usual answer, and needs no write
            if not con.execute("SELECT 1 FROM notify_held").fetchone():
                return []
        with self._db.write() as con:
            held = [dict(r) for r in con.execute("SELECT card, title, line FROM notify_held ORDER BY at")]
            con.execute("DELETE FROM notify_held")
            return held

    def _open(self, card):
        got = line(self.desk, "cards.record", lambda: self.desk.cards.record(card=card)) or {}
        c = got.get("card")
        return (c if isinstance(c, dict) else got).get("status") == "open"

    @staticmethod
    def _quiet(hours, now=None):
        """Whether it is quiet now.  hours: "22:00-07:00", or empty."""
        if not hours:
            return False
        start, end = hours.split("-")
        now = now or dt.datetime.now().strftime("%H:%M")
        return start <= now < end if start <= end else now >= start or now < end

    # -------------------------------------------------------------------------------------------------- the sending
    def _send(self, alert):
        if not self._phones():
            return {"sent": False, "why": "no phone or browser has notifications turned on"}
        threading.Thread(target=self._push_all, args=(alert,), name="phone alert", daemon=True).start()
        return {"sent": True, "why": ""}

    def _push_all(self, alert):
        """To each phone or browser. One whose address the push service no longer knows is dropped."""
        try:
            private, public = self._keys()
            words, gone = json.dumps(alert, ensure_ascii=True).encode("ascii"), []
            for p in self._phones():
                try:
                    code = self._post(p["endpoint"], _seal(words, **p["keys"]), {
                        "Authorization": _vapid(p["endpoint"], private, public), "Content-Encoding": "aes128gcm",
                        "Content-Type": "application/octet-stream", "TTL": str(KEEP_S), "Urgency": "high"})
                    if code in (404, 410):
                        gone.append(p["endpoint"])
                    if code not in (200, 201, 202, 204):
                        self.desk.log.warning("a phone alert was not taken: the push service answered %s", code)
                except Exception as e:  # noqa: BLE001 - the other phones still get theirs
                    self.desk.log.error("a phone alert was not sent: %s: %s", type(e).__name__, e)
            if gone:
                with self._lock:
                    self.desk.accounts.secret(name="phone address", keep=json.dumps([p for p in self._phones() if p["endpoint"] not in gone]))
        except Exception as e:  # noqa: BLE001
            self.desk.log.error("phone alerts failed: %s: %s", type(e).__name__, e)

    @staticmethod
    def _post(url, body, headers):
        """push.send.  Gives: the answer's number."""
        ask = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.build_opener(_NoRedirect).open(ask, timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
