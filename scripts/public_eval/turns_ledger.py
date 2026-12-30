"""Reconcile claims, receipts and counters against the locked eleventh study."""

from collections import Counter
from pathlib import Path

from scripts.public_eval import clause_ledger as previous
from scripts.public_eval import turns_boundaries as boundaries
from scripts.public_eval import turns_gate as gate
from scripts.public_eval import turns_inputs as inputs
from scripts.public_eval import turns_service as service
from scripts.public_eval import turns_wire as wire
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_generate import MAXIMUM, SHORT

FROZEN = "afe9c2f1b8eac801da62d9da9eedc46b057fd72e61ad516ac19bd04a85889fa2"
DISPATCH = service.DISPATCH


def verify(selected=None):
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "different registration")
    lock = load(wire.LOCK)
    restored = Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_TURNS", 1)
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


def items(card, sample, gen, votes):
    total = sample["n"]
    require(len(card["groups"]) == total and len(card["requests"]) == 2 * total, "missing request")
    n = len(card["entries"])
    require(
        len(votes["codes"]) == len(votes["calibrated"]) == n + 6 * wire.PAIRS
        and votes["cost"]["calls"] == 2 * len(votes["codes"]),
        "missing reader",
    )
    require(
        votes["cut"] == 1.75 and votes["offset"] == load(wire.BIND)["dev"]["offset"] == 2.25,
        "changed reader calibration",
    )
    replies = []
    unique = {}
    for i, (state, links) in enumerate(card["requests"]):
        count = i // 2
        domain, width, people, plain, _, _, question, bucket = sample["schedule"][count]
        group = card["groups"][count]
        require(group[:2] == [width, plain] and type(group[2]) is bool, "swapped company")
        require(
            (state == "ok" and len(links) == 1)
            or (state == "multiple" and 2 <= len(links) <= 8)
            or (state in ("format", "empty") and not links),
            "lost a statement",
        )
        fields = {
            "key": count,
            "cluster": bucket,
            "source": domain,
            "turns": width,
            "people": people,
            "question": ("role", "effect")[question],
            "plain": plain,
            "request": i,
            "model": "small" if group[2] == (i % 2 == 0) else "large",
        }
        statements = []
        for position, refs in links:
            require(type(position) is int and 1 <= position <= n, "mixing controls")
            record = (
                previous.read_entry(width, refs, card["entries"][position - 1])
                | fields
                | {"slot": position}
            )
            previous.second(record, votes["codes"][position - 1])
            adjusted = votes["calibrated"][position - 1]
            require(
                len(adjusted) == 2 and set(adjusted) <= set("AR") and record["other"] in adjusted,
                "impossible average",
            )
            record["calibrated_stable"] = adjusted[0] == adjusted[1]
            if position in unique:
                require(
                    unique[position]["key"] == count and unique[position]["refs"] == refs,
                    "repeated crossing",
                )
            unique.setdefault(position, record)
            statements.append(record)
        replies.append({"record": fields | {"state": state}, "statements": statements})
    require(len(unique) == n and set(gen) == {"small", "large"}, "extra vote or missing model")
    for size, m in gen.items():
        subset = [r for r in replies if r["record"]["model"] == size]
        require(
            len(subset) == m["requests"] == total
            and m["state"] == Counter(r["record"]["state"] for r in subset)
            and m["input"] > 0
            and 0 < m["output"] <= MAXIMUM * total
            and m["multiple_refs"]
            == sum(
                len(r["statements"][0]["refs"]) > 1 for r in subset if len(r["statements"]) == 1
            ),
            "generation receipts do not match",
        )
    return replies, unique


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
    return items(primary, sample, load(wire.GEN), other)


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
    names = ("alignments", "sequences", "scores", "prior_scores", "structural", "paths", "ranks")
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
        and 0 <= observed["ranks"] <= min(observed["alignments"], limit)
        and 0 <= observed["sequences"] <= observed["ranks"] <= observed["paths"] <= limit
        and 0 <= observed["structural"] <= limit
        and observed["sequences"]
        <= observed["scores"]
        <= observed["sequences"] + observed["paths"],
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
            require(
                r["exhaustive"] == r[gate.ARMS[0]]
                and r["exhaustive_notice"] == r[gate.ARMS[0] + "_notice"],
                "skipped check changed user outcome",
            )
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
    require(
        tests[gate.ARMS[0]] == tests["exhaustive"]
        and costs[gate.ARMS[0]]["sequences"] <= costs["exhaustive"]["sequences"],
        "wrong cost control",
    )
    decisions(answers, selected)
    if selected:
        require(
            tests[selected] == tests["delivery"]
            and all(v == costs["delivery"][k] for k, v in costs[selected].items() if k != "ms"),
            "changed controls or cost",
        )
    return answers, unique, costs, tests
