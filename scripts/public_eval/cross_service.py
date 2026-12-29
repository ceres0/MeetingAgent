"""Cross-version replay against exactly the same first responses after the blind ledger is locked."""

import argparse
from collections import Counter
from functools import partial
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio.entailment import LocalEntailment
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import run
from scripts.public_eval.semantic_runner import save

HOME = PUBLIC.parents[2] / "data/local/cross-v1"
PROMPT = "5da2ad71df03aceec12de34b26c942c8c8ec983cc8886a184d1f799f7a64f286"
NAMES = {"1.56.0": "base", "1.58.0": "first", "1.59.0": "candidate", "1.60.0": "release"}


def replay(row, net, policy):
    name = NAMES[__version__]
    if row["status"] != "ok":
        return {"id": row["id"], "state": row["status"]}
    require(row["permitted_systems"] == [PROMPT], "unmeasured generation")
    methods = ["daily", "strict", "balanced"]
    values = {}
    times = {}
    for method in methods:
        start = perf_counter_ns()
        v = run(row, method)
        times[method] = round((perf_counter_ns() - start) / 1e6, 4)
        values[method] = v
    if net:
        values["nli"] = run(row, net=net)
    require(all(v["prompt"] == PROMPT for v in values.values()), "instruction change")
    if name == "candidate":
        from meeting_agent.studio import path_review, path_weights

        choose = path_review.decide
        identical = []
        for method in (
            ("scan", "auto") if int(sha(row["id"].encode())[-1], 16) % 2 else ("auto", "scan")
        ):
            trace = []
            start = perf_counter_ns()
            with patch.object(
                path_review, "decide", partial(choose, exhaustive=method == "scan", trace=trace)
            ):
                actual = run(row)
            times[method] = round((perf_counter_ns() - start) / 1e6, 4)
            require(actual == values["daily"], "early exit changed the reported decision")
            identical.append(method)
            values[method] = {"trace": trace}
        with patch.object(path_weights, "THRESHOLD", float("inf")):
            values["structural"] = run(row)
        require(len(identical) == 2, "missing replay")
    if policy == "verify":
        return {"id": row["id"], "state": "ok", **values}
    return {"id": row["id"], "state": "ok", **values, "timing": times}


def compare(path):
    pack = load(HOME / "cross-pack.json")
    reading = load(PUBLIC / "cross-readings.json")
    require(
        sha(canonical(pack)) == reading["pack"], "do not inspect outcomes before sealing the labels"
    )
    name = NAMES[__version__]
    target = HOME / ("cross-" + name + "-wire.json")
    need = target.exists()
    if need:
        active = load(target)
        require(
            active["input"] == reading["pack"]
            and active["version"] == __version__
            and active["nli"] == bool(path),
            "mode changed",
        )
    net = LocalEntailment(path) if path else None
    rows = []
    for i, data in enumerate(pack["rows"]):
        row = replay(data, net, "verify" if need else "first")
        if need:
            saved = active["rows"][i].copy()
            saved.pop("timing", None)
            require(row == saved, "replay drift")
        rows.append(row)
    if not need:
        save(
            target,
            {"rows": rows, "version": __version__, "input": reading["pack"], "nli": bool(path)},
        )
    print(
        name,
        len(rows),
        Counter(v.get("daily", {}).get("decision", "outside") for v in rows),
        "optional checks",
        sum(v.get("nli", {}).get("attempts", 0) for v in rows),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--nli", type=Path)
    compare(p.parse_args().nli)
