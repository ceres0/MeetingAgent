"""Controlled speaker contrasts are never counted as natural model replies."""

import argparse
from unittest.mock import patch

from meeting_agent import __version__
from scripts.public_eval import exchange_controls as controls
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_service import HOME, VERSIONS
from scripts.public_eval.semantic_runner import save

ITEMS = HOME / "actor-pairs.json"
REPORT = PUBLIC / "owner-quotations.json"


def build():
    from scripts.public_eval import owner_wire
    from scripts.public_eval.exchange_anchors import direct

    require(owner_wire.GRADE.exists(), "seal the main reader first")
    with owner_wire.study() as batch:
        inputs = batch.source("cross")
    pairs = [
        ["actor", r[0], t["correct"], t["claim"], t["refs"], r[-1]]
        for r in inputs
        for t in direct(r)
    ]
    save(ITEMS, pairs)
    print(len(pairs), "controlled rows")


def score():
    require(__version__ in VERSIONS, "unexpected product")
    with patch.object(controls, "HOME", HOME):
        controls.run(load(ITEMS))


def report():
    data = load(ITEMS)
    pairs = {}
    for v, name in VERSIONS.items():
        answers = load(HOME / f"test-audit-{v}.json")
        require(
            answers["data"] == sha(canonical(data)) and len(answers["outcomes"]) == len(data),
            "different contrast",
        )
        pairs[name] = [k for _, k in answers["outcomes"]]
    save(REPORT, {"input": sha(canonical(data)), "statuses": pairs})


def check():
    data = load(REPORT)["statuses"]
    require(set(data) == set(VERSIONS.values()), "incomplete")
    reference = load(PUBLIC / "owner-evaluation.json")["release"]
    require(
        [k == "stop" for k in data["release"]] == [k == "stop" for k in data[reference]],
        "changed quotation handling",
    )
    n = len(data["base"])
    require(n > 0 and n % 2 == 0 and n <= load(PUBLIC / "owner-sample.json")["n"] * 2, "pair count")
    for k, v in data.items():
        require(len(v) == n, "missing decisions")
        print(k, controls.summarize([["actor", s] for s in v])["actor"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    for name in ("build", "score", "report"):
        g.add_argument("--" + name, action="store_true")
    opt = p.parse_args()
    if opt.build:
        build()
    elif opt.score:
        score()
    else:
        if opt.report:
            report()
        check()
