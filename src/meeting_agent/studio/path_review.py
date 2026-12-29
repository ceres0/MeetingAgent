"""Escalate only findings that carry a link back to a local turn."""

import re
from math import fsum

from meeting_agent.studio import exchange_check as prior
from meeting_agent.studio.evidence_paths import MORE, features
from meeting_agent.studio.turn_alignment import Alignment, folded

# Strong direct evidence and independently supported combinations. The
# "retells" gate avoids treating a report of a question as an endorsement.
RELIABLE = {
    "reversal",
    "reported",
    "voice",
    "addressee",
    "adoption",
    "condition",
    "question",
    "collective",
    "absent",
    "uncited",
    "separated",
}
PROBES = {"competing", "option", "no_speaker", "opinion", "drop", "missing", "component"}
LABELLED = re.compile(
    r"((?:发言人|参会者|成员|嘉宾|发言者|speaker)[\s\-]*[a-z甲乙丙丁戊己庚辛壬癸])(?:说|提到|表示|问|回答|写道)\s*[: ]?\s*(?:「(.+)」|“(.+)”)[。.]?"
)


def certain(kind, f):
    if f.get("verbatim"):
        return None
    if kind in RELIABLE:
        return "original"
    if "metric" in f:
        return "comparison"
    if "pair" in f:
        return "apart"
    if "unquoted" in f:
        return "position"
    if "option" in f:
        return "proposal"
    if "unlinked" in f:
        return "apart"
    if "added" in f and not f["retells"] and (kind or f["new"] >= 0.4 or f["added"] == 1):
        return "bridge"
    if "different" in f and f["new"] >= 0.3:
        return "apart"
    if "competing" in f and "edge" in f:
        return "misplaced"
    if "drop" in f and "edge" in f and not f["retells"]:
        return "premise"
    if "opinion" in f and (f["new"] > 0.5 or "competing" in f):
        return "misplaced" if f["opinion"] > 0.6 else "position"
    if kind and not f["retells"] and (kind == "hypothesis" or f["new"] > 0.5):
        return "original"
    return None


def need_score(kind, f):
    return not f.get("verbatim") and bool(kind or PROBES.intersection(f))


def score(features, weights):
    return weights["constant"] + fsum(value * weights.get(k, 0.0) for k, value in features.items())


def evaluate(turns, refs, claim, lead, *, exhaustive=False):
    # Offset-preserving character folds only. Use the original name even
    # when two visually similar names occur in different turns.
    index = Alignment([dict(t, text=t["text"].translate(MORE)) for t in turns], refs)
    f, hints = features(index, folded(claim.translate(MORE)), lead, exhaustive=exhaustive)
    if lead and lead.strength >= 2:
        f["strong"] = 1.0
    return f, hints


def direct(turns, ids, claim):
    # The real author is in the cited turn even when the *attributed*
    # actor last appeared outside the local context. Only compare
    # unambiguous structured speaker IDs, not surnames or nicknames.
    m = LABELLED.fullmatch(folded(claim))
    if not m:
        return None
    who = m[1]
    quote = (m[2] or m[3]).strip()
    matches = [
        (v, folded(v.get("speaker") or "").strip())
        for v in turns
        if v["id"] in ids and folded(v["text"]).strip() == quote
    ]
    if not matches:
        return None
    if any(s == who for _, s in matches):
        return True
    if any(who[:-1] != s[:-1] or len(s) != len(who) for _, s in matches):
        return None
    v = matches[0][0]
    return prior.Lead(
        "exchange_speaker",
        "reported",
        3,
        ({"ref": v["id"], "start": 0, "end": len(v["text"]), "kind": "voice", "cited": True},),
    )


def decide(turns, refs, claim, *, strict=False, exhaustive=False, trace=None):
    from meeting_agent.studio.path_weights import COEFFICIENTS, THRESHOLD

    if not 2 <= len(turns) <= 25 or not 1 <= len(refs) <= 5 or not 1 <= len(claim) <= 800:
        return None
    if any(len(t["text"]) > 1000 for t in turns) or sum(len(t["text"]) for t in turns) > 7200:
        return None
    if len(set(refs)) != len(refs) or not set(refs) <= {t["id"] for t in turns}:
        return None

    def record(name):
        if trace is not None:
            trace.append(name)

    record("quote")
    quote = direct(turns, refs, claim)
    if quote is not None and not exhaustive:
        return None if quote is True else (quote, True)
    record("align")
    lead = prior.choose(turns, refs, claim, strict=strict, exhaustive=exhaustive)
    kind = lead.kind if lead else None
    # A true verbatim report using ordinary names may bypass attribution
    # checks too. Use speaker-specific aliases, not the shared last name.
    original = (
        prior.exact_report(Alignment(turns, refs), folded(claim))
        if not lead and any(c in claim for c in '「“『"')
        else None
    )
    plain = folded(claim.translate(MORE)).strip()
    unchanged = any(
        t["id"] in refs and folded(t["text"].translate(MORE)).strip() == plain for t in turns
    )
    if not exhaustive:
        if original is True or unchanged:
            return None
        if kind in RELIABLE:
            return lead, True
    record("paths")
    f, hints = evaluate(turns, refs, claim, lead, exhaustive=exhaustive)
    choice = certain(kind, f)
    rank = None
    if exhaustive or (not choice and need_score(kind, f)):
        record("score")
        rank = score(f, COEFFICIENTS)
    if quote is not None:
        return None if quote is True else (quote, True)
    if original is True or unchanged:
        return None
    if choice == "original":
        return lead, True
    if choice:
        hint = max((x for x in hints if x.name == choice), key=lambda x: x.certainty, default=None)
        if hint:
            return hint, True
    if need_score(kind, f) and rank is not None and rank >= THRESHOLD:
        if lead:
            return lead, True
        if hints:
            return max(hints, key=lambda x: x.certainty), True
    if lead:
        return lead, strict
    if hints and (
        strict or "possible" in f or need_score(kind, f) and rank is not None and rank >= 0.5
    ):
        return max(hints, key=lambda x: x.certainty), strict
    return None


def assess(turns, positions, refs, claim, *, strict=False, balanced=False, earlier=None):
    if len(turns) < 2 or len({turns[positions[k]].get("part") for k in refs}) > 1:
        return None
    selected = decide(prior.nearby(turns, positions, refs), refs, claim, strict=strict)
    if not selected:
        return None
    lead, take = selected
    if not take and earlier:
        return None
    mode = "strict" if strict else "balanced" if balanced else "auto"
    action = "withhold" if take else "remind"
    result = lead.public(mode, action)
    return (lead.code, result) if isinstance(lead, prior.Lead) else result
