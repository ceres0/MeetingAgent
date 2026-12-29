"""Reconcile claims, receipts and counters against the locked tenth study."""

from pathlib import Path

from scripts.public_eval import clause_ledger as previous
from scripts.public_eval import round_boundaries as boundaries
from scripts.public_eval import round_gate as gate
from scripts.public_eval import round_inputs as inputs
from scripts.public_eval import round_service as service
from scripts.public_eval import round_wire as wire
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require

FROZEN = "5be458be023a5207a897bfdaa0caad94e2e9429c5b9f5380b43a55c65da74f54"
DISPATCH = service.DISPATCH


def verify(selected=None):
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "different registration")
    lock = load(wire.LOCK)
    restored = Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_ROUND", 1)
    require(sha(restored) == lock["preseal_ledger"], "ledger changed")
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


def ballots(selected):
    sample = verify(selected)
    primary, other = load(wire.GRADE), load(wire.SECOND)
    require(
        primary["freeze"] == FROZEN
        and primary["input"] == sample["material"]
        and primary["generation"] == sha(wire.GEN.read_bytes())
        and other["first"] == sha(wire.GRADE.read_bytes()),
        "uncommitted vote",
    )
    with wire.study():
        return previous.items(primary, sample, load(wire.GEN), other)


def receipt(side, run, selected):
    lock = load(wire.LOCK)
    if side == "old":
        expected = lock["old_code"]
    else:
        key = "src/meeting_agent/studio/"
        files = lock["before_files"] if side == "previous" else lock["files"]
        switch = lock["profiles"][selected] if side == "delivery" else files[DISPATCH]
        expected = dict(
            guard=files[key + "claim_guard.py"],
            service=files[key + "intelligence.py"],
            switch=switch,
        )
    require(run["code"] == expected, "logic identity mismatch")


def counts(side, k, run, records):
    m = {j: run[j] for j in ("ms", "calls", "additional", "inferences")}
    names = ("alignments", "sequences", "scores", "prior_scores")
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
        and set(values) <= {"requests", *names}
        and all(type(v) is int for v in observed.values())
        and 0 <= observed["prior_scores"] <= observed["alignments"] <= 2 * limit
        and 0 <= observed["scores"] <= observed["sequences"] <= min(observed["alignments"], limit),
        "impossible cost",
    )
    return m | observed


def decisions(records, selected):
    for reply in records:
        require(
            all(reply[m] == reply["previous"] for m in gate.METHODS),
            "changed format or numeric checks",
        )
        for r in reply["statements"]:
            for a, b in (gate.ARMS[:2], gate.ARMS[1:], ("uniform", "uniform_high")):
                require(not (r[a] == "pass" and r[b] == "stop"), "inverted thresholds")
            # A second discrepancy can still veto an otherwise sound
            # opinion. A mandatory stop cannot be weakened by the ranker.
            if r["recover_only"] == "stop":
                require(
                    all(r[m] == "stop" for m in (*gate.ARMS, "uniform", "uniform_high")),
                    "overridden direct contrast",
                )
            if selected:
                require(
                    r["delivery"] == r[selected]
                    and r["delivery_notice"] == r[selected + "_notice"],
                    "not the selected policy",
                )
        if selected:
            require(reply["delivery"] == reply[selected], "delivery status mismatch")


def load_results(selected=None):
    answers, unique = ballots(selected)
    grade = load(wire.GRADE)
    probes = load(service.INDEX)
    require(grade["pack"] == probes["pack"], "probe assignment changed")
    costs = {}
    tests = {}
    for version, side in service.PANELS.items():
        if not selected and side == "delivery":
            continue
        run = load(service.target(side))
        require(
            run["version"] == version
            and run["pack"] == grade["pack"]
            and run["readings"] == sha(wire.GRADE.read_bytes())
            and set(run["results"]) == set(service.MODES[side]),
            "service joined to other inputs",
        )
        receipt(side, run, selected)
        for k, block in run["results"].items():
            previous.reconcile(answers, k, block)
            costs[k] = counts(side, k, block, answers)
            tests[k] = [(*v, c) for v, c in zip(probes["pairs"], block["probes"], strict=True)]
    decisions(answers, selected)
    if selected:
        require(
            tests[selected] == tests["delivery"]
            and all(v == costs["delivery"][k] for k, v in costs[selected].items() if k != "ms"),
            "changed controls or cost",
        )
    return answers, unique, costs, tests
