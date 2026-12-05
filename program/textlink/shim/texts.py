"""Stand-in for the old desk's texts module: what textlink.py asks the desk, answered by the desk's own texts part over loopback HTTP."""
from _assistant import call


def next_send(for_link=False):
    return call("next_send", {"for_link": bool(for_link)}).get("item") or None


def report(item_id, ok, words=""):
    return call("report", {"id": item_id, "ok": bool(ok), "words": str(words or "")})


def link_match(convs):
    return call("link_match", {"convs": convs}, timeout=300)


def remove_duplicates():
    return int(call("remove_duplicates", timeout=300).get("removed") or 0)
