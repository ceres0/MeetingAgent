"""Attribute ninth-study rejections, preserving the original whole-reply checks."""

import argparse
from collections import Counter

from meeting_agent import __version__
from meeting_agent.studio import claim_guard
from scripts.public_eval import balance_losses as earlier
from scripts.public_eval import scope_ledger, scope_report, scope_wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "scope-losses.json"


def capture_losses(replies):
    archive = load(scope_wire.PACK)
    require(
        __version__ == "1.74.0" and sha(canonical(archive)) == load(scope_wire.GRADE)["pack"],
        "need original sources",
    )
    scope_ledger.verify("previous")
    return [
        earlier.cause(q, doc, i)
        for q, doc in zip(replies, archive["rows"], strict=True)
        for i, r in enumerate(q["statements"])
        if r["previous"] == "stop" and r["label"] == "A"
    ]


def tally(replies, issues):
    results = {"shared": Counter(), "extra": Counter(), "recovered": Counter()}
    positions = []
    for q in replies:
        for row in q["statements"]:
            if row["label"] == "A" and row["previous"] == "stop":
                positions.append((q["previous"], row))
    require(len(positions) == load(scope_report.DELIVERY)["scores"]["false"], "incomplete audit")
    for (state, row), reason in zip(positions, issues, strict=True):
        require(
            (state == "ok" and reason in claim_guard.REASONS and reason not in earlier.VALUE)
            or (state in earlier.VALUE and state == reason),
            "wrong failure stage",
        )
        results["shared" if row["old"] == "stop" else "extra"][reason] += 1
        if row["contextual"] == "pass":
            results["recovered"][reason] += 1
    return dict(report=sha(scope_report.OUT.read_bytes()), issues=issues, counts=results)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    flag = p.parse_args().capture
    replies = scope_ledger.load_results()[0]
    report = tally(replies, capture_losses(replies) if flag else load(OUT)["issues"])
    if flag:
        save(OUT, report)
    require(report == load(OUT), "different loss attribution")
    print(report["counts"])
