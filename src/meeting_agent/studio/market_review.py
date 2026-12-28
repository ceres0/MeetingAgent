"""Support recheck with an ensemble calibrated by historical batch, without network access."""

import re
from dataclasses import dataclass
from math import fsum

from meeting_agent.studio import selective_review as prior
from meeting_agent.studio.automatic_review import choose as original
from meeting_agent.studio.edit_support import flatten, identify
from meeting_agent.studio.market_weights import COEFFICIENTS, THRESHOLD
from meeting_agent.studio.scope_projection import CUE, ROLE_LINK, TIE, project, substitutions
from meeting_agent.studio.semantic_policy import ISSUES, RelationChoice


@dataclass(frozen=True)
class Review:
    observations: list
    direct: bool
    strict_signal: str | None
    attempted: tuple[str, ...]


def supported(item, source, claim):
    """Discard false premises when an alternative local reading is present."""
    lo, hi = item.span
    if "test.condition" in item.features:
        if source[lo:hi] == "若" and source[hi : hi + 1] == "干":
            return True
    if "test.outlook" in item.features:
        if source[lo:hi] == "计划" and source[hi : hi + 1] in ("书", "表"):
            return True
    if "test.causal" in item.features:
        # The same framing already relates the endpoints, although a
        # modifier like "相关" may look like mere correlation on its own.
        a = source[max(0, lo - 14) : hi + 12]
        if re.search("受[^。；]{1,35}影响", a) and re.search("受[^。；]{1,35}影响", claim):
            return True
        if any(
            word in a and word in claim
            for word in ("造成", "导致", "引发", "带动", "推动", "促进", "使得", "源于")
        ):
            return True
    return False


def review(source, claim, old, exhaustive=False):
    report = prior.collect(source, claim, exhaustive)
    attempted = list(report.tasks)
    if report.direct and not exhaustive:
        return Review(report.observations, True, old.issue, tuple(attempted))
    observations = [e for e in report.observations if not supported(e, source, claim)]
    if exhaustive or CUE.search(source):
        attempted.append("project")
        added = list(project(source, claim))
        if not report.direct:
            observations.extend(added)
    if exhaustive or ROLE_LINK.search(claim) or TIE.search(source):
        attempted.append("roles")
        if not report.direct:
            observations.extend(substitutions(source, claim))
    return Review(observations, report.direct, old.issue, tuple(attempted))


def features(report, source, claim):
    values = {}
    facts = flatten(report.observations)
    if report.strict_signal:
        values["alert." + report.strict_signal] = 1.0
    for k in facts:
        values[k] = 1.0
    for topic in ("T", "S", "C"):
        items = [m for m in report.observations if m.topic == topic]
        if len(items) > 1:
            values["plural." + topic] = 1.0
    edits = identify(source, claim)
    # Test for support using the original neighborhood. Comparing the
    # same occurrence is stronger than any edit anywhere in the answer.
    for item in report.observations:
        family = next(iter(item.features))
        for e in edits:
            overlap = max(item.span[0], e.span[0]) < min(item.span[1], e.span[1])
            if overlap and e.topic == item.topic:
                values["match." + family] = 1.0
    if report.strict_signal:
        for k in facts:
            if k.count(".") == 1:
                values["second." + k] = 1.0
    if prior.certified(facts):
        values["anchored"] = 1.0
    if any(k.startswith("project.") for k in facts) and any(
        k.startswith(("test.", "edge.")) for k in facts
    ):
        values["two_views"] = 1.0
    if {"swap.actor", "swap.connector", "swap.affiliation"} & facts.keys():
        values["anchored"] = 1.0
        values["transfer"] = 1.0
    if report.strict_signal and (
        "lost_time" in facts or "project.subset.category" in facts or "project.condition" in facts
    ):
        values["anchored"] = 1.0
        values["cross_check"] = 1.0
    if "project.rank.comparison" in facts and "project.rank.survives" in facts:
        values["anchored"] = 1.0
    return values


def scores(values):
    return [w["bias"] + fsum(w.get(k, 0) * v for k, v in values.items()) for w in COEFFICIENTS]


def choose(source, claim, *, strict=False, exhaustive=False, trace=None):
    old = original(source, claim, strict=strict)
    if not prior.eligible(source, claim) or old.action == "withhold" and not exhaustive:
        return old
    report = review(source, claim, old, exhaustive)
    if trace is not None:
        trace.extend(report.attempted)
    signals = report.observations
    if not signals and not exhaustive:
        return old
    decision = report.direct
    predicted = []
    if exhaustive or (not strict and not decision):
        if trace is not None:
            trace.append("model")
        vector = features(report, source, claim)
        predicted = scores(vector)
        decision = decision or (
            "anchored" in vector and fsum(predicted) / len(predicted) >= THRESHOLD
        )
    if old.action == "withhold" or not signals:
        return old
    # Avoid a notification on every deletion. Weak edits remain visible
    # without a new warning when even the most permissive model disagrees.
    if (
        not (strict or decision)
        and max(predicted) < THRESHOLD
        and not prior.certified(flatten(signals))
    ):
        return old
    veto = strict or decision
    if not veto and old.action == "remind":
        return old
    chosen = max(
        signals,
        key=lambda e: (
            prior.certified(e.features),
            sum(w.get(k, 0) for w in COEFFICIENTS for k in e.features),
        ),
    )
    return RelationChoice(
        ISSUES[chosen.topic],
        list(chosen.span),
        "withhold" if veto else "remind",
        old.mode,
        "semantic",
        old.attempts + ("semantic",),
    )


def advise(source, claim, *, strict=False):
    """Fallback selected only if the confirmation gate fails."""
    from dataclasses import replace

    outcome = choose(source, claim, strict=strict)
    if strict or outcome.check != "semantic":
        return outcome
    baseline = original(source, claim)
    if baseline.action != "pass":
        return baseline
    return replace(outcome, action="remind")
