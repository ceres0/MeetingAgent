"""Verify archive lookup coverage, exact excerpts and identifier controls without downloading data."""

import argparse
import json
from collections import Counter, defaultdict

from scripts.public_eval.archive_search import MANIFEST, RESULTS, Y, blocks, cases, sha
from scripts.public_eval.community_archive import PUBLIC

REPORT = PUBLIC / "archive-search.json"
SPLITS = {"dev": 343, "test": 380, "excerpt": 417, "absent": 24}
STAGES = ("old", "pages", "first", "headings", "visible", "filtered")


def read(path):
    return json.loads(path.read_text("utf-8"))


def signatures():
    return {
        k: sha(PUBLIC / (k + ".json"))
        for k in ("community-files", "community-split", "community-external-first", "i18n", "apa")
    }


def repeated(name):
    grouped = defaultdict(Counter)
    for source, _, lines, _ in cases(name):
        for v in blocks(lines):
            grouped[v["title"][:200].strip().casefold()][source.key] += 1
    return {
        "inputs": len(grouped),
        "queries": sum(sum(matches.values()) for matches in grouped.values()),
        "multiple": sum(len(matches) > 1 for matches in grouped.values()),
        "max_first": sum(max(matches.values()) for matches in grouped.values()),
    }


def gather():
    return {
        "manifests": signatures(),
        "groups": {k: repeated(k) for k in ("dev", "test")},
        "stages": {
            stage: {k: read(RESULTS / f"{stage}-{k}.json") for k in SPLITS} for stage in STAGES
        },
        "edits": {v: read(RESULTS / f"edits-{v}.json") for v in ("initial", "filtered")},
        "tickets": {v: read(RESULTS / f"receipts-{v}.json") for v in ("prefix", "identifier")},
    }


def check(test):
    if not test:
        raise ValueError("inconsistent archive retrieval result")


def validate(data):
    check(data["manifests"] == signatures())
    stages = data["stages"]
    for k, n in SPLITS.items():
        before = stages["old"][k]
        for stage in STAGES:
            result = stages[stage][k]
            check(result["manifest"] == sha(MANIFEST) and result["links"] == sha(Y))
            check(result["files"] == 417 and result["fingerprint"] == before["fingerprint"])
            v = result["counts"]
            check(v["queries"] == n)
            check(v["available"] == (0 if k == "absent" else n))
            for key in ("unique_inputs", "available", "expected", "ambiguous", "clipped", "late"):
                check(v[key] == before["counts"][key])
            check(0 <= v["first"] <= v["exact_target"] <= v["seen"] <= n)
            check(v["visible"] + v["hidden"] == v["exact_target"])
            check(v["empty"] <= n - v["seen"] and v["late_visible"] <= v["late"])
            check(0 <= v["literal"] <= v["reported"] <= v["rows"])
            check(v["literal"] <= v["expected"])
            times = result["milliseconds"]
            check(0 < times["median"] <= times["p95"] <= times["max"])
            if k in data["groups"]:
                g = data["groups"][k]
                check(g["queries"] == n and g["inputs"] == v["unique_inputs"])
                check(v["first"] <= g["max_first"] <= n)
            if stage == "visible":
                check(v["marked"] == v["visible"] == v["available"])
                check(v["complete"] == n)
                check(
                    v["reported"] == 0
                    if k == "absent"
                    else v["first"] == stages["headings"][k]["counts"]["first"]
                )
            if stage == "filtered":
                check(v == stages["visible"][k]["counts"])
            if stage == "pages":
                check(v["complete"] == n and v["exact_target"] == v["available"])
    check(stages["old"]["excerpt"]["counts"]["visible"] == 11)
    check(stages["pages"]["excerpt"]["counts"]["visible"] == 345)
    check(stages["first"]["dev"]["counts"]["visible"] == 342)
    check(stages["visible"]["test"]["counts"]["first"] == 339)
    for size, expected in ((0, 0), (100, 4), (417, 16)):
        a, b = (data["edits"][stage][str(size)] for stage in ("initial", "filtered"))
        check(a["fingerprint"] == b["fingerprint"])
        old, updated = a["counts"], b["counts"]
        check(old["queries"] == updated["queries"] == 16)
        check(old["matches"] == updated["matches"] == expected)
        check(old.get("documents", 0) == size * 16 and updated.get("documents", 0) == expected)
    baseline, new = (data["tickets"][v] for v in ("prefix", "identifier"))
    check(baseline["inputs"] == new["inputs"])
    summary = Counter()
    for group in ("i18n", "apa"):
        a, b = baseline[group], new[group]
        check(a["expected"] == b["expected"] == a["found"] == b["found"] == b["linked"])
        check(a["files"] == b["files"] and a["truncated"] == b["truncated"])
        check(
            a["truncated_with_hit"] == b["truncated"]
            and b["truncated_with_hit"] == b["truncated_results"] == 0
        )
        check(b["extra"] == 0 and a["identifiers"] == b["identifiers"] == b["covered"])
        summary.update(b)
    check(summary["files"] == 315 and summary["expected"] == 857 and summary["truncated"] == 50)
    return dict(summary)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = gather() if args.write else read(REPORT)
    counts = validate(data)
    if args.write:
        REPORT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("verified 417 meetings and 1,164 archive probes", counts)


if __name__ == "__main__":
    main()
