r"""The Card button on every message, in every channel (Kevin 2026-11-28: "It should be available on all messages in all
channels if it's turned on in the settings."), and its weekly card ("on with a card once a week as long as it's on,
offering to turn it off").

The switch is Settings, Sources, "Card button on messages" (settings_page.card_button, kept in the settings file as
{"card_button": {"on": bool, "since": when it was last switched, "offered_at": the last weekly card}}). The press itself is
mail_card.py, for an email, a text or a message of any added channel alike.

    weekly(pass_id, now=None)   the week's card offering to turn it off, made once a week while the button is on; 1 when made
    offer(pass_id)              that card made now, whatever the date (what weekly() does when it is due)
    is_offer(item) / handle(rec)    the card's own two answers: Keep it on, Turn it off

A checker makes the card at once with `python card_button.py offer`, or makes the next pass find it due with
`python card_button.py due` (it sets the last offer back eight days).
"""
import datetime as dt
import json
import re
import sys

import common

PREFIX = "live:cardbutton-"
KEEP = "Keep it on"
TURN_OFF = "Turn it off"
WEEK = dt.timedelta(days=7)
AREA = "System"


def _part():
    s = common.settings()
    return s, (s.get("card_button") if isinstance(s.get("card_button"), dict) else {})


def on():
    import settings_page
    return settings_page.card_button()


def is_offer(item):
    return str((item or {}).get("source_key") or "").startswith(PREFIX)


def choices(item):
    return [] if (item or {}).get("state") == "done" else [KEEP, TURN_OFF]


def _open():
    import items
    return [r for r in items.rows("state <> 'done' AND starts_with(source_key, ?)", (PREFIX,))]


def _since(c):
    for k in ("offered_at", "since"):
        try:
            return dt.datetime.fromisoformat(str(c.get(k))[:19])
        except (TypeError, ValueError):
            continue
    return common.setup_at()


def due(now=None):
    """True when the week's card is due: the button is on, a week has passed since the last card (or since it was turned on,
    or since setup), and no earlier one is still open."""
    now = now or common.now()
    if not on():
        return False
    _s, c = _part()
    return now - _since(c) >= WEEK and not _open()


def offer(pass_id="card-button"):
    """The card, made now. Returns its id."""
    import items
    now = common.now()
    iid, _how = items.upsert(
        PREFIX + now.strftime("%Y-%m-%d"), pass_id, kind="question", state="question", area=AREA,
        title="Keep the Card button on your messages?",
        detail=("Every message in Email, Texts and your other channels has a Card button, so you can turn any one of them into "
                "a card with one press, and I learn from it that messages like that should get a card. I ask about it once a "
                "week while it's on. Want to keep it?"),
        asks=["Keep the Card button?"],
        why="The Card button is on, and once a week I check that you still want it.")
    s, c = _part()
    c["offered_at"] = now.isoformat(timespec="seconds")
    s["card_button"] = c
    common.write_json(common.SETTINGS, s)
    return iid


def weekly(pass_id, now=None):
    if not due(now):
        return 0
    offer(pass_id)
    return 1


def _when(rec):
    try:
        return dt.datetime.fromisoformat(str(rec.get("at"))[:19])
    except (TypeError, ValueError):
        return common.now()


def handle(rec, on_update=None):
    """One answer on the weekly card. Keep it on closes it; Turn it off switches the button off in Settings and closes it.
    Any other press (Done, Drop) closes it and leaves the button as it is."""
    import answers
    import items
    import presses
    iid = str(rec.get("id") or "")
    item = items.card_for(iid, wait=True) if re.fullmatch(r"L\d{1,7}", iid) else None
    if not item or not is_offer(item):
        return {"ok": False, "error": "That card is gone.", "items": []}
    when = _when(rec)
    text = " ".join(str(rec.get("text") or "").split())
    if item.get("state") == "done":
        said, status = "This card is already answered.", None
    elif rec.get("action") == "answer" and text.lower() == TURN_OFF.lower():
        s, c = _part()
        c.update(on=False, since=common.now().isoformat(timespec="seconds"))
        s["card_button"] = c
        common.write_json(common.SETTINGS, s)
        said, status = "Turned off. The Card button is gone from your messages; turn it back on in Settings, under Sources.", "Turned off"
    elif rec.get("action") == "answer" and text and not text.startswith("{") and text.lower() != KEEP.lower():
        said, status = "Press Keep it on or Turn it off.", None
    else:
        said, status = "Kept on. I'll ask again next week.", "Kept on"
    if status:
        items.update(iid, "card-button", state="done", status=status, answer=text[:60] or None, answered_at=when,
                     last_press=json.dumps(presses._mark("answer", when, said)),
                     assistant_did=f"{said} ({when:%m/%d %I:%M %p})")
    else:
        items.update(iid, "card-button", last_press=json.dumps(presses._mark("answer", when, said)))
    got = items.card_for(iid, wait=True)
    try:
        answers._patch_snapshot([got] if got else [])
    except Exception:  # noqa: BLE001  the page's copy catches up at the next pass
        pass
    return {"ok": True, "items": [got] if got else [], "result": said, "thought": False, "secs": {}}


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "offer":
        print("made" if on() and offer("card-button-cli") else "not made: the Card button is off")
    elif arg == "due":
        s, c = _part()
        c["offered_at"] = (common.now() - WEEK - dt.timedelta(days=1)).isoformat(timespec="seconds")
        s["card_button"] = c
        common.write_json(common.SETTINGS, s)
        print("the weekly card is due at the next check" if due() else "not due: the button is off or a card is still open")
    else:
        print("python card_button.py offer | due")
