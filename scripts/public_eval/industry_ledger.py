"""Reconcile claims, receipts and counters against the locked fifteenth study."""

from pathlib import Path
from unittest.mock import patch

from meeting_agent.studio.source_receipt import VALUE_ERRORS
from scripts.public_eval import industry_boundaries as boundaries
from scripts.public_eval import industry_gate as gate
from scripts.public_eval import industry_inputs as inputs
from scripts.public_eval import industry_service as service
from scripts.public_eval import industry_wire as wire
from scripts.public_eval import turns_ledger as prior
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_generate import MAXIMUM, SHORT

FROZEN = "0653d10dff72b32370cba788be926f4fc78ab1a3e882bacf5441ff535dfbb9f5"
DISPATCH = service.DISPATCH


def verify(selected=None):
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "different registration")
    lock = load(wire.LOCK)
    restored = Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_INDUSTRY", 1)
    require(sha(restored) == lock["preseal_ledger"], "ledger changed")
    require(
        lock["max_tokens"] == MAXIMUM
        and lock["short"] == SHORT
        and lock["batch"] == 8
        and lock["reader_batch"] == 4,
        "cap or batch changed",
    )
    options = lock["profiles"]
    require(
        set(options) == {*gate.ARMS, "previous"}
        and len(set(options.values())) == len(options)
        and tuple(lock["order"]) == gate.ARMS
        and options[gate.ARMS[0]] == lock["files"][DISPATCH]
        and lock["modes"] == {k: list(v) for k, v in service.MODES.items()}
        and (selected is None or selected in options),
        "changed choices",
    )
    for name, digest in lock["files"].items():
        p = (ROOT / name).resolve()
        require(p.is_file() and p.is_relative_to(ROOT), "missing frozen dependency")
        expected = (
            [digest] if name != DISPATCH else [options[selected]] if selected else options.values()
        )
        require(sha(p.read_bytes()) in expected, "unregistered change " + name)
    sample = load(inputs.SAMPLE)
    pairing = load(wire.BIND)
    require(
        sample["material"] == pairing["input"] == lock["cohort"]
        and pairing == lock["pairing"]
        and pairing["questions"]
        == [sha(v.encode()) for v in (inputs.QUESTION_ROLE, inputs.QUESTION_EFFECT)]
        and pairing["pairs"] == wire.PAIRS
        and pairing["repeat"] == wire.REPEATS,
        "incorrect pairing",
    )
    boundaries.verify()
    return sample


def receipt(side, run, selected):
    lock = load(wire.LOCK)
    versions = lock["versions"]
    expected = (
        versions[side]
        if side != "delivery"
        else versions["candidate"] | {"dispatch": lock["profiles"][selected]}
    )
    require(run["code"] == expected, "different service or default")


def counts(side, key, block, records):
    from scripts.public_eval import summit_ledger

    with patch.object(summit_ledger, "service", service):
        return summit_ledger.counts(side, key, block, records)


def decisions(records, selected):
    first = gate.ARMS[0]
    for q in records:
        require(
            q["previous"] == q["current"] == q["no_numeric"] and q[first] == q["exhaustive"],
            "incomparable original or forced response",
        )
        for mode in gate.METHODS:
            if q[mode] != q["previous"]:
                require(
                    q[mode] in ("partial", "invalid_citation")
                    and q["previous"] in VALUE_ERRORS
                    and (mode in service.MODES["candidate"] or mode == "investigate"),
                    "unregistered recovery",
                )
        for row in q["statements"]:
            for a, b in (("current", "previous"), (first, "exhaustive")):
                require(all(row[a + s] == row[b + s] for s in ("", "_notice")), "reference changed")
            for a, b in (
                (first, gate.ARMS[1]),
                (gate.ARMS[1], gate.ARMS[2]),
                ("flat", "uniform"),
                ("uniform", "uniform_high"),
            ):
                require(not (row[a] == "pass" and row[b] == "stop"), "inconsistent scoring")
            if q["previous"] == "ok":
                require(
                    all(row[first + s] == row["no_numeric" + s] for s in ("", "_notice")),
                    "isolation changed a valid reply",
                )
                if row["recover_only"] == "stop":
                    require(
                        all(
                            row[k] == "stop"
                            for k in (*gate.ARMS, "uniform", "flat", "uniform_high")
                        ),
                        "fixed conflict lost",
                    )
            if row[first] == "stop":
                require(row["no_recovery"] == "stop", "release added an unexplained stop")
            elif row["no_recovery"] == "stop":
                require(row[first + "_notice"], "unmarked restored item")
            if selected:
                require(
                    all(row[selected + s] == row["delivery" + s] for s in ("", "_notice")),
                    "release disagrees",
                )
        if selected:
            require(q["delivery"] == q[selected], "delivery status mismatch")


def load_results(selected=None):
    # The older roster decoder checks reference position, request order,
    # statement count, the actual service receipt and the exact probe pairs.
    with patch.multiple(
        prior,
        verify=verify,
        wire=wire,
        service=service,
        FROZEN=FROZEN,
        gate=gate,
        receipt=receipt,
        counts=counts,
        decisions=decisions,
    ):
        records, slots, costs, probes = prior.load_results(selected)
    first = gate.ARMS[0]
    require(
        costs[first]["ranks"] == costs["exhaustive"]["ranks"]
        and probes["current"] == probes["previous"]
        and probes[first] == probes["exhaustive"]
        and costs[first]["routes_hit"] == costs["exhaustive"]["probes"]
        and costs[first]["probes"] <= costs["exhaustive"]["probes"]
        and costs[first]["blocks_hit"]
        == sum(
            r["no_recovery"] == "stop" and r[first] != "stop"
            for q in records
            for r in q["statements"]
        ),
        "changed comparison units",
    )
    return records, slots, costs, probes
