"""Validate the independently selected pressure cohort and recount all three historical controls."""

import argparse
from collections import Counter
from unittest.mock import patch

from scripts.public_eval import confirm_pdf
from scripts.public_eval import route_analysis as stats
from scripts.public_eval import transfer_report as protocol
from scripts.public_eval.confirm_runner import GRADE, HOME, LOCK, SAMPLE
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import POLICY, require

REPORT = PUBLIC / "confirm-evaluation.json"


def check_version():
    require(sha(LOCK.read_bytes()) == protocol.CURRENT_DIGEST, "successor modified")
    spec = load(LOCK)
    for name, digest in spec["files"].items():
        require(
            sha((protocol.base.ROOT / name).read_bytes()) == POLICY.get(name, digest),
            "modified " + name,
        )
    fit = load(PUBLIC / "confirm-fit.json")
    require(
        protocol.estimate(fit["documents"]) == fit["weights"] == protocol.policy.WEIGHTS,
        "inconsistent calibration",
    )
    require(fit["threshold"] == spec["threshold"] == protocol.policy.MINIMUM, "threshold changed")


def roster():
    sample = load(SAMPLE)
    raw = confirm_pdf.archive()
    require(
        set(raw) == set(confirm_pdf.urls()) and sha(canonical(raw)) == sample["archive"]["pdf"],
        "source drift",
    )
    counts = sample["counts"]["pdf"]
    require(counts["selected"] == sample["n"] == sum(sample["years"].values()), "missing answers")
    require(
        sum(counts.values()) == 2 * len(raw) and counts["total"] == len(raw), "exclusion imbalance"
    )
    require(
        Counter("unavailable_" + v for v in raw.values() if len(v) != 64)
        == {k: v for k, v in counts.items() if k.startswith("unavailable_")},
        "acquisition losses",
    )
    return sample


def run(capture):
    with patch.multiple(
        protocol, HOME=HOME, REPORT=REPORT, GRADE=GRADE, frozen=check_version, verify_sources=roster
    ):
        if capture:
            protocol.capture(replication=True)
        summary = protocol.verify()
    record = load(REPORT)
    with patch.object(stats, "TOOLS", protocol.TOOLS):
        rows = stats.decode(record["table"], load(GRADE), roster())
    values = record["intermediate"]
    require(len(values) == len(rows) and set(values) <= set("01"), "incomplete previous release")
    previous = [
        dict(x, old="pass" if bit == "1" else "stop", old_notice=False)
        for bit, x in zip(values, rows, strict=True)
    ]
    comparison = stats.compact(previous, "old")
    print("1.50 fixed comparison", comparison)
    require(all(summary["gate"].values()), "do not ship a default that failed the registered gate")
    return summary, comparison


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    run(p.parse_args().capture)
