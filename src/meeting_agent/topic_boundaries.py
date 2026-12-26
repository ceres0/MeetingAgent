"""Optional source-only protection of adjacent question/answer topic boundaries."""

import re

_PREFIX = re.compile(r"^\s*(?:\[\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\]\s*)?[^:：\n]{1,60}[:：]\s*")
_CORRECTION = re.compile(r"^(?:actually\b|correction\b|to clarify\b|更正|纠正|准确地说|应该说)", re.IGNORECASE)


def protect_dialogue_boundaries(transcript: str, cuts: list[int], turns: list) -> tuple[list[int], dict]:
    """Remove inferred cuts separating a question or explicit correction pair.

    The caller supplies only a single unmarked topic region. Explicit structural
    boundaries and safety caps are outside this policy and always take priority.
    It does not resolve pronouns or claim that two turns logically entail one another.
    """
    by_start = {turn.start: index for index, turn in enumerate(turns)}
    kept, protected = [], []
    for cut in cuts:
        index = by_start.get(cut)
        if index is None or index == 0:
            kept.append(cut)
            continue
        previous, following = turns[index - 1], turns[index]
        before = transcript[previous.start:previous.end].strip()
        after = transcript[following.start:following.end].lstrip()
        after = _PREFIX.sub("", after, count=1).lstrip()
        reason = None
        if previous.end == following.start and before.endswith(("?", "？")):
            reason = "adjacent_question_reply"
        elif previous.end == following.start and _CORRECTION.match(after):
            reason = "explicit_correction_reply"
        if reason is None:
            kept.append(cut)
        else:
            protected.append({"char_start": cut, "reason": reason})
    return kept, {"policy": "source-dialogue-guard-v1", "protected_boundaries": protected,
                  "protected_boundary_count": len(protected)}
