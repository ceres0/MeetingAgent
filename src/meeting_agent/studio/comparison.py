"""Surface extraction disagreements without silently choosing a winner."""

import re
from collections import defaultdict

from meeting_agent.retrieval import tokenize


def _similarity(left, right):
    a, b = set(tokenize(left["text"])), set(tokenize(right["text"]))
    return len(a & b) / max(1, min(len(a), len(b)))


def _differences(local, model):
    fields = []
    if local["owner"] != model["owner"]:
        fields.append("owner")
    if (local["due_date"] or local.get("due_raw")) != (model["due_date"] or model.get("due_raw")):
        fields.append("due")
    if bool(local.get("condition")) != bool(model.get("condition")):
        fields.append("condition")
    if _similarity(local, model) < 0.25 or re.findall(
        r"\d+(?:\.\d+)?", local["text"]
    ) != re.findall(r"\d+(?:\.\d+)?", model["text"]):
        fields.append("subject")
    return fields


def compare_actions(local, model):
    """Only pair unambiguous candidates sharing a reference.

    Matching is for display only and cannot create a task, change a field, or
    suppress a user's existing selection. Multi-action turns require shared
    subject text or are presented separately.
    """
    if not model:
        return []
    by_ref = defaultdict(set)
    for i, action in enumerate(local["actions"]):
        for ref in action["refs"]:
            by_ref[ref].add(i)
    pairs, used = [], set()
    for candidate in model["actions"]:
        possible = set().union(*(by_ref[ref] for ref in candidate["refs"])) - used
        if len(possible) > 1:
            possible = {i for i in possible if _similarity(local["actions"][i], candidate) >= 0.65}
        if len(possible) != 1:
            pairs.append({"fields": ["model_only"], "model": candidate, "local": None})
            continue
        i = possible.pop()
        match = local["actions"][i]
        used.add(i)
        if fields := _differences(match, candidate):
            pairs.append({"fields": fields, "model": candidate, "local": match})
    pairs.extend(
        {"fields": ["local_only"], "local": item, "model": None}
        for i, item in enumerate(local["actions"])
        if i not in used
    )
    return pairs
