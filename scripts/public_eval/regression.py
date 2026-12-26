"""Compare the second candidate to the frozen 1.9.0 run.

Replayed examples are regression observations, never independent improvements.
Only the month-sampled chat logs have not been used before.
"""

import argparse
from collections import Counter
from pathlib import Path

from meeting_agent.studio.commitments import withdrawn_entries
from scripts.public_eval.bootstrap import PUBLIC, history
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import build, fingerprint, minutes
from scripts.public_eval.sources import records
from scripts.public_eval.speech_review import ROUND, report, source
from scripts.public_eval.summarize import compare, load, validated, write


def fixed_audit():
    labels = {v["meeting"]: v for v in load(PUBLIC / "action-review.json")}
    counts = Counter()
    for domain in sorted({r["corpus"] for r in labels.values()}):
        for r in records(domain, "train"):
            if r.uid not in labels:
                continue
            doc, mapping = build(r)
            result = minutes.local_minutes(doc)
            marked = labels[r.uid]
            tasks = {mapping[source] for a in result["actions"] for source in a["refs"]}
            hints = {mapping[x["ref"]] for x in result["review_cues"]}
            i = marked["source"]
            kind = "task" if i in tasks else "review" if i in hints else "absent"
            counts[marked["label"] + "_" + kind] += 1
    assert sum(counts.values()) == len(labels)
    return dict(counts)


def new_logs():
    out = report(
        load(ROUND / "baseline.json"),
        load(ROUND / "candidate.json"),
        load(PUBLIC / "review-next.json"),
    )
    withdrawals = Counter()
    for r in source():
        doc, mapping = build(r)
        dropped = withdrawn_entries(doc["turns"])
        active = {mapping[t] for a in minutes.local_minutes(doc)["actions"] for t in a["refs"]}
        marked = r.labels["actions"]
        revoked = marked & {mapping[k] for k in dropped}
        withdrawals.update(
            withdrawn=len(revoked),
            withdrawn_kept=len(revoked & active),
            remaining=len(marked - revoked),
            remaining_hit=len((marked - revoked) & active),
        )
    out["receipt_diagnostic"] = dict(withdrawals)
    return out


def stable(q):
    return [{k: v for k, v in a.items() if k != "ms"} for a in q]


def compare_release(earlier, later):
    freeze = load(PUBLIC / "freeze-next.json")
    if fingerprint() != freeze["candidate"]:
        raise ValueError("check out the evaluated version for regression")
    totals = Counter()
    changes = {}
    for corpus, meta in history().items():
        for split, pin in meta["partitions"].items():
            first, a = validated(earlier, corpus, split, pin)
            second, b = validated(later, corpus, split, pin)
            if first["code"] != freeze["baseline"] or second["code"] != freeze["candidate"]:
                raise ValueError("wrong release")
            compare(a, b)
            changed = 0
            for x, y in zip(a, b, strict=True):
                one, two = stable(x["qa"]), stable(y["qa"])
                totals.update(
                    records=1,
                    questions=len(one),
                    changed_queries=sum(p != q for p, q in zip(one, two, strict=True)),
                    summary_comparisons=int("summary_f1" in y),
                    changed_summary_f1=int(x.get("summary_f1") != y.get("summary_f1")),
                    unresolved_refs=y["unknown_refs"],
                    refs=y["refs"],
                )
                changed += int(x["candidates"]["actions"] != y["candidates"]["actions"])
            if changed:
                changes[f"{corpus}-{split}"] = {
                    "records_with_count_change": changed,
                    "before": first["stats"]["actions"],
                    "after": second["stats"]["actions"],
                }
    for split in ("train", "dev", "test"):
        if (
            load(earlier / f"intake-{split}.json")["scores"]
            != load(later / f"intake-{split}.json")["scores"]
        ):
            raise ValueError("raw input result changed")
        if split != "train" and load(earlier / f"controls-{split}.json") != load(
            later / f"controls-{split}.json"
        ):
            raise ValueError("stress controls changed")
    return {
        "new_source": new_logs(),
        "fixed_training_audit": fixed_audit(),
        "paired_regression": dict(totals),
        "action_count_changes": changes,
        "mrda_regression": {
            key: load(later / f"promises-{key}.json")
            for key in ("train", "dev", "test", "external")
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    write(args.output, compare_release(HOME / "runs/final", HOME / "runs/ship"))
