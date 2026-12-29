"""Replay 1.56 without importing later prompt, splice or alignment implementations.

The general registry imports modules that were added after 1.56. Keep its
actual service and pre-inference checks identical. Only paths and action
serialization are handled here; no additional app module may be loaded.
"""

import argparse
from pathlib import Path
from unittest.mock import patch

from meeting_agent import __version__
from meeting_agent.studio import claim_guard, intelligence
from scripts.public_eval import exchange_service, owner_service
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

DATA = PUBLIC.parents[2] / "data/local"
HOME = DATA / "link-v1"
GRADE = PUBLIC / "link-readings.json"


def original():
    folder = Path(intelligence.__file__).resolve().parent
    require(
        __version__ == "1.56.0"
        and not (folder / "exchange_prompt.py").exists()
        and not (folder / "exchange_check.py").exists()
        and sha(Path(claim_guard.__file__).read_bytes())
        == "044eed377f9795501f51b7420b4e97acf675a91a256de893ff52b680889f8276"
        and sha(Path(intelligence.__file__).read_bytes())
        == "880b96dd71590dcf11ae79928417961da074a022024afb3e246e9818edc20146",
        "use the unmodified 74f2b9b package",
    )


def encode(value):
    return {"pass": 0, "stop": 1, "invalid": 1, "warn": 2}[value["decision"]]


def history():
    groups = {}
    for tag, location in (
        ("first", "exchange-v1/test-pack.json"),
        ("second", "cross-v1/cross-pack.json"),
        ("third", "owner-v1/cross-pack.json"),
    ):
        units = [
            r for r in load(DATA / location)["rows"] if tag != "first" or r["id"].endswith("-prior")
        ]
        values = [encode(exchange_service.run(r)) if r["status"] == "ok" else 1 for r in units]
        groups[tag] = {"inputs": sha(canonical(units)), "actions": values}
    save(PUBLIC / "link-history-base.json", groups)


def replay(nli):
    pack = load(HOME / "cross-pack.json")
    stamp = sha(canonical(pack))
    require(load(GRADE)["pack"] == stamp, "seal primary labels first")
    model = owner_service.LocalEntailment(nli)
    rows = [owner_service.score(q, model) for q in pack["rows"]]
    output = HOME / "link-base-wire.json"
    if output.exists():
        for r, old in zip(rows, load(output)["rows"], strict=True):
            if "ms" in r:
                r["ms"] = old["ms"]
    save(output, {"input": stamp, "version": __version__, "rows": rows})
    print(__version__, len(rows), sum(r.get("nli", {}).get("attempts", 0) for r in rows))


def controls():
    from scripts.public_eval import exchange_controls

    require(GRADE.exists(), "read answers before testing")
    with patch.object(exchange_controls, "HOME", HOME):
        exchange_controls.run(load(HOME / "link-probes.json"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--history", action="store_true")
    g.add_argument("--nli", type=Path)
    g.add_argument("--controls", action="store_true")
    a = p.parse_args()
    original()
    if a.history:
        history()
    elif a.controls:
        controls()
    else:
        replay(a.nli)
