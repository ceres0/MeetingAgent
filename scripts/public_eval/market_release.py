"""Check the shipped branch against the adoption gate and all recorded service actions."""

import argparse

from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.market_report import HOME, REPORT, ROOT, TABLE, study
from scripts.public_eval.semantic_runner import save

RESULT = PUBLIC / "market-release.json"


def capture():
    telemetry = load(HOME / "release-telemetry.json")
    rows = load(HOME / "test-release.json")
    require(
        sha(canonical(rows)) == telemetry["identity"] and telemetry["version"] == "1.56.0",
        "wrong packaged service",
    )
    return {
        "telemetry": telemetry,
        "states": [
            [
                study.state(r["normal"]),
                study.state(r["strict"]),
                study.state(r["nli"]),
                r["local"],
                r["attempts"],
            ]
            for r in rows
        ],
    }


def check(data):
    adopt = load(REPORT)["activate"]
    module = ROOT / "src/meeting_agent/studio/release_policy.py"
    expected = "choose" if adopt else "advise"
    require(
        f"from meeting_agent.studio.market_review import {expected} as choose"
        in module.read_text(),
        "wrong deployment branch",
    )
    table = load(TABLE)
    total = 0
    for entry, values in zip(table["rows"], data["states"], strict=True):
        r = dict(zip(table["order"], entry, strict=True))
        normal, strict, nli, local, calls = values
        require(strict == r["strict"], "different strict action")
        if adopt:
            require(normal == r["auto"] and nli == r["new_nli"], "candidate mismatch")
        else:
            require(
                (normal == 1) == (r["before"] == 1) and (nli == 1) == (r["old_nli"] == 1),
                "fallback drift",
            )
        require(local == r["local_new" if adopt else "local_old"], "local draft mismatch")
        require(calls == r["calls_new" if adopt else "calls_old"], "changed attempt count")
        total += calls
    require(total == data["telemetry"]["calls"], "wrong release total")
    return {
        "activation": adopt,
        "telemetry": data["telemetry"],
        "states": data["states"],
        "n": len(data["states"]),
        "visible_alerts": sum(r[0] == 2 for r in data["states"]),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(RESULT, check(capture()))
    recorded = load(RESULT)
    require(check(recorded) == recorded, "release actions changed")
    print(recorded["n"], "release outcomes verified, activation", recorded["activation"])


if __name__ == "__main__":
    main()
