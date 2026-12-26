"""Select the conservative evidence option under per-source recall floors, training only."""

from collections import defaultdict

from meeting_agent.studio.constraints import absent, literal_requirements
from meeting_agent.studio.evidence import EvidenceIndex, terms
from scripts.public_eval.collect import HOME
from scripts.public_eval.negative_controls import controls
from scripts.public_eval.press import meetings
from scripts.public_eval.score import build
from scripts.public_eval.sources import records
from scripts.public_eval.summarize import write


def data(domain):
    corpus = list(
        meetings("train", with_questions=False) if domain == "stats" else records(domain, "train")
    )
    wrong = defaultdict(list)
    for i, j, k in controls(corpus):
        wrong[k].append(corpus[i].queries[j])
    for i, r in enumerate(corpus):
        doc, projection = build(r)
        turns = doc["turns"]
        index = EvidenceIndex(turns)
        indexes = {t["id"]: i for i, t in enumerate(turns)}
        for is_wrong, queries in ((False, r.queries), (True, wrong[i])):
            for q in queries:
                candidates, ok = index.candidates(q.question, 16)
                ids = [indexes[t["id"]] for t in candidates]
                strength = index.support(q.question, ids)
                literal = literal_requirements(q.question)
                missing = len(absent(literal, [t["text"] for t in candidates[:5]]))
                keys = set(terms(q.question))
                support = max(
                    [len(keys & set(index.tf[k])) / max(1, len(keys)) for k in ids[:5]] or [0]
                )
                positions = [projection[t["id"]] for t in candidates[:5]]
                found = any(a <= v <= b for v in positions for a, b in q.spans)
                yield (is_wrong, ok, found, strength, missing, support)


def grade(rows, threshold, allowed, minimum):
    negatives = sum(r[0] for r in rows)
    abstained = sum(
        not (ok and mass >= threshold and missing <= allowed and support >= minimum)
        for neg, ok, _, mass, missing, support in rows
        if neg
    )
    hits = sum(
        ok and found and mass >= threshold and missing <= allowed and support >= minimum
        for neg, ok, found, mass, missing, support in rows
        if not neg
    )
    return {
        "queries": len(rows) - negatives,
        "hit5": hits,
        "controls": negatives,
        "abstentions": abstained,
    }


if __name__ == "__main__":
    bank = {}
    for domain in ("stats", "mot", "vcsum"):
        bank[domain] = list(data(domain))
    reference = {k: grade(v, 0, 99, 0) for k, v in bank.items()}
    allowed = []
    for threshold in (0.27, 0.29, 0.31, 0.33, 0.35, 0.37, 0.39, 0.41, 0.43, 0.45):
        for misses in (0, 1, 99):
            for minimum in (0, 0.08, 0.12, 0.16, 0.2, 0.24):
                result = {k: grade(v, threshold, misses, minimum) for k, v in bank.items()}
                if all(d["hit5"] >= 0.90 * reference[k]["hit5"] for k, d in result.items()):
                    allowed.append(
                        {
                            "threshold": threshold,
                            "missing": misses,
                            "minimum": minimum,
                            "result": result,
                        }
                    )

    def key(r):
        result = r["result"]
        return (
            result["stats"]["abstentions"],
            sum(x["abstentions"] for x in result.values()),
            sum(x["hit5"] for x in result.values()),
        )

    allowed.sort(key=key, reverse=True)
    print(reference, "eligible", len(allowed), allowed[:2])
    write(HOME / "runs/constraint-grid.json", {"baseline": reference, "feasible": allowed})
