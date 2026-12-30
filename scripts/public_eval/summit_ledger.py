"""Reconcile claims, receipts and counters against the locked fourteenth study."""

from pathlib import Path
from unittest.mock import patch

from meeting_agent.studio.source_receipt import VALUE_ERRORS
from scripts.public_eval import summit_boundaries as boundaries
from scripts.public_eval import summit_gate as gate
from scripts.public_eval import summit_inputs as inputs
from scripts.public_eval import summit_service as service
from scripts.public_eval import summit_wire as wire
from scripts.public_eval import turns_ledger as prior
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_generate import MAXIMUM, SHORT

FROZEN = "611d2c24e245e2bdc0bdf6b9e5d5ef9374177fb4e2c508ddfaf9cd585e8879d8"
DISPATCH = service.DISPATCH


def verify(selected=None):
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "different registration")
    lock = load(wire.LOCK)
    restored = sealed_source()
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
        installed(name, sha(p.read_bytes()), expected)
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
    timing = {k: block[k] for k in ("ms", "calls", "additional", "inferences")}
    names = (
        "alignments",
        "sequences",
        "scores",
        "prior_scores",
        "structural",
        "paths",
        "ranks",
        "forced",
        "appeals",
        "shown",
        "graphs",
        "graphs_hit",
        "blocks",
        "blocks_hit",
        "isolation",
        "isolation_hit",
        "partially_visible",
        "bylines",
        "bylines_hit",
        "routes",
        "routes_hit",
        "probes",
        "probes_hit",
        "single",
        "single_hit",
    )
    if side not in ("candidate", "delivery"):
        return timing | dict.fromkeys(names, 0)
    meter = load(service.fees(side))
    require(
        meter["actions"] == sha(service.target(side).read_bytes())
        and set(meter["counts"]) == set(service.MODES[side]),
        "changed meter",
    )
    raw = meter["counts"][key]
    n = {k: raw.get(k, 0) for k in names}
    limit = sum(len(r["statements"]) for r in records)
    require(
        raw["requests"] == timing["calls"] == len(records)
        and set(raw) <= {"requests", *names}
        and all(type(v) is int and 0 <= v <= 10 * limit for v in n.values())
        and n["forced"] == (n["ranks"] if key == "exhaustive" else 0)
        and n["ranks"] <= min(limit, n["paths"], n["alignments"])
        and n["probes_hit"] <= n["probes"] <= n["routes_hit"] <= n["routes"] == n["ranks"]
        and n["bylines_hit"] <= n["bylines"] <= 2 * limit
        and n["single_hit"] <= n["single"] <= n["isolation"]
        and (key not in (*service.THRESHOLDS, "no_probe") or n["probes"] == n["routes_hit"] == 0)
        and (key != "exhaustive" or n["probes"] == n["routes_hit"])
        and (key != "old_numeric" or n["single"] == 0)
        and (key != "no_byline" or n["bylines"] == 0)
        and n["prior_scores"] <= n["alignments"]
        and n["shown"] <= n["appeals"] <= limit
        and n["graphs_hit"] <= n["graphs"] <= 2 * limit
        and n["blocks_hit"] <= n["blocks"] <= limit
        and n["isolation_hit"] <= n["isolation"] <= limit
        and n["partially_visible"] == sum(q[key] == "partial" for q in records)
        and n["sequences"] <= n["scores"] <= n["sequences"] + n["paths"]
        and (key != "no_recovery" or n["blocks"] == 0)
        and (key != "no_numeric" or n["isolation"] == n["partially_visible"] == 0),
        "impossible number of comparisons",
    )
    return timing | n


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
                    and (mode in service.MODES["candidate"] or mode == "attributed"),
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


# Pinned successors, including the single corrected four-character vote index.
SUCCESSORS = {
    "scripts/public_eval/summit_slices.py": (
        "097396686880f38b171b5ef2777e5188be18c2f571b5d1468381cc29871e3896",
    ),
}


def installed(name, digest, expected):
    if name == "scripts/public_eval/summit_slices.py":
        # Kept the original pre-registration. Verify that this change
        # affects only the reporting of the extra paired controls.
        path = ROOT / name
        before = b"y = tuple(other[i : i + 2])"
        after = b"y = tuple(code[1] for code in other[i : i + 2])"
        raw = path.read_bytes()
        require(
            raw.count(after) == 1
            and sha(
                raw.replace(after, before).replace(b"summit-slices-v2.json", b"summit-slices.json")
            )
            in expected
            and digest in SUCCESSORS[name],
            "unexpected control change",
        )
    require(digest in (*expected, *SUCCESSORS.get(name, ())), "unregistered change " + name)


def sealed_source():
    code = Path(__file__).read_bytes().split(b"\n\n# Pinned successors,", 1)[0]
    return (
        code.replace(FROZEN.encode(), b"UNSET_SUMMIT", 1)
        .replace(
            b"sealed_source()",
            b'Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_SUMMIT", 1)',
            1,
        )
        .replace(
            b"installed(name, sha(p.read_bytes()), expected)",
            b'require(sha(p.read_bytes()) in expected, "unregistered change " + name)',
            1,
        )
    )
