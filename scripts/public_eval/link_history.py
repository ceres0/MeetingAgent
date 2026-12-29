"""Preserve all 848 prior same-question decisions and inspect changes by diagnosis."""

from scripts.public_eval import cross_report, exchange_report, owner_report
from scripts.public_eval.cross_report import set_mode
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import PRIMARY, stats

PRIOR = PUBLIC / "link-regression.json"


def provenance(name):
    return PUBLIC / ("link-history-" + name + ".json")


def read(shipping=None):
    early = exchange_report.read(exchange_report.verify(), True)
    groups = {
        "first": [r for r in early if r["arm"] == "prior"],
        "second": cross_report.read(True),
        "third": owner_report.data(),
    }
    for r in groups["first"]:
        r.update(grade=r["kind"], detail="")
    kinds = load(PUBLIC / "cross-subtypes.json")["types"]
    for r, k in zip(groups["second"], kinds, strict=True):
        r["detail"] = k
    earlier = load(PUBLIC / "owner-retention.json")
    stages = (*PRIMARY, "release") if shipping else PRIMARY
    logs = {name: load(provenance(name)) for name in stages}
    for data in logs.values():
        require(set(data) == set(groups), "missing timing cohort")
    results = {}
    for cohort, legacy in zip(groups, ("prior", "cross", "owner"), strict=True):
        rows = groups[cohort]
        reference = earlier[legacy]
        require(
            [y for _, y in reference["actions"]] == logs["current"][cohort]["actions"],
            "not the same 1.62 action",
        )
        digest = logs["current"][cohort]["inputs"]
        if cohort != "third":
            require(digest == reference["input"], "prior answer bytes changed")
        for stage, log in logs.items():
            require(log[cohort]["inputs"] == digest, "changed panel")
            for row, a in zip(rows, log[cohort]["actions"], strict=True):
                if stage == "base":
                    require((a == 1) == (row["base"] == "stop"), "baseline mismatch")
                set_mode(row, stage, a)
        if shipping:
            require(all(v["release"] == v[shipping] for v in rows), "regression during delivery")
        results[cohort] = {s: stats(rows, s) for s in stages}
    require(sum(g["base"]["n"] for g in results.values()) == 848, "incorrect request count")
    return {"cohorts": results, "hashes": {s: sha(provenance(s).read_bytes()) for s in stages}}


if __name__ == "__main__":
    result = read()
    for name, stage in result["cohorts"].items():
        print(
            name,
            {
                k: [v["miss"], v["false"], v["by_kind"]["T"][0], v["by_kind"]["C"][0]]
                for k, v in stage.items()
            },
        )
