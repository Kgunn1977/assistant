r"""The one list of rules: every rule I follow, approved and learned, shown as the Rule book in Settings, Automation.

Sections are by message source: a rule for every source is listed once, under All sources; a rule for one source is under
that source (Email, Texts, or another source by its name). The rules he wrote or approved (filters.rules) are for every
source. A learned rule (lesson_rules) is under the source it was learned from; the same words learned from more than one
source, or the same words as an approved rule, are listed once, under All sources.

    for_settings()      {"label", "explain", "sections": [{"id", "label", "approved": bool, "learned": [rows]}]}
"""
import filters
import lesson_rules as lr

ALL = "all"
ALL_LABEL = "All sources"
EXPLAIN = ("Every rule I follow, in one list, by message source. A rule for every source is listed once, under All sources; "
           "the rules you wrote or approved, on a card, in chat or here, are there. A rule I learned from your answers on cards "
           "is under the source it came from, with how many answers went with it and against it; one I learned from more than "
           "one source is under All sources. Add, change, pause or remove your rules and press Save; Edit or Delete on a "
           "learned rule takes effect at once.")


def _same(text):
    return " ".join(str(text or "").lower().split())


def _label(src):
    return lr.SOURCE_BOOKS.get(src) or (src[:1].upper() + src[1:])


def for_settings():
    approved = {_same(r.get("text")) for r in filters.rules()}
    learned = lr.for_settings().get("rules") or []
    by_text = {}
    for r in learned:
        if _same(r.get("rule")) in approved:
            continue                        # already listed as the rule he approved
        by_text.setdefault(_same(r.get("rule")), []).append(r)
    sections = {ALL: []}
    for rows in by_text.values():
        srcs = list(dict.fromkeys(r.get("source") or lr.SOURCE_DEFAULT for r in rows))
        row = dict(rows[0], id=",".join(r["id"] for r in rows), sources=[_label(s) for s in srcs])
        sections.setdefault(ALL if len(srcs) > 1 or srcs[0] == ALL else srcs[0], []).append(row)
    order = [ALL] + [s for s in lr.SOURCE_BOOKS if s != ALL] + sorted(k for k in sections if k != ALL and k not in lr.SOURCE_BOOKS)
    out = [{"id": s, "label": ALL_LABEL if s == ALL else _label(s), "approved": s == ALL, "learned": sections.get(s, [])}
           for s in order]
    return {"label": "Rule book", "explain": EXPLAIN, "sections": out,
            "count": len(approved) + sum(len(x["learned"]) for x in out)}
