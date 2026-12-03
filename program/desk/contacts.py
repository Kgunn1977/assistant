"""Contacts (map part `contacts`): his Google address books through Thunderbird (P29), and the desk's own copy of them, with a table of phone numbers by
their digits, because Thunderbird's own search does not find phone numbers. Requests travel the add-on's link: self.desk.mailsvc.listen(op=...).
The copy is kept in memory and in contacts_copy.json in the desk's data folder."""
import json
import os
import re
import threading
import time

from desk.gate import is_gate_key

FILE = "contacts_copy.json"


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def _num_key(s):
    """A number's key: its last 10 digits, when it has at least 7 (audit2 contactround's table)."""
    d = _digits(s)
    return d[-10:] if len(d) >= 7 else ""


class Contacts:
    """The copy, the known-person check, lookup and changes."""

    def __init__(self, desk):
        self.desk = desk
        self._lock = threading.Lock()
        self._copy = None          # {"at", "books", "contacts"}; None until a copy exists
        self._by_mail, self._by_num = {}, {}

    def copy(self):
        """Brings the desk's own copy of all his address books up to date (all books load in under 0.1 s: P29).
        Result: {"contacts": n, "numbers": n, "books": n, "at": ms}."""
        v = self.desk.mailsvc.listen(op="contacts_all", lane="bg", timeout=150)
        data = {"at": int(time.time() * 1000), "books": v.get("books", []),
                "contacts": [{k: c.get(k) for k in ("book_id", "id", "name", "emails", "phones")} for c in v.get("contacts", [])]}
        self._set(data)
        path = os.path.join(self.desk.data_dir, FILE)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
        return {"contacts": len(data["contacts"]), "numbers": len(self._by_num), "books": len(data["books"]), "at": data["at"]}

    def known(self, address=None, number=None):
        """Is this a person in his address books? Looks in the copy only, by email address or by the phone number's digits.
        Result: {"known": True, "who": name, "contact": {...}}, {"known": False}, or {"known": None, "why": "..."} when it cannot check."""
        self._load()
        if self._copy is None:
            return {"known": None, "why": "No copy of the address books yet."}
        hit = None
        if address:
            m = re.search(r"[^\s<>\"',;]+@[^\s<>\"',;]+", str(address))
            hit = self._by_mail.get(m.group(0).lower()) if m else None
        if hit is None and number:
            k = _num_key(number)
            hit = self._by_num.get(k) if k else None
        if hit is None:
            return {"known": False}
        return {"known": True, "who": hit.get("name") or "", "contact": hit}

    def lookup(self, name):
        """Finds someone's address or number with Thunderbird's own search. Result: {"contacts": [{"book_id", "id", "name", "emails", "phones"}]}."""
        return self.desk.mailsvc.listen(op="contacts_search", args={"query": str(name)})

    def change(self, action, book_id=None, contact_id=None, vcard=None, expect=None, _key=None):
        """Adds, changes or removes a contact, or puts a removed one back from its kept copy with the same id (P29). Changes reach Google by themselves in
        3 to 4 s. action: create (book_id, vcard), update (contact_id, vcard), delete (contact_id), put_back (book_id, vcard = the kept copy).
        expect (update or delete, for an undo): the vCard it should still be; the add-on reads the contact first and, when it was changed since, touches
        nothing and answers {"saved": False, "removed": False, "changed_since": True, "now": its vCard}.
        Only the safety gate calls this (its own key, _key); otherwise PermissionError.
        Result: {"saved" or "removed", "id", "kept"? (the vCard before an update or delete, for undo), "now"? (the vCard after a create, update or
        put back), "book_id"?}."""
        if not is_gate_key(self.desk, _key):
            raise PermissionError("only the safety gate may change a contact")
        r = self.desk.mailsvc.listen(op="contacts_write", args={"action": action, "book_id": book_id, "id": contact_id, "vcard": vcard,
                                                                **({"expect": expect} if expect else {})}, _key=_key)
        if not (isinstance(r, dict) and r.get("changed_since")):
            self._patch(action, r, book_id, vcard)
        return r

    # ------------------------------------------------------------------ private
    def _set(self, data):
        by_mail, by_num = {}, {}
        for c in data["contacts"]:
            for e in c.get("emails") or []:
                by_mail.setdefault(str(e).lower(), c)
            for p in c.get("phones") or []:
                k = _num_key(p)
                if k:
                    by_num.setdefault(k, c)
        with self._lock:
            self._copy, self._by_mail, self._by_num = data, by_mail, by_num

    def _load(self):
        if self._copy is not None:
            return
        path = os.path.join(self.desk.data_dir, FILE)
        try:
            with open(path, encoding="utf-8") as f:
                self._set(json.load(f))
        except (OSError, ValueError):
            pass

    def _patch(self, action, r, book_id, vcard):
        """Keeps the copy current after a change, without a full reload."""
        self._load()
        if self._copy is None or not isinstance(r, dict):
            return
        cid = r.get("id")
        rows = [c for c in self._copy["contacts"] if c.get("id") != cid]
        if action in ("create", "update", "put_back") and vcard:
            rows.append(dict(_facts(vcard), id=cid, book_id=r.get("book_id") or book_id))
        self._set(dict(self._copy, contacts=rows))


def _facts(v):
    """audit2 cardFacts: name, emails, phone digits of one vCard."""
    lines = re.split(r"\r?\n", re.sub(r"\r?\n[ \t]", "", str(v or "")))      # not splitlines(): a card's line ends only there

    def val(n):
        return [x[x.rfind(":") + 1:].strip() for x in lines if re.match(r"^(?:[\w-]+\.)?" + n + r"[;:]", x, re.I)]
    return {"name": (val("FN") or [""])[0], "emails": [e.lower() for e in val("EMAIL")], "phones": [d for d in (_digits(t) for t in val("TEL")) if d]}
