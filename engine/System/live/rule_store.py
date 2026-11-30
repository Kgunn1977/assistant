r"""The one list of rules, in one file: every rule I follow, approved and learned, and the cards' lessons.

    <home>\personal\rules.json   {"seq", "next", "rules": {id: rule}, "cards": {card id: lesson}, "asks": [question]}

A rule's "kind" is "approved" (he wrote or approved it: filters.py reads and writes these, ids are numbers, every source)
or "learned" (lesson_rules.py reads and writes these, ids "r...", each with its "source", "all" for every source). A learned
rule made after the move is a guess ("guess": true) and is not used until he confirms it; one moved from the old files
counts as confirmed.

The move. The first time the list is read where the two old files are (personal\lesson_rules.json, the learned rules and the
cards' lessons; personal\filter_rules.json, the approved rules), every rule is moved into this list: the approved ones as
they are; a learned one with the same words as a rule already on the list merges into it, and every other learned one
joins the list and keeps acting from the moment of the move (he reviewed them: "let the rules keep acting"), marked
"judge_pending" until it is judged as any new rule is (judge_moved(), rule_judge.py, one model run each), by the update
itself (setup_steps.judge_moved_rules) once the new version is laid down: a duplicate merges into the rule it repeats, a
conflict with a rule he approved takes it out and puts it to him as a question on a card (ask_cards()). A judging that
fails never fails the update; it leaves the rule acting and marked, and the next check judges it before any mail.
His hand edits and deletions are in the old files already, so they are kept as he left them. The two old files are then
left untouched under a dated name beside this list (lesson_rules 2026-11-30.json), so the update can be undone: put the old
version back and copy the two files back to their names. An old file found again at its name (the old version ran after an
undo) is the truth for its kind of rule: its rules are moved in again in place of the list's rules of that kind.

    read()              the list as it is on file (the move made first when it is due)
    write(got)          the whole list written (inside lock)
    lock                one writer at a time across every program and thread
    judge_moved()       the moved learned rules judged against the list (one model run each); how many were settled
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
        if has_l and not r.get("retired"):          # acting now; judged against the list at the next check
            r["judge_pending"] = True
        got["rules"][rid] = r
        by_text[_same(r["rule"])] = rid
    common.write_json(STORE, got)
    day = common.now().strftime("%Y-%m-%d")
    for p in (OLD_LEARNED, OLD_APPROVED):
        if os.path.exists(p):
            os.replace(p, _dated(p, day))
    common.log_line(os.path.join(common.LOGS, "lessons.log"),
                    f"the rules moved into one list: {len(got['rules'])} rules, "
                    f"{sum(1 for r in got['rules'].values() if r.get('judge_pending'))} to be judged")


def judge_moved():
    """Each learned rule moved in by an update, judged against the rest of the list (rule_judge.judge, outside the lock so
    no one waits on a model run): kept as it is, merged into the rule it repeats, or, when it pulls against a rule he
    approved, taken out and put to him as a question. A failed judging leaves it acting and marked. Returns how many."""
    import rule_judge
    n = 0
    for rid, r in list(read()["rules"].items()):
        if not r.get("judge_pending"):
            continue
        j = rule_judge.judge(r.get("rule") or "", r.get("source") or "email", skip=[rid])
        if j["verdict"] == "failed":
            continue
        with lock:
            got = read()
            held = got["rules"].get(rid)
            if not held or not held.get("judge_pending"):
                continue
            held.pop("judge_pending", None)
            k = got["rules"].get(j["rule"]) if j["rule"] else None
            if j["verdict"] == "duplicate" and k:
                got["rules"].pop(rid)
                k.setdefault("merged", []).append(rid)
                if k.get("kind") == "learned":
                    k["events"] = sorted((k.get("events") or []) + (held.get("events") or []), key=lambda e: e.get("n") or 0)
                    if (k.get("source") or "email") != (held.get("source") or "email"):
                        k["source"] = ALL
            elif j["verdict"] == "conflict" and k and k.get("kind") == "approved":
                got["rules"].pop(rid)
                got["asks"].append({"rule": held["rule"], "id": rid, "against": j["text"], "against_id": j["rule"],
                                    "asked": None, "made": common.now().isoformat(timespec="seconds")})
            write(got)
        n += 1
    return n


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
