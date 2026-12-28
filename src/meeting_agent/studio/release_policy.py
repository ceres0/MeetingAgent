"""The 1.52 detector missed the adoption gate. Surface new leads for review only."""

from dataclasses import replace

from meeting_agent.studio.automatic_review import choose as previous
from meeting_agent.studio.relation_safety import checked


def choose(source, claim, *, strict=False):
    result = checked(source, claim, strict=strict)
    if strict or result.check != "semantic":
        return result
    old = previous(source, claim)
    if old.action != "pass":
        return old
    return replace(result, action="remind")
