r"""Lessons: the rules learned from the owner's answers on cards, each with a weight (Kevin, 2026-11-27, "What a lesson is").

"It's the rules that are the learning." Every answer on a card is turned into its reason, kept as a rule about a kind of
matter (never about one sender), one line: "When [kind of situation], [do this], because [his reason], unless [exception]"
(Kevin, 2026-11-27, "Build in the research": Rule writing research.md). Each rule keeps its up and down counts apart and the
date it was last used. How a rule is worded lives in prompts\lesson.md; the weight arithmetic lives in weight() and its
constants.

How an answer moves the rules: one small change to one rule, never a rewrite of the list, tried in this order:
- UP or DOWN first. The card says which rules it followed (`rules_used`, written by the thinking step). He did what such a
  rule offered: UP, no AI run. A rule was the card's recommendation and he did something else: DOWN, and the card asks him
  what is different this time.
- Otherwise one small AI run (prompts\lesson.md) picks UP, DOWN, EDIT (narrow it or add an exception), MERGE (two rules that
  say the same thing become one), ADD (only when nothing similar fits) or REMOVE (only when his own words say a rule is
  wrong). It finds the reason by comparing this answer with an earlier opposite answer on a similar matter where one exists
  (from rule_book.jsonl). On a press with no words it works out the likeliest reason from the message and the choice
  pressed, applies it, and shows that guess on the card for him to correct; it asks him one short why only when no sensible
  reason can be worked out, and makes no rule and asks nothing when the answer is plainly a one-off. A reason he typed shows
  on the card as his own, never as a guess.
- An answer that goes against a rule's action is counted against that rule (-1), whatever is then done to its wording: an
  EDIT or MERGE that adds an exception for it still counts it as a contradiction. On a card that offered or recommended a
  rule, doing something else counts against it first (a press against the recommendation at once; otherwise as the reason
  step judges it, "went_against", even when his words never name the rule; putting a matter off is not going against it);
  only then is the wording refined or a new rule considered. A press with no words against an offered rule is asked what
  is different, as a press against a recommendation is; it is never refined from a guess.
- Typed words that could mean more than one rule or matter ("do it like last time" when earlier answers went different
  ways, "the other one" when more than one choice fits) are asked which he means (CLARIFY), and nothing is counted for or
  against any rule until he says; his answer is then read with his first words. He is asked that once only.
- Typed words are the reason, never asked why afterwards; a reason about this one occasion or sender makes no rule and asks
  nothing. Words that go against a rule and give no reason are asked what is different; a reply to that is never asked again.
  "took_recommendation" only when he did exactly what was recommended.
- A newer answer on the card replaces a reason step still running on the older one, whose result (an old why) is dropped.
- The check: an ADD, EDIT or MERGE is replayed against his earlier answers (rule_book.jsonl, a second small AI run) and kept
  only when it agrees, net of the answers it goes against, with at least as many as the old version did (for an ADD the
  old version is no rule, so it must agree with at least as many as it goes against). A change that fails is not saved, and
  the card says so.
- His answer to "what is different" edits the rule to carry the exception; a second rule is written only when his reply is
  about a different kind of matter. The DOWN stays: his answer went against the rule's action.

Weights (approved by Kevin 2026-11-27): a rule's weight is the sum of its events, each +1 (UP) or -1 (DOWN) times what the
answer was worth (WORTH: a typed reason or corrected guess 3, choosing something I did not suggest 2, pressing my own
recommendation 1), the newest event counting in full and each older one a little less (RECENT, by order of his answers,
never by the clock: nothing fades with time). A rule made from one answer is held at NEW_RULE_MOST, below the line, so it
is only offered as a choice; below RECOMMEND_AT the rule's action is offered as a choice; from RECOMMEND_AT it is the
recommendation; from DO_AT it may be done for him, only where he raised the learning level (levels.act). A rule whose
weight falls to 0 or below is retired: kept in the list, marked retired, and not used (it comes back only if a taken-back
answer lifts it above 0). A narrower rule beats a general one; otherwise the heavier wins. His edit in Settings is final
for the wording only; it changes no weight and is not checked.

Each message source keeps its own rules (fix list 24, spec 6.6: "Every message source has it's own rule book. Email, text,
slack in my case."; his answer 3a: a rule made on an email covers email only). A rule records the source of the card it was
learned on ("source": email, text, or another source's kind); a card's answer is read only against rules of its own
source, so the same lesson on a text card makes a separate text rule. A rule made before sources were kept is an email rule.

The plain log of presses (rule_book.jsonl) is kept only as the record rules are checked against; this file is the learning.

    STORE                         the one list of rules (rule_store.py), whose learned rules and cards' lessons this file
                                  keeps: {"seq", "rules": {id: rule}, "cards": {card id: lesson}} as _load() gives them. A
                                  rule made here is a guess ("guess": true) and is not used until he confirms it.
    weight(rule), use(rule)       the rule's weight; "recommend", "offer" or "none"
    counts(rule), strength(rule)  (up, down); "4 up, 1 down"
    for_thinking(), may_apply()   the rules the thinking step is given, and which could apply to one matter
    clean_used(raw, choices)      the card writer's `rules_used`, checked, with each rule's use as it was then
    after_answer(before, ...)     an answer on a card: confirm, contradict, or queue the reason step; never raises
    run_pending(limit)            the reason step for answers still waiting (the pass's safety net)
    answer(rec)                   his words on a card's lesson: why, what is different, a correction, Don't learn from this,
                                  or Discuss (talking the rule's wording over; only Use this wording rewords it, in place)
    on_card(it)                   the card's lesson as the page draws it, or None
    for_settings(), act(rec)      the learned rules for the Rule book (rule_list.py): each as a sentence with its strength; Edit and Delete
    backs(it, pick)               True when a rule heavy enough to act on backs this card's pick (levels.act)
"""
import json
import os
import re
import threading
import uuid

import common

import rule_store  # noqa: E402

STORE = rule_store.STORE
WORTH = {"typed": 3.0, "corrected": 3.0, "press": 2.0, "took_recommendation": 1.0}
RECENT, RECENT_FLOOR = 0.1, 0.5         # each older event counts 0.1 less than the one after it, never under half
NEW_RULE_MOST = 1.0                     # a rule made from one answer weighs at most this: offered, not recommended
RECOMMEND_AT = 2.0
DO_AT = 6.0
RULE_MIN, RULE_MAX = 12, 300
THINK_MOST = 80                         # rules the thinking step is given, heaviest first
PAST_MOST = 24                          # earlier answers the reason step compares with and the check replays
MODEL = "sonnet"
RUN_SECONDS = 180
WORKING_MINUTES = 10                    # a reason step claimed this long ago and not finished is tried again
DECISIONS = ("done", "drop", "not_needed", "approve", "got_it", "wait_longer", "no", "always_show", "keep_showing")
SOURCE_DEFAULT = "email"
TEXT_KINDS = ("sms", "mms", "rcs", "text", "texts", "imessage")
SOURCE_BOOKS = {"email": "Email", "text": "Texts"}      # a source's name in Settings; another source is named by its kind
CARD_PRESS = "card"    # his Card press on a message of any channel I made no card for (mail_card.py): this kind of message gets a card
CARD_DID = ("Pressed Card on this {WHAT}: {OWNER} made a card for a {WHAT} I had kept off the page (I made no card for "
            "it), so this kind of {WHAT} should get a card")
_lock = rule_store.lock     # the list's load and save, one at a time across every program and thread


def _now():
    return common.now().isoformat(timespec="seconds")


def _replaying():
    return os.environ.get("ASSISTANT_REPLAY") == "1"


def _log(text):
    common.log_line(os.path.join(common.LOGS, "lessons.log"), text)


def _err(text):
    common.log_line(os.path.join(common.LOGS, "errors.log"), f"lessons: {text}")


def _load():
    """The learned rules of the one list, with the cards' lessons and the event counter."""
    got = rule_store.read()
    got["rules"] = {k: r for k, r in got["rules"].items() if isinstance(r, dict) and r.get("kind") == "learned"}
    got["cards"] = got.get("cards") if isinstance(got.get("cards"), dict) else {}
    return got


def _save(got):
    """The learned rules, cards and counter written back into the one list; its approved rules and the rest as on file."""
    with _lock:
        disk = rule_store.read()
        keep = {k: r for k, r in disk["rules"].items() if isinstance(r, dict) and r.get("kind") != "learned"}
        keep.update({k: dict(r, kind="learned") for k, r in got["rules"].items()})
        disk.update(rules=keep, cards=got.get("cards") or {}, seq=int(got.get("seq") or 0))
        rule_store.write(disk)


def _one(text):
    return " ".join(str(text or "").split())


# --- weights ------------------------------------------------------------------------------------------------------------
def weight(rule):
    """The sum of the rule's events, newest first at full worth, each older one RECENT less (by order, never by date)."""
    evs = sorted((e for e in (rule or {}).get("events") or [] if isinstance(e, dict)), key=lambda e: e.get("n") or 0, reverse=True)
    w = 0.0
    for i, e in enumerate(evs):
        w += (1 if e.get("sign", 1) > 0 else -1) * WORTH.get(e.get("how"), WORTH["press"]) * max(RECENT_FLOOR, 1 - RECENT * i)
    if len(evs) == 1:
        w = min(w, NEW_RULE_MOST)       # one answer makes a rule only a choice; the second makes it the recommendation
    return round(w, 1)


def retired(rule):
    return bool((rule or {}).get("retired"))


def use(rule):
    w = weight(rule)
    if retired(rule) or (rule or {}).get("guess"):     # a guess is not used until he confirms it
        return "none"
    return "recommend" if w >= RECOMMEND_AT else "offer" if w > 0 else "none"


def counts(rule):
    """(up, down): how many of his answers went with the rule and against it, kept apart."""
    evs = [e for e in (rule or {}).get("events") or [] if isinstance(e, dict)]
    up = sum(1 for e in evs if e.get("sign", 1) > 0)
    return up, len(evs) - up


def strength(rule):
    """His answers on the rule in plain words: "4 up, 1 down"."""
    up, down = counts(rule)
    return f"{up} up, {down} down" if up or down else "no answers yet"


def _settle(r):
    """A rule whose weight fell to 0 or below is retired (kept in the list, not used); one lifted above 0 again by a taken-back
    answer comes back. A rule merged into another or stopped by his words stays retired."""
    if r.get("retired_why") not in (None, "weight"):
        return
    if r.get("events") and weight(r) <= 0:
        if not r.get("retired"):
            r.update(retired=_now(), retired_why="weight")
    elif r.get("retired"):
        r.update(retired=None, retired_why=None)


def _use_words(rule):
    w, u = weight(rule), use(rule)
    if retired(rule):
        if rule.get("retired_why") == "merged":
            return "I don't use it now: I joined it with a rule that says the same thing."
        if rule.get("retired_why") == "his words":
            return "I don't use it now: you told me it was wrong."
        return "I don't use it now: you've gone against it more than with it."
    if u == "none":
        return "I don't use it now: you've gone against it more than with it."
    if u == "offer":
        return f"I offer it as a choice. At weight {RECOMMEND_AT:g} I recommend it."
    if w >= DO_AT:
        return "I recommend it, and I may do it for you where you raised the learning level."
    return "I recommend it on cards it fits."


def _event(got, rid, sign, how, card, why=""):
    r = got["rules"].get(rid)
    if not r:
        return False
    got["seq"] = int(got.get("seq") or 0) + 1
    r.setdefault("events", []).append({"n": got["seq"], "at": _now(), "card": card, "sign": 1 if sign > 0 else -1,
                                       "how": how if how in WORTH else "press", "why": _one(why)[:200]})
    r["last_used"] = _now()
    _settle(r)
    return True


def _take_back(got, card, rid=None, sign=None):
    """This card's events come off (on every rule, or on rid only; sign: only those). Rules left with no events and made from
    this card alone go too. Returns how many events came off."""
    n = 0
    for k in list(got["rules"]):
        r = got["rules"][k]
        if rid and k != rid:
            continue
        keep = [e for e in r.get("events") or [] if not (e.get("card") == card and (sign is None or e.get("sign") == sign))]
        n += len(r.get("events") or []) - len(keep)
        r["events"] = keep
        if not keep and r.get("made_from") == card and not r.get("edited"):
            _drop_rule(got, k)
        else:
            _settle(r)
    return n


def _drop_rule(got, rid):
    got["rules"].pop(rid, None)
    for r in got["rules"].values():
        if r.get("narrower_than") == rid:
            r["narrower_than"] = None


def _same_text(got, text, src=None):
    t = re.sub(r"[^a-z0-9 ]", "", _one(text).lower())
    return next((k for k, r in got["rules"].items()
                 if not retired(r) and (src is None or covers(r, src))
                 and re.sub(r"[^a-z0-9 ]", "", _one(r.get("rule")).lower()) == t), None)


def _words(raw):
    out = []
    for w in raw if isinstance(raw, list) else []:
        w = _one(w).lower()
        if 3 <= len(w) <= 30 and w not in out:
            out.append(w)
    return out[:10]


def _new_rule(got, text, words, section, card, narrower_than=None, source=SOURCE_DEFAULT):
    same = _same_text(got, text, source)
    if same:
        return same
    rid = "r" + uuid.uuid4().hex[:8]
    got["rules"][rid] = {"id": rid, "rule": _one(text)[:RULE_MAX], "words": _words(words), "section": section,
                         "narrower_than": narrower_than if narrower_than in got["rules"] else None,
                         "made": _now(), "made_from": card, "events": [], "source": source_word(source), "guess": True}
    return rid


# --- one rule book per message source (fix list 24, spec 6.6; his answer 3a: a rule made on an email covers email only) --
def source_word(raw):
    """A message source as the rules keep it: "email", "text", or another source's own kind ("slack")."""
    c = re.sub(r"[^a-z0-9_-]", "", str(raw or "").strip().lower())
    if c in ("", "mail", "email", "e-mail", "gmail", "imap"):
        return SOURCE_DEFAULT
    return "text" if c in TEXT_KINDS else c[:30]


def covers(rule, src):
    """Is the rule for this source: its own, or every source."""
    return source(rule) in (source_word(src), rule_store.ALL)


def source(rule):
    """The source a rule was learned from; a rule made before sources were kept is an email rule."""
    return source_word((rule or {}).get("source"))


def source_of(it):
    """The message source a card came from: its key ("mail:", "sms:" ...), its channel, else its messages' channel in the
    database (the newest one that came in); email when none says."""
    it = it if isinstance(it, dict) else {}
    key = str(it.get("source_key") or "")
    key = key[5:] if key.startswith("task:") else key
    head = key.split(":", 1)[0].lower() if ":" in key else ""
    if head in ("mail", "email") or head in TEXT_KINDS or head == "phone":
        return "text" if head in TEXT_KINDS or head == "phone" else SOURCE_DEFAULT
    if it.get("channel"):
        return source_word(it.get("channel"))
    ids = [int(m) for m in (it.get("source_messages") or [])[:25] if str(m).isdigit()]
    if ids:
        try:
            import db
            row = db.query(f"SELECT channel FROM messages WHERE id IN ({','.join('?' for _ in ids)}) "
                           "ORDER BY direction = 'in' DESC, ts DESC LIMIT 1", tuple(ids))
            if row:
                return source_word(row[0][0])
        except Exception as e:  # noqa: BLE001
            _err(f"source of card: {type(e).__name__}: {e}")
    return SOURCE_DEFAULT


# --- what the thinking step is given -----------------------------------------------------------------------------------
def for_thinking(src=None):
    """The rules in use, heaviest first: [{"id", "rule", "weight", "use", "narrower_than", "source"}]; only one source's rules
    when src is given (each source keeps its own rules)."""
    try:
        got = _load()
    except Exception as e:  # noqa: BLE001
        _err(f"read: {type(e).__name__}: {e}")
        return []
    out = []
    for r in got["rules"].values():
        u = use(r)
        if u == "none" or (src is not None and not covers(r, src)):
            continue
        out.append({"id": r["id"], "rule": r.get("rule"), "weight": weight(r), "use": u,
                    "narrower_than": r.get("narrower_than"), "source": source(r)})
    out.sort(key=lambda x: -x["weight"])
    return out[:THINK_MOST]


def may_apply(text, section=None, rules=None, src=None):
    """The ids of rules in use that could apply to one matter: the same kind of work (section), or one of the rule's own
    words in what the matter says; only rules of the matter's own source when src is given. A quick look only; the
    thinking step judges the rest from the whole list."""
    low = " " + re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()) + " "
    try:
        got = _load()["rules"]
    except Exception:  # noqa: BLE001
        return []
    ids = {r["id"] for r in (rules if rules is not None else for_thinking())}
    out = []
    for rid in ids:
        r = got.get(rid) or {}
        if src is not None and not covers(r, src):
            continue
        if (section and r.get("section") == section) or any(f" {w} " in low for w in r.get("words") or []):
            out.append(rid)
    return sorted(out)


def clean_used(raw, choices=None):
    """The card writer's `rules_used`: [{"rule", "choice"|"press", "use"}] for rules that exist, each with its use as it was
    when the card was written. A choice must be one of the card's own, word for word (case aside)."""
    if not isinstance(raw, list):
        return []
    with _lock:
        store = _load()
        got = store["rules"]
        have = {_one(c.get("text") if isinstance(c, dict) else c).lower() for c in choices or []}
        out = []
        for u in raw[:6]:
            if not isinstance(u, dict) or u.get("rule") not in got or retired(got[u["rule"]]):
                continue
            e = {"rule": u["rule"], "use": use(got[u["rule"]])}
            if u.get("choice") and _one(u["choice"]).lower() in have:
                e["choice"] = _one(u["choice"])
            elif u.get("press") in DECISIONS + ("later",):
                e["press"] = u["press"]
            else:
                continue
            out.append(e)
            got[u["rule"]]["last_used"] = _now()       # a card followed it: the date Settings shows as last used
        if out and not _replaying():
            _save(store)
    return out


def _used_of(it):
    ex = (it or {}).get("extra")
    if isinstance(ex, str):
        try:
            ex = json.loads(ex)
        except ValueError:
            ex = None
    ex = ex if isinstance(ex, dict) else {}
    u = (it or {}).get("rules_used") or ex.get("rules_used")
    return [x for x in u if isinstance(x, dict)] if isinstance(u, list) else []


def backs(it, pick):
    """True when a rule the card followed as its recommendation is heavy enough to act on (DO_AT) and says this pick."""
    try:
        got = _load()["rules"]
        for u in _used_of(it):
            r = got.get(u.get("rule"))
            if r and not retired(r) and weight(r) >= DO_AT and u.get("press") and (pick or {}).get("press") == u["press"]:
                return True
    except Exception as e:  # noqa: BLE001
        _err(f"backs: {type(e).__name__}: {e}")
    return False


# --- an answer on a card -----------------------------------------------------------------------------------------------
def _skip(it):
    import picks
    key = str((it or {}).get("source_key") or "")
    if not it or key.startswith(picks.PROGRAM_CARDS) or it.get("rsi") or it.get("rule"):
        return True
    try:
        import mods
        if mods.owns(it):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _label(did, src=None):
    import picks
    if did.get("do") == "press" and did.get("press") == CARD_PRESS:     # named by the card's own source: email, text, a channel's message
        s = source_word(src)
        what = s if s in ("email", "text") else f"{common.channel_word(s)} message"
        return CARD_DID.replace("{OWNER}", common.owner()).replace("{WHAT}", what)
    if did.get("do") == "words":
        return did.get("words") or ""
    return picks._habit_label(did) or did.get("press") or ""


def _choices(it):
    ex = it.get("extra") if isinstance(it.get("extra"), dict) else {}
    return it.get("choices") or ex.get("choices") or []


def _facts(it):
    """What the reason step reads about the card."""
    ch = []
    for c in _choices(it):
        if isinstance(c, dict):
            ch.append({"text": c.get("text") or c.get("label"), "recommended": bool(c.get("recommended"))})
        else:
            ch.append({"text": str(c), "recommended": False})
    return {k: v for k, v in {"title": it.get("title"), "header": it.get("header") or it.get("short_header"),
                              "why": it.get("why"), "detail": _one(it.get("detail"))[:1500], "area": it.get("area"),
                              "kind": it.get("kind"), "recommended": it.get("recommended"),
                              "asks": list(it.get("asks") or [])[:3], "choices": ch}.items() if v}


def _sender_words(it):
    """The sender's own names, which a rule must never be keyed to."""
    who = it.get("sender") if isinstance(it.get("sender"), dict) else {}
    raw = " ".join(re.sub(r"^[a-z]+:", "", str(x or "").strip())        # a key's channel ("email:") is not the sender's name
                   for x in (it.get("source_who"), who.get("name"), who.get("address"), who.get("key")))
    out = set()
    for w in re.split(r"[^A-Za-z]+", raw):
        if len(w) >= 3 and w.lower() not in ("com", "net", "org", "mail", "gmail", "yahoo", "outlook", "hotmail", "info", "the", "and"):
            out.add(w.lower())
    return out


def _matches(u, did):
    if u.get("choice") and did.get("do") == "choice":
        return _one(did.get("text")).lower() == u["choice"].lower()
    if u.get("press") and did.get("do") == "press":
        return did.get("press") == u["press"]
    return False


def after_answer(before, press_name, choice="-", words="", pick=None, took=False):
    """His answer on one card: the rules it bears on are confirmed or contradicted at once where the card says which rules it
    followed; otherwise the reason step is queued and started. Never raises; a replay day does nothing."""
    try:
        if _replaying() or _skip(before):
            return None
        import picks
        import items
        if press_name == "choice":      # a button's words, without the mark the page puts on the recommended one
            choice = str(choice or "").replace(items.RECOMMENDED_MARK, "")
            words = str(words or "").replace(items.RECOMMENDED_MARK, "")
        did = picks.did_of(press_name, choice, words)
        if did.get("do") == "press" and did.get("press") not in DECISIONS + (CARD_PRESS,):
            return None
        if did.get("do") == "words" and not did.get("words"):
            return None
        import rule_book
        cid = str(before.get("id") or "")
        rec_text = next((_one(c.get("text")) for c in _choices(before) if isinstance(c, dict) and c.get("recommended")), "")
        if did.get("do") == "choice" and rec_text:     # exactly the recommended choice, word for word
            suggested = _one(did.get("text")).lower() == rec_text.lower()
        else:
            suggested = did.get("do") != "words" and picks.outcome(pick, did) == "matched"     # what he did, not the button's flag
        how = "typed" if did.get("do") == "words" else "took_recommendation" if suggested else "press"
        against_how = "press" if how == "took_recommendation" else how     # going against a rule is never taking my recommendation
        src = source_of(before)       # each source keeps its own rules: a rule of another source is never moved here
        with _lock:
            got = _load()
            used = [u for u in _used_of(before) if u.get("rule") in got["rules"] and covers(got["rules"][u["rule"]], src)]
            hit = [u for u in used if u["rule"] in got["rules"] and _matches(u, did)]
            if hit and did.get("do") != "words":
                for u in hit:
                    _event(got, u["rule"], 1, how, cid)
                got["cards"][cid] = {"state": "counted", "rule": hit[0]["rule"], "at": _now(), "did": _label(did, src)}
                _save(got)
                _log(f"{cid}: counted toward {', '.join(u['rule'] for u in hit)} ({how})")
                return "counted"
            against = next((u for u in used if u.get("use") == "recommend" and u["rule"] in got["rules"]), None)
            if against and did.get("do") != "words":
                _event(got, against["rule"], -1, against_how, cid)
                # the card as the reason step reads it, as for any other answer: his reply to "what is different" is read
                # against this card, the rule it recommended and his earlier answers like it, never against an empty card
                got["cards"][cid] = dict(_context(before, did, how, suggested, src), state="ask_different", rule=against["rule"],
                                         offered=[{"rule": against["rule"], "does": against.get("choice") or against.get("press")}],
                                         counted_against=[against["rule"]])
                _save(got)
                _log(f"{cid}: went against {against['rule']} ({against_how}); asking what is different")
                return "ask_different"
            # a rule the card only offered: the reason step says whether what he did went against it (putting a matter off
            # does not), and it is counted against first
            offered = [u for u in used if u["rule"] in got["rules"] and not retired(got["rules"][u["rule"]])]
            counted = []
            got["cards"][cid] = dict(_context(before, did, how, suggested, src), state="pending",
                                     offered=[{"rule": u["rule"], "does": u.get("choice") or u.get("press")} for u in offered],
                                     counted_against=counted)
            _save(got)
        _start(cid)
        return "pending"
    except Exception as e:  # noqa: BLE001
        _err(f"after answer: {type(e).__name__}: {e}")
        return None


def _context(before, did, how, suggested, src):
    """What a card's waiting lesson keeps about the card and his answer, for the reason step."""
    import rule_book
    return {"at": _now(), "did": _label(did, src), "how": how, "suggested": suggested, "facts": _facts(before),
            "section": rule_book.section(before), "avoid": sorted(_sender_words(before)),
            "words": did.get("words") if did.get("do") == "words" else None, "typed": did.get("do") == "words",
            "card_press": did.get("press") == CARD_PRESS, "source": src}


def _start(cid):
    t = threading.Thread(target=_run_safe, args=(cid,), name=f"lesson-{cid}", daemon=True)
    t.start()
    return t


def _run_safe(cid):
    """The reason step started by his answer, then its guess or question on the page at once, with no wait for the next
    check. A step another worker had claimed shows nothing here: that worker shows its own."""
    try:
        line = _reason(cid)
    except Exception as e:  # noqa: BLE001
        _err(f"reason {cid}: {type(e).__name__}: {e}")
        return
    try:
        with _lock:
            c = _load()["cards"].get(cid) or {}
        if line is None and c.get("state") in ("pending", "working"):
            return          # not this thread's to finish (claimed elsewhere, or a newer answer took over)
        _show_now(cid, line)
    except Exception as e:  # noqa: BLE001
        _err(f"show {cid}: {type(e).__name__}: {e}")


_showing = threading.Lock()     # one lesson at a time is put on the page from this program
PAGE_WAIT = 90                  # seconds to wait for a page refresh already running (a check's) to finish first


def _show_now(cid, line):
    """The card as it reads now, with its lesson, on the page: the line in its history (once), the card in Live\\items.json,
    and the page refreshed the way a check ends (live_page/publish.py). Hidden, never a window. True when the page has it."""
    import subprocess
    import sys
    import time
    with _showing:
        if line:
            _refresh(cid, line)
        else:       # nothing to say in the history (nothing learned): the card still drops its "working" line
            import answers
            import card
            snap = common.read_json(common.ITEMS_JSON, {}) or {}
            it = next((i for i in snap.get("items") or [] if i.get("id") == cid), None)
            if it is None:
                return False
            answers._patch_snapshot([card.fill(dict(it))])
        if not os.path.exists(common.PUBLISH) or os.environ.get("ASSISTANT_PAGE_LATER"):
            return False
        end = time.time() + PAGE_WAIT
        while True:     # a refresh already running may have read the cards before this one changed: run after it
            try:
                code = subprocess.run([sys.executable, common.PUBLISH], capture_output=True, timeout=PAGE_WAIT,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
            except (OSError, subprocess.TimeoutExpired) as e:
                _err(f"show {cid} on the page: {type(e).__name__}")
                return False
            if code != 3 or time.time() > end:
                break
            time.sleep(2)
        if code:
            _err(f"show {cid} on the page: page refresh exit {code}")
        else:
            _log(f"{cid}: lesson shown on the page")
        return code == 0


def _claim(cid):
    """The card's waiting lesson, marked as being worked on, or None when there is none or another worker has it."""
    import datetime as dt
    with _lock:
        got = _load()
        c = got["cards"].get(cid)
        if not c or c.get("state") != "pending":
            return None
        w = c.get("working")
        if w:
            try:
                if common.now() - dt.datetime.fromisoformat(w) < dt.timedelta(minutes=WORKING_MINUTES):
                    return None
            except (TypeError, ValueError):
                pass
        c["working"] = _now()
        _save(got)
        return dict(c)


HISTORY_LINES = 10     # the newest lesson lines kept on a card's lesson, for the page to know them (on_card "lines")


def _said_in_history(cid, line):
    """Note a line this lesson put in the card's history: the page then leaves it off the card's face while the lesson box
    says the same rule, so the rule is shown once."""
    line = str(line or "").strip()
    if not line or line.startswith("Not done"):
        return
    try:
        with _lock:
            got = _load()
            c = got["cards"].get(cid)
            if not c:
                return
            had = [x for x in c.get("lines") or [] if x != line]
            c["lines"] = (had + [line])[-HISTORY_LINES:]
            _save(got)
    except Exception as e:  # noqa: BLE001
        _err(f"lines {cid}: {type(e).__name__}: {e}")


def _refresh(cid, line):
    """The card shows its lesson at once: a line in its history, landed the way every answer is. A line the card's history
    already ends with (shown by the step his answer started, then tried again by a check) is not added a second time."""
    _said_in_history(cid, line)
    try:
        import answers
        snap = common.read_json(common.ITEMS_JSON, {}) or {}
        it = next((i for i in snap.get("items") or [] if i.get("id") == cid), None) or {}
        if str(it.get("assistant_did") or "").split("\n")[-1].strip() == str(line).strip():
            return
        answers._land(answers._set(cid, did=line))
    except Exception as e:  # noqa: BLE001
        _err(f"refresh {cid}: {type(e).__name__}: {e}")


PROMPT_FILE = os.path.join(common.PROMPTS, "lesson.md")     # the rule wording and the choice of change, in one file
SPLIT = "=== WHAT IS DIFFERENT ==="
CHECK_SPLIT = "=== CHECK ==="
DISCUSS_SPLIT = "=== DISCUSS ==="
OPS = {"UP": "same", "DOWN": "against", "EDIT": "refine", "MERGE": "merge", "ADD": "new", "REMOVE": "remove",
       "ASK": "ask", "CLARIFY": "clarify", "NONE": "none"}
_STOP = {"this", "that", "with", "from", "your", "have", "will", "about", "they", "them", "their", "what", "when", "there",
         "would", "could", "should", "were", "been", "into", "just", "only", "also", "more", "some", "here"}


def _prompts():
    """(the reason prompt, the "what is different" part, the check prompt) from prompts/lesson.md, below its header line."""
    with open(PROMPT_FILE, encoding="utf-8") as f:
        text = f.read().split("\n---\n", 1)[1]
    rest, _, check = text.partition(CHECK_SPLIT)
    check = check.partition(DISCUSS_SPLIT)[0]
    main, _, diff = rest.partition(SPLIT)
    return main.strip() + "\n", diff.strip() + "\n", check.strip() + "\n"


def _discuss_prompt():
    """The Discuss run's prompt: the part of prompts/lesson.md after "=== DISCUSS ===" (talking a saved rule's wording over)."""
    with open(PROMPT_FILE, encoding="utf-8") as f:
        return f.read().split("\n---\n", 1)[1].partition(DISCUSS_SPLIT)[2].strip() + "\n"


def _fill(text, slots):
    for k, v in slots.items():
        text = text.replace("{" + k + "}", str(v))
    return text


def _sig(text):
    return {w for w in re.split(r"[^a-z]+", str(text or "").lower()) if len(w) >= 4 and w not in _STOP}


def _row_did(r):
    """What he did on an earlier card, in words, from its rule book row."""
    import picks
    did = r.get("did") if isinstance(r.get("did"), dict) else None
    if did is None:
        did = picks.did_of(r.get("press") or "", r.get("choice") or "-", "")
    try:
        return _one(_label(did, r.get("source") or r.get("channel")))[:160]
    except Exception:  # noqa: BLE001
        return _one(r.get("choice") if r.get("choice") not in (None, "-") else r.get("press"))[:160]


def _past(cid, section, facts, most=PAST_MOST):
    """His earlier answers on the matters most like this card, from the rule book (rule_book.jsonl): one per card, never this
    card, the same kind of work and the most words in common first, then the newest. [{"card", "what", "kind", "did", "at"}]."""
    import rule_book
    got = _load()
    seen = {}
    for r in rule_book.rows():          # newest first
        card = str(r.get("card") or "")
        if not card or card == cid or card in seen:
            continue
        did = _row_did(r)
        if not did:
            continue
        title = ((got["cards"].get(card) or {}).get("facts") or {}).get("title")
        seen[card] = {"card": card, "section": r.get("section"), "kind": r.get("card_kind") or r.get("card_area"),
                      "what": _one(title or (r.get("seen") or {}).get("what"))[:160], "did": did,
                      "at": str(r.get("at") or "")[:10]}
    mine = _sig(" ".join(str((facts or {}).get(k) or "") for k in ("title", "header", "why", "detail")))
    rows = list(seen.values())
    rows.sort(key=lambda p: (p["section"] != section, -len(mine & _sig(p["what"]))))     # stable: newest first within ties
    return [{k: v for k, v in p.items() if k != "section"} for p in rows[:most]]


def _call(prompt, step):
    """One AI run. Returns (the reply as a dict or None, why not)."""
    import ai_steps
    res = ai_steps._call(prompt, MODEL, RUN_SECONDS, tools="")
    out, why = None, ""
    if res.ok:
        m = re.search(r"\{.*\}", res.text or "", re.S)
        try:
            out = json.loads(m.group(0)) if m else None
        except ValueError:
            out = None
        if not isinstance(out, dict):
            out, why = None, "the reply held no usable answer"
    else:
        why = res.why
    try:
        with open(common.AI_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": _now(), "pass": "answer", "step": step, "model": MODEL, "ok": out is not None,
                                "secs": round(res.secs, 1), "why": why, "follow_up": False}) + "\n")
    except OSError:
        pass
    return out, why


def _offered_says(c, got):
    """The rules this card offered or recommended, for the reason step, with which of them are already counted against."""
    rows = []
    for u in c.get("offered") or []:
        r = got["rules"].get(u.get("rule"))
        if r and not retired(r):
            rows.append({"id": r["id"], "rule": r.get("rule"), "card_offered": u.get("does"),
                         "already_counted_against": u.get("rule") in (c.get("counted_against") or [])})
    if not rows:
        return "The card offered none of the rules."
    return "The rules this card offered or recommended:\n" + json.dumps(rows, indent=1, ensure_ascii=False)


def _ask(c, his_words="", mode="", parent=None, note="", past=None):
    """The reason step's AI run. Returns (the reply as a dict or None, why not)."""
    got = _load()
    src = source_word(c.get("source"))
    rules = sorted((r for r in got["rules"].values() if not retired(r) and covers(r, src)),
                   key=lambda r: (r.get("section") != c.get("section"), -weight(r)))[:THINK_MOST]
    slots = {
        "OWNER": common.owner(),
        "CARD_JSON": json.dumps(c.get("facts") or {}, indent=1, ensure_ascii=False, default=str),
        "DID": c.get("did") or "-",
        "SUGGESTED": ("That was my own recommendation, so it says less than a choice I did not suggest."
                      if c.get("suggested") else "That was not my recommendation."),
        "HIS_WORDS": (f"{common.owner()}'s own words on why: \"{his_words}\"\nWrite the rule's reason from those words.\n"
                      if his_words and mode != "different" else ""),
        "RULES_JSON": json.dumps([{"id": r["id"], "rule": r.get("rule"), "up": counts(r)[0], "down": counts(r)[1],
                                   "narrower_than": r.get("narrower_than")} for r in rules], indent=1, ensure_ascii=False),
        "PAST_JSON": json.dumps(past or [], indent=1, ensure_ascii=False) if past else "(none yet)",
        "OFFERED": _offered_says(c, got),
        "APPROVED_JSON": json.dumps([{"id": r["id"], "rule": r["rule"]} for r in _approved_now()], indent=1, ensure_ascii=False),
    }
    prompt, diff_says, _check_says = _prompts()
    prompt = _fill(prompt, slots)
    if mode == "different" and parent:
        prompt += "\n" + _fill(diff_says, {"OWNER": common.owner(), "PARENT": parent.get("rule"), "PARENT_ID": parent["id"],
                                           "WORDS": his_words})
    if note:
        prompt += "\n" + note
    return _call(prompt, "lesson")


def _check(versions, past):
    """The check: each version of a rule ({name: wording}) replayed against his earlier answers. Returns ({name: {"agrees",
    "against"}}, why not); {} when there are no earlier answers to replay (nothing to go against); None when the run failed."""
    if not past:
        return {}, ""
    rows = [dict(p, n=i + 1) for i, p in enumerate(past)]
    _r, _d, says = _prompts()
    prompt = _fill(says, {"OWNER": common.owner(), "VERSIONS_JSON": json.dumps(versions, indent=1, ensure_ascii=False),
                          "PAST_JSON": json.dumps([{k: v for k, v in p.items() if k != "card"} for p in rows], indent=1,
                                                  ensure_ascii=False)})
    out, why = _call(prompt, "lesson_check")
    if out is None or not isinstance(out.get("rows"), list):
        return None, why or "the check held no usable answer"
    tally = {name: {"agrees": 0, "against": 0} for name in versions}
    ns = {p["n"] for p in rows}
    for row in out["rows"]:
        if not isinstance(row, dict) or row.get("n") not in ns:
            continue
        for name in versions:
            v = str(row.get(name) or "").lower()
            if v in ("agrees", "against"):
                tally[name][v] += 1
    return tally, ""


def _net(tally, name):
    t = (tally or {}).get(name) or {}
    return t.get("agrees", 0) - t.get("against", 0)


def _passes(kind, tally):
    """An ADD, EDIT or MERGE is kept only when it agrees, net of the answers it goes against, with at least as many earlier
    answers as the old version did (an ADD's old version is no rule: 0)."""
    if not tally:
        return True
    old = _net(tally, "old") if kind == "refine" else max(_net(tally, "a"), _net(tally, "b")) if kind == "merge" else 0
    return _net(tally, "new") >= old


def _keyed(text, avoid):
    low = set(re.split(r"[^a-z]+", str(text or "").lower()))
    return sorted(low & set(avoid or []))


def _fix_note(text, avoid):
    """What to tell the reason step when its wording breaks the form, or "" when it holds."""
    if not text:
        return ""
    bad = _keyed(text, avoid)
    if bad:
        return (f"Your rule named {', '.join(bad)}, which is about this one sender. Write it about the kind of matter, with no "
                "names.")
    low = text.lower()
    if not low.startswith("when ") or (" because " not in low and f" {GUESS_SAYS.lower()} " not in low):
        return ("Write the rule in the form \"When [kind of situation], [do this], because [the reason], unless "
                "[exception].\", leaving off the unless part when there is no exception.")
    return ""


def _good(out, got, src=None):
    """The reply, checked: (kind, rule id or None, text or None, other rule id or None). kind: same, against, refine, merge,
    new, remove, ask, none. Only rules in use can be changed."""
    live = {k for k, r in got["rules"].items() if not retired(r) and (src is None or covers(r, src))}
    kind = OPS.get(str(out.get("op") or "").upper())
    rid = out.get("rule") if out.get("rule") in live else None
    text = _one(out.get("text"))
    ok_text = RULE_MIN <= len(text) <= RULE_MAX
    if kind in ("none", "ask", "clarify"):
        return kind, None, None, None
    if kind in ("same", "against", "remove") and rid:
        return kind, rid, None, None
    if kind == "refine" and rid and ok_text:
        return kind, rid, text, None
    if kind == "merge" and rid and out.get("merge") in live and out.get("merge") != rid and ok_text:
        return kind, rid, text, out["merge"]
    if kind == "new" and ok_text:
        return kind, None, text, None
    return "ask", None, None, None


def _merge(got, keep, gone, text, words):
    """Two rules that say the same thing become one: the kept one takes the joined wording and both rules' answers; the other
    is retired as merged, kept in the list."""
    k, g = got["rules"][keep], got["rules"][gone]
    k.setdefault("was", []).append(k.get("rule"))
    k["rule"] = text
    k["words"] = _words((k.get("words") or []) + (g.get("words") or []) + list(words or []))
    k["events"] = sorted((k.get("events") or []) + (g.get("events") or []), key=lambda e: e.get("n") or 0)
    g.update(retired=_now(), retired_why="merged", merged_into=keep)
    for r in got["rules"].values():
        if r.get("narrower_than") == gone and r["id"] != keep:
            r["narrower_than"] = keep
    if k.get("narrower_than") == gone:
        k["narrower_than"] = None
    _settle(k)


def _reason(cid, his_words="", mode="", how=None):
    """The reason step for one card's waiting lesson. mode: "" (a guess from his answer), "why" or "correct" (his words are
    the reason), "different" (his words say what is different from the rule he went against). Returns the line said."""
    c = _claim(cid) if not mode else None
    if not mode and c is None:
        return None
    claimed = not mode      # a newer answer on the card replaces this claim; this run's result is then dropped
    claim_mark = (c or {}).get("working")
    with _lock:
        got = _load()
        if mode:
            c = dict(got["cards"].get(cid) or {})
            if not c:
                return None
    import settings_page
    if settings_page.at_limit():
        with _lock:
            got = _load()
            cc = got["cards"].get(cid) or {}
            cc.update(state="pending", working=None)
            if his_words:
                cc.update(words=his_words, mode=mode, how=how or cc.get("how"))
            got["cards"][cid] = cc
            _save(got)
        return "Your words are kept. " + settings_page.LIMIT_SAYS
    his_words = his_words or c.get("words") or ""
    mode = mode or c.get("mode") or ""
    how = how or c.get("how") or "press"
    parent = got["rules"].get(c.get("rule")) if mode == "different" else None
    try:
        past = _past(cid, c.get("section"), c.get("facts"))
    except Exception as e:  # noqa: BLE001  no earlier answers to compare with: the step goes on without them
        _err(f"past answers: {type(e).__name__}: {e}")
        past = []
    stale = False
    for _try in range(RERUNS + 1):
        seen = _approved_sig()
        out, why, tally, judged = _think(c, his_words, mode, parent, past)
        stale = _approved_sig() != seen
        if not stale:
            break
        _log(f"{cid}: a rule he approved landed while the reason step ran; run again with it")
    with _lock:
        got = _load()
        if claimed and (got["cards"].get(cid) or {}).get("working") != claim_mark:
            _log(f"{cid}: a newer answer on this card took over; this reason step's result is dropped")
            return None
        cc = got["cards"].get(cid) or dict(c)
        cc.pop("working", None)
        if stale:       # rules he approved kept landing on every run: no result from stale facts; the next check runs it again
            cc.update(state="pending")
            if mode:
                cc.update(words=his_words, mode=mode, how=how)
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: rules he approved changed on every run; no result kept, waiting for the next check")
            return None
        if out is None:
            cc.update(state="pending", failed=why)       # tried again by the next pass (run_pending), his words kept
            if mode:
                cc.update(words=his_words, mode=mode, how=how)
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: reason step failed: {why}")
            return f"I couldn't work out a rule just now ({why}). I'll try again the next time I check for messages."
        kind, rid, text, other = _settled(out, got, c, his_words, mode)
        reason = _one(out.get("reason"))[:200]
        against_how = "press" if how == "took_recommendation" else how
        if kind == "clarify":
            # his words could mean more than one rule or matter: asked which he means; nothing is counted for or against
            # any rule until he says (fix list 32, spec 7.12: "If it was confused, it should have asked.")
            q = _one(out.get("ask"))[:160]
            cc.update(state="ask_why", clarify=True, clarify_of=his_words or cc.get("words") or cc.get("did"), words=None,
                      mode=None, ask=q if q.endswith("?") else "Which do you mean?")
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: not sure which he meant; asking")
            return "I wasn't sure which you meant, so I asked you on the card."
        # a rule the card offered whose action he did not take is counted against first (-1), before any wording changes
        already = set(cc.get("counted_against") or [])
        if mode != "different":
            offered = {u.get("rule") for u in cc.get("offered") or []}
            gone = [x for x in out.get("went_against") or [] if isinstance(x, str)]
            if out.get("against") is True and rid:
                gone.append(rid)
            for x in gone:
                if x in offered and x not in already and x in got["rules"] and not retired(got["rules"][x]):
                    if _event(got, x, -1, against_how, cid, reason):
                        already.add(x)
        cc["counted_against"] = sorted(already)
        # a press with no words against a rule the card only offered is a press against it, as against a recommendation
        # (decision 2, offered and recommended alike): counted against above, then asked what is different; a press gives
        # no difference, so the rule is never refined or a new one made from a guess here
        if not mode and not his_words and not cc.get("typed") and already:
            first = rid if rid in already else sorted(already)[0]
            cc.update(state="ask_different", rule=first, reason=reason, ask=None, words=None, mode=None, clarify=False,
                      failed=None)
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: went against offered {first} ({against_how}); asking what is different")
            return f"This went against your rule \"{got['rules'][first]['rule']}\", so I asked you on the card what's different."
        if kind == "same" and rid in already:
            kind = "against"
        if kind == "against" and mode in ("why", "correct"):
            if rid not in already and _event(got, rid, -1, against_how, cid, reason):
                already.add(rid)
            cc["counted_against"] = sorted(already)
            kind = "none"       # his own words are in hand: counted against, no question
        if kind == "none":
            if already:
                first = sorted(already)[0]
                cc.update(state="counted_against", rule=first, reason=reason, ask=None, words=None, mode=None, failed=None)
                got["cards"][cid] = cc
            else:
                got["cards"].pop(cid, None)
            _save(got)
            return (f"I counted this against your rule: \"{got['rules'][sorted(already)[0]]['rule']}\""
                    if already else None)
        if kind == "ask":
            q = _one(out.get("ask"))[:120]
            cc.update(state="ask_why" if mode != "different" else "ask_different", words=None, mode=None, clarify=False,
                      ask=q if q.endswith("?") else None)
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: not sure; asking why")
            return "I couldn't tell why you chose this, so I asked you on the card."
        if kind == "against":
            if rid not in already:
                _event(got, rid, -1, against_how, cid, reason)
            cc.update(state="ask_different", rule=rid, counted_against=sorted(already | {rid}))
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: went against {rid}; asking what is different")
            return f"This went against your rule \"{got['rules'][rid]['rule']}\", so I asked you on the card what's different."
        if kind == "remove":
            got["rules"][rid].update(retired=_now(), retired_why="his words")
            cc.update(state="saved", rule=rid, reason=reason, said="I stopped using your rule", words=None, mode=None,
                      failed=None, ask=None)
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: remove {rid} (his words)")
            return f"I stopped using your rule: \"{got['rules'][rid]['rule']}\""
        raw_text = text
        own = how in ("typed", "corrected") or bool(his_words)        # this answer's words are his
        if not own and kind in ("refine", "merge") and any(_his(got["rules"].get(x)) for x in (rid, other)):
            kind = "same"       # a rule in his own words is never reworded by a press without words: counted toward it
        if text:      # a guessed reason is kept as "My guess: ...", never as his own motive (1.6)
            text = _voiced(text, not own)
        if kind in ("refine", "new", "merge") and _passes(kind, tally):
            j = judged if judged and judged.get("of") == raw_text else None
            if j and j["verdict"] in ("duplicate", "conflict") and (
                    j["rule"] not in got["rules"] or not covers(got["rules"][j["rule"]], c.get("source"))):
                _log(f"{cid}: {j['verdict']} against {j['rule']} refused: that rule is not for this {source_word(c.get('source'))} message")
                j = dict(j, verdict="keep", rule=None, text=None, kind=None)     # never merged into another source's rule
            if j is None:       # the reply's wording changed since it was judged: judged again by the next check
                cc.update(state="pending", failed="not judged yet")
                got["cards"][cid] = cc
                _save(got)
                return None
            if j["verdict"] == "duplicate" and j["kind"] == "learned" and j["rule"] in got["rules"]:
                kind, rid = "same", j["rule"]           # the same as a learned rule: merged into it, counted toward it
            elif j["verdict"] == "duplicate":
                cc.update(state="covered", approved=j["rule"], approved_text=j["text"], reason=reason, words=None, mode=None,
                          failed=None, ask=None)
                got["cards"][cid] = cc
                _save(got)
                _log(f"{cid}: the same as his rule {j['rule']}; nothing new kept")
                return f"That is already your rule: \"{j['text']}\""
            elif j["verdict"] == "conflict":
                import rule_judge
                cc.update(state="ask_conflict", proposed=text, against=j["rule"], against_text=j["text"], reason=reason,
                          ask=rule_judge.question(text, j), words=None, mode=None, failed=None)
                got["cards"][cid] = cc
                _save(got)
                _log(f"{cid}: \"{text}\" pulls against {j['rule']}; not kept, asked on the card")
                return "This pulls against one of your rules, so I asked you on the card which to follow."
        if kind in ("refine", "new", "merge") and not _passes(kind, tally):
            n = (tally.get("new") or {}).get("against", 0)
            said = ("I didn't change your rule. The new wording went against more of your earlier answers than the rule as it reads now."
                    if kind != "new" else
                    f"I didn't save a rule from this. \"{text}\" went against {n} of your earlier answers.")
            cc.update(state="kept_out", rule=rid, proposed=text, reason=reason, said=said, check=tally, words=None,
                      mode=None, failed=None, ask=None)
            got["cards"][cid] = cc
            _save(got)
            _log(f"{cid}: {kind} kept out by the check {json.dumps(tally)}")
            return said
        # he did the opposite of the rule's action: a contradiction, whatever is done to its wording
        sign = -1 if kind in ("same", "refine", "merge") and out.get("against") is True else 1
        if kind == "same":
            said = "I counted this toward your rule"
        elif kind == "refine":
            r = got["rules"][rid]
            r.setdefault("was", []).append(r.get("rule"))
            r["rule"] = text
            r["his_words"] = own        # whether the wording is his travels with the rule
            r["words"] = _words((r.get("words") or []) + list(out.get("words") or []))
            said = "I changed your rule to cover this"
        elif kind == "merge":
            _merge(got, rid, other, text, out.get("words"))
            got["rules"][rid]["his_words"] = own
            said = "I joined two of your rules that said the same thing"
        else:
            src = source_word(cc.get("source"))
            same = _same_text(got, text, src)
            rid = same or _new_rule(got, text, out.get("words"), cc.get("section"), cid, out.get("narrower_than"), src)
            if not same:
                got["rules"][rid]["his_words"] = own
            said = "I counted this toward your rule" if same else "I saved this as a rule"
        counted_here = rid in already or (kind == "merge" and other in already)
        if not counted_here and not (mode == "different" and parent and parent["id"] in (rid, other)):
            _event(got, rid, sign, against_how if sign < 0 else how, cid, reason)   # a "what is different" reply: its DOWN already counts it
        if (sign < 0 or counted_here) and kind == "same":
            said = "I counted this against your rule"
        cc.update(state="saved" if how in ("typed", "corrected") or his_words else "guess", rule=rid, reason=reason,
                  said=said, words=None, mode=None, failed=None, ask=None, contrast=out.get("contrast") or None,
                  check=tally or None)
        got["cards"][cid] = cc
        _save(got)
        _log(f"{cid}: {kind} {rid} ({how})")
        return f"{said}: \"{got['rules'][rid]['rule']}\""


RERUNS = 2      # a reason step run again at most this often when rules he approves land while it runs


def _approved_now():
    """The rules he wrote or approved that are on: [{"id", "rule"}], for the reason step to read (never to change)."""
    try:
        import filters
        return [{"id": str(r["id"]), "rule": r.get("text")} for r in filters.rules(only_on=True)]
    except Exception as e:  # noqa: BLE001
        _err(f"approved rules: {type(e).__name__}: {e}")
        return []


def _approved_sig():
    return sorted((r["id"], r["rule"]) for r in _approved_now())


def _think(c, his_words, mode, parent, past):
    """One reason run on the card's lesson as it is now, with the form fixed once, a new wording checked against his
    earlier answers, then judged against every rule on the list (rule_judge.py; a judging that failed keeps nothing):
    (reply or None, why not, the check's tally, the judging or None)."""
    out, why = _ask(c, his_words, mode, parent, past=past)
    if out is not None:
        t0 = _good(out, _load(), c.get("source"))[2]
        note = _fix_note(t0, c.get("avoid"))
        if note:
            out, why = _ask(c, his_words, mode, parent, note=note, past=past)
    tally = {}
    if out is not None:
        kind, rid, text, other = _settled(out, _load(), c, his_words, mode)
        if kind in ("refine", "new", "merge"):
            rules = _load()["rules"]
            versions = {"new": text}
            if kind == "refine":
                versions["old"] = rules[rid].get("rule")
            if kind == "merge":
                versions.update(a=rules[rid].get("rule"), b=rules[other].get("rule"))
            tally, cwhy = _check(versions, past)
            if tally is None:
                out, why = None, cwhy
            elif _passes(kind, tally):
                import rule_judge
                judged = rule_judge.judge(text, source_word(c.get("source")), skip=[x for x in (rid, other) if x])
                if judged["verdict"] == "failed":
                    return None, f"the new rule could not be judged against your other rules ({judged['why']})", tally, None
                return out, why, tally, dict(judged, of=text)
    return out, why, tally, None


def settle(cid, state, rule=None):
    """One press, one learning path (1.4): when his words on a card became a rule offer ("offer"), or he approved the rule
    offered on it ("approved", with the saved rule), that is the card's lesson. A reason step still running for the card
    finds the card taken over and its result is dropped; none is started for it."""
    try:
        if _replaying() or not cid:
            return
        with _lock:
            got = _load()
            cc = {k: v for k, v in (got["cards"].get(cid) or {}).items() if k in ("lines", "source", "section")}
            cc.update(state=state, at=_now())
            if rule:
                cc.update(approved=str(rule.get("id")), approved_text=rule.get("text"))
            got["cards"][cid] = cc
            _save(got)
        _log(f"{cid}: its lesson is {'the rule he approved' if state == 'approved' else 'the rule offered on it'}")
    except Exception as e:  # noqa: BLE001
        _err(f"settle {cid}: {type(e).__name__}: {e}")


FIRST_PERSON = re.compile(r"\b(i|i'm|i've|i'd|i'll|me|my|mine|myself|we|we're|our|ours|us|ourselves)\b", re.I)
GUESS_SAYS = "My guess:"


def _his(rule):
    """Is the rule's wording his: marked so, or confirmed before the mark was kept (no mark and not a guess: he reviewed it)."""
    r = rule or {}
    return bool(r.get("his_words")) or (bool(r) and "his_words" not in r and not r.get("guess"))


def _voiced(text, guessed):
    """A rule as it is kept (1.6: a learned rule never puts a motive in his mouth). His own words keep "because"; a guessed
    reason is said as "My guess: ...", and one in the first person is left off (no words rewritten), whatever the reply."""
    text = _one(text)
    head, sep, why = text.partition(" because ")
    if not sep:
        head, sep, why = text.partition(f" {GUESS_SAYS} ")
        head = head.rstrip(".")
    if not sep or not guessed:
        return text
    head = head.rstrip(",. ")
    if FIRST_PERSON.search(why):
        return head + "."
    return f"{head}. {GUESS_SAYS} {why.strip()}"


def _settled(out, got, c, his_words, mode):
    """The reply as the change to make, with the form's limits applied: (kind, rule id, text, other rule id)."""
    kind, rid, text, other = _good(out, got, c.get("source"))
    if text and _fix_note(text, c.get("avoid")):
        kind, rid, text, other = "ask", None, None, None
    if kind == "remove" and not his_words:
        kind, rid = "ask", None         # only his own words stop a rule
    if mode == "different" and kind in ("against", "ask", "clarify"):
        kind = "none"                   # he was asked once already: his DOWN stands, nothing more is asked
    if kind == "clarify" and c.get("clarify_of"):
        kind = "none"                   # he was asked which he meant once already: never asked again
    if kind == "ask" and c.get("typed") and not mode:
        kind = "none"                   # he typed his answer: never asked why afterwards
    return kind, rid, text, other


def run_pending(limit=5):
    """The reason step for answers still waiting (the listener was off, or the day's limit was reached). Returns how many."""
    try:
        if _replaying():
            return 0
        got = _load()
        n = 0
        for cid, c in list(got["cards"].items()):
            if n >= limit:
                break
            if c.get("state") == "pending":
                line = _reason(cid) if not c.get("mode") else _reason_again(cid, c)
                if line:
                    n += 1
                    _refresh(cid, line)
        return n
    except Exception as e:  # noqa: BLE001
        _err(f"pending: {type(e).__name__}: {e}")
        return 0


def _reason_again(cid, c):
    with _lock:
        got = _load()
        got["cards"][cid]["state"] = "working"
        _save(got)
    return _reason(cid, c.get("words") or "", c.get("mode"), c.get("how"))


# --- his words on a card's lesson --------------------------------------------------------------------------------------
def answer(rec):
    """His press or words on a card's lesson (page id "lesson:<card>:<time>"): {"lesson": {"card", "op", "words"}}. op: why,
    different, correct, forget, or one of DISCUSS_OPS (talking the rule's wording over, _discuss). Returns (card id or None,
    the line he reads)."""
    try:
        body = json.loads(rec.get("text") or "{}").get("lesson") or {}
    except (ValueError, AttributeError):
        body = {}
    cid, op, words = str(body.get("card") or ""), str(body.get("op") or ""), _one(body.get("words"))[:600]
    if not re.fullmatch(r"L\d{1,7}", cid) or op not in ("why", "different", "correct", "forget", "confirm") + DISCUSS_OPS:
        return None, "Not done: I couldn't tell which card this was for."
    if op in DISCUSS_OPS:
        line = _discuss(cid, op, words)
        _said_in_history(cid, line)
        return cid, line
    if op == "confirm":
        rid = str((_load()["cards"].get(cid) or {}).get("rule") or "")
        line = confirm(rid)
        _said_in_history(cid, line)
        return cid, line
    with _lock:
        got = _load()
        c = got["cards"].get(cid)
        if not c:
            return cid, "Not done: this card has no lesson waiting."
        if op == "forget":
            n = _take_back(got, cid)
            got["cards"].pop(cid, None)
            _save(got)
            _log(f"{cid}: Don't learn from this ({n} event(s) taken back)")
            return cid, "Got it. I won't learn from this card."
        if not words:
            return cid, "Not done: write a few words first."
        if op == "correct":
            _take_back(got, cid)        # my guess was wrong: what it added comes off, and his words are the reason
            c["counted_against"] = []
        if op == "why" and c.get("clarify"):    # his answer to "which do you mean": read with his first words
            words = _one(f"{c.get('clarify_of') or ''} (asked which I meant, {common.owner()} said: \"{words}\")")[:600]
        c.pop("working", None)          # a reason step still running on the earlier answer no longer owns the card
        c.update(state="working", words=words)
        got["cards"][cid] = c
        _save(got)
    mode = "different" if op == "different" else "why"
    how = "corrected" if op == "correct" else "typed"
    line = _reason(cid, words, mode, how) or "Got it. That doesn't change how I handle cards like this."
    _said_in_history(cid, line)     # the caller puts it in the card's history
    return cid, line


# --- That's right: a guess confirmed --------------------------------------------------------------------------------------
CONFIRM_SAYS = ("This is my guess. It changes nothing I do until you press That's right; pressing Done approves nothing.")


def confirm(rid):
    """That's right on a guessed rule (on its card or in the Rule book): judged against every rule on the list first
    (rule_judge.py), as any new rule is; then a confirmed rule, its answers as they were (no added weight). A duplicate
    merges into the rule it repeats; a conflict with a rule he approved stays a guess and is said; a failed judging changes
    nothing. The line he reads."""
    import rule_judge
    r = _load()["rules"].get(rid)
    if not r:
        return "Not done: that rule is gone already."
    if not r.get("guess"):
        return "That rule is already confirmed."
    j = rule_judge.judge(r.get("rule") or "", source(r), skip=[rid])
    if j["verdict"] == "failed":
        return "Not done: I couldn't check this rule against your other rules just now. Press That's right again in a minute."
    if j["verdict"] == "conflict" and j["kind"] == "approved":
        return f"Not confirmed: \"{r.get('rule')}\" pulls against your rule \"{j['text']}\". Which should I follow? Correct it, or change your rule in Settings, Automation, Rule book."
    with _lock:
        got = _load()
        r = got["rules"].get(rid)
        if not r:
            return "Not done: that rule is gone already."
        if j["verdict"] == "duplicate" and j["kind"] == "learned" and j["rule"] in got["rules"]:
            _merge(got, j["rule"], rid, got["rules"][j["rule"]].get("rule"), [])
            got["rules"][j["rule"]].pop("guess", None)
            for c in got["cards"].values():
                if c.get("rule") == rid:
                    c["rule"] = j["rule"]
            said = f"Confirmed. It says the same as your rule \"{got['rules'][j['rule']].get('rule')}\", so I joined them."
        elif j["verdict"] == "duplicate":
            _drop_rule(got, rid)
            said = f"Confirmed. It is already your rule: \"{j['text']}\"."
        else:
            r.pop("guess", None)
            r["confirmed"] = _now()
            said = f"Confirmed. I follow this rule from now on: \"{r.get('rule')}\""
        _save(got)
    _log(f"{rid}: That's right ({j['verdict']})")
    return said


# --- Discuss on a rule's note: talking its wording over -----------------------------------------------------------------
# The rule stays in force all through the talk. Each of his words gets one run (prompts\lesson.md, DISCUSS) that answers him
# and may offer a new wording, held to the rule's form (_fix_note, RULE_MIN..RULE_MAX). Only Use this wording rewords the
# rule, in place: the same rule, its up and down counts unchanged. Keep it as it was ends the talk with nothing changed.
DISCUSS_OPS = ("discuss", "use_wording", "keep_wording")
DISCUSS_STATES = ("guess", "saved", "counted", "counted_against")      # the notes that name a rule in force
DISCUSS_TALK = 10


def _discuss_rule(got, c):
    """The rule a card's note names, when it may be talked over: in force, on a note that names it. Else None."""
    r = got["rules"].get(c.get("rule")) if c else None
    if not r or retired(r) or c.get("state") not in DISCUSS_STATES:
        return None
    return r


def _discuss(cid, op, words):
    """Discuss on a card's rule note. op: discuss (his words; one run answers and may offer a new wording), use_wording (the
    offered wording rewords the same rule), keep_wording (the talk ends, nothing changed). Returns the line he reads."""
    with _lock:
        got = _load()
        c = got["cards"].get(cid)
        r = _discuss_rule(got, c)
        if not r:
            return "Not done: this card's note names no rule I'm using now."
        d = c.get("discuss") if isinstance(c.get("discuss"), dict) and c["discuss"].get("rule") == r["id"] else {}
        if op == "keep_wording":
            c.pop("discuss", None)
            _save(got)
            _log(f"{cid}: discuss on {r['id']} ended, wording kept")
            return f"I left your rule as it was: \"{r.get('rule')}\""
        if op == "use_wording":
            text = d.get("proposed")
            if not text:
                return "Not done: there is no new wording to use yet."
            if d.get("base") != r.get("rule"):
                d.update(proposed=None, base=r.get("rule"))
                c["discuss"] = d
                _save(got)
                return "Not done: your rule's wording changed since I offered that. Tell me again how it should read."
            r.setdefault("was", []).append(r.get("rule"))
            r.update(rule=text, reworded=_now(), his_words=True)        # his chosen wording; the same rule: its events (up and down) are left as they are
            c.pop("discuss", None)
            _save(got)
            _log(f"{cid}: {r['id']} reworded after Discuss")
            return f"I reworded your rule: \"{text}\""
        if not words:
            return "Not done: write a few words first."
        talk = [t for t in d.get("talk") or [] if isinstance(t, dict)] + [{"who": "you", "text": words}]
        base, avoid, rid = r.get("rule"), c.get("avoid"), r["id"]
    import settings_page
    if settings_page.at_limit():
        return "Not done: " + settings_page.LIMIT_SAYS
    told = "\n".join(f"- {'You (the assistant)' if t.get('who') == 'it' else common.owner()}: {t.get('text')}"
                     for t in talk[-DISCUSS_TALK:])
    prompt = _fill(_discuss_prompt(), {"OWNER": common.owner(), "RULE": base, "TALK": told})
    out, why = _call(prompt, "lesson_discuss")
    text = _one((out or {}).get("text"))
    if out is not None and text and (_fix_note(text, avoid) or not RULE_MIN <= len(text) <= RULE_MAX):
        note = _fix_note(text, avoid) or f"Keep the rule between {RULE_MIN} and {RULE_MAX} characters."
        out, why = _call(prompt + "\n" + note, "lesson_discuss")
        text = _one((out or {}).get("text"))
        if out is not None and text and (_fix_note(text, avoid) or not RULE_MIN <= len(text) <= RULE_MAX):
            out = dict(out, text=None, say="I couldn't word it that way and keep the rule's form: one kind of matter, "
                                           "no names, with its reason. Tell me another way it should read.")
            text = ""
    if out is None:
        return f"Not done: I couldn't answer just now ({why}). Your rule is unchanged."
    say = _one(out.get("say"))[:400]
    if text == base:
        text = ""
    with _lock:
        got = _load()
        c = got["cards"].get(cid)
        r = _discuss_rule(got, c)
        if not r or r["id"] != rid:
            return "Not done: this card's note changed while I was answering. Your rule is unchanged."
        reply = say or ("Here's how it could read." if text else "I left the wording as it is.")
        c["discuss"] = {"rule": rid, "base": base, "proposed": text or None,       # base: the wording the offer rewords
                        "talk": (talk + [{"who": "it", "text": reply}])[-DISCUSS_TALK:]}
        _save(got)
    _log(f"{cid}: discuss on {rid}" + (" offered a new wording" if text else ""))
    return reply + (f" New wording: \"{text}\" Use it or keep the rule as it was." if text else "")


def on_card(it):
    """The card's lesson as the page draws it: {"state", "say", "rule", "ask", "clarify", "can_correct"}, or None."""
    try:
        cid = str((it or {}).get("id") or "")
        got = _load()
        c = got["cards"].get(cid)
        if not c:
            return None
        r = got["rules"].get(c.get("rule")) or {}
        st = c.get("state")
        out = _on_card(c, r, st)
        if out and _discuss_rule(got, c):
            out["can_discuss"] = True       # Discuss: talk this rule's wording over (_discuss)
            d = c.get("discuss") if isinstance(c.get("discuss"), dict) else {}
            if d.get("rule") == r.get("id"):
                out["discuss"] = {"rule": r.get("rule"), "proposed": d.get("proposed"), "talk": list(d.get("talk") or [])[-6:]}
        if out and c.get("lines"):
            out["lines"] = list(c["lines"])     # the history lines this lesson wrote: the card's face leaves them to the box
        return out
    except Exception as e:  # noqa: BLE001
        _err(f"on card: {type(e).__name__}: {e}")
        return None


def _on_card(c, r, st):
    """on_card's lesson for one card's stored lesson c, its rule r and state st."""
    if st in ("pending", "working"):
        return {"state": "working", "say": "You're done with this card. I'm working out why you chose this, and I may add a note here."}
    if st == "ask_why" and c.get("clarify"):
        q = c.get("ask") or "Which do you mean?"
        return {"state": st, "ask": "why", "clarify": True, "say": f"I wasn't sure what you meant. {q} Tell me, and I'll go by your answer."}
    if st == "ask_why":
        q = c.get("ask") or "Why did you choose this?"
        return {"state": st, "ask": "why", "say": f"I couldn't tell why. {q} Tell me, and I'll handle cards like it the same way."}
    if st == "ask_different" and r:
        return {"state": st, "ask": "different", "rule": r.get("rule"),
                "say": f"Your rule says: \"{r.get('rule')}\" This time you did something else. What's different?"}
    if st == "counted" and r:
        return {"state": st, "rule": r.get("rule"), "can_correct": True,
                "say": f"I counted this toward your rule: \"{r.get('rule')}\" So far it's {strength(r)}."}
    if st == "counted_against" and r:
        return {"state": st, "rule": r.get("rule"), "can_correct": True,
                "say": f"I counted this against your rule: \"{r.get('rule')}\" So far it's {strength(r)}."}
    if st in ("guess", "saved") and r:
        lead = c.get("said") or "I saved this as a rule"
        why = _one(c.get("reason")).rstrip(".")
        why = re.sub(r"^(?:(?:my|a) )?(?:best )?guess(?: at (?:your|the) reason)?(?: is)?\s*[:,-]\s*", "", why, flags=re.I)
        if st == "guess" and GUESS_SAYS in str(r.get("rule") or ""):
            tail = " Correct it if I got it wrong."         # the rule already says "My guess: ..."
        elif st == "guess":
            tail = (f" My guess at your reason: {why}." if why else " This is my guess at your reason.") + \
                " Correct it if I got it wrong."
        else:
            tail = " This is the reason you gave me."
        out = {"state": st, "rule": r.get("rule"), "can_correct": True, "say": f"{lead}: \"{r.get('rule')}\"{tail}"}
        if r.get("guess"):          # 1.7: a guess acts only after That's right
            out.update(can_confirm=True, say=out["say"] + " " + CONFIRM_SAYS)
        return out
    if st == "covered":
        return {"state": st, "can_correct": True, "say": f"That is already your rule: \"{c.get('approved_text')}\""}
    if st == "ask_conflict":
        return {"state": st, "ask": "why", "rule": c.get("against_text"),
                "say": (c.get("ask") or "Which rule should I follow?") + " Tell me, and I'll go by your answer."}
    if st == "kept_out":
        return {"state": st, "can_correct": True,
                "say": (c.get("said") or "I didn't save a rule from this.") + " Correct it if you want me to keep your reason."}
    return None


# --- the Rule book's learned rules ----------------------------------------------------------------------------------------------
SETTINGS_EXPLAIN = ("The rules I learned from your answers on cards, each with how many answers went with it (up) and against it "
                    f"(down). A new rule is offered as a choice, and from weight {RECOMMEND_AT:g} it's my recommendation. A rule "
                    "you've gone against more than with is retired: I keep it here but don't use it. Every message source "
                    "keeps its own rules: a rule learned on an email is used only for email, one learned on a text only for "
                    "texts. Edit changes its words "
                    "and Delete removes it, both at once.")


def for_settings():
    """Every rule as a readable sentence, its weight, its strength in plain words and what I do with it, heaviest first."""
    try:
        got = _load()
    except Exception:  # noqa: BLE001
        got = {"rules": {}}
    rows = []
    for r in got["rules"].values():
        parent = got["rules"].get(r.get("narrower_than")) if r.get("narrower_than") else None
        up, down = counts(r)
        rows.append({"id": r["id"], "rule": r.get("rule"), "source": source(r),
                     "book": SOURCE_BOOKS.get(source(r), source(r)[:1].upper() + source(r)[1:]),
                     "weight": weight(r), "strength": strength(r), "up": up,
                     "down": down, "last_used": r.get("last_used"), "retired": bool(retired(r)),
                     "use": _use_words(r), "narrower": parent.get("rule") if parent else None,
                     "made": r.get("made"), "edited": r.get("edited"), "guess": bool(r.get("guess"))})
    rows.sort(key=lambda x: (x["retired"], -x["weight"], str(x.get("made") or "")))
    return {"label": "Rule book", "explain": SETTINGS_EXPLAIN, "rules": rows, "count": len(rows)}


def act(rec):
    """Edit or Delete on one rule in the Rule book (page id "lesson-rule:<time>"): {"lesson_rule": {"op", "rule", "text"}}.
    "rule" may name several ids, comma-separated: the same words learned from more than one source, listed once."""
    try:
        body = json.loads(rec.get("text") or "{}").get("lesson_rule") or {}
    except (ValueError, AttributeError):
        body = {}
    op, text = body.get("op"), _one(body.get("text"))
    ids = [x for x in (s.strip() for s in str(body.get("rule") or "").split(",")) if x]
    if op == "confirm":         # That's right in the Rule book: the same as on the card
        return {"ok": True, "items": [], "result": " ".join(confirm(x) for x in ids) or "Not done: that rule is gone already."}
    with _lock:
        got = _load()
        ids = [x for x in ids if x in got["rules"]]
        if not ids:
            return {"ok": True, "items": [], "result": "Not done: that rule is gone already."}
        if op == "delete":
            for rid in ids:
                _drop_rule(got, rid)
                _log(f"{rid}: deleted in Settings")
            _save(got)
            return {"ok": True, "items": [], "result": "I deleted the rule. I won't use it again."}
        if op == "edit":
            if not RULE_MIN <= len(text) <= RULE_MAX:
                return {"ok": True, "items": [], "result": f"Not done: a rule is {RULE_MIN} to {RULE_MAX} characters."}
            for rid in ids:
                r = got["rules"][rid]
                r.setdefault("was", []).append(r.get("rule"))
                r.update(rule=text, edited=_now(), his_words=True)      # his own words in the Rule book
                _log(f"{rid}: edited in Settings")
            _save(got)
            return {"ok": True, "items": [], "result": "I saved your words. I use the rule as it reads now."}
    return {"ok": True, "items": [], "result": "Not done: I couldn't tell what to change."}
