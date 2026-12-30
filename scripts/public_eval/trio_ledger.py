"""Reconcile claims, receipts and counters against the locked twelfth study."""

from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import trio_boundaries as boundaries
from scripts.public_eval import trio_gate as gate
from scripts.public_eval import trio_inputs as inputs
from scripts.public_eval import trio_service as service
from scripts.public_eval import trio_wire as wire
from scripts.public_eval import turns_ledger as prior
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_generate import MAXIMUM, SHORT

FROZEN = "eb35dc200070dd8fa1ec1fb68809f9fa5bd63fa9949cbc099451007296e5a5ba"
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


def counts(side, k, run, records):
    m = {j: run[j] for j in ("ms", "calls", "additional", "inferences")}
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
    )
    if side not in ("candidate", "delivery"):
        return m | dict.fromkeys(names, 0)
    meter = load(service.fees(side))
    require(
        sha(service.target(side).read_bytes()) == meter["actions"]
        and set(meter["counts"]) == set(service.MODES[side]),
        "different counters",
    )
    values = meter["counts"][k]
    observed = {key: values.get(key, 0) for key in names}
    limit = sum(len(r["statements"]) for r in records if r[k] == "ok")
    require(
        values["requests"] == m["calls"] == len(records)
        and 0 <= observed["shown"] <= observed["appeals"] <= limit
        and observed["forced"] == (observed["ranks"] if k == "exhaustive" else 0)
        and set(values) <= {"requests", *names}
        and all(type(v) is int for v in observed.values())
        and 0 <= observed["prior_scores"] <= observed["alignments"] <= 3 * limit
        and 0 <= observed["ranks"] <= min(observed["alignments"], limit)
        and 0 <= observed["sequences"] <= observed["ranks"] + observed["appeals"] <= limit
        and observed["ranks"] <= observed["paths"] <= 2 * limit
        and 0 <= observed["structural"] <= limit
        and observed["sequences"]
        <= observed["scores"]
        <= observed["sequences"] + observed["paths"],
        "impossible cost",
    )
    return m | observed


# Reuse the sealed decoder without an edit to a historical ballot, including
# the public check on threshold order and actual delivery decisions.
standard_decisions = prior.decisions


def decisions(records, selected):
    standard_decisions(records, selected)
    for q in records:
        require(q["previous"] == q["current"], "published response state changed")
        for r in q["statements"]:
            require(
                all(r["current" + suffix] == r["previous" + suffix] for suffix in ("", "_notice")),
                "live release differs from declared reference",
            )
            if r[gate.ARMS[0]] == "stop":
                require(r["screen_only"] == "stop", "unexpected extra withdrawal")
            if r[gate.ARMS[0]] != "stop" and r["screen_only"] == "stop":
                require(r[gate.ARMS[0] + "_notice"], "unmarked recovery")
            for a, b in zip(service.prior.ARMS[:-1], service.prior.ARMS[1:], strict=True):
                require(not (r[a] == "pass" and r[b] == "stop"), "nonmonotone replica")


def load_results(selected=None):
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
        and costs[first]["appeals"] == costs["exhaustive"]["appeals"]
        and costs["screen_only"]["appeals"] == 0
        and probes["current"] == probes["previous"]
        and costs[first]["shown"]
        == sum(
            r["screen_only"] == "stop" and r[first] != "stop"
            for q in records
            for r in q["statements"]
        ),
        "incomplete cost or restoration comparison",
    )
    return records, slots, costs, probes


# Pinned successors, recorded after primary review. The only change in the
# replay driver moves the target binding out of patch.multiple. Validate
# both its new digest and the exact pre-fix bytes from the original seal.
SUCCESSORS = {
    "scripts/public_eval/trio_service.py": (
        "88ab99fc9172072f70ec750dd81c676c99a7d69958c08ceeb30da4f1b0385fea",
    ),
}


def installed(name, digest, expected):
    if name == "scripts/public_eval/trio_service.py" and digest not in expected:
        text = (ROOT / name).read_text()
        head, sep, after = text.partition(
            '    with (\n        patch.object(engine, "target", target),\n        patch.multiple(\n'
        )
        block, end, tail = after.partition("        ),\n    ):\n        if controls:")
        require(sep and end, "missing target binding")
        old = (
            head
            + "    with patch.multiple(\n"
            + "".join(line[4:] for line in block.splitlines(True))
            + "        target=target,\n    ):\n        if controls:"
            + tail
        )
        require(sha(old.encode()) in expected, "replay driver changed")
    require(digest in (*expected, *SUCCESSORS.get(name, ())), "unregistered change " + name)


def sealed_source():
    """Undo exactly the two calls above. Include every other original byte."""
    code = Path(__file__).read_bytes().split(b"\n\n# Pinned successors,", 1)[0]
    return (
        code.replace(FROZEN.encode(), b"UNSET_TRIO", 1)
        .replace(
            b"sealed_source()",
            b'Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_TRIO", 1)',
            1,
        )
        .replace(
            b"installed(name, sha(p.read_bytes()), expected)",
            b'require(sha(p.read_bytes()) in expected, "unregistered change " + name)',
            1,
        )
    )
