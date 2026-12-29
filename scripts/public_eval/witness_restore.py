"""Verify local copies of first generations before restoring the version-independent request file."""

from collections import defaultdict
from unittest.mock import patch

from scripts.public_eval import witness_wire as wire
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_ledger import labels


def verify():
    labels()
    with wire.study() as w:
        stats = w.stats()
        for size, ref in load(wire.GEN).items():
            require(
                {k: v for k, v in stats[size].items() if k != "ms"}
                == {k: v for k, v in ref.items() if k != "ms"},
                "different first response stream",
            )
    pack, natural, links, controls, shown = wire.roster()
    card = load(wire.GRADE)
    groups = [
        [len(r[-1]), r[4][1], pack["rows"][i * 2]["id"].endswith("-small-prior")]
        for i, r in enumerate(load(wire.DATA))
    ]
    require(
        card["pack"] == sha(canonical(pack))
        and card["order"] == sha(canonical(natural))
        and card["screen"] == sha(canonical([x["key"] for x in shown]))
        and card["requests"] == links
        and card["groups"] == groups,
        "different claims or references",
    )
    index = defaultdict(list)
    for n, entry in enumerate(shown):
        index[entry["key"]].append(n)
    require(
        len(index) == len(natural) + len(controls) and max(map(len, index.values())) == 2,
        "hidden duplicate",
    )
    periods = []
    for n, r in enumerate(natural, 1):
        places = index[r["key"]]
        if len(places) == 2:
            periods.append([n, places[1] - places[0]])
    require(periods == [r[:2] for r in card["repeats"]], "different repeated items")
    for (key, side, record), (name, arm, _, length, refs) in zip(
        controls, card["controls"], strict=True
    ):
        require(
            [key, side, record["refs"], len(record["turns"])] == [name, arm, refs, length],
            "unmatched control",
        )
    save(wire.HOME / "cross-pack.json", pack)
    if (wire.HOME / "witness-review/result.json").exists():
        with patch.object(wire, "save", compare):
            wire.secondary()
        print("verified both secondary vote orders")
    else:
        print("no local secondary votes; used archived receipts for public counts only")
    print(
        len(links),
        "requests",
        len(natural),
        "unique statements",
        len(controls),
        "controls",
        len(periods),
        "repeats",
    )


def compare(path, observed):
    require(
        path == wire.SECOND and observed == load(wire.SECOND), "different ordered votes or inputs"
    )


if __name__ == "__main__":
    verify()
