"""Original document-level feature set retained for ablation only."""

from meeting_agent.studio.evidence_alignment import GROUPS, mapping, scan


def strength(t, at, side):
    # Weigh words near a qualifier more than distant shared topic words.
    indices = (
        range(t.end, min(t.end + 14, t.right))
        if side == "right"
        else range(t.start - 1, max(t.left - 1, t.start - 11), -1)
    )
    hits = [(i, at[j]) for i, j in enumerate(indices) if j in at]
    if not hits:
        return 0.0, []
    weight = sum(1 / (1 + i / 4) for i, _ in hits)
    magnitude = min(1.0, weight / 3.5)
    return magnitude, [pos for _, pos in hits]


def compatible(kind, other):
    return kind == other or any(kind in g and other in g for g in GROUPS)


def features(source, claim):
    """Document-independent numerical features. No names, IDs, model or scores."""
    a, left = scan(source)
    b, right = scan(claim)
    if not a or not b or len(a) > 600 or len(b) > 800:
        return {}
    forward, reverse = mapping(a, b)
    coverage = len(forward) / len(b)
    data = {
        "retention": coverage,
        "fraction": min(1.0, len(b) / len(a)),
        "novel": min(1.0, (len(b) - len(reverse)) / 10),
    }
    for start, (tags, opposite, index) in zip(
        ("drop", "add"), ((left, right, forward), (right, left, reverse)), strict=True
    ):
        for t in tags:
            before, lo = strength(t, index, "left")
            after, hi = strength(t, index, "right")
            context = hi[:5] + lo[:3]
            if not context:
                continue
            near = [
                q
                for q in opposite
                if any(q.left <= p < q.right and abs(p - q.start) < 16 for p in context)
            ]
            if any(q.kind == t.kind for q in near):
                continue
            # Suppress unchanged morphemes whose wider tokenization changed.
            if all(k in index for k in range(t.start, t.end)):
                continue
            weight = max(after, before * 0.60)
            if not hi and t.end < t.right - 2:
                weight *= 0.3
            if any(compatible(t.kind, q.kind) for q in near):
                weight *= 0.15
            feature = start + "." + t.kind
            data[feature] = max(data.get(feature, 0), weight)
            if start == "drop":
                if any(q.kind in ("done", "current", "certain", "absolute") for q in near):
                    data["strong." + t.kind] = max(data.get("strong." + t.kind, 0), weight)
                data["attached." + t.kind] = max(
                    data.get("attached." + t.kind, 0), min(after, before)
                )
    return data
