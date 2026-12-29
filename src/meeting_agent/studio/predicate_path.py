"""Local evidence projections for the scope of one predicate at a time.

No speaker name, word identity or numeric value leaves this function. We
compare five support sets for each phrase rather than comparing all its
words to every word uttered in the meeting. Forward costs expose a path
which needs a speaker switch or a jump across unrelated questions.
"""

import re
from collections import Counter
from dataclasses import dataclass
from math import fsum

from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import clause_trace as cues
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import support_alignment as align

SEPARATOR = re.compile("[。!?！？；;\\n]")
# Correlated scopes. Matching the predicate without its condition, modal,
# speaker or negative is not the same as matching both at the same place.
AXES = (
    ("intent", paths.EXPECTED),
    ("stage", paths.DONE),
    ("condition", paths.links.CONDITION),
    ("neg", paths.CONFLICT),
    ("proposal", cues.MODAL),
    ("question", cues.QUESTION),
    ("actor", roles.SUBJECT),
    ("task", paths.DUTY),
    ("role", roles.ACTIVITY),
    ("speech", paths.ACT),
    ("causal", align.RELATION),
    ("goal", cues.CONCEPT),
    ("verb", paths.RELATION),
)
LIMIT = 144


@dataclass(frozen=True)
class Passage:
    unit: object
    sentence: int
    bag: frozenset
    masks: dict
    flags: frozenset
    labels: frozenset


def labels(text):
    return frozenset(roles.ROLE_TYPES.get(t, t) for t in roles.SUBJECT.findall(text))


def flags(text):
    return frozenset(k for k, p in AXES if p.search(text))


def passages(local, refs):
    previous = None
    sentence = 0
    for unit in paths.units(local, refs):
        raw = local[unit.row]["text"]
        if (
            not previous
            or previous.row != unit.row
            or SEPARATOR.search(raw[previous.end : unit.start])
        ):
            sentence += 1
        previous = unit
        yield Passage(
            unit,
            sentence,
            frozenset(paths.grams(unit.text)),
            align.index(paths.words(unit.text)),
            flags(unit.text),
            labels(unit.text),
        )


def link(rows, prior, values):
    """Reward a coherent path across adjacent predicates. Free restarts
    happen outside the claim, never between two terms of one purpose."""
    if not prior:
        return values
    best = max(prior)
    result = []
    by_sentence = {}
    by_turn = {}
    for p, x in zip(rows, prior, strict=True):
        by_sentence[p.sentence] = max(x, by_sentence.get(p.sentence, -1.0))
        by_turn[p.unit.row] = max(x, by_turn.get(p.unit.row, -1.0))
    for j, (p, v) in enumerate(zip(rows, values, strict=True)):
        chain = max(
            prior[j], best - 0.48, by_sentence[p.sentence] - 0.16, by_turn[p.unit.row] - 0.33
        )
        if j and rows[j - 1].unit.row == p.unit.row:
            chain = max(chain, prior[j - 1] - 0.055)
        result.append(chain + v)
    return result


def measure(local, refs, claim):
    from itertools import islice

    rows = list(islice(passages(local, refs), LIMIT + 1))
    if not rows or len(rows) > LIMIT:
        return {}, []
    name = roles.norm(claim)
    names = sorted(
        {v.unit.speaker for v in rows if 2 <= len(v.unit.speaker) <= 32}, key=lambda v: (-len(v), v)
    )
    clauses = list(align.clauses(name, names))
    if not 1 <= len(clauses) <= 28:
        return {}, []
    active = [p for p in rows if p.unit.cited]
    if not active:
        return {}, []
    f = {}

    def add(k, v=1.0):
        if v > 0:
            f[k] = max(f.get(k, 0), round(min(v, 1.0), 6))

    def point(p):
        return dict(
            ref=local[p.unit.row]["id"],
            start=p.unit.start,
            end=p.unit.end,
            cited=p.unit.cited,
            kind="anchor" if p.unit.cited else "contrast",
        )

    best_points = []
    distance = 0
    ranking = -1
    chain = []
    common = Counter(a for p in active for a in p.bag)
    used = set()
    scores = []
    prev = None
    total = 0
    for speaker, phrase, _named in clauses:
        body = paths.words(phrase)
        pair = set(paths.grams(phrase))
        if len(body) < 3 or not pair:
            continue
        axes = flags(phrase)
        actors = labels(phrase)
        weights = {a: 1 / (1 + common[a]) ** 0.5 for a in pair}
        # Use fsum for order-independent float results.
        denom = fsum(weights.values())

        def support(p, pair=pair, weights=weights, denom=denom, body=body):
            lexical = fsum(weights[k] for k in pair & p.bag) / denom
            return 0.55 * lexical + 0.45 * align.subsequence(body, p.masks)

        values = [support(p) for p in rows]
        within = [v if p.unit.cited else 0 for p, v in zip(rows, values, strict=True)]
        j = max(
            range(len(rows)),
            key=lambda i: (within[i], rows[i].unit.cited, not rows[i].unit.question),
        )
        k = max(
            range(len(rows)),
            key=lambda i: (values[i], rows[i].unit.cited, not rows[i].unit.question),
        )
        target = rows[j]
        fit = within[j]
        total += 1
        scores.append(fit)
        used.add(target.sentence)
        chain = link(rows, chain, within)

        def best(test, within=within):
            return max((x for p, x in zip(rows, within, strict=True) if test(p)), default=0.0)

        loss = values[k] - fit
        add("uncited", loss)
        add("nonquestion", fit - best(lambda p: not p.unit.question))
        add("quote", body in paths.words(target.unit.text))
        if speaker:
            shift = fit - best(lambda p, who=speaker: p.unit.speaker == who)
            add("speaker", shift)
            loss = max(shift, loss)
        if actors:
            lost = fit - best(lambda p, actors=actors: actors.issubset(p.labels))
            add("role_loss", lost)
            add("role_clash", lost if target.labels and target.labels.isdisjoint(actors) else 0)
            add("weak_role", 1 - best(lambda p, actors=actors: actors.issubset(p.labels)))
            loss = max(lost, loss)
        for axis, _ in AXES:
            if axis in axes:
                gap = fit - best(lambda p, m=axis: m in p.flags)
                add("added_" + axis, gap)
                if axis in ("goal", "causal", "role", "task", "intent", "neg", "stage"):
                    loss = max(loss, gap)
            elif axis in target.flags:
                add("lost_" + axis, fit)
        edge = bool(axes.intersection(("goal", "verb", "causal")))
        if edge:
            add("edge_weak", 1 - fit)
            add("edge_local", fit)
        if prev:
            old, oldfit, oldindex = prev
            joint = min(fit, oldfit)
            if old.unit.row != target.unit.row:
                add("other_turn", joint)
                if old.unit.speaker != target.unit.speaker:
                    add("other_speaker", joint)
            if target.sentence != old.sentence:
                add("different", joint)
                if edge:
                    add("split_edge", joint)
                    loss = max(loss, joint)
            if oldindex > j:
                add("reverse", joint)
                if edge:
                    add("reverse_edge", joint)
            distance += min(abs(j - oldindex), 10) / 10
        if loss > ranking:
            ranking = loss
            best_points = [point(target)]
            if k != j and values[k] > fit:
                best_points.append(point(rows[k]))
            elif prev and prev[2] != j:
                best_points.append(point(prev[0]))
        prev = target, fit, j
    if not scores:
        return {}, []
    add("path", max(chain) / total)
    add("path_loss", (fsum(scores) - max(chain)) / max(total - 1, 1))
    add("displacement", distance / max(total - 1, 1))
    add("average", fsum(scores) / total)
    add("minimum", min(scores))
    add("gap", max(scores) - min(scores))
    add("uncertain", sum(v < 0.47 for v in scores) / total)
    add("spread", len(used) / total)
    add("fragmentation", len(used) / 7)
    add("anchor", max(scores))
    return f, best_points
