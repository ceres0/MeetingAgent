"""Same-answer historical regression and ablation. Never reads the new test lines."""

import argparse

from meeting_agent import __version__
from scripts.public_eval import cross_report as cross
from scripts.public_eval import exchange_report as original
from scripts.public_eval import exchange_service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_analysis import measure
from scripts.public_eval.owner_inputs import HOME
from scripts.public_eval.semantic_runner import save

DEST = PUBLIC / "owner-development.json"


def replay():
    source = exchange_service.HOME
    versions = {"1.60.0": "start", "1.61.0": "proposal", "1.62.0": "ship"}
    version = versions[__version__]
    records = {}
    for name, path in (
        ("prior", source / "test-pack.json"),
        ("cross", cross.w.HOME / "cross-pack.json"),
    ):
        pack = load(path)
        rows = [r for r in pack["rows"] if name == "cross" or r["id"].endswith("-prior")]
        result = []
        for row in rows:
            v = exchange_service.run(row) if row["status"] == "ok" else None
            result.append([row["id"], original.action(v) if v else 1])
        records[name] = {"input": sha(canonical(rows)), "actions": result}
    save(HOME / ("history-" + version + ".json"), records)
    print(version, {k: len(v["actions"]) for k, v in records.items()})


def summary(shipping=False):
    versions = ["start", "proposal"] + (["ship"] if shipping else [])
    loaded = {k: load(HOME / ("history-" + k + ".json")) for k in versions}
    collections = {
        "prior": [v for v in original.read(original.verify(), True) if v["arm"] == "prior"],
        "cross": cross.read(True),
    }
    result = {}
    for name, panel in collections.items():
        for version, data in loaded.items():
            z = data[name]
            expected = loaded["start"][name]
            require(
                z["input"] == expected["input"]
                and [t[0] for t in z["actions"]] == [v[0] for v in expected["actions"]],
                "unpaired historical answers",
            )
            for r, (_, action) in zip(panel, z["actions"], strict=True):
                cross.set_mode(r, version, action)
                if name == "cross":
                    require(r["start"] == r["candidate"], "baseline drift")
        summary = {}
        for method in ["base", *versions]:
            x = measure(panel, method)
            x["typed"] = {
                tag: sum(
                    r[method] == "pass" and r.get("kind", r.get("grade")) == tag for r in panel
                )
                for tag in "TCSO"
            }
            summary[method] = x
        result[name] = summary | {"input": expected["input"]}
    file = PUBLIC / "owner-regression.json" if shipping else DEST
    save(file, result)
    for k, v in result.items():
        print(
            k,
            {
                method: [m["miss"], m["false"], m["typed"]]
                for method, m in v.items()
                if method != "input"
            },
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", action="store_true")
    p.add_argument("--shipping", action="store_true")
    a = p.parse_args()
    if a.report or a.shipping:
        summary(a.shipping)
    else:
        replay()
