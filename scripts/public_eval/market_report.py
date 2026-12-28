"""Grouped cross-market confirmation, reusing the previous paired test with two extra controls."""

import argparse
from unittest.mock import patch

from meeting_agent.studio import claim_guard
from meeting_agent.studio import market_review as engine
from scripts.public_eval import selective_report as study
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.market_runner import GRADE, HOME, LOCK, NOTES, SAMPLE, TYPES
from scripts.public_eval.route_replay import observed
from scripts.public_eval.semantic_runner import ROOT, save

PIN = "f1860535dc5eced17602626411a2b7566a5a772c16b25892bd648950dfead9b9"
TABLE = PUBLIC / "market-decisions.json"
REPORT = PUBLIC / "market-evaluation.json"
EXTRAS = ("dual", "no_model")
TOOLS = (*study.TOOLS[:-1], "project", "roles", "model")


def cohort():
    return patch.multiple(
        study,
        HOME=HOME,
        SAMPLE=SAMPLE,
        LOCK=LOCK,
        GRADE=GRADE,
        TYPES=TYPES,
        NOTES=NOTES,
        TABLE=TABLE,
        REPORT=REPORT,
        TOOLS=TOOLS,
        ARMS=study.ARMS + EXTRAS,
        FIXED=study.FIXED + ("dual",),
        FIELDS=study.FIELDS + EXTRAS,
    )


def capture():
    extra = load(HOME / "test-second.json")
    require(
        sha(canonical(extra)) == load(HOME / "second-telemetry.json")["identity"],
        "changed 1.54 service",
    )

    def controls(i, s, raw, old):
        r = extra[i]
        require(
            all(r[k] == old[k] for k in ("source", "claim", "status", "id", "label")),
            "1.54 response mismatch",
        )
        with patch.object(claim_guard, "choose", study.policy.choose):
            require(
                canonical(observed(s, raw)) == canonical(r["normal"]),
                "not the registered dual threshold",
            )
        with (
            patch.object(engine, "scores", return_value=[100.0]),
            patch.object(claim_guard, "choose", engine.choose),
        ):
            no_model = observed(s, raw)
        return [study.state(r["normal"]), study.state(no_model)]

    study.replay(engine.choose, controls)


def verify():
    require(sha(LOCK.read_bytes()) == PIN, "changed confirmation")
    spec = load(LOCK)
    for name, h in spec["files"].items():
        path = (ROOT / name).resolve()
        require(path.is_relative_to(ROOT), "invalid path")
        data = path.read_bytes()
        if name == "src/meeting_agent/studio/release_policy.py":
            data = data.replace(
                b"market_review import advise as choose", b"market_review import choose as choose"
            )
        require(sha(data) == h, "changed " + name)
    require(
        spec["members"] == len(engine.COEFFICIENTS) and spec["cut"] == engine.THRESHOLD,
        "different ensemble",
    )
    sample = load(SAMPLE)
    data = load(PUBLIC / "market-pdf-archive.json")
    require(
        set(data) == set(load(PUBLIC / "market-pdf.json"))
        and sha(canonical(data)) == sample["archive"],
        "changed receipt",
    )
    require(
        sum(sample["counts"].values()) == 2 * len(data)
        and sample["counts"]["available"] == sample["issuers"] + sample["reserve"],
        "source balance",
    )
    return sample


def recount():
    sample = verify()
    table = load(TABLE)
    for k, path in [("reading", GRADE), ("types", TYPES), ("notes", NOTES)]:
        require(table[k] == sha(path.read_bytes()), "changed reading")
    rows = study.decode(table, sample, load(GRADE), load(TYPES), load(NOTES)["precision_only"])
    for mode, k in (("baseline", "calls_old"), ("candidate", "calls_new")):
        require(sum(r[k] for r in rows) == table["meta"]["nli"][mode]["calls"], "changed costs")
    result = study.summarize(rows)
    main = result["panels"]["main"]
    basis = set(load(GRADE)["basis_only"])
    require(
        all(1 <= i <= len(rows) and rows[i - 1]["kind"] == "S" for i in basis),
        "invalid accounting sensitivity",
    )
    main["without_basis"] = study.stats(
        [r | {"label": "U"} if i in basis else r for i, r in enumerate(rows, 1)]
    )
    main["without_both"] = study.stats(
        [r | {"label": "U"} if i in basis or r["approx"] else r for i, r in enumerate(rows, 1)]
    )
    robust = main["without_approx"]["before"]["miss"] > main["without_approx"]["auto"]["miss"]
    main["gate"]["beyond_estimates"] = robust
    result["activate"] &= robust
    result["stable"] &= robust
    return result | {"table": sha(TABLE.read_bytes())}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    with cohort():
        if args.capture:
            verify()
            capture()
        result = recount()
        if args.capture:
            save(REPORT, result)
        require(result == load(REPORT), "changed report")
        for k, b in result["panels"].items():
            print(
                k,
                {
                    name: [v["miss"], v["R"], v["false"], v["A"], v["usable"]]
                    for name, v in b["scores"].items()
                },
            )
        print(result["activate"], result["stable"])


if __name__ == "__main__":
    main()
