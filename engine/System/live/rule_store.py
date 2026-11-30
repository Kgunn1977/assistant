r"""The one list of rules, in one file: every rule I follow, approved and learned, and the cards' lessons.

    <home>\personal\rules.json   {"seq", "next", "rules": {id: rule}, "cards": {card id: lesson}, "asks": [question]}

A rule's "kind" is "approved" (he wrote or approved it: filters.py reads and writes these, ids are numbers, every source)
or "learned" (lesson_rules.py reads and writes these, ids "r...", each with its "source", "all" for every source). A learned
rule made after the move is a guess ("guess": true) and is not used until he confirms it; one moved from the old files
counts as confirmed.

The move. The first time the list is read where the two old files are (personal\lesson_rules.json, the learned rules and the
cards' lessons; personal\filter_rules.json, the approved rules), every rule is moved into this list: the approved ones as
they are, then each learned one judged as a new rule is: the same words as a rule already on the list merge into it, and one
that pulls against a rule he approved is not kept but put to him as a question on a card (pass.py makes it: ask_cards()).
His hand edits and deletions are in the old files already, so they are kept as he left them. The two old files are then
left untouched under a dated name beside this list (lesson_rules 2026-11-30.json), so the update can be undone: put the old
version back and copy the two files back to their names. An old file found again at its name (the old version ran after an
undo) is the truth for its kind of rule: its rules are moved in again in place of the list's rules of that kind.

    read()              the list as it is on file (the move made first when it is due)
    write(got)          the whole list written (inside lock)
    lock                one writer at a time across every program and thread
    ask_cards(pass_id)  a question card for each conflict not yet asked; how many were made
"""
import os
import re

import common

STORE = os.path.join(common.PERSONAL, "rules.json")
OLD_LEARNED = os.path.join(common.PERSONAL, "lesson_rules.json")
OLD_APPROVED = os.path.join(common.PERSONAL, "filter_rules.json")
ALL = "all"
lock = common.FileLock(STORE)

SHOW_LESS = re.compile(r"\b(show less|less of|hide|never show|keep off)\b", re.I)
SHOW = re.compile(r"\b(always show|show)\b", re.I)


def _empty():
    return {"seq": 0, "next": 1, "rules": {}, "cards": {}, "asks": []}


def read():
    with lock:
        if os.path.exists(OLD_LEARNED) or os.path.exists(OLD_APPROVED) or not os.path.exists(STORE):
            _move()
        got = common.read_json(STORE, None)
    got = got if isinstance(got, dict) else _empty()
    for k, v in _empty().items():
        got.setdefault(k, v)
    if not isinstance(got["rules"], dict):
        got["rules"] = {}
    return got


def write(got):
    with lock:
        common.write_json(STORE, got)


def _same(text):
    return re.sub(r"[^a-z0-9 ]", "", " ".join(str(text or "").lower().split()))


def _way(text):
    """A learned rule's show-or-hide pull, where its words say one: show_less, always_show or None."""
    t = str(text or "")
    return "show_less" if SHOW_LESS.search(t) else "always_show" if SHOW.search(t) else None


def _against(text, approved):
    """The approved rule a learned rule's words pull against, or None (filters.contradictions: the same matter, one way
    show less and the other always show)."""
    import filters
    way = _way(text)
    if not way:
        return None
    me = {"text": text, "way": way, "on": True}
    return next((a for a in approved if a.get("on", True) and filters.contradictions([a, me])), None)


def _dated(path, day):
    base, ext = os.path.splitext(path)
    out, n = f"{base} {day}{ext}", 2
    while os.path.exists(out):
        out, n = f"{base} {day} ({n}){ext}", n + 1
    return out


def _move():
    """The old files' rules into the one list (see the top of this file). Writes the list first, then sets the old files
    aside, so a move cut short is made again from them."""
    has_l, has_a = os.path.exists(OLD_LEARNED), os.path.exists(OLD_APPROVED)
    now = common.read_json(STORE, None) if os.path.exists(STORE) else None
    now = now if isinstance(now, dict) and isinstance(now.get("rules"), dict) else _empty()
    if not has_l and not has_a:
        common.write_json(STORE, _empty())          # a new home: an empty list
        return
    learned_old = common.read_json(OLD_LEARNED, {}) if has_l else {}
    approved_old = common.read_json(OLD_APPROVED, {}) if has_a else {}
    learned_old = learned_old if isinstance(learned_old, dict) else {}
    approved_old = approved_old if isinstance(approved_old, dict) else {}
    got = _empty()
    if has_a:
        approved = [r for r in approved_old.get("rules") or [] if isinstance(r, dict) and r.get("text") and r.get("id") is not None]
        nxt = int(approved_old.get("next") or 1)
    else:
        approved = [r for r in now["rules"].values() if isinstance(r, dict) and r.get("kind") == "approved"]
        nxt = int(now.get("next") or 1)
    if has_l:
        got["seq"] = int(learned_old.get("seq") or 0)
        got["cards"] = learned_old.get("cards") if isinstance(learned_old.get("cards"), dict) else {}
        old_rules = learned_old.get("rules") if isinstance(learned_old.get("rules"), dict) else {}
    else:
        got.update(seq=int(now.get("seq") or 0), cards=now.get("cards") or {}, asks=now.get("asks") or [])
        old_rules = {k: r for k, r in now["rules"].items() if isinstance(r, dict) and r.get("kind") == "learned"}
    for r in approved:
        got["rules"][str(r["id"])] = dict(r, kind="approved", source=ALL)
    got["next"] = max([nxt] + [int(r["id"]) + 1 for r in approved if str(r["id"]).isdigit()])
    by_text = {_same(r["text"]): str(r["id"]) for r in approved}
    for rid, r in old_rules.items():
        if not isinstance(r, dict) or not r.get("rule"):
            continue
        r = dict(r, id=rid, kind="learned")
        if has_l:
            r.pop("guess", None)                    # learned before the move: counts as confirmed
        same = by_text.get(_same(r["rule"]))
        if same:                                    # a duplicate merges into the rule already on the list
            k = got["rules"][same]
            k.setdefault("merged", []).append(rid)
            if k.get("kind") == "learned":
                k["events"] = sorted((k.get("events") or []) + (r.get("events") or []), key=lambda e: e.get("n") or 0)
                if (k.get("source") or "email") != (r.get("source") or "email"):
                    k["source"] = ALL
            continue
        against = None if r.get("retired") else _against(r["rule"], approved)
        if against:                                 # pulls against a rule he approved: a question, not a rule
            got["asks"].append({"rule": r["rule"], "id": rid, "against": against["text"], "against_id": against["id"],
                                "asked": None, "made": common.now().isoformat(timespec="seconds")})
            continue
        got["rules"][rid] = r
        by_text[_same(r["rule"])] = rid
    common.write_json(STORE, got)
    day = common.now().strftime("%Y-%m-%d")
    for p in (OLD_LEARNED, OLD_APPROVED):
        if os.path.exists(p):
            os.replace(p, _dated(p, day))
    common.log_line(os.path.join(common.LOGS, "lessons.log"),
                    f"the rules moved into one list: {len(got['rules'])} rules, {len(got['asks'])} put as a question")


def ask_cards(pass_id):
    """A question card for each learned rule that pulled against one he approved, once."""
    with lock:
        got = read()
        todo = [a for a in got["asks"] if not a.get("asked")]
        if not todo:
            return 0
        import items
        for a in todo:
            items.upsert(f"live:rule-ask-{a['id']}", pass_id, kind="question", state="question", area="System",
                         title=f'Keep the rule "{a["rule"]}"?',
                         detail=(f'I had learned "{a["rule"]}" from your answers, but it pulls against a rule you approved: '
                                 f'"{a["against"]}". I kept yours and left mine out. Should I follow mine instead?'),
                         asks=[f'Follow "{a["rule"]}" instead of "{a["against"]}"?'],
                         why="Your rules moved into one list, and this learned rule pulls against one you approved.")
            a["asked"] = common.now().isoformat(timespec="seconds")
        write(got)
    return len(todo)
