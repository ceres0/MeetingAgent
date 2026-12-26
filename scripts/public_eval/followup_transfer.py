"""Count extra non-executing cues and prior cues displaced on older recordings."""

import argparse
import re
from collections import Counter

from scripts.public_eval.field_archive import OUT
from scripts.public_eval.mrda import dataset
from scripts.public_eval.score import build, fingerprint, minutes
from scripts.public_eval.sources import digest, records
from scripts.public_eval.summarize import write


def replay(group, blind):
    domain, split = group.split("-")
    ds = dataset(split) if domain == "icsi" else records(domain, split)
    counts = Counter()
    groups = []
    for r in ds:
        doc, match = build(r, blind=blind)
        results = minutes.local_minutes(doc)
        labels = r.labels.get("actions", set())
        pending = {match[v["ref"]] for v in results["review_cues"]}
        extra = {match[v["ref"]] for v in results.get("request_cues", [])}
        strong = {match[ref] for action in results["actions"] for ref in action["refs"]}
        counts.update(
            records=1,
            marked=len(labels),
            actions=len(strong),
            hit=len(labels & strong),
            old=len(pending),
            old_hit=len(labels & pending),
            extra=len(extra),
            extra_hit=len(labels & extra),
        )
        groups.append([r.uid, r.text_hash, sorted(labels), sorted(pending)])
    return {
        "counts": dict(counts),
        "selection": digest(str([g[:3] for g in groups])),
        "prior_cues": digest(str(groups)),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen", required=True)
    args = p.parse_args()
    if not re.fullmatch(r"[\w-]{1,50}", args.run) or args.frozen != fingerprint():
        p.error("pin implementation")
    out = OUT / args.run
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    result = {}
    for name in [
        "debian-test",
        "opendev-test",
        "icsi-test",
        "icsi-external",
        "academic-test",
        "committee-test",
    ]:
        for marked in [False, True] if name.startswith(("debian", "opendev")) else [False]:
            key = name + ("-unmarked" if marked else "")
            result[key] = replay(name, marked)
            print(key, result[key]["counts"], flush=True)
    if args.frozen != fingerprint():
        raise ValueError("changed while scoring")
    write(out / "transfer.json", {"code": args.frozen, "sets": result})
