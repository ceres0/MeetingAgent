"""Evaluate optional cautious evidence and verify top-five membership on another source."""

import argparse
from collections import Counter, defaultdict

from scripts.public_eval.collect import HOME
from scripts.public_eval.environment import meetings
from scripts.public_eval.negative_controls import controls
from scripts.public_eval.press import meetings as financial
from scripts.public_eval.score import build, fingerprint, minutes, ref_scores
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import write


def assess(data, variant):
    totals = Counter()
    groups = defaultdict(Counter)
    wrong = defaultdict(list)
    checks = []
    for i, q, k in controls(data):
        wrong[k].append(data[i].queries[q].question)
        checks.append([data[i].uid, q, data[k].uid])
    for i, r in enumerate(data):
        doc, projection = build(r)
        summary = minutes.local_minutes(doc)
        one = groups[r.uid]
        opts = {"strict": True} if variant == "cautious" else {}
        one["records"] += 1
        for q in r.queries:
            result = minutes.answer(doc, q.question, summary, **opts)
            order = [projection[ref] for item in result["items"] for ref in item["refs"]]
            m = ref_scores(order, q.spans)
            one.update(
                n=1,
                first=m["hit1"],
                five=m["hit5"],
                rr=m["rr5"],
                empty=m["no_refs"],
                warned=int(bool(result.get("unmatched"))),
                demoted=int(result["intent"] == "evidence_gap"),
            )
            checks.append([r.uid, digest(q.question)])
        for question in wrong[i]:
            result = minutes.answer(doc, question, summary, **opts)
            one.update(
                controls=1,
                abstained=int(result["insufficient"]),
                warning=int(bool(result.get("unmatched")) and not result["insufficient"]),
            )
        totals.update(one)
    totals["mrr5"] = round(totals.pop("rr") / totals["n"], 6)
    return {
        "code": fingerprint(),
        "selection": digest(str(checks)),
        "metrics": dict(totals),
        "by_meeting": {k: dict(v) for k, v in groups.items()},
    }


def run(source, variant):
    data = (
        list(meetings())
        if source == "environment"
        else list(financial(source, with_questions=False))
    )
    return assess(data, variant)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen")
    p.add_argument(
        "--sources", nargs="+", choices=["train", "dev", "test", "environment"], required=True
    )
    p.add_argument("--cautious", action="store_true")
    args = p.parse_args()
    if not args.run.isalnum() or (
        set(args.sources) & {"test", "environment"} and args.frozen != fingerprint()
    ):
        p.error("choose a safe name and freeze before scoring")
    dest = HOME / "runs" / args.run
    dest.mkdir(exist_ok=True, parents=True)
    for source in args.sources:
        val = run(source, "cautious" if args.cautious else "standard")
        print(source, val["metrics"], flush=True)
        write(dest / f"coverage-{source}.json", val)
