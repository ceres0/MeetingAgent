"""Independent negative controls for the fixed recording questions and the same text inputs."""

import argparse
import hashlib
import json
import re
from collections import Counter

from scripts.public_eval.recording_qa import (
    REPORT,
    answer,
    load_doc,
    local_minutes,
    references,
)

FAKE = ("73918.532%", "ZKQ-84217")


def probe_cases(split, mode):
    input_digest = hashlib.sha256()
    cohort = []
    for probe, duration, manual, _, _ in references(split):
        doc, stamp = load_doc(mode, probe.key, duration, manual)
        input_digest.update(stamp.encode())
        if any(term.casefold() in t["text"].casefold() for t in doc["turns"] for term in FAKE):
            raise ValueError("control present")
        cohort.append((doc, local_minutes(doc), [q.question for q in probe.queries]))
    checks = Counter()
    fixed = {k: hashlib.sha256() for k in ("original_strict", "altered", "altered_strict")}
    for i, (doc, minutes, originals) in enumerate(cohort):
        other, other_minutes, _ = cohort[(i + 1) % len(cohort)]
        for q in originals:
            checks["n"] += 1
            altered = q.rstrip(" ?") + " at " + FAKE[0] + " for " + FAKE[1] + "?"
            for k, query, strict in (
                ("original_strict", q, True),
                ("altered", altered, False),
                ("altered_strict", altered, True),
            ):
                response = answer(doc, query, minutes, strict=strict)
                if k == "altered" and response["items"]:
                    checks["both_alerted"] += int(
                        set(FAKE) <= set(response.get("unseen_numbers", []))
                    )
                stable = {
                    key: v
                    for key, v in response.items()
                    if key not in {"unseen_numbers", "unchecked_numbers"}
                }
                fixed[k].update(json.dumps(stable, sort_keys=True).encode("utf-8"))
                checks[k + "_no_refs"] += int(not response["items"])
                if k == "altered_strict":
                    checks["both_marked_missing"] += int(
                        set(FAKE) <= set(response.get("unmatched", []))
                    )
            for strict in (False, True):
                response = answer(other, q, other_minutes, strict=strict)
                checks["different_strict" if strict else "different"] += int(not response["items"])
    return {
        "input": input_digest.hexdigest(),
        "counts": dict(checks),
        "fingerprints": {k: v.hexdigest() for k, v in fixed.items()},
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=["dev", "test"])
    p.add_argument("modes", nargs="+", choices=["manual", "en_plus", "auto"])
    p.add_argument("--label", required=True)
    args = p.parse_args()
    if not re.fullmatch("[0-9a-z]{1,24}", args.label):
        raise ValueError("label")
    REPORT.mkdir(mode=0o700, exist_ok=True, parents=True)
    for mode in args.modes:
        dest = REPORT / f"controls-{args.label}-{args.split}-{mode}.json"
        if dest.exists():
            raise ValueError("prior result")
        data = probe_cases(args.split, mode)
        with dest.open("x") as f:
            json.dump(data, f, indent=2)
        print(args.label, args.split, mode, data["counts"], flush=True)


if __name__ == "__main__":
    main()
