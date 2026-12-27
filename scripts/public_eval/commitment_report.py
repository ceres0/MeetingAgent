"""Check rule, diagnostic and local model results without loading private data in CI."""

import argparse
import hashlib
import json
import math
import statistics
from collections import Counter

from scripts.public_eval.commitment_sample import DEST, LABELS, REV
from scripts.public_eval.field_archive import PUBLIC

RESULT = PUBLIC / "spoken-work.json"
GROUPS = ("dev", "review")
TRIALS = (
    "original",
    "convert",
    "lead",
    "bounded",
    "restricted",
    "restricted-plus",
    "final",
    "expanded",
)


def read(name):
    return json.loads((DEST / (name + ".json")).read_text(encoding="utf-8"))


def summarize(predictions):
    truth = Counter()
    for t in predictions:
        if t["channel"] != "none":
            truth[t["label"]] += 1
    return {
        "firm": truth["G"] + truth["P"],
        "request": truth["R"],
        "unclear": truth["C"],
        "negative": truth["I"] + truth["D"] + truth["N"],
        "shown": sum(truth.values()),
    }


def local(kind, sample, labels):
    result = read("local-" + kind)
    if result["input"] != read("local-model")["input"] or len(result["items"]) != 500:
        raise ValueError("inconsistent local input")
    times = [v["seconds"] for v in result["items"].values()]
    out = {
        "input": result["input"],
        "latency": {
            "seconds": round(sum(times), 2),
            "median": round(statistics.median(times), 4),
            "p95": round(sorted(times)[math.ceil(len(times) * 0.95) - 1], 4),
        },
    }
    for segment in GROUPS:
        ids = sorted(k for k, v in sample.items() if v[0] == segment)
        actions = Counter()
        for key, truth in zip(ids, labels[segment], strict=True):
            scores = result["items"][key]["scores"]
            if len(scores) != (2 if kind == "binary" else 3) or not all(
                math.isfinite(x) for x in scores
            ):
                raise ValueError("invalid token scores")
            actions[truth + str(max(range(len(scores)), key=scores.__getitem__))] += 1
        out[segment] = dict(actions)
    return out


def gather():
    selection = read("commitment-sample")
    sample = selection["picked"]
    lab = json.loads(LABELS.read_text(encoding="utf-8"))
    labels = {s: "".join(lab[s]["labels"]) for s in GROUPS}
    profiles = {}
    for name in TRIALS:
        profiles[name] = {}
        for split in GROUPS:
            if name == "bounded" and split == "review":
                continue
            run = read("signals-" + name + "-" + split)
            if "".join(v["label"] for v in run["predictions"]) != labels[split]:
                raise ValueError("changed comparison")
            profiles[name][split] = {
                "metrics": summarize(run["predictions"]),
                **{k: v for k, v in run.items() if k != "predictions"},
            }
    grid = read("work-fit")
    return {
        "source": REV,
        "sampling": selection["counts"],
        "label_hash": hashlib.sha256(LABELS.read_bytes()).hexdigest(),
        "comparisons": profiles,
        "inspections": {k: read("audit-" + k) for k in ("bounded", "final")},
        "thresholds": read("signals-trade"),
        "ranking": {k: grid[k] for k in ("picked", "later")},
        "model": {k: local(k, sample, labels) for k in ("binary", "three")},
    }


def require(value, reason):
    if not value:
        raise ValueError(reason)


def verify(data):
    require(data["source"] == REV, "source version")
    require(
        hashlib.sha256(LABELS.read_bytes()).hexdigest()
        == data["label_hash"]
        == "ef4f2bf33e76e5cf9c7cc5a39b77bc2c616c4b1c7619b632105decbb1483e74e",
        "labels",
    )
    labels = json.loads(LABELS.read_text(encoding="utf-8"))
    comparisons = data["comparisons"]
    for split in GROUPS:
        actual = Counter("".join(labels[split]["labels"]))
        require(sum(actual.values()) == 250, "denominator")
        for name in TRIALS:
            if name == "bounded" and split == "review":
                continue
            x = comparisons[name][split]
            require(actual == x["size"], "pairing")
            c = x["coverage"]
            for letter, n in actual.items():
                require(
                    sum(c.get(letter + "_" + k, 0) for k in ("none", "review", "action")) == n,
                    "tally",
                )
            require(x["observed"]["files"] == (165 if split == "dev" else 277), "population")
            m = x["metrics"]
            require(
                sum(m[k] for k in ("firm", "request", "unclear", "negative")) == m["shown"],
                "categories",
            )
            if name in ("final", "expanded"):
                require(x["burden"]["review"]["max"] <= (4 if name == "final" else 6), "bounded")
                require(c["owner_prefilled"] == 0, "unapproved attribution")
        for kind in ("binary", "three"):
            values = data["model"][kind][split]
            require(sum(values.values()) == 250, "local model sample")
            for tag, n in actual.items():
                require(
                    sum(values.get(tag + str(i), 0) for i in range(3)) == n, "local label order"
                )
    for name, firm, errors in (
        ("original", 0, 0),
        ("convert", 1, 9),
        ("lead", 59, 18),
        ("final", 59, 2),
        ("expanded", 72, 9),
    ):
        counts = [comparisons[name][split]["metrics"] for split in GROUPS]
        require(
            sum(x["firm"] for x in counts) == firm and sum(x["negative"] for x in counts) == errors,
            "changed case total",
        )
    for tag, count in (("bounded", 60), ("final", 80)):
        require(sum(data["inspections"][tag]["labels"].values()) == count, "extra audit")
    require(
        len(data["thresholds"]) == 28
        and data["model"]["binary"]["input"] == data["model"]["three"]["input"],
        "paired models",
    )
    print(
        "Verified 500 stratified judgments, 28 review settings, 140 additional inspections and two local model passes."
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    opts = p.parse_args()
    data = gather() if opts.write else json.loads(RESULT.read_text(encoding="utf-8"))
    verify(data)
    if opts.write:
        RESULT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
