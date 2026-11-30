r"""The Card press in the Email part: older mail the owner picks becomes a card at once, by the same judging and card writing
as gathered mail (think.py), never waiting for the next check. New mail already becomes cards on its own; nothing old is
worked unless he picks it.

    make(rec)       one press {"mail_card": {"messages": [id, ...], "all": true}} on key mail-card:<ms>, or, from Texts or any
                    added channel's part of the page, {"message_card": {"channel": "sms", "messages": [id]}} or
                    {"message_card": {"channel": "<its kind>", "provider_ids": ["<the message's own id there>"]}} on key
                    msg-card:<ms>

Every message in every channel has this Card button while Settings, Sources, "Card button on messages" is on
(card_button.py); with it off, a press makes nothing. A text or another channel's message stands for itself, not its
conversation. Its lesson is kept with its own source (lesson_rules.source_of reads the card's messages): a Card press on a
text teaches a text rule, one on a Slack message a rule of that channel.

Each picked email stands for its conversation (as the Email part's rows do). An email already on a card (an open one, or a
finished one still on the page) makes no new card: the result names that card, and the page opens it. The rest are judged
first when they carry no verdict yet, then placed by the card writer in one run, grouped by topic as gathered mail is: several
emails on one matter make one card, and one that belongs to an open card goes onto it. The writer may not pass a picked
email over. A Card press teaches, as every answer does (the owner's words: "I expect the judge to learn from everything I
do in the system"): each new card it made is handed to the lesson step (lesson_rules.after_answer, press "card"), whose
lesson is that this kind of message gets a card, a rule with my guess at the reason shown on the card, or a why question
when nothing can be worked out; a second press on a similar email from another sender adds weight to that rule.
"""
import datetime as dt
import json
import re

import common

MOST_PICKED = 15        # emails worked per press: one writing run's worth (think.LOOSE_BATCH)
PER_CONVERSATION = 6    # a conversation's newest emails a press puts on its card


def _conversation(mid):
    import mail
    return mail._conversation(mid, "card")[:PER_CONVERSATION]


def _on_cards(ids):
    """{message id: card id} for the picked emails already on a card that is open, or finished and still on the page."""
    import items
    import settings_page
    cutoff = common.now() - dt.timedelta(days=settings_page.done_days())
    want, out = {str(i) for i in ids}, {}
    for r in sorted(items.rows("state <> 'done' OR done_at >= ?", (cutoff,)), key=lambda r: r["state"] == "done"):
        if str(r.get("source_key") or "").startswith(items.RETIRED_PREFIXES):
            continue
        for m in want & set(r["source_messages"] or []):
            out.setdefault(m, r["id"])
    return out


def _unjudged(ids):
    import db
    marks = ",".join("?" for _ in ids)
    done = {r[0] for r in db.query(f"SELECT key FROM answered WHERE domain='judged' AND key IN ({marks})",
                                   tuple(f"msg:{i}" for i in ids))}
    return [i for i in ids if f"msg:{i}" not in done]


def _cards_for(ids):
    """The cards the emails are on now, newest change first."""
    import items
    want = {str(i) for i in ids}
    got = [r for r in items.rows("state <> 'done'") if want & set(r["source_messages"] or [])]
    return [r["id"] for r in sorted(got, key=lambda r: str(r.get("updated_at") or ""), reverse=True)]


def _result(words, card_ids):
    import answers
    import items
    shown = [c for c in (items.card_for(i, wait=True) for i in card_ids) if c is not None]
    if shown:
        answers._patch_snapshot(shown)
    return {"ok": True, "items": shown, "result": words, "thought": bool(card_ids)}


def _teach(card_ids):
    """Each new card the press made teaches the lesson step that its kind of message gets a card. Never raises."""
    try:
        import items
        import lesson_rules
        for cid in card_ids:
            it = items.card_for(cid, wait=True)
            if it:
                lesson_rules.after_answer(it, lesson_rules.CARD_PRESS)
    except Exception as e:  # noqa: BLE001  the cards are made; a lesson that cannot start is logged
        common.log_line(common.PASS_LOG, f"Card press lesson not started: {type(e).__name__}: {e}")


def _what(channel):
    """How one message of this channel is named: "email", "text", or "<channel's word> message"."""
    w = common.channel_word(channel) if channel and channel != "email" else "email"
    return w if w in ("email", "text") else f"{w} message"


def _by_provider(channel, pids):
    """The stored messages of this channel with these ids of its own (a part of the page knows only those)."""
    import db
    pids = [str(p)[:200] for p in pids if str(p).strip()][:MOST_PICKED]
    if not pids:
        return []
    return [int(r[0]) for r in db.query(f"SELECT id FROM messages WHERE channel=? AND provider_id IN ({','.join('?' for _ in pids)})",
                                        (channel,) + tuple(pids))]


def _read(rec):
    """(picked ids, all of their conversations, the channel) of one press, or None when it cannot be read."""
    raw = json.loads(rec.get("text") or "")
    if "mail_card" in raw:
        got = raw["mail_card"]
        return [int(i) for i in got["messages"]][:MOST_PICKED], bool(got.get("all")), "email"
    got = raw["message_card"]
    channel = re.sub(r"[^a-z0-9_-]", "", str(got.get("channel") or "").lower())[:30]
    if not channel:
        raise KeyError("channel")
    ids = [int(i) for i in got.get("messages") or []][:MOST_PICKED]
    return ids + [i for i in _by_provider(channel, got.get("provider_ids") or []) if i not in ids], False, channel


def make(rec):
    try:
        picked, every, channel = _read(rec)
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"ok": False, "error": "That press could not be read. Nothing was made.", "items": []}
    import card_button
    if not card_button.on():
        return {"ok": True, "items": [], "result": "Not done: the Card button is off. Turn it on in Settings, under Sources."}
    what = _what(channel)
    if not picked:
        if channel != "email":
            return {"ok": True, "items": [], "result": f"Not done: I haven't read that {what} yet. Press Card again after my next check."}
        return {"ok": False, "error": "That press could not be read. Nothing was made.", "items": []}
    import gather
    import items
    import limits
    import think
    pass_id = "card-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if not gather.take_lock(pass_id):
        return {"ok": True, "items": [], "result": "Not done: I'm checking your messages right now. Press Card again in a minute."}
    try:
        convs = [_conversation(m) if every else [m] for m in picked]
        everything = sorted({i for c in convs for i in c})
        on = _on_cards(everything)
        had = list(dict.fromkeys(on[str(i)] for c in convs for i in c if str(i) in on))
        fresh = sorted({i for c in convs if not any(str(i) in on for i in c) for i in c}, reverse=True)
        if not fresh:
            return _result((f"That {what} is already on a card." if len(picked) == 1 else f"Those {what}s are already on a card.")
                           if len(had) == 1 else f"Those {what}s are already on {len(had)} cards.", had)
        limits.begin(pass_id)
        think._current["pass"] = pass_id
        if _unjudged(fresh):                    # never judged yet: the same judging as gathered mail, first
            ok, said = think.judge()
            if not ok and _unjudged(fresh):
                return {"ok": True, "items": [], "result": f"Not done: I couldn't read {'that ' + what if len(fresh) == 1 else 'those ' + what + 's'} just now. Press Card again in a minute."}
        before = {r["id"] for r in items.rows("state <> 'done'")}
        # what the judge left open becomes its own card now, as in a pass (items.sync_from_tasks right after judging), so
        # the next pass never makes a second card for the same message; only what is on no card yet is placed loose
        made_t, changed_t, _closed = items.sync_from_tasks(pass_id)
        touched = set(made_t) | set(changed_t)
        import mods
        import presses
        import rsi_loop
        import wouldhide
        work = [r for r in items.rows("state <> 'done'") if r["id"] in touched and not mods.owns(r)     # the judging round's
                and not presses.is_junk_ask(r) and not rsi_loop.is_card(r) and not wouldhide.is_card(r)]  # cards, as write_items takes them
        work, _put = think.put_brain_cards(work)
        now_on = _on_cards(fresh)
        loose = [i for i in fresh if str(i) not in now_on]
        with open(common.paths.GOALS, encoding="utf-8") as f:
            goals = f.read()
        ok, why = (think._write_batch(work, loose, {str(i) for i in fresh}, goals, picked=set(loose))
                   if work or loose else (True, ""))
        if not ok:
            common.log_line(common.PASS_LOG, f"{pass_id}: Card press on {len(fresh)} {what}(s) not done: {why}")
            return {"ok": True, "items": [], "result": "Not done: I couldn't write the card just now. Press Card again in a minute."}
        made = _cards_for(fresh)
        common.log_line(common.PASS_LOG, f"{pass_id}: Card press on {len(fresh)} {what}(s): card(s) {', '.join(made) or 'none'}")
        items.export(pass_id)
        new, old = [c for c in made if c not in before], [c for c in made if c in before]
        _teach(new)
        try:        # each new card looks back through his older messages (lookback.py), at the next check
            import lookback
            lookback.queue(new)
        except Exception as e:  # noqa: BLE001  the card is made; its look-back is logged
            common.log_line(common.PASS_LOG, f"Card press look-back not queued: {type(e).__name__}: {e}")
        one = len(fresh) == 1
        words = " ".join(x for x in (
            (f"I made a card from that {what}." if one else f"I made a card from those {what}s." if len(new) == 1
             else f"I made {len(new)} cards from those {what}s, one for each topic.") if new else "",
            ("I added it to a card you already have." if one else "I added some to a card you already have." if new
             else "I added them to a card you already have.") if old else "") if x) or "Not done: no card came of it."
        return _result(words, list(dict.fromkeys(made + had)))
    finally:
        limits.end()                # this listener thread's pass is over: its clock limits nothing after
        gather.drop_lock()
