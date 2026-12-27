"""Separate diagnostic for longer summaries. Select by reference words, not by model verdict."""

import json
import re
from collections import Counter

from meeting_agent.studio.evidence import terms
from scripts.public_eval.claim_cases import WORK
from scripts.public_eval.sources import digest, records


def select():
    rows = []
    stats = Counter()
    for source in ("vcsum", "academic", "committee"):
        for split in ("dev", "test"):
            for d in records(source, split):
                for i, q in enumerate(d.queries):
                    indexes = sorted({j for a, b in q.spans for j in range(a, b + 1)})
                    reference = q.reference.strip()
                    if (
                        len(indexes) <= 5
                        and sum(len(d.turns[j][1]) for j in indexes) <= 500
                        and len(q.reference) <= 200
                    ):
                        stats["short"] += 1
                        continue
                    if not reference or len(reference) > 800:
                        stats["empty_or_over_800"] += 1
                        continue
                    words = set(terms(reference))
                    options = []
                    for j in indexes:
                        for loc, part in enumerate(
                            re.split(r"(?<=[。！？])|(?<=[.?!])\s+", d.turns[j][1])
                        ):
                            if not 6 <= len(part) <= 350:
                                continue
                            score = len(set(terms(part)) & words)
                            if score:
                                options.append((-score, j, loc, part))
                    if not options:
                        stats["no_overlap"] += 1
                        continue
                    chosen = sorted(sorted(options)[:3], key=lambda v: v[1:3])
                    rows.append(
                        [
                            split,
                            source,
                            digest(f"{d.uid}:{i}"),
                            [x[-1] for x in chosen],
                            q.reference,
                        ]
                    )
                    stats["selected"] += 1
    text = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    file = WORK / "selected.json"
    if file.exists() and file.read_text() != text:
        raise ValueError("reference projection changed")
    file.write_text(text)
    print(stats, digest(text))


if __name__ == "__main__":
    select()
