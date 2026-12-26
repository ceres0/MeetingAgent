"""Check paired recording retrieval counts without distributing audio, answers or transcripts."""

import argparse
import json
import re
from collections import Counter
from itertools import groupby

from scripts.public_eval.collect import sha
from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.recording_qa import RATE, REPORT, question_files

DEST = PUBLIC / "recording-qa.json"
ARMS = ("base", "crossbase", "clock1", "pin")
MODES = ("manual", "en_plus", "auto")
PARTITIONS = {"dev": 45, "test": 49}
MANIFESTS = ("speech-long", "speech-files", "recording-questions", "timed-selection")


def require(test, message):
    if not test:
        raise ValueError(message)


def packet():
    return {
        "manifests": {v: sha(PUBLIC / (v + ".json")) for v in MANIFESTS},
        "rate": RATE,
        "frames": {
            split: sum(r["frames"] for r, p, _ in question_files() if p["split"] == split)
            for split in PARTITIONS
        },
    }


def band(changes, denominators):
    """Exact percentile bootstrap of pooled change, drawing complete meetings with replacement."""
    population = list(zip(changes, denominators, strict=True))
    states = Counter({(0, 0): 1})
    for _ in population:
        new = Counter()
        for (x, y), count in states.items():
            for d, n in population:
                new[x + d, y + n] += count
        states = new
    total = sum(states.values())
    result = []
    count = 0
    for (numerator, n), weight in sorted(states.items(), key=lambda pair: pair[0][0] / pair[0][1]):
        count += weight
        while len(result) < 2 and count * 40 >= (1, 39)[len(result)] * total:
            result.append(round(100 * numerator / n, 2))
    return result


def grouping(rows):
    return [list(v) for k, v in groupby(rows, key=lambda x: x["case"].rsplit("-", 1)[0])]


def shared(rows):
    ids = [v["case"] for v in rows]
    require(len(set(ids)) == len(ids), "duplicate tests")
    n = [len(m) for m in grouping(rows)]
    require(len(n) == len({t.rsplit("-", 1)[0] for t in ids}) == 9, "meeting grouping")
    return {
        "questions": len(rows),
        "meeting_sizes": n,
        "reference_spans": sum(v["spans"] for v in rows),
        **{k: round(sum(v[k] for v in rows), 4) for k in ("random1", "random5")},
    }


def arm(rows, base, meetings):
    require(len(rows) == len(base) == sum(meetings), "unpaired")
    changes = {k: [] for k in ("hit1", "hit5")}
    for old, new in zip(base, rows, strict=True):
        require(
            all(old[k] == new[k] for k in ("case", "spans", "random1", "random5")),
            "wrong reference",
        )
        for k in changes:
            require(0 <= new[k] <= 1, "invalid hit")
            changes[k].append(new[k] - old[k])
    result = {k: sum(v[k] for v in rows) for k in ("no_refs", "references", "span_hit")}
    result["mrr5"] = round(sum(v["rr5"] for v in rows) / len(rows), 5)
    for k, diffs in changes.items():
        by_meeting = []
        start = 0
        for n in meetings:
            by_meeting.append(sum(diffs[start : start + n]))
            start += n
        result[k] = {
            "count": sum(v[k] for v in rows),
            "gained": diffs.count(1),
            "lost": diffs.count(-1),
            "deltas": by_meeting,
            "delta_pp_95": band(by_meeting, meetings),
        }
    return result


def compare_readers(rows, old, new, top):
    return {
        "initial": sum(v[old] for v in rows),
        "switched": sum(v[new] for v in rows),
        "gained": sum(v[new] > v[old] for v in rows),
        "lost": sum(v[new] < v[old] for v in rows),
        "additional_positions": sum(v[f"extra{top}"] for v in rows),
    }


def review(split, mode, base):
    suffix = f"-{split}-{mode}.json"
    current = json.loads((REPORT / ("offered" + suffix)).read_text("utf-8"))
    require(
        all(current[k] == base[k] for k in ("input", "reference", "inventory")),
        "different review material",
    )
    for old, new in zip(base["rows"], current["rows"], strict=True):
        require(
            all(
                old[k] == new[k]
                for k in (
                    "case",
                    "references",
                    "hit1",
                    "hit5",
                    "rr5",
                    "span_hit",
                    "intent",
                    "no_refs",
                )
            ),
            "unrequested order change",
        )
        require(
            (not new["offered"] and not new["extra5"] and not new["extra8"])
            or (new["offered"] and 1 <= new["extra5"] <= 4),
            "empty alternative",
        )
    variants = [
        json.loads((REPORT / ("controls-" + v + suffix)).read_text("utf-8"))
        for v in ("base", "pin", "offered")
    ]
    for variant in variants:
        require(variant["input"] == base["input"], "different control materials")
        require(variant["fingerprints"] == variants[0]["fingerprints"], "control answer changed")
        for k, v in variant["counts"].items():
            if k != "both_alerted":
                require(v == variants[0]["counts"][k], "control changed")
    baseline = variants[0]["counts"].get("both_alerted", 0)
    counts = variants[-1]["counts"]
    rows = current["rows"]
    return {
        "opportunities": sum(r["offered"] for r in rows),
        "five": compare_readers(rows, "hit5", "switched_hit5", 5),
        "eight": compare_readers(rows, "old8", "new8", 8),
        "controls": {"alerted_before": baseline, **counts},
    }


def validate_review(values, baseline, n):
    offered = values["opportunities"]
    require(0 <= offered <= n - baseline["no_refs"], "switch availability")
    require(values["five"]["initial"] == baseline["hit5"]["count"], "different baseline")
    for k in ("five", "eight"):
        r = values[k]
        require(0 <= r["initial"] <= n and 0 <= r["switched"] <= n, "invalid reader total")
        require(r["initial"] + r["gained"] - r["lost"] == r["switched"], "unpaired reading")
        require(0 <= r["gained"] + r["lost"] <= offered, "unavailable option")
        require(0 <= r["additional_positions"] <= 7 * offered, "expanded options")
        require(
            values["five"]["initial"] <= r["initial"]
            and values["five"]["switched"] <= r["switched"],
            "missing initial five positions",
        )
    require(offered <= values["five"]["additional_positions"] <= 4 * offered, "empty switch")
    c = values["controls"]
    require(c["n"] == n and all(0 <= i <= n for i in c.values()), "wrong controls")
    require(
        c["altered_no_refs"] + c["both_alerted"] == n and not c["alerted_before"],
        "missing numeric alert",
    )
    require(c["altered_strict_no_refs"] == n, "changed conservative checks")


def gather_mode(split, mode):
    docs = {
        label: json.loads((REPORT / f"{label}-{split}-{mode}.json").read_text("utf-8"))
        for label in ARMS
    }
    base = docs["base"]
    common = shared(base["rows"])
    result = {"input": base["input"], "turns": base["inventory"]["turns"]}
    result["review"] = review(split, mode, base)
    for label, doc in docs.items():
        require(
            all(doc[k] == base[k] for k in ("input", "inventory", "reference")), "changed trial"
        )
        require(
            doc["version"] == ("1.24.2" if label in {"base", "crossbase"} else "1.25.0"),
            "unrecognized run",
        )
        result[label] = arm(doc["rows"], base["rows"], common["meeting_sizes"])
    return {
        **common,
        "reference": base["reference"],
        "alignment": {k: base["inventory"][k] for k in ("matched", "units", "mapped", "files")},
    }, result


def gather():
    data = packet()
    for split in PARTITIONS:
        result = {}
        source = None
        for mode in MODES:
            ref, counts = gather_mode(split, mode)
            require(source is None or source == ref, "reference changed between decoders")
            source = ref
            result[mode] = counts
        data[split] = {**source, "modes": result}
    return data


def validate(data):
    for key, value in packet().items():
        require(data[key] == value, "manifest mismatch")
    seen = set()
    for split, n in PARTITIONS.items():
        section = data[split]
        lengths = section["meeting_sizes"]
        require(
            sum(lengths) == section["questions"] == n and len(lengths) == 9 and min(lengths) > 0,
            "partition size",
        )
        stats = section["alignment"]
        require(
            stats["files"] == len(lengths) and 0 < stats["matched"] <= stats["units"], "alignment"
        )
        require(stats["mapped"] == section["reference_spans"] == 49, "unmapped reference")
        require(0 < section["random1"] <= section["random5"] <= n, "duration range")
        for sig in (section["reference"], *(section["modes"][m]["input"] for m in MODES)):
            require(re.fullmatch(r"[a-f0-9]{64}", sig) and sig not in seen, "input identifier")
            seen.add(sig)
        for mode in MODES:
            results = section["modes"][mode]
            require(
                results["turns"] > 0 and set(results) == {"turns", "input", "review", *ARMS},
                "modes",
            )
            base = results["base"]
            validate_review(results["review"], base, n)
            for arm_name in ARMS:
                r = results[arm_name]
                available = n - r["no_refs"]
                require(
                    0 <= available <= n and available <= r["references"] <= 5 * available,
                    "reference budget",
                )
                first, top = r["hit1"]["count"], r["hit5"]["count"]
                require(
                    0 <= first <= top <= available and top <= r["span_hit"] <= 49,
                    "actual hit count",
                )
                require(first / n - 1e-5 <= r["mrr5"] <= top / n + 1e-5, "reciprocal rank")
                for k in ("hit1", "hit5"):
                    a = r[k]
                    pre = base[k]["count"]
                    require(0 <= a["lost"] <= pre and 0 <= a["gained"] <= n - pre, "paired changes")
                    require(
                        a["count"] - pre == a["gained"] - a["lost"] == sum(a["deltas"]),
                        "net change",
                    )
                    require(
                        all(abs(x) <= v for x, v in zip(a["deltas"], lengths, strict=True)),
                        "meeting count",
                    )
                    require(
                        sum(abs(v) for v in a["deltas"]) <= a["gained"] + a["lost"],
                        "invalid changes",
                    )
                    require(a["delta_pp_95"] == band(a["deltas"], lengths), "bad bootstrap")
                    if arm_name == "base" or arm_name == "pin" and k == "hit1":
                        require(a["lost"] == a["gained"] == 0, "first hit changed")
                if arm_name in {"clock1", "pin"}:
                    require(
                        all(r[k] == base[k] for k in ("no_refs", "references")), "expanded evidence"
                    )
    human = data["test"]["modes"]["manual"]
    require(
        [human[m]["hit1"]["count"] for m in ("base", "clock1", "pin")] == [21, 18, 21],
        "missing regression",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true", help="rebuild only from the recorded trials")
    args = p.parse_args()
    data = gather() if args.write else json.loads(DEST.read_text("utf-8"))
    validate(data)
    if args.write:
        DEST.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("verified 94 questions, 98 time ranges, 3 inputs and 4 paired rankings")


if __name__ == "__main__":
    main()
