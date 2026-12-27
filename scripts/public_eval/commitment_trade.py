"""Compare review caps on development documents. A line counts once, even across split turns."""

import json
from collections import Counter
from itertools import product
from statistics import median

from meeting_agent.studio.spoken_work import ranked
from scripts.public_eval.commitment_eval import DEST, cases, material, sources


def sweep():
    lookup = cases()
    docs = []
    for split, key, body in sources(Counter()):
        if split != "dev":
            continue
        raw = material(body)
        turns = raw["turns"]
        locations = {t["id"]: t["source_line"] for t in turns}
        candidates = [(score, locations[v["ref"]]) for score, v in ranked(turns, set())]
        annotated = {index: tag for _, index, tag in lookup[key]}
        docs.append((candidates, annotated))
    points = []
    for cap, floor in product((2, 3, 4, 6), (8, 9, 10, 11, 12, 13, 14)):
        labels = Counter()
        sizes = []
        for rows, judged in docs:
            allowed = {i for score, i in rows[:cap] if score >= floor}
            labels.update(judged[i] for i in allowed if i in judged)
            sizes.append(len(allowed))
        points.append(
            dict(
                cap=cap,
                floor=floor,
                total=sum(sizes),
                median=median(sizes),
                firm=labels["P"] + labels["G"],
                request=labels["R"],
                conditional=labels["C"],
                negative=labels["D"] + labels["I"] + labels["N"],
            )
        )
    return points


if __name__ == "__main__":
    data = sweep()
    (DEST / "signals-trade.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print("cap floor total median firm request conditional negative")
    for row in data:
        print(*row.values())
