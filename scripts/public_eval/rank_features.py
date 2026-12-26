"""Non-identifying evidence features from the question and the current meeting."""

import math
import re

from meeting_agent.studio.evidence import _speaker_query, focused_text, terms

WIDTH = 24
_ASK = re.compile(r"[?？]|\b(?:question|wondering|curious|explain)\b|请问|想问", re.I)
_FLOOR = re.compile(
    r"感谢|谢谢|欢迎|请坐|自我介绍|掌声|\b(?:thank|chair|go ahead|good morning|welcome)\b", re.I
)
_FILL = re.compile(r"\{(?:vocalsound|disfmarker|pause)\}|\b(?:um|uh|ah|oh|yeah)\b", re.I)


def table(index, question, ids, scores):
    ids = ids[:WIDTH]
    if not ids:
        return []
    query = focused_text(question) or question
    weights = index.weights(query)
    mass = math.fsum(weights.values()) or 1.0
    names = _speaker_query(question, index.turns)
    common = set(weights)
    maximum = max(scores[i] for i in ids) or 1
    ordered = list(terms(query))
    pairs = set(zip(ordered, ordered[1:], strict=False))
    profile = [index.length[i] for i in ids]
    typical = sum(profile) / len(profile) or 1
    rows = []
    for rank, i in enumerate(ids):
        t = index.turns[i]
        body = t["text"]
        words = set(index.tf[i]) & common
        tokens = list(terms(body))
        phrase = len(pairs.intersection(zip(tokens, tokens[1:], strict=False))) / max(1, len(pairs))
        ratio = scores[i] / maximum
        coverage = len(words) / max(1, len(common))
        matched = math.fsum(weights[key] for key in words) / mass
        named = bool(names and t.get("speaker") in names)
        response = bool(_ASK.search(body))
        signals = []
        for distance in (2, 8):
            near = set()
            density = 0
            previous_q = False
            count = 0
            speaker = False
            for direction in (-1, 1):
                chars = 0
                for step in range(1, distance + 1):
                    j = i + direction * step
                    if not 0 <= j < index.size:
                        break
                    neighbor = index.turns[j]
                    if t.get("part") != neighbor.get("part"):
                        break
                    chars += len(neighbor["text"])
                    if chars > 2000:
                        break
                    count += 1
                    support = common.intersection(index.tf[j])
                    near.update(support)
                    density += len(support) / max(1, len(common))
                    if step <= 2 and direction < 0:
                        previous_q |= bool(support and _ASK.search(neighbor["text"]))
                    speaker |= bool(support and names and neighbor.get("speaker") in names)
            signals.extend(
                (
                    len(near - words) / max(1, len(common)),
                    math.fsum(weights[key] for key in near) / mass,
                    density / max(1, count),
                    speaker,
                    previous_q,
                )
            )
        count = index.length[i]
        rows.append(
            (
                ratio,
                1 / (1 + rank),
                int(rank == 0),
                rank / len(ids),
                ratio**2,
                matched,
                coverage,
                matched * named,
                phrase,
                phrase * ratio,
                coverage**2,
                coverage == 1,
                max((weights[k] for k in words), default=0) / mass,
                query.casefold() in body.casefold(),
                min(1, len(common) / 10),
                min(1, count / 12),
                math.log1p(count) / 5,
                count < 4,
                min(2, count / max(index.average, 1)),
                min(2, count / typical),
                bool(names),
                named,
                not named and bool(names),
                i / index.size,
                math.log1p(index.size) / 7,
                min(1, index.average / 40),
                response,
                body.rstrip().endswith(("?", "？")),
                bool(_FLOOR.search(body)),
                bool(_FILL.search(body)),
                bool(re.search(r"\d", body)),
                bool(_ASK.search(body[:25])),
                t.get("speaker") is not None,
                ratio * response,
                ratio * math.log1p(count) / 5,
                math.fsum(min(3, index.tf[i][w]) for w in words) / max(1, len(common)),
                *signals,
            )
        )
    return rows


def scores_for(rows, coefficients):
    return [
        coefficients[0] + math.fsum(x * w for x, w in zip(row, coefficients[1:], strict=True))
        for row in rows
    ]


def rerank(values, strength):
    if not values:
        return []
    low, high = min(values), max(values)
    norm = [(v - low) / max(1e-8, high - low) for v in values]
    return sorted(
        range(len(values)), key=lambda j: -(norm[j] * strength + (1 - strength) * 4 / (4 + j))
    )
