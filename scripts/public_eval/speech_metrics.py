"""Count edit operations and listening coverage. No recordings or excerpts in results."""

import math
from collections import Counter

from scripts.public_eval.speech_data import RATE, units


def compare(reference, hypothesis):
    from rapidfuzz.distance import Levenshtein

    scores = Counter(op.tag for op in Levenshtein.editops(reference, hypothesis))
    return {
        "units": len(reference),
        "hyp_units": len(hypothesis),
        "insert": scores["insert"],
        "delete": scores["delete"],
        "replace": scores["replace"],
        "edits": scores.total(),
    }


def score(turns, hypothesis, duration, lang):
    """Input and reference timestamps are in seconds on the original source clock."""
    import numpy as np

    ref = np.zeros(duration, dtype=np.int16)
    predicted = np.zeros(duration, dtype=bool)
    spans = []
    for r in turns:
        ref[round(r.start * RATE) : round(r.end * RATE)] += 1
    cursor = 0
    for row in hypothesis:
        start, end = round(row["start"] * RATE), round(row["end"] * RATE)
        if not 0 <= cursor <= start < end <= duration or not row["text"].strip():
            raise ValueError("invalid or overlapping output range")
        cursor = end
        if not units(row["text"], lang):
            continue
        spans.append(end - start)
        predicted[start:end] = True
    reference = " ".join(t.text for t in turns)
    output = " ".join(t["text"] for t in hypothesis)
    totals = Counter(compare(units(reference, lang), units(output, lang)))
    if lang == "zh":
        totals.update(
            digit_folded=compare(units(reference, lang, True), units(output, lang, True))["edits"]
        )
    totals.update(
        files=1,
        frames=duration,
        speech=int(np.count_nonzero(ref)),
        overlapping=int(np.count_nonzero(ref > 1)),
        uncovered=int(np.count_nonzero((ref > 0) & ~predicted)),
        outside=int(np.count_nonzero((ref == 0) & predicted)),
        segments=len(spans),
        turns=len(turns),
        no_reference=int(not turns),
        empty=int(not spans),
    )
    for r in turns:
        begin, end = round(r.start * RATE), round(r.end * RATE)
        short = (end - begin) <= RATE
        missed = int(not np.any(predicted[begin:end]))
        totals.update(short=int(short), missed=missed, missed_short=int(short) * missed)
    return totals, spans


def summary(counts, spans):
    def q(x):
        return round(sorted(spans)[math.ceil(len(spans) * x) - 1] * 1000 / RATE) if spans else None

    return {
        **dict(sorted(counts.items())),
        "median_ms": q(0.5),
        "p90_ms": q(0.9),
        "longest_ms": q(1.0),
        "error_pct": round(counts["edits"] * 100 / counts["units"], 2) if counts["units"] else None,
        "missed_time_pct": round(counts["uncovered"] * 100 / counts["speech"], 2)
        if counts["speech"]
        else None,
    }
