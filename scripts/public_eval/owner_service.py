"""Use PYTHONPATH to select one official app tree. Never issue a live request."""

import argparse
from pathlib import Path
from time import perf_counter_ns

from meeting_agent import __version__
from meeting_agent.studio.entailment import LocalEntailment
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import run
from scripts.public_eval.semantic_runner import save

HOME = PUBLIC.parents[2] / "data/local/owner-v1"
VERSIONS = {"1.56.0": "base", "1.60.0": "current", "1.61.0": "candidate", "1.62.0": "release"}
PROMPT = "5da2ad71df03aceec12de34b26c942c8c8ec983cc8886a184d1f799f7a64f286"


def score(request, net):
    row = {"id": request["id"], "state": request["status"]}
    if request["status"] != "ok":
        return row
    start = perf_counter_ns()
    row["daily"] = run(request)
    row["ms"] = round((perf_counter_ns() - start) / 1e6, 5)
    row["strict"] = run(request, "strict")
    row["balanced"] = run(request, "balanced")
    row["nli"] = run(request, net=net)
    require(
        all(row[m]["prompt"] == PROMPT for m in ("daily", "balanced", "strict", "nli")),
        "changed generator",
    )
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--nli", type=Path, required=True)
    a = p.parse_args()
    batch = load(HOME / "cross-pack.json")
    labels = load(PUBLIC / "owner-readings.json")
    stamp = sha(canonical(batch))
    require(stamp == labels["pack"], "labels must be sealed first")
    model = LocalEntailment(a.nli)
    name = VERSIONS[__version__]
    rows = [score(t, model) for t in batch["rows"]]
    result = {"version": __version__, "input": stamp, "rows": rows}
    output = HOME / f"owner-{name}-wire.json"
    if not output.exists():
        save(output, result)
    else:
        old = load(output)
        for x, y in zip(old["rows"], rows, strict=True):
            if "ms" in y:
                y["ms"] = x["ms"]
        require(old == result, "changed paired outcomes")
    print(__version__, len(rows), sum(r.get("nli", {}).get("attempts", 0) for r in rows))


if __name__ == "__main__":
    main()
