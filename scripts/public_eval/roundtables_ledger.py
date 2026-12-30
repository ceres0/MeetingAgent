"""Reconcile claims, receipts and counters against the locked seventeenth study."""

from pathlib import Path
from unittest.mock import patch

from meeting_agent.studio.source_receipt import VALUE_ERRORS
from scripts.public_eval import roundtables_boundaries as boundaries
from scripts.public_eval import roundtables_gate as gate
from scripts.public_eval import roundtables_inputs as inputs
from scripts.public_eval import roundtables_service as service
from scripts.public_eval import roundtables_wire as wire
from scripts.public_eval import turns_ledger as prior
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.turns_generate import MAXIMUM, SHORT

FROZEN = "5a062f2f8d15455fe83e4b853eb77ee593d3a0a08510723bdc14ffa2b844b370"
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
    from scripts.public_eval import dialogues_ledger as previous

    with patch.object(previous, "service", service):
        measured = previous.counts(side, key, block, records)
    zeros = dict.fromkeys(("confirm", "joint", "frames", "discourse", "joint_speaker"), 0)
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
        and all(type(v) is int and 0 <= v <= limit for v in n.values())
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
                    and (mode in service.MODES["candidate"] or mode == "grounded"),
                    "unregistered recovery",
                )
        for row in q["statements"]:
            for a, b in (("current", "previous"), (first, "exhaustive")):
                require(all(row[a + s] == row[b + s] for s in ("", "_notice")), "reference changed")
            for a, b in (
                (first, gate.ARMS[1]),
                (gate.ARMS[1], gate.ARMS[2]),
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
                        all(
                            row[k] == "stop"
                            for k in (*gate.ARMS, *service.FIXED, "uniform", "flat", "uniform_high")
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
        and costs[first]["topics"] <= costs["exhaustive"]["topics"]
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


# Pinned successors, validated against the original dependency list.
SUCCESSORS = {
    "scripts/public_eval/anchor_ledger.py": (
        "5771910ab2699e6704f4b672b3504fa9bdfb833e3f336bc9ac077073e972db5d",
        "000fd0a503d4d8699c4e843e00bf418def1cfe6e23711f833e89286849d47ce6",
    ),
    "scripts/public_eval/balance_ledger.py": (
        "137eb29fb51aa2cf0a55e16507f5388839333c06be0c8a615958a51b6d3f2d16",
        "24f106fb12ce5c4c13b5e5a29d49acda2001461f2b9a86d3f2c8922241d6b763",
    ),
    "scripts/public_eval/clause_ledger.py": (
        "a0c1c84e532f58927f24cf40928d866228aa3d4e9580e11fb110c65ae7443d23",
        "8619f0f4d907436d280c3bd976a5d4b0db43e0ed8dd7656f54feb0f270d959aa",
    ),
    "scripts/public_eval/dialogues_ledger.py": (
        "ecab34f945c3a5895baf0f870b7d5d3e409e9e7cafea85679ec62ddd31563fb4",
        "bfe963c95722cc6f52f90b3e315aa57c812ea09f302abc2bc336db23f5587ef9",
    ),
    "scripts/public_eval/executive_ledger.py": (
        "f5dc02be7ab5dcee4dd43b1b3b40f5bc4b4c6cb6e3153072cc7d434270404fb8",
        "ecd8f46266b8d5a4aa725b62465c473208a164b6d1ecd34affeedb483f649ff5",
    ),
    "scripts/public_eval/industry_ledger.py": (
        "fe6b5463887ec2f5f3c7c89f425d7ad6727545681579b6d4d748c1182cb23086",
        "9dccc5f295062c4e5e34aeb469d7d8430666e9226ef59c63a5d0a9a4bb1d5d86",
    ),
    "scripts/public_eval/round_ledger.py": (
        "5c8f4c839abdef4de9dd7c0a7d04f4e667ed3a4c0fdee611ed7a1c85d9ae9480",
        "124449f3216cc902c9b5b2a5799ecf355e724201def70b20fccd25931df8fee1",
    ),
    "scripts/public_eval/scope_ledger.py": (
        "3971da0abcd7777a3011cf249451fa8672058e5cd566572340d63e2262b78c82",
        "928a0a022366601b8b7e31c503c82cee333960912ea2fe06b585c3cca1e78951",
    ),
    "scripts/public_eval/summit_ledger.py": (
        "6e12a496318f3c1728cb1d4651d1c96a5e6eef9dbcb234336866196c1d312409",
        "fdb58bd3ae5e911f0746837ce3682928ef8a81a35d5f7a221f4a3438d9bb435e",
    ),
    "scripts/public_eval/trio_ledger.py": (
        "2e52a7bec975a87b3804786f6ddae3deb063502989eb2c46d3a2f1b05cdf684e",
        "905a0e90fd90c9db7616b831a6d57d7c5437bcc6dfef8511903dadf58614bd45",
    ),
    "scripts/public_eval/turns_ledger.py": (
        "a045279c36d068af67cf24cf6f038d2a80ab01a3671d9a3faa156ed7392ab3ff",
        "29e605f525200894022550e3c369b1d7c797cba2bd2770cb33885e5293f496fc",
    ),
    "src/meeting_agent/studio/chain_review.py": (
        "6ce89583b8c00c4aa551dc0f1ac298d0c045a8b4294b0ed6dee8bd75989792f5",
        "644745ab202d4e336bd87f823e58320816effcc9aae78a18224fd96c6a26e0ad",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "8ef8dfca51847ea58d9ee6bf16175b2f937a5ef6fffc630f7e88df1318e7d89b",
        "25915f2cd3f63d8fb6c04c3f2ab5aed4a92fa25ea387c80ba205272c1afadb08",
        "7dae4325a9e1cc281f056f1d70b42b0fb56aefdd70b1ea8be864bdd5d8a6d7aa",
        "158026e6a2efe1b84f701bcc33e23605b00fdbb15c3787ffb6a443203c773297",
        "842aeb19ee4d0dbf4d3cce54883522a3a8a019b605c0f95b656ba2a41636880a",
        "60be6a504e7a2d9c7492141ea9fe64d98a54df7b54aa7b70696fb16be10b204c",
        "8e92396078b1d4df643a2cccc65dc255a6654965a01403f12fc9c7373c7fa72d",
        "b2957aa86a684ff4e34e1abc8c9aec9233c9cb2caf337983f317202e684c4ce9",
    ),
}


def installed(name, digest, expected):
    require(digest in (*expected, *SUCCESSORS.get(name, ())), "unregistered change " + name)


def sealed_source():
    # Restore the two earlier lines to verify the exact preregistration.
    code = Path(__file__).read_bytes().split(b"\n\n# Pinned successors,", 1)[0]
    return (
        code.replace(FROZEN.encode(), b"UNSET_ROUNDTABLES", 1)
        .replace(
            b"sealed_source()",
            b'Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_ROUNDTABLES", 1)',
            1,
        )
        .replace(
            b"installed(name, sha(p.read_bytes()), expected)",
            b'require(sha(p.read_bytes()) in expected, "unregistered change " + name)',
            1,
        )
    )
