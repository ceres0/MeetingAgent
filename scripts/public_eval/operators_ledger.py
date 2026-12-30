"""Reconcile claims, receipts and counters against the locked nineteenth study."""

from pathlib import Path
from unittest.mock import patch

from meeting_agent.studio.source_receipt import VALUE_ERRORS
from scripts.public_eval import operators_boundaries as boundaries
from scripts.public_eval import operators_gate as gate
from scripts.public_eval import operators_inputs as inputs
from scripts.public_eval import operators_service as service
from scripts.public_eval import operators_wire as wire
from scripts.public_eval import turns_ledger as prior
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_generate import MAXIMUM, SHORT

FROZEN = "38331e42ea2b3236c2fe2617a907a0aa3f4f37385e1b6ffb856301151624ca41"
DISPATCH = service.DISPATCH


def verify(selected=None):
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "different registration")
    lock = load(wire.LOCK)
    restored = Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_OPERATORS", 1)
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
    from scripts.public_eval import dialogues_ledger as previous

    with patch.object(previous, "service", service):
        measured = previous.counts(side, key, block, records)
    zeros = dict.fromkeys(
        (
            "confirm",
            "joint",
            "frames",
            "discourse",
            "joint_speaker",
            "maps",
            "new_scores",
            "asked_scores",
            "bindings",
            "appeal_tests",
            "inspected",
            "eligible",
            "scored",
            "reopened",
        ),
        0,
    )
    if side not in ("candidate", "delivery"):
        return measured | zeros
    extra = load(service.routing(side))
    require(
        extra["input"] == sha(service.target(side).read_bytes())
        and set(extra["counts"]) == set(service.MODES[side]),
        "wrong profiling run",
    )
    raw = extra["counts"][key]
    n = zeros | raw
    limit = sum(len(q["statements"]) for q in records)
    require(
        set(raw) <= set(zeros)
        and all(
            type(v) is int and 0 <= v <= (3 if k in ("maps", "bindings") else 1) * limit
            for k, v in n.items()
        )
        and n["new_scores"] <= n["asked_scores"] <= n["maps"]
        and n["reopened"] <= n["scored"] <= n["eligible"] <= n["inspected"]
        and (
            key not in (*service.REOPEN, "exhaustive", "no_context_gate")
            or n["scored"] == n["eligible"]
        )
        and (key not in ("keep_stops", "new_strict") or n["inspected"] == 0)
        and (key not in (*service.SUPPORT, "exhaustive") or n["new_scores"] == n["asked_scores"])
        and n["confirm"] <= n["joint"] <= n["frames"] <= measured["ranks"]
        and (key != "no_second" or not n["confirm"])
        and (
            key not in (*service.FIXED, "exhaustive")
            or n["frames"] == measured["ranks"] == measured["topics"]
        )
        and (key not in service.FIXED or not n["confirm"])
        and (key != "exhaustive" or n["confirm"] == n["joint"])
        and (
            key not in (*service.THRESHOLDS, "fixed_both", "base_only", "no_router")
            or not n["frames"]
        ),
        "impossible comparison count",
    )
    return measured | n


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
                    and (mode in service.MODES["candidate"] or mode == "compared"),
                    "unregistered recovery",
                )
        for row in q["statements"]:
            for a, b in (("current", "previous"), (first, "exhaustive")):
                require(all(row[a + s] == row[b + s] for s in ("", "_notice")), "reference changed")
            for a, b in (
                (first, gate.ARMS[1]),
                (gate.ARMS[1], gate.ARMS[2]),
                ("cautious_fixed", "mid_fixed"),
                ("mid_fixed", "wide_fixed"),
                ("wide_fixed", "no_context_gate"),
                ("single_low", "single"),
                ("single", "single_high"),
                ("joint_low", "joint"),
                ("joint", "joint_high"),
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
                        row["keep_stops"] == "stop",
                        "lost an earlier stop with reconsideration disabled",
                    )
            for mode in (first, *service.REOPEN, "no_context_gate"):
                if row[mode] != row["keep_stops"]:
                    require(
                        row["keep_stops"] == "stop"
                        and row[mode] == "pass"
                        and row[mode + "_notice"],
                        "unmarked change to an earlier veto",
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
        >= sum(
            r["no_recovery"] == "stop" and r[first] != "stop"
            for q in records
            for r in q["statements"]
        )
        and all(
            costs[first][k] == costs["exhaustive"][k] for k in ("eligible", "inspected", "reopened")
        )
        and all(
            costs[k]["reopened"]
            == sum(
                row[k] == "pass" and row["keep_stops"] == "stop"
                for q in records
                for row in q["statements"]
            )
            for k in (first, *service.REOPEN, "no_context_gate")
        )
        and costs[first]["topics"] <= costs["exhaustive"]["topics"]
        and costs[first]["new_scores"] <= costs["exhaustive"]["new_scores"]
        and costs[first]["asked_scores"] == costs["exhaustive"]["asked_scores"]
        and costs[first]["maps"] == costs["exhaustive"]["maps"]
        and all(costs[first][k] <= costs["exhaustive"][k] for k in ("frames", "joint", "confirm")),
        "changed comparison units",
    )
    # Treat the unnamed press seat as one party, even across several questions.
    checks = load(inputs.SAMPLE)["checks"]
    for reply in records:
        record = reply["record"]
        seq, n, *_ = checks[record["key"]]
        count = n + int("q" in seq)
        record["people"] = count
        for row in reply["statements"]:
            row["people"] = count
    return records, slots, costs, probes
