"""Contacts (map part `contacts`): his Google address books through Thunderbird (P29), and the desk's own copy of them, with a table of phone numbers by
their digits, because Thunderbird's own search does not find phone numbers. Requests travel the add-on's link: self.desk.mailsvc.listen(op=...).
The copy is kept in memory and in contacts_copy.json in the desk's data folder.
People the assistant added by itself (note 47) are kept in contacts_added.json beside it, with the fill's marker and its waiting list."""
import datetime as dt
import email.utils
import hashlib
import json
import os
import re
import threading
import time

from assistant.gate import is_gate_key

FILE = "contacts_copy.json"
ADDED = "contacts_added.json"
PROGRAM = {"by": "program", "part": "contacts.fill"}        # the gate's authority for the fill's own adds and removals
NO_REPLY = re.compile(r"no[-_]?reply|do[-_]?not[-_]?reply", re.I)
BACK_S = 3 * 86400                                            # how far before the last fill a look for new messages starts
WEEK_S = 7 * 86400


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def _num_key(s):
    """A number's key: its last 10 digits, when it has at least 7 (audit2 contactround's table)."""
    d = _digits(s)
    return d[-10:] if len(d) >= 7 else ""


def _mail_key(s):
    m = re.search(r"[^\s<>\"',;]+@[^\s<>\"',;]+", str(s or "")) if s else None
    return m.group(0).lower() if m else ""


class Contacts:
    """The copy, the known-person check, lookup and changes."""

    def __init__(self, desk):
        self.desk = desk
        self._lock = threading.Lock()
        self._copy = None          # {"at", "books", "contacts"}; None until a copy exists
        self._by_mail, self._by_num = {}, {}      # address / number key -> [contacts in the copy holding it]
        self._added = None         # contacts_added.json: {"contacts", "marker", "waiting"}
        self._filling = threading.Lock()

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

    def known(self, address=None, number=None, contact_id=None):
        """Is this a person in his address books? Looks in the copy and in the assistant's own added list (contacts_added.json), by email address or
        by the phone number's digits. "added" is True only when no contact of his own (one whose id is not in the added list) holds it.
        Or contact_id: that contact, added True only when its id is in the added list.
        Result: {"known": True, "who": name, "contact": {...}, "added": bool}, {"known": False, "added": False}, or {"known": None, "why": "..."}
        when it cannot check; with contact_id {"known": bool, "added": bool}."""
        self._load()
        st = self._state()
        mine = {str(a.get("book_contact_id")) for a in st["contacts"] if a.get("book_contact_id")}
        if contact_id is not None:
            cid = str(contact_id)
            ours = any(cid in (str(a.get("id")), str(a.get("book_contact_id") or "")) for a in st["contacts"])
            in_copy = any(str(c.get("id")) == cid for c in (self._copy or {}).get("contacts") or [])
            return {"known": ours or in_copy, "added": ours}
        for kind, key in (("address", _mail_key(address)), ("number", _num_key(number))):
            if not key:
                continue
            hits = (self._by_mail if kind == "address" else self._by_num).get(key) or []
            own = [c for c in hits if str(c.get("id")) not in mine]
            if own:
                return {"known": True, "who": own[0].get("name") or "", "contact": own[0], "added": False}
            ours = [a for a in st["contacts"] if key == (a.get("address") if kind == "address" else _num_key(a.get("number")))]
            if hits or ours:
                hit = hits[0] if hits else ours[0]
                return {"known": True, "who": hit.get("name") or "", "contact": hit, "added": True}
        if self._copy is None:
            return {"known": None, "why": "No copy of the address books yet."}
        return {"known": False, "added": False}

    def lookup(self, name):
        """Finds someone's address or number: an empty name lists everyone, from the copy and the assistant's own added list; a name is found with
        Thunderbird's own search and in the added list. Each person the assistant added says "added": True (Added by the assistant).
        Result: {"contacts": [{"book_id", "id", "name", "emails", "phones", "added"?}]}."""
        self._load()
        st = self._state()
        q = str(name or "").strip().lower()
        if not q and self._copy is not None:
            r = {"contacts": [dict(c) for c in self._copy["contacts"]]}
        else:
            r = self.desk.mailsvc.listen(op="contacts_search", args={"query": str(name or "")})
            if not (isinstance(r, dict) and isinstance(r.get("contacts"), list)):
                return r
        mine = {str(a.get("book_contact_id")) for a in st["contacts"] if a.get("book_contact_id")}
        rows = [dict(c, added=True) if str(c.get("id")) in mine else c for c in r["contacts"]]
        rows += [{"book_id": None, "id": a["id"], "name": a.get("name") or "", "emails": [a["address"]] if a.get("address") else [],
                  "phones": [a["number"]] if a.get("number") else [], "added": True}
                 for a in st["contacts"] if a.get("where") == "assistant"
                 and (not q or q in " ".join(str(a.get(k) or "") for k in ("name", "address", "number")).lower())]
        return dict(r, contacts=rows)

    def books(self):
        """The writable address books in the copy that sync with a Google account, each with that account's address, for Settings, Contacts.
        Result: {"books": [{"id", "name", "account"}]}."""
        return {"books": self._writable()}

    def _writable(self):
        self._load()
        return [{"id": b.get("id"), "name": b.get("name") or "", "account": b.get("account")}
                for b in (self._copy or {}).get("books") or [] if b.get("account") and not b.get("read_only")]

    def fill(self):
        """Contacts fill in by themselves (note 47): someone he wrote to (sent mail as index.list reads Sent, or a text he sent) and someone whose
        email or text reached him and was not hidden, since the last fill. Arriving messages sorting has not finished with (state new or held) wait
        for the next fill. Never added: one hidden (hide list, a rule in use, or sort.hide_check), his own addresses, one already known or added,
        a no-reply address. Kept only in the assistant (gate.log, with its undo) or added to the Google book contacts_go_to names (gate.act, by
        the program authority). A contact the assistant added that is now on the hide list or hidden by a rule in use is removed.
        Takes: nothing. Result: {"added": [{id, name, address or number, where}], "removed": [{id, why}], "waiting": n}
        (and "why" when it could not look)."""
        with self._filling:
            self._load()
            st = self._state()
            if self._copy is None:
                return {"added": [], "removed": [], "waiting": len(st["waiting"]), "why": "No copy of the address books yet."}
            mk = st.get("marker") or {}
            now = time.time()
            since_s = (mk.get("at") or now) - (BACK_S if mk else WEEK_S)
            since = dt.datetime.fromtimestamp(since_s).isoformat(timespec="seconds")
            last, sent_last = int(mk.get("store") or 0), int(mk.get("sent") or 0)
            look = {"hide": self._hide_list(), "rules": {}}
            removed = self._sweep(st, look)
            people, own, waiting, top, sent_top = [], set(), [], last, sent_last
            rows = list(self.desk.store.get(ids=list(st["waiting"])) or []) if st["waiting"] else []
            fresh = list(self.desk.store.get(since=since) or [])
            top = max([top] + [int(m["id"]) for m in fresh])
            rows += [m for m in fresh if int(m["id"]) > last and m.get("direction") == "in" and m.get("channel") in ("email", "text")]
            seen = set()
            for m in rows:
                if m["id"] in seen:
                    continue
                seen.add(m["id"])
                if m.get("channel") == "email" and m.get("mailbox"):
                    own.add(str(m["mailbox"]).lower())
                if m.get("state") in ("new", "held"):
                    waiting.append(m["id"])
                    continue
                if m.get("state") == "hidden" or "hide" in (self.desk.sort.hide_check(message=m) or {}):
                    continue
                if m.get("channel") == "text":
                    people.append((_num_key(m.get("from_key")), m.get("subject") or "", "text", m.get("message_id")))
                else:
                    nm, ad = email.utils.parseaddr(str(m.get("from_key") or ""))
                    people.append((ad.lower(), nm, "email", m.get("message_id")))
            for h in self._sent(since_s, sent_last):
                sent_top = max(sent_top, int(h["id"]))
                own |= {str(x).lower() for x in (h.get("mailbox"), email.utils.parseaddr(str(h.get("from") or ""))[1]) if x}
                to = h.get("to") if isinstance(h.get("to"), list) else [h.get("to") or ""]
                people += [(ad.lower(), nm, "email", h.get("message_id")) for nm, ad in email.utils.getaddresses([str(x) for x in to]) if ad]
            for conv in self.desk.texts.list() or []:
                if int((conv.get("last") or {}).get("id") or 0) <= last:
                    continue
                for t in self.desk.texts.list(conversation=conv["conversation"]) or []:
                    top = max(top, int(t["id"]))
                    if t.get("direction") == "out" and int(t["id"]) > last:
                        people.append((_num_key(t.get("from_key")), t.get("subject") or conv.get("subject") or "", "text", t.get("message_id")))
            added = []
            for key, name, channel, mid in people:
                if not key or key in own or (channel == "email" and NO_REPLY.search(key.partition("@")[0])):
                    continue
                if self._hidden(key, channel, look, check=True):
                    continue
                if (self.known(**({"address": key} if channel == "email" else {"number": key})) or {}).get("known"):
                    continue
                added.append(self._add(st, key, name, channel, mid))
            st["marker"] = {"store": top, "sent": sent_top, "at": now}
            st["waiting"] = waiting
            self._save_state()
            return {"added": added, "removed": removed, "waiting": len(waiting)}

    def change(self, action, book_id=None, contact_id=None, vcard=None, expect=None, where=None, entry=None, _key=None):
        """Adds, changes or removes a contact, or puts a removed one back from its kept copy with the same id (P29). Changes reach Google by themselves in
        3 to 4 s. action: create (book_id, vcard), update (contact_id, vcard), delete (contact_id), put_back (book_id, vcard = the kept copy).
        expect (update or delete, for an undo): the vCard it should still be; the add-on reads the contact first and, when it was changed since, touches
        nothing and answers {"saved": False, "removed": False, "changed_since": True, "now": its vCard}.
        where="assistant" (note 47, the gate's undo): the assistant's own added list in contacts_added.json, never the address book; delete (contact_id)
        takes that person off it, put_back (entry = the kept list entry) puts them back with the same id.
        Only the safety gate calls this (its own key, _key); otherwise PermissionError.
        Result: {"saved" or "removed", "id", "kept"? (the vCard before an update or delete, for undo), "now"? (the vCard after a create, update or
        put back), "book_id"?}; where="assistant": {"saved" or "removed", "id"} or with "why" when it could not."""
        if not is_gate_key(self.desk, _key):
            raise PermissionError("only the safety gate may change a contact")
        if where == "assistant":
            return self._change_own(action, contact_id, entry)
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
                by_mail.setdefault(str(e).lower(), []).append(c)
            for p in c.get("phones") or []:
                k = _num_key(p)
                if k:
                    by_num.setdefault(k, []).append(c)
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

    # the assistant's own added list (note 47)
    def _state(self):
        if self._added is None:
            st = {}
            try:
                with open(os.path.join(self.desk.data_dir, ADDED), encoding="utf-8") as f:
                    st = json.load(f)
            except (OSError, ValueError):
                pass
            self._added = {"contacts": list(st.get("contacts") or []), "marker": st.get("marker"), "waiting": list(st.get("waiting") or []),
                           "said": list(st.get("said") or [])}
        return self._added

    def _save_state(self):
        path = os.path.join(self.desk.data_dir, ADDED)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self._added, f)
        os.replace(path + ".tmp", path)

    def _change_own(self, action, contact_id, entry):
        """The assistant's own added list: delete takes contact_id off it, put_back puts the kept entry back with its id."""
        with self._filling:
            st = self._state()
            if action == "delete":
                cid = str(contact_id or "")
                hit = [a for a in st["contacts"] if a.get("where") == "assistant" and str(a.get("id")) == cid]
                if not hit:
                    return {"removed": False, "id": contact_id, "why": "that person is not on the assistant's own contact list"}
                st["contacts"] = [a for a in st["contacts"] if a not in hit]
                self._save_state()
                return {"removed": True, "id": contact_id}
            if action == "put_back":
                if not (isinstance(entry, dict) and entry.get("id")):
                    return {"saved": False, "why": "no copy of the contact from before was kept"}
                if not any(str(a.get("id")) == str(entry["id"]) for a in st["contacts"]):
                    st["contacts"].append(dict(entry))
                    self._save_state()
                return {"saved": True, "id": entry["id"]}
            return {"saved": False, "removed": False, "why": f"the assistant's own contact list does not take {action}"}

    def _hide_list(self):
        """The senders the hide list hides by address (not by subject words)."""
        got = self.desk.sort.add_hide(list=True) or {}
        return {str(e.get("sender") or "").lower() for e in got.get("entries") or [] if not e.get("words")}

    def _hidden(self, key, channel, look, check=False):
        """On the hide list, or hidden by a rule in use; with check, also what sort.hide_check says of a message from it."""
        if key in look["hide"]:
            return True
        if key not in look["rules"]:
            got = self.desk.rules.find(sender=key, domain=key.rpartition("@")[2] if "@" in key else None, channel=channel) or {}
            look["rules"][key] = any((r.get("does") or {}).get("type") == "hide" for r in got.get("rules") or [])
        if look["rules"][key]:
            return True
        return check and "hide" in (self.desk.sort.hide_check(message={"channel": channel, "direction": "in", "from_key": key, "subject": ""}) or {})

    def _sent(self, since_s, after):
        """His sent mail newer than the marker, as index.list reads Sent (newest first)."""
        out, page = [], {"n": 500}
        while True:
            got = self.desk.index.list(folder="sent", date_from=int(since_s * 1000), page=page) or {}
            heads = got.get("headers") or []
            out += [h for h in heads if int(h.get("id") or 0) > after]
            if not got.get("next") or any(int(h.get("id") or 0) <= after for h in heads):
                return out
            page = {"n": 500, "before": got["next"]}

    def _add(self, st, key, name, channel, mid):
        where = "assistant"
        name = str(name or "").strip() or key
        ent = {"id": "a-" + hashlib.sha1(key.encode()).hexdigest()[:12], "name": name, "address": key if channel == "email" else None,
               "number": key if channel == "text" else None, "where": where, "book_contact_id": None, "from_message": mid,
               "added": dt.datetime.now().isoformat(timespec="seconds")}
        go = "assistant"
        try:
            go = str(self.desk.settings.get("contacts_go_to") or "assistant")
        except Exception:  # noqa: BLE001 - the setting not there yet: the start, only in the assistant
            pass
        if go.startswith("book:"):
            bid = go[5:]
            why = None
            if bid not in {b["id"] for b in self._writable()}:
                why = "that address book is gone or cannot be written"
            else:
                vc = "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:" + name + "\r\n" + ("EMAIL:" if channel == "email" else "TEL:") + key + "\r\nEND:VCARD\r\n"
                r = self.desk.gate.act(action={"type": "contact_add", "items": [name], "contact": {"vcard": vc, "book_id": bid}}, authority=PROGRAM) or {}
                if r.get("done"):
                    ent.update(where=go, book_contact_id=r.get("contact_id") or r.get("id"))
                else:
                    why = r.get("why") or "the address book did not take it"
            if why and bid not in st["said"]:
                st["said"].append(bid)
                self.desk.log.warning("contacts.fill: people added go only to the assistant: %s", why)
        if ent["where"] == "assistant":
            self.desk.gate.log(entry={"what": "contact_add", "items": [ent["id"]], "by": "program", "detail": {"part": "contacts.fill", "contact": ent},
                                      "undo": {"type": "contact_add", "where": "assistant", "contact_id": ent["id"]}})
        st["contacts"].append(ent)
        self._save_state()
        return {"id": ent["id"], "name": name, ("address" if channel == "email" else "number"): key, "where": ent["where"]}

    def _sweep(self, st, look):
        """Takes out each contact the assistant added that is now on the hide list or hidden by a rule in use; his own are never touched."""
        removed = []
        for a in list(st["contacts"]):
            key, channel = (a["address"], "email") if a.get("address") else (_num_key(a.get("number")), "text")
            if not key or not self._hidden(key, channel, look):
                continue
            if a.get("where") == "assistant":
                self.desk.gate.log(entry={"what": "contact_remove", "items": [a["id"]], "by": "program",
                                          "detail": {"part": "contacts.fill", "why": "hidden"}, "undo": {"type": "contact_remove", "where": "assistant", "kept": a}})
            else:
                bcid = a.get("book_contact_id")
                if not bcid:
                    continue
                r = self.desk.gate.act(action={"type": "contact_remove", "items": [bcid], "contact": {"id": bcid, "book_id": a["where"][5:]}},
                                       authority=PROGRAM) or {}
                if not r.get("done"):
                    self.desk.log.warning("contacts.fill: could not take out %s: %s", a["id"], r.get("why"))
                    continue
            st["contacts"].remove(a)
            removed.append({"id": a["id"], "why": "hidden"})
        if removed:
            self._save_state()
        return removed


def _facts(v):
    """audit2 cardFacts: name, emails, phone digits of one vCard."""
    lines = re.split(r"\r?\n", re.sub(r"\r?\n[ \t]", "", str(v or "")))      # not splitlines(): a card's line ends only there

    def val(n):
        return [x[x.rfind(":") + 1:].strip() for x in lines if re.match(r"^(?:[\w-]+\.)?" + n + r"[;:]", x, re.I)]
    return {"name": (val("FN") or [""])[0], "emails": [e.lower() for e in val("EMAIL")], "phones": [d for d in (_digits(t) for t in val("TEL")) if d]}
