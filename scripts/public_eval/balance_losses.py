"""Locate false withdrawals at their first decision, without exposing transcript text."""

import argparse
import json
from collections import Counter
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import balance_ledger, balance_report, balance_wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "balance-losses.json"
VALUE = ("unverified_number", "unverified_quantity", "unverified_date", "unverified_relation")


def cause(group, evidence, index):
    # In particular, never turn a whole-reply numeric/citation failure
    # into an item-level semantic decision.
    if group["previous"] != "ok":
        require(group["previous"] in VALUE, "unknown whole-answer rejection")
        return group["previous"]
    turns = [dict(id=k, speaker=u, text=v) for k, u, v in evidence["payload"]["turns"]]
    item = json.loads(evidence["raw"])["items"][index]
    response = dict(items=[dict(text=item["text"], refs=item["refs"])])
    claim_guard.check_result("ask", response, turns)
    require(not response["items"] and len(response["withheld"]) == 1, "claim unexpectedly visible")
    result = response["withheld"][0]
    require(result["refs"][: len(item["refs"])] == item["refs"], "claim order changed")
    return result["issue"]


def reconstruct(groups):
    archive = load(balance_wire.PACK)
    lock = load(balance_wire.LOCK)
    guard = Path(claim_guard.__file__)
    require(
        __version__ == "1.72.0"
        and sha(canonical(archive)) == load(balance_wire.GRADE)["pack"]
        and sha(guard.read_bytes()) == lock["files"]["src/meeting_agent/studio/claim_guard.py"]
        and sha(guard.with_name("clause_policy.py").read_bytes()) == lock["profiles"]["previous"],
        "replay from the original 1.72 service only",
    )
    return [
        cause(q, doc, index)
        for q, doc in zip(groups, archive["rows"], strict=True)
        for index, r in enumerate(q["statements"])
        if r["previous"] == "stop" and r["label"] == "A"
    ]


def summary(groups, issues):
    dropped = [
        r for q in groups for r in q["statements"] if r["previous"] == "stop" and r["label"] == "A"
    ]
    earlier = Counter()
    joint = Counter()
    for row, code in zip(dropped, issues, strict=True):
        status = groups[row["request"]]["previous"]
        require(
            (status == "ok" and code not in VALUE and code in claim_guard.REASONS)
            or (status in VALUE and code == status),
            "failure assigned to wrong stage",
        )
        (earlier if row["old"] == "stop" else joint)[code] += 1
    after = [
        r
        for q in groups
        for r in q["statements"]
        if r["previous"] == "pass" and r["adaptive"] == "stop"
    ]
    require(
        len(dropped) == load(balance_report.DELIVERY)["scores"]["false"], "wrong default losses"
    )
    return dict(
        study=sha(balance_report.OUT.read_bytes()),
        issues=issues,
        also_early=earlier,
        since_early=joint,
        added_by_candidate=[
            [r["request"] + 1, r["key"] + 1, r["slot"], r["grade"], r["detail"], r["other"]]
            for r in after
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    flag = parser.parse_args().capture
    records = balance_ledger.load_results()[0]
    data = summary(records, reconstruct(records) if flag else load(OUT)["issues"])
    if flag:
        save(OUT, data)
    require(load(OUT) == data, "changed failure evidence")
    print(
        sum(data["also_early"].values()),
        sum(data["since_early"].values()),
        len(data["added_by_candidate"]),
    )
