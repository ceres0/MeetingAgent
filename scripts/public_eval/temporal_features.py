"""Local temporal context features for directly matching, timestamped evidence."""

import math
import re
from collections import Counter

LIMIT = 36
RADII = (6, 20, 60)
GAP = 4


def valid(turns):
    if len(turns) < 80:
        return False
    last = None
    for r in turns:
        if r.get("start") is None or r.get("end") is None or r["start"] >= r["end"]:
            return False
        if last and r.get("part") == last.get("part") and r["start"] < last["start"]:
            return False
        last = r
    return True


def context(turns, i):
    t = turns[i]
    middle = (t["end"] + t["start"]) * 0.5
    yield i, 0.0
    for direction in (-1, 1):
        pos = i
        for _ in range(36):
            nxt = pos + direction
            if nxt < 0 or nxt >= len(turns):
                break
            other = turns[nxt]
            if t.get("part") != other.get("part"):
                break
            before, after = (turns[pos], other) if direction > 0 else (other, turns[pos])
            if after["start"] - before["end"] > GAP:
                break
            delta = (other["start"] + other["end"]) * 0.5 - middle
            if abs(delta) > max(RADII):
                # Overlapping speech can have a later start but an earlier end.
                if direction > 0 and other["start"] > middle + max(RADII):
                    break
            else:
                yield nxt, delta
            pos = nxt


def features(index, q, order, scores, tokenize):
    if not order:
        return {}
    weights = index.weights(q)
    keys = set(weights)
    if not keys:
        return {}
    turns = index.turns
    total = sum(weights.values())
    top = max(weights.values())

    def mass(items):
        return sum(weights[k] for k in sorted(items)) / total

    ordered = list(tokenize(q))
    pairs = set(zip(ordered, ordered[1:], strict=False))
    values = {}
    for rank, i in enumerate(order[:LIMIT]):
        t = turns[i]
        direct = keys.intersection(index.tf[i])
        boost = scores[i] / scores[order[0]]
        words = list(tokenize(t["text"]))
        pairs_found = len(pairs.intersection(zip(words, words[1:], strict=False)))
        row = [
            boost,
            rank == 0,
            rank < 5,
            1 / (rank + 1),
            mass(direct),
            len(direct) / len(keys),
            len(direct) > 1,
            len(direct) > 2,
            max((weights[v] for v in direct), default=0.0) / top,
            sum(index.tf[i][v] for v in direct) / max(1, index.length[i]),
            min(len(words), 16) / 16,
            min(len(words), 40) / 40,
            min(10.0, t["end"] - t["start"]) / 10,
            "?" in t["text"],
            bool(
                re.search(
                    r"\b(?:because|so that|rather than|for example|such as|means|reason|problem|think|solution|issue)\b",
                    t["text"],
                    re.I,
                )
            ),
            min(2, pairs_found) / 2,
        ]
        near = list(context(turns, i))
        for radius in RADII:
            counts = Counter()
            peak = energy = repeat = count = 0.0
            range_keys = set()
            different = set()
            for j, gap in near:
                if abs(gap) > radius:
                    continue
                match = keys.intersection(index.tf[j])
                counts.update(match)
                range_keys.update(match)
                if j == i:
                    continue
                peak = max(peak, scores[j] / scores[order[0]])
                energy += scores[j] / scores[order[0]] / (1 + abs(gap) * 2 / radius)
                if match:
                    count += 1
                    if direct & match:
                        repeat += 1
                    different.update(match - direct)
            row.extend(
                [
                    mass(range_keys),
                    len(range_keys) / len(keys),
                    mass(different),
                    peak,
                    math.log1p(energy),
                    math.log1p(repeat),
                    math.log1p(count),
                    mass({k for k, v in counts.items() if v >= 2}),
                ]
            )
        values[i] = row
    return values
