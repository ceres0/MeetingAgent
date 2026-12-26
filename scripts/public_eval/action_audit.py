"""Sample a fixed list of naturally occurring predictions for contextual review.

Raw examples (including aliases) are local only. The public audit file stores
source IDs as hashes and a categorical label, not the meeting or the names.
"""

import argparse
import json
from collections import Counter

from meeting_agent.studio.minutes import local_minutes
from scripts.public_eval.collect import HOME, ROOT
from scripts.public_eval.score import build
from scripts.public_eval.sources import digest, records

PUBLIC = ROOT / "docs/studio/real-validation"
LABELS = {"N": "not_a_commitment", "U": "unclear", "P": "candidate_commitment"}


def sample(domain, split, count):
    choices = []
    # One draw per meeting, with deterministic group and within-group ordering.
    ids = sorted(records(domain, split), key=lambda rec: digest("audit-1226:" + rec.uid))
    for rec in ids:
        try:
            doc, mapping = build(rec)
        except ValueError:
            continue
        available = local_minutes(doc)["actions"]
        if not available:
            continue
        picked = min(available, key=lambda a: digest(rec.uid + repr(a)))
        t = next(t for t in doc["turns"] if t["id"] == picked["refs"][0])
        i = mapping[t["id"]]
        key = digest(f"{rec.uid}:{i}:{picked['text']}")[:24]
        choices.append(
            {
                "corpus": domain,
                "meeting": rec.uid,
                "source": i,
                "key": key,
                "title": picked["text"],
                "owner": picked["owner"],
                "body": t["text"],
            }
        )
        if len(choices) == count:
            break
    return choices


def compare(path):
    labels = json.loads(path.read_text())
    by_meeting = {r["meeting"]: r for r in labels}
    result = Counter()
    for corpus in sorted({r["corpus"] for r in labels}):
        for r in records(corpus, "train"):
            if r.uid not in by_meeting:
                continue
            label = by_meeting[r.uid]
            doc, mapping = build(r)
            actions = local_minutes(doc)["actions"]
            found = any(any(mapping[t] == label["source"] for t in a["refs"]) for a in actions)
            result[label["label"]] += 1
            result[label["label"] + "_still_has_action"] += int(found)
    return dict(result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sample", action="store_true")
    p.add_argument("--label")
    args = p.parse_args()
    local = HOME / "runs" / "blind-owner-review.json"
    public = PUBLIC / "action-review.json"
    if args.sample:
        cases = [
            r
            for domain in ("vcsum", "mot", "academic", "committee", "bank", "opendev")
            for r in sample(domain, "train", 5 if domain == "mot" else 12)
        ]
        with local.open("x", encoding="utf-8") as out:
            json.dump(cases, out, ensure_ascii=False, indent=2)
    elif args.label:
        labels = args.label.replace(" ", "")
        cases = json.loads(local.read_text())
        if len(cases) != len(labels) or set(labels) - LABELS.keys():
            raise SystemExit("one label for every selected example required")
        with public.open("x") as out:
            json.dump(
                [
                    {
                        **{k: r[k] for k in ("corpus", "key", "source", "meeting")},
                        "label": LABELS[tag],
                    }
                    for tag, r in zip(labels, cases, strict=True)
                ],
                out,
                indent=2,
            )
            out.write("\n")
    else:
        print(compare(public))


if __name__ == "__main__":
    main()
