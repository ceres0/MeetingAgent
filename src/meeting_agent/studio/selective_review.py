"""Select independent checks by support needed, with an abstaining learned policy."""

from dataclasses import dataclass
from math import fsum

from meeting_agent.studio import semantic_policy as policy
from meeting_agent.studio import semantic_probes as probes
from meeting_agent.studio.automatic_review import choose as previous
from meeting_agent.studio.claim_edges import REL, bind
from meeting_agent.studio.edit_support import Change, flatten, identify
from meeting_agent.studio.relation_safety import BOUNDARY, direct_conflict, directed
from meeting_agent.studio.selective_weights import WEIGHTS
from meeting_agent.studio.support_graph import view

ALL = (probes.figures, probes.owners, probes.causes, probes.modality)


@dataclass(frozen=True)
class Evidence:
    observations: list[Change]
    tasks: tuple[str, ...]
    direct: bool


def tasks(source, claim):
    # Dispatch by the variables a verifier can actually bind. The same
    # checks run unconditionally in the exhaustive control.
    normalized = probes.compact(claim)[0]
    if any(q.isdigit() for q in normalized):
        yield probes.figures
    if REL.search(normalized) or any(
        term in normalized for term in ("通过", "借助", "利用", "凭借", "直接", "间接")
    ):
        yield probes.owners
    if probes.DIRECT.search(normalized):
        yield probes.causes
    premise = probes.compact(source)[0]
    if probes.POSSIBLE.search(premise) or probes.CONDITION.search(premise):
        yield probes.modality


def collect(source, claim, exhaustive=False):
    a, b = view(source), view(claim)
    direct = next(direct_conflict(a, b), None)
    if direct and not exhaustive:
        return Evidence(
            [Change(direct.kind, tuple(direct.span(a)), {"conflict": 1.0})], ("direction",), True
        )
    todo = ALL if exhaustive else tuple(tasks(source, claim))
    observations = list(probes.audit(source, claim, todo))
    linked = {pair for pair, _, _ in directed(a)}
    claims = [pair for pair, _, _ in directed(b)]
    supported = bool(claims) and all(p in linked for p in claims)
    for edge, span in bind(source, claim):
        if edge.kind == "S" and BOUNDARY.search(source[span[0] : span[1]]):
            continue
        if edge.kind == "C" and supported:
            continue
        if edge.channel in policy.DIRECT and direct is None:
            direct = edge
        observations.append(Change(edge.kind, tuple(span), {"edge." + edge.channel: 1.0}))
    if direct:
        observations = [Change(direct.kind, tuple(direct.span(a)), {"conflict": 1.0})]
    return Evidence(
        observations, ("direction", "binding", *(fn.__name__ for fn in todo)), bool(direct)
    )


def representation(observations, edits):
    """Aggregate similar contextual edits. Do not fit names or literal content."""
    facts = flatten(observations)
    terms = flatten(edits)
    out = {}
    for k, v in terms.items():
        if k.count(".") <= 1:
            out[k] = v
        elif k.endswith(
            (
                ".instead",
                ".quantity",
                ".inverted",
                ".cause",
                ".tight",
                ".other_label",
                ".different_owner",
            )
        ):
            out[k] = v
    for name in facts:
        out[name] = 1.0
    if facts:
        out["supported_edit"] = 1.0
        if any(x.topic == y.topic for x in observations for y in edits):
            out["same_topic"] = 1.0
        if any(
            max(x.span[0], y.span[0]) < min(x.span[1], y.span[1])
            for x in observations
            for y in edits
        ):
            out["same_position"] = 1.0
        if len(observations) > 1:
            out["multiple"] = 1.0
    return out


def score(signals):
    return WEIGHTS["bias"] + fsum(WEIGHTS.get(k, 0) * v for k, v in signals.items())


def eligible(s, t):
    if not s or not t or s == t or len(s) > 600 or len(t) > 800:
        return False
    text = t.strip().rstrip("。！？!?；;")
    return bool(text) and all(text != part.strip() for part in BOUNDARY.split(s))


# A paired quantity, transferred actor, or an explicit link has an
# independent witness. A missing phrase alone must clear a higher bar.
MATCH = {
    "test.precision.same",
    "test.precision.all",
    "test.window",
    "test.denominator",
    "test.adjacent_role",
    "test.inherit",
    "test.temporal",
    "test.explicit",
    "test.condition",
    "test.strength",
    "edge.base",
    "edge.extent",
    "edge.basis",
    "edge.period",
    "edge.force",
    "edge.reverse",
}
SUPPORTED_CUT = -2.0
WEAK_CUT = 1.0
FLAT_CUT = -0.5


def certified(facts):
    return bool(MATCH.intersection(facts))


def select(facts, value, *, strict=False, fixed=False):
    if not facts:
        return False
    if strict or "conflict" in facts:
        return True
    if fixed:
        return value >= FLAT_CUT
    return value >= (SUPPORTED_CUT if certified(facts) else WEAK_CUT)


def choose(source, claim, *, strict=False, exhaustive=False, fixed=False, trace=None):
    old = previous(source, claim, strict=strict)
    if not eligible(source, claim) or (not exhaustive and old.action == "withhold"):
        return old
    evidence = collect(source, claim, exhaustive)
    if trace is not None:
        trace.extend(evidence.tasks)
    marks = evidence.observations
    if not marks and not exhaustive:
        return old
    value = 0.0
    if exhaustive or not (strict or evidence.direct):
        if trace is not None:
            trace.append("model")
        value = score(representation(marks, identify(source, claim)))
    if not marks or old.action == "withhold":
        return old
    take = select(flatten(marks), value, strict=strict, fixed=fixed)
    if not take and old.action == "remind":
        return old
    best = max(
        marks, key=lambda v: (certified(v.features), sum(WEIGHTS.get(k, 0) for k in v.features))
    )
    return policy.RelationChoice(
        policy.ISSUES[best.topic],
        list(best.span),
        "withhold" if take else "remind",
        old.mode,
        "semantic",
        old.attempts + ("semantic",),
    )
