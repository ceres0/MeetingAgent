"""Run the fixed generator reply through each official package without contacting a model."""

import argparse
from pathlib import Path

from meeting_agent import __version__
from scripts.public_eval import owner_service as prior
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.link_inputs import HOME
from scripts.public_eval.link_wire import GRADE
from scripts.public_eval.semantic_runner import save

PROMPT = prior.PROMPT
VERSIONS = {"1.56.0": "base", "1.62.0": "current", "1.63.0": "candidate", "1.64.0": "release"}


def replay(nli):
    pack = load(HOME / "cross-pack.json")
    stamp = sha(canonical(pack))
    require(load(GRADE)["pack"] == stamp, "seal primary labels first")
    model = prior.LocalEntailment(nli)
    rows = [prior.score(q, model) for q in pack["rows"]]
    output = HOME / f"link-{VERSIONS[__version__]}-wire.json"
    if output.exists():
        for r, old in zip(rows, load(output)["rows"], strict=True):
            if "ms" in r:
                r["ms"] = old["ms"]
    save(output, {"input": stamp, "version": __version__, "rows": rows})
    print(__version__, len(rows), sum(r.get("nli", {}).get("attempts", 0) for r in rows))


def history():
    from scripts.public_eval import cross_wire, exchange_service, owner_wire
    from scripts.public_eval.exchange_report import action
    from scripts.public_eval.exchange_service import run

    older = {
        "first": exchange_service.HOME / "test-pack.json",
        "second": cross_wire.HOME / "cross-pack.json",
        "third": owner_wire.HOME / "cross-pack.json",
    }
    groups = {}
    for tag, path in older.items():
        units = [q for q in load(path)["rows"] if tag != "first" or q["id"].endswith("-prior")]
        values = [action(run(q)) if q["status"] == "ok" else 1 for q in units]
        groups[tag] = {"inputs": sha(canonical(units)), "actions": values}
        print(tag, len(values), values.count(1))
    save(PUBLIC / f"link-history-{VERSIONS[__version__]}.json", groups)


def controls():
    from unittest.mock import patch

    from scripts.public_eval import exchange_controls
    from scripts.public_eval.exchange_controls import run
    from scripts.public_eval.link_inputs import DATA
    from scripts.public_eval.link_wire import probes

    require(GRADE.exists(), "read answers before testing")
    items = [
        [kind, card["key"], side == 0, card["claim"], card["refs"], card["turns"]]
        for kind, side, card in probes(load(DATA))
    ]
    with patch.object(exchange_controls, "HOME", HOME):
        run(items)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    opts = p.add_mutually_exclusive_group(required=True)
    opts.add_argument("--nli", type=Path)
    opts.add_argument("--history", action="store_true")
    opts.add_argument("--controls", action="store_true")
    args = p.parse_args()
    if args.history:
        history()
    elif args.controls:
        controls()
    else:
        replay(args.nli)
