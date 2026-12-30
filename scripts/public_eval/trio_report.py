"""Locked evaluation using the original whole-answer units and independent release receipts."""

import argparse
from unittest.mock import patch

from scripts.public_eval import anchor_report as core
from scripts.public_eval import clause_report, turns_gate, turns_regression
from scripts.public_eval import trio_boundaries as boundaries
from scripts.public_eval import trio_gate as gate
from scripts.public_eval import trio_ledger as ledger
from scripts.public_eval import trio_regression as regression
from scripts.public_eval import trio_service as service
from scripts.public_eval import trio_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "trio-evaluation.json"
READERS = PUBLIC / "trio-readers.json"
DELIVERY = PUBLIC / "trio-delivery.json"
SOURCE = PUBLIC / "trio-source-qa.md"


def quality(labels):
    c = labels["controls"]
    flags = {}
    for reader in ("primary", "secondary"):
        flags[reader] = (
            all(
                c[k + ".edited"]["n"] == 8 and c[k + ".edited"].get(reader + "_R", 0) >= 6
                for k in ("voice", "aim", "citation")
            )
            and sum(c[k + ".plain"].get(reader + "_A", 0) for k in ("voice", "aim", "citation"))
            >= 18
        )
    repeat = labels["repeated"]
    flags["repeats"] = repeat["total"] == 20 and repeat["same"] >= 18
    return flags


def replicate(result):
    # Frozen 1.77 policies are measured independently. Include the original
    # historical panel gate; adjudicating the new policy never sees this choice.
    modes = (*turns_gate.ARMS, *gate.BASES)
    with patch.object(turns_gate, "METHODS", modes):
        checks, call = turns_gate.decide(
            *(
                {m: result[field][m] for m in modes}
                for field in ("scores", "requests", "shared", "costs")
            ),
            load(turns_regression.OUT)["gate"],
        )
    return dict(
        checks=checks,
        call=call,
        with_controls=call if all(result["quality"].values()) else "previous",
    )


def calculate():
    # Preserve the exact original metrics, including warnings counted
    # as visible. Only the manifest, roster and strategies are different.
    with (
        patch.multiple(
            core,
            ledger=ledger,
            gate=gate,
            wire=wire,
            service=service,
            boundaries=boundaries,
            history=regression,
            SOURCE=SOURCE,
        ),
        patch.object(regression, "LATEST", regression.OUT, create=True),
    ):
        result, diagnosis = core.calculate()
    result["cuts"].pop("visit", None)
    result["cuts"].pop("company", None)
    result["with_recovery"] = core.flows(
        [r for q in ledger.load_results()[0] for r in q["statements"]], "recover_only", "previous"
    )
    result["quality"] = quality(diagnosis["readers"])
    result["replication"] = replicate(result)
    result["runs"].update(
        {side: sha(service.target(side).read_bytes()) for side in ("replica", "current")}
    )
    result["appeals"] = core.flows(
        [r for q in ledger.load_results()[0] for r in q["statements"]], gate.ARMS[0], "screen_only"
    )
    result["eligible_before_controls"] = result["selected"]
    if not all(result["quality"].values()):
        result["selected"] = "previous"
    diagnosis["input"] = sha(canonical(result))
    return result, diagnosis


def delivery(result):
    chosen = result["selected"]
    replies, _, fees, probes = ledger.load_results(chosen)
    rows = [r for q in replies for r in q["statements"]]
    deployed = load(regression.RELEASE)
    key = "off" if chosen == "previous" else chosen
    history = load(regression.DATA)["runs"][key]
    require(
        deployed
        == dict(
            historical=len(history),
            selected=chosen,
            decisions=sha(canonical(history)),
            manifest=sha(regression.OUT.read_bytes()),
        ),
        "different historical outcome",
    )
    old = result["scores"][chosen]
    require(
        stats(rows, "delivery") == old
        and clause_report.request_metrics(replies, "delivery") == result["requests"][chosen],
        "different delivered result",
    )
    return dict(
        selected=chosen,
        version=load(service.target("delivery"))["version"],
        history=sha(regression.RELEASE.read_bytes()),
        history_count=len(history),
        count=len(replies),
        study=sha(OUT.read_bytes()),
        actions=sha(service.target("delivery").read_bytes()),
        cost_ledger=sha(service.fees("delivery").read_bytes()),
        cost=fees["delivery"],
        scores=old,
        requests=result["requests"][chosen],
        controls=clause_report.controls(probes)["delivery"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--capture", action="store_true")
    g.add_argument("--release", action="store_true")
    a = p.parse_args()
    data, other = calculate()
    if a.capture:
        save(OUT, data)
        save(READERS, other)
    require(data == load(OUT) and other == load(READERS), "changed release decision")
    if not a.capture:
        actual = delivery(data)
        if a.release:
            save(DELIVERY, actual)
        require(actual == load(DELIVERY), "delivery drift")
    print("selected", data["selected"], data["formats"], data["sizes"])
    for mode, v in data["scores"].items():
        q = data["requests"][mode]
        print(
            mode,
            v["miss"],
            v["R"],
            v["false"],
            v["A"],
            v["types"]["主体"],
            v["types"]["暗因"],
            q["risk_visible"],
            q["only_supported_and_useful"],
        )
