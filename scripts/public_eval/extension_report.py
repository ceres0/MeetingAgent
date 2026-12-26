"""Companion aggregates for the frozen paired run. No raw transcripts or answers."""

import argparse
from pathlib import Path

from scripts.public_eval.bootstrap import PUBLIC, history
from scripts.public_eval.collect import HOME
from scripts.public_eval.summarize import compare, load, validated, write

RUNS = HOME / "runs"


def aggregate(default, cross, original, earlier):
    frozen = load(PUBLIC / "freeze.json")
    expected = frozen["candidate"]["code"]
    inventory = history()
    result = {"candidate": expected}
    for name, splits in [
        ("chapters", ("train", "dev", "test")),
        ("promises", ("train", "dev", "test", "external")),
        ("progress", ("train", "dev", "test")),
    ]:
        rows = result[name] = {}
        for split in splits:
            packet = load(default / f"{name}-{split}.json")
            if packet.pop("code") != expected:
                raise ValueError("not the frozen candidate")
            if name == "progress":
                before = load(earlier / f"progress-{split}.json")
                if packet["signature"] != before["signature"]:
                    raise ValueError("different repeated tasks")
                packet["before"] = before
            rows[split] = packet
    extra = result["optional_cross_encoder"] = {}
    for split in frozen["secondary"]["splits"]:
        extra[split] = {}
        grouped = [[], [], []]
        for name in frozen["secondary"]["corpora"]:
            pinned = inventory[name]["partitions"][split]
            a, b = validated(default, name, split, pinned)
            c, d = validated(cross, name, split, pinned)
            if (
                a["code"] != expected
                or c["code"] != expected
                or not c["cross"]
                or a["manifest"] != c["manifest"]
            ):
                raise ValueError("mismatched cross encoder comparison")
            extra[split][name] = {"scores": c["stats"], "vs_default": compare(b, d)}
            if name in {"academic", "committee"}:
                base, raw = validated(original, name, split, pinned)
                if base["code"] != frozen["baseline"]["code"]:
                    raise ValueError("baseline mismatch")
                for group, rows in zip(grouped, (raw, b, d), strict=True):
                    group.extend(rows)
        result.setdefault("qmsum_natural", {})[split] = {
            "groups": len({r["group"] for r in grouped[0]}),
            "questions": sum(r["queries"] for r in grouped[0]),
            "default_vs_baseline": compare(grouped[0], grouped[1]),
            "cross_vs_baseline": compare(grouped[0], grouped[2]),
            "cross_vs_default": compare(grouped[1], grouped[2]),
        }
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--default", default="final")
    p.add_argument("--cross", default="finalCross")
    p.add_argument("--baseline", default="baseline")
    p.add_argument("--earlier", default="v170")
    args = p.parse_args()
    if not all(key.isalnum() for key in (args.default, args.cross, args.baseline, args.earlier)):
        p.error("simple run names only")
    write(
        args.out,
        aggregate(
            RUNS / args.default, RUNS / args.cross, RUNS / args.baseline, RUNS / args.earlier
        ),
    )
