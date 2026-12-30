"""Require more evidence to suppress a summary than to check a named relation.

The route is determined by the actual claim and the cited span contrast.
Costs and calibrated scores are not presented as truth probabilities. These
settings are build profiles for a paired replay, not request parameters.
"""

from meeting_agent.studio import support_probe

PROFILE = {"targeted": 0.0, "corroborated": 0.25, "conservative_review": 0.5}


def condition(kind, text, facts):
    """A lower cutoff requires both a specific binding and a competing reading."""
    if kind in ("voice", "summary", "role"):
        if max(facts.get("x_lost_speaker", 0), facts.get("x_unquoted_identity", 0)) > 0.25 and (
            facts.get("p_speaker", 0) > 0.10 or facts.get("x_unknown_label")
        ):
            return 1.0
        if kind == "role" and not facts.get("x_lost_speaker"):
            return 2.5
        return 1.75
    if kind in ("edge", "purpose", "outside"):
        # Standalone change verbs can be enumeration. They do not by
        # themselves state a means or an intention.
        arrow = support_probe.INSTRUMENT.search(text) or (
            facts.get("purpose") and support_probe.OBJECTIVE.search(text)
        )
        weak = facts.get("p_edge_weak", 0) >= 0.60 and facts.get("p_edge_local", 1) < 0.45
        # For a multi-topic digest a weak match and a relation cue may
        # refer to different sentences. Do not pool them into one veto.
        if (
            len(
                [
                    row
                    for row in text.replace("；", "。").replace(";", "。").split("。")
                    if row.strip()
                ]
            )
            > 1
        ):
            return 2.5 if kind == "outside" else 1.75
        if (
            arrow
            and weak
            and (
                facts.get("trace_goal")
                or facts.get("x_inferred", 0) > 0.12
                or facts.get("p_added_goal", 0) > 0.12
            )
        ):
            return 1.0
        if arrow and weak and kind != "outside":
            return 1.25
        if kind == "outside":
            return 2.5
        return 1.75
    if kind == "premise" and facts.get("x_asking") == 0 and facts.get("p_speaker", 0) > 0.12:
        return 1.25
    return 1.75


def cut(mode, kind, text, refs, values):
    return condition(kind, text, values) + PROFILE[mode]
