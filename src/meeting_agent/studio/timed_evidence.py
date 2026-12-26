"""Reorder direct English matches by local topic coverage on a recording clock."""

import math
import re
from collections import Counter

WINDOW = 20
SEPARATION = 60
MAX_GAP = 4
SHORTLIST = 36
FLOOR = 0.65


def _mid(turn):
    return (turn["start"] + turn["end"]) * 0.5


def eligible(turns, question):
    if len(turns) < 80 or re.search(r"[\d\"“”‘’「」《》\u3400-\u9fff]", question):
        return False
    prev = None
    for t in turns:
        if t.get("start") is None or t.get("end") is None or t["start"] >= t["end"]:
            return False
        if prev and prev.get("part") == t.get("part") and t["start"] < prev["start"]:
            return False
        prev = t
    return True


def neighbors(turns, anchor):
    """Retain overlaps, stop at a source boundary or a real break."""
    this = turns[anchor]
    middle = _mid(this)
    yield anchor, 0.0
    for direction in (-1, 1):
        last = anchor
        for _ in range(SHORTLIST):
            other = last + direction
            if other < 0 or other >= len(turns):
                break
            t = turns[other]
            if this.get("part") != t.get("part"):
                break
            before, after = (turns[last], t) if direction > 0 else (t, turns[last])
            if after["start"] - before["end"] > MAX_GAP:
                break
            delta = abs(_mid(t) - middle)
            if delta <= WINDOW:
                yield other, delta
            elif direction > 0 and t["start"] > middle + WINDOW:
                break
            last = other


def distinct(turns, current, alternative):
    """Offer a switch only when at least one additional minute is accessible."""
    return any(
        all(
            turns[i].get("part") != turns[j].get("part")
            or abs(_mid(turns[i]) - _mid(turns[j])) >= SEPARATION
            for j in current
        )
        for i in alternative
    )


def reorder(index, query, order, scores, first):
    weights = index.weights(query)
    if not weights or len(order) < 2 or scores[order[0]] <= 0:
        return order
    total = sum(weights.values())
    peak = scores[order[0]]
    turns = index.turns
    values = {}
    for i in order[:SHORTLIST]:
        counts = Counter()
        nearby = 0.0
        for j, distance in neighbors(turns, i):
            counts.update(k for k in index.tf[j] if k in weights)
            if i != j:
                nearby += scores[j] / peak / (1 + distance * 2 / WINDOW)
        coverage = sum(weights[k] for k in sorted(counts)) / total
        repeated = sum(weights[k] for k in sorted(counts) if counts[k] >= 2) / total
        values[i] = scores[i] / peak + 0.7 * coverage + 0.3 * math.log1p(nearby) + 0.4 * repeated
    ranked = sorted(values, key=lambda i: -values[i])
    # The old displayed lead may have been promoted for substantive wording.
    # Keep it even when repeated neighboring terminology beats it numerically.
    selected = [first]
    for i in ranked:
        if values[i] < FLOOR * values[ranked[0]]:
            break
        if all(
            turns[i].get("part") != turns[j].get("part")
            or abs(_mid(turns[i]) - _mid(turns[j])) >= SEPARATION
            for j in selected
        ):
            selected.append(i)
        if len(selected) == 5:
            break
    for i in ranked:
        if len(selected) == 5:
            break
        if i not in selected:
            selected.append(i)
    return selected + [i for i in order if i not in selected]
