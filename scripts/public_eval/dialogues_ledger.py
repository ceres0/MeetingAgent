"""Reconcile claims, receipts and counters against the locked sixteenth study."""

from pathlib import Path
from unittest.mock import patch

from meeting_agent.studio.source_receipt import VALUE_ERRORS
from scripts.public_eval import dialogues_boundaries as boundaries
from scripts.public_eval import dialogues_gate as gate
from scripts.public_eval import dialogues_inputs as inputs
from scripts.public_eval import dialogues_service as service
from scripts.public_eval import dialogues_wire as wire
from scripts.public_eval import turns_ledger as prior
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_generate import MAXIMUM, SHORT

FROZEN = "4107028ec12f970ae1e110ced71bb92f26e9261be7e6bcd14faecd882805de6f"
DISPATCH = service.DISPATCH


def verify(selected=None):
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "different registration")
    lock = load(wire.LOCK)
    restored = Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_DIALOGUES", 1)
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
        old = summit_ledger.counts(side, key, block, records)
    labels = ("topics", "declarations", "proofs")
    extra = {k: 0 for name in labels for k in (name, name + "_hit")}
    if side not in ("candidate", "delivery"):
        return old | extra
    data = load(service.fees(side))
    require(
        set(data) == {"counts", "comparisons", "actions"}
        and set(data["comparisons"]) == set(service.MODES[side]),
        "incomplete comparison counters",
    )
    row = data["comparisons"][key]
    limit = sum(len(q["statements"]) for q in records)
    require(
        set(row) <= set(extra) and all(type(v) is int and 0 <= v <= limit for v in row.values()),
        "invalid counts",
    )
    extra.update(row)
    require(
        all(extra[k + "_hit"] <= extra[k] for k in labels)
        and extra["topics"] <= old["ranks"]
        and (key not in ("exhaustive", "fixed_both") or extra["topics"] == old["ranks"])
        and (key not in (*service.THRESHOLDS, "base_only") or not extra["topics"])
        and (key != "fixed_both" or not (old["probes"] or old["routes_hit"]))
        and (key != "no_context" or not extra["declarations_hit"])
        and (key not in ("old_numeric", "no_proof", "no_numeric") or not extra["proofs_hit"]),
        "inconsistent escalation",
    )
    return old | extra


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
                    and (mode in service.MODES["candidate"] or mode == "targeted"),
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
        )
        and costs[first]["topics"] <= costs["exhaustive"]["topics"],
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
