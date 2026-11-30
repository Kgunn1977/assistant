r"""Every new or changed rule, learned or written, is judged against every rule on the one list before it is kept (the
owner's words: "every rule that's written needs to be judged against all the other rules that are already there. That's
the whole point of one rule list.").

One model run per rule judged; none when the list holds no other rule. The run is given the new rule and every other rule
on the list (approved and learned, with where each applies) and answers in JSON:

    {"verdict": "keep" | "duplicate" | "conflict", "rule": "<id of the rule on the list it duplicates or conflicts with, or null>",
     "why": "<one short plain sentence>"}

    judge(text, source="all", skip=())   {"verdict": keep, duplicate, conflict or failed, "rule": id or None, "text": that
                                         rule's words, "kind": approved or learned, "why"}; "failed" when the run failed or
                                         its reply could not be used: the caller then keeps nothing.
    question(new, j)                     the question put to him on a conflict, naming both rules
    crosses(a, b)                        do two rules apply only to different sources (then never duplicate or conflict)

A rule for one source is judged only against rules for that source and rules for every source; a rule for every source is
judged against all. Whatever the run replies, a verdict against a rule of another source only is read as "keep".
"""
import json
import os
import re

import common

MODEL = "sonnet"
RUN_SECONDS = 120
VERDICTS = ("keep", "duplicate", "conflict")

PROMPT = """You keep {OWNER}'s one list of rules for their assistant. A new rule is about to be added. Judge it against
every rule already on the list.

The new rule (applies to: {SOURCE}):
{NEW}

Rules for one source (email, text, ...) apply only to messages from it; "all" applies to every source. A rule for one
source is never a duplicate of, and never conflicts with, a rule for a different single source.

The rules on the list now. "approved" means {OWNER} wrote or approved it; "learned" means it was learned from their answers:
{RULES}

Decide one of:
- "duplicate": a rule on the list already says the same thing (the same kind of matter and the same action, in other
  words). Give that rule's id.
- "conflict": both rules would apply to the same message or situation and tell the assistant to do incompatible things
  there, so it could not follow both. It need not be an exact opposite. Give the id of the rule it pulls against, an
  approved one first when there are several.
- "keep": neither; it is about a different kind of thing, or only narrows or adds to a rule without going against it.
  Rules about different kinds of thing are "keep" even when both mention times, days, people or similar actions (a rule
  about appointment times and a rule about rehearsal times are "keep").

Answer with only this JSON, nothing else:
{{"verdict": "keep" | "duplicate" | "conflict", "rule": "<the id, or null for keep>", "why": "<one short plain sentence>"}}
"""


def _where(source, kind=None):
    """A rule's source as the list keeps it: "all", "email", "text" or another source's kind; a learned rule made before
    sources were kept is an email rule, an approved one is for every source."""
    import lesson_rules
    import rule_store
    if not source:
        return lesson_rules.SOURCE_DEFAULT if kind == "learned" else rule_store.ALL
    return lesson_rules.source_word(source)


def crosses(a, b):
    import rule_store
    return a != rule_store.ALL and b != rule_store.ALL and a != b


def _rules(skip):
    import rule_store
    got = rule_store.read()
    out = []
    for k, r in got["rules"].items():
        if not isinstance(r, dict) or k in skip or r.get("retired") or r.get("on") is False:
            continue
        text = r.get("text") or r.get("rule")
        where = _where(r.get("source"), r.get("kind"))
        if text:
            out.append({"id": k, "rule": text, "kind": r.get("kind"), "applies_to": where})
    return out


def _log(text):
    common.log_line(os.path.join(common.LOGS, "lessons.log"), f"judging: {text}")


def judge(text, source="all", skip=()):
    source = _where(source or "all")
    every = _rules({str(x) for x in skip})
    rules = [r for r in every if not crosses(source, r["applies_to"])]
    if not rules:
        return {"verdict": "keep", "rule": None, "text": None, "kind": None, "why": "the list holds no other rule"}
    import ai_steps
    prompt = PROMPT.format(OWNER=common.owner(), SOURCE=source, NEW=" ".join(str(text).split()),
                           RULES=json.dumps(rules, indent=1, ensure_ascii=False))
    res = ai_steps._call(prompt, MODEL, RUN_SECONDS, tools="", voice=False)
    got = None
    if res.ok:
        m = re.search(r"\{.*\}", res.text or "", re.S)
        try:
            got = json.loads(m.group(0)) if m else None
        except ValueError:
            got = None
    by_id = {r["id"]: r for r in every}
    verdict = str((got or {}).get("verdict") or "").lower() if isinstance(got, dict) else ""
    rid = str(got.get("rule")) if isinstance(got, dict) and got.get("rule") is not None else None
    if verdict not in VERDICTS or (verdict != "keep" and rid not in by_id):
        why = res.why if not res.ok else "the reply could not be read"
        _log(f"failed for \"{text}\": {why}")
        return {"verdict": "failed", "rule": None, "text": None, "kind": None, "why": why or "the run failed"}
    hit = by_id.get(rid) if verdict != "keep" else None
    if hit and crosses(source, hit["applies_to"]):       # never against a rule for another source only, whatever the reply
        _log(f"{verdict} against {rid} refused for \"{text}\": {source} rule against a {hit['applies_to']} rule; kept")
        verdict, hit, got = "keep", None, {"why": "it is for another source than that rule"}
    _log(f"{verdict} for \"{text}\"" + (f" against {rid}" if hit else ""))
    return {"verdict": verdict, "rule": rid if hit else None, "text": hit["rule"] if hit else None,
            "kind": hit["kind"] if hit else None, "source": hit["applies_to"] if hit else None, "why": " ".join(str(got.get("why") or "").split())[:200]}


def question(new, j):
    return (f'I learned "{new}" from this, but it pulls against your rule "{j["text"]}". Which should I follow?')
