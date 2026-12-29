"""Paired mechanism checks, distinct from observed model errors in each cohort."""

import argparse
from collections import Counter
from unittest.mock import patch

from meeting_agent import __version__
from scripts.public_eval import exchange_controls as previous
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = PUBLIC.parents[2] / "data/local/cross-v1"
ITEMS = HOME / "pairs.json"
RESULT = PUBLIC / "cross-pairs.json"
VERSIONS = ("1.56.0", "1.58.0", "1.59.0", "1.60.0")


def build():
    from scripts.public_eval.cross_wire import GRADE, source
    from scripts.public_eval.exchange_anchors import direct

    require(GRADE.is_file(), "finish the main reading first")
    pairs = []
    for row in source("cross"):
        for kind, factory in (("actor", direct), ("causal", previous.causal)):
            for c in factory(row):
                pairs.append([kind, row[0], c["correct"], c["claim"], c["refs"], row[-1]])
    require(len(pairs) == 410, "different controls")
    save(ITEMS, pairs)
    print(Counter(t[0] for t in pairs))


def evaluate():
    require(__version__ in VERSIONS, "unexpected code version")
    with patch.object(previous, "HOME", HOME):
        previous.run(load(ITEMS))


def assemble():
    controls = load(ITEMS)
    digest = sha(canonical(controls))
    outcomes = {}
    for version in VERSIONS:
        trial = load(HOME / f"test-audit-{version}.json")
        require(digest == trial["data"], "changed intervention")
        rows = trial["outcomes"]
        require([row[0] for row in rows] == [q[0] for q in controls], "invalid trial order")
        outcomes[version] = [v for _, v in rows]
    save(RESULT, {"data": digest, "kinds": [v[0] for v in controls[::2]], "decisions": outcomes})


def verify():
    table = load(RESULT)
    require(
        set(table["decisions"]) == set(VERSIONS)
        and Counter(table["kinds"]) == {"actor": 143, "causal": 62},
        "partial contrast",
    )
    kinds = [k for v in table["kinds"] for k in (v, v)]
    results = {
        v: previous.summarize(list(zip(kinds, table["decisions"][v], strict=True)))
        for v in VERSIONS
    }
    policy = load(PUBLIC / "cross-evaluation.json")["release"]
    ref = {"base": "1.56.0", "first": "1.58.0", "candidate": "1.59.0"}[policy]
    require(
        [v == "stop" for v in table["decisions"][ref]]
        == [v == "stop" for v in table["decisions"]["1.60.0"]],
        "unexpected release behavior",
    )
    for v in VERSIONS:
        print(v, results[v])
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    g = parser.add_mutually_exclusive_group()
    for name in ("build", "score", "report"):
        g.add_argument("--" + name, action="store_true")
    a = parser.parse_args()
    if a.build:
        build()
    elif a.score:
        evaluate()
    else:
        if a.report:
            assemble()
        verify()
