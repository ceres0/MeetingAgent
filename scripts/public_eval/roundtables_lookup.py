"""Measure the manual source locator using the closed source-first ballots only.

This is a supplemental lookup test. Suggestions never replace an original
decision, count as verified content, enter model training, or leave the machine.
"""

import argparse
import json
import subprocess
from collections import Counter

from scripts.public_eval import (
    dialogues_ledger,
    dialogues_reconstruction,
    roundtables_ledger,
    roundtables_reconstruction,
)
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

FEATURE = ROOT / "src/meeting_agent/web/studio/quote-search.js"
RUN = ROOT / "scripts/public_eval/quote_locator.mjs"
OUT = PUBLIC / "roundtables-lookup.json"
STUDIES = {
    "dialogues": (dialogues_ledger, dialogues_reconstruction),
    "roundtables": (roundtables_ledger, roundtables_reconstruction),
}


def capture(source, slots):
    wire = source.wire
    require(sha(canonical(load(wire.PACK))) == load(wire.GRADE)["pack"], "wrong material")
    originals = wire.restore()[: len(slots)]
    rows = []
    for i, item in enumerate(originals, 1):
        require(item["refs"] == slots[i]["refs"], "reference changed")
        rows.append([item["claim"], item["refs"], item["turns"]])
    completed = subprocess.run(
        ["node", str(RUN)],
        input=canonical(rows),
        capture_output=True,
        check=True,
        timeout=50,
        cwd=ROOT,
    )
    return json.loads(completed.stdout)


def quality(mark, refs, ids):
    if mark not in ("N", "U"):
        combined = set(refs) | set(ids)
        return any(len(group) <= 5 and set(map(int, group)) <= combined for group in mark)
    return False


def assess(slots, form, data):
    positions = {slot: v for (_, slot), v in zip(form["positions"], form["readings"], strict=True)}
    require(set(positions) == set(slots) == set(range(1, len(data) + 1)), "incomplete lookup")
    counts = Counter()
    for i, (total, ids) in enumerate(data, 1):
        row = slots[i]
        refs = row["refs"]
        require(
            type(total) is int
            and 0 <= total <= row["turns"] - len(refs)
            and len(ids) == len(set(ids)) == min(3, total)
            and all(type(k) is int and 1 <= k <= row["turns"] and k not in refs for k in ids),
            "not outside original",
        )
        mark = positions[i]
        status = roundtables_reconstruction.classify(mark, refs)
        for category in ("all", "visible") if row["previous"] == "pass" else ("all",):
            key = category + "_" + status
            counts[key] += 1
            counts[key + "_offered"] += bool(total)
            if status == "missing":
                counts[key + "_first"] += quality(mark, refs, ids[:1])
                counts[key + "_three"] += quality(mark, refs, ids)
    return counts


def build(run):
    result = {}
    for name, (ledger, source) in STUDIES.items():
        slots = ledger.load_results()[1]
        form = load(source.FORM)
        locations = capture(source, slots) if run else load(OUT)["studies"][name]["positions"]
        result[name] = dict(
            positions=locations,
            literal=assess(slots, form, [v[0] for v in locations]),
            summary=assess(slots, form, [v[1] for v in locations]),
            source=sha(source.FORM.read_bytes()),
            actions=sha(ledger.service.target("previous").read_bytes()),
        )
    return dict(program=sha(FEATURE.read_bytes()), adapter=sha(RUN.read_bytes()), studies=result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    result = build(args.capture)
    if args.capture:
        save(OUT, result)
    require(result == load(OUT), "changed retrieval diagnostic")
    for k, v in result["studies"].items():
        print(k, v["literal"], v["summary"])
