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


# Pinned successors, validated against the original dependency list.
SUCCESSORS = {
    "scripts/public_eval/anchor_ledger.py": (
        "df9db91040e70b9fcb3003987b0aa77c422f216c34d1127af2e66425c26d4dc0",
        "828725ac9607e63679d9825239a999a8ac114c4959f9140c1dfab591cb28bd2d",
        "5771910ab2699e6704f4b672b3504fa9bdfb833e3f336bc9ac077073e972db5d",
        "000fd0a503d4d8699c4e843e00bf418def1cfe6e23711f833e89286849d47ce6",
    ),
    "scripts/public_eval/balance_ledger.py": (
        "b63dc60c5b10c36999224880dcae9b90739891d99bdb8e11e5359b44d6b4e232",
        "e4e59806f2eabaf2021b0316d4337664827bd0743c1dbc25d6dd98b007c635c5",
        "137eb29fb51aa2cf0a55e16507f5388839333c06be0c8a615958a51b6d3f2d16",
        "24f106fb12ce5c4c13b5e5a29d49acda2001461f2b9a86d3f2c8922241d6b763",
    ),
    "scripts/public_eval/clause_ledger.py": (
        "cd4371de6f7786fdac218558e9d214d518076e281307b0eae7e9d0f3cb3ce967",
        "843406d7a0d8a612d67402fe92719a6dcf0dbfc4b3dd89d43f297e9558772628",
        "a0c1c84e532f58927f24cf40928d866228aa3d4e9580e11fb110c65ae7443d23",
        "8619f0f4d907436d280c3bd976a5d4b0db43e0ed8dd7656f54feb0f270d959aa",
    ),
    "scripts/public_eval/executive_ledger.py": (
        "2bfe2644dacab8b16614a6801c622a3939d229ceb6453bbf1d21e5e8e2e5f826",
        "da3d1575d46cd016db6b754f758f45a5b59ce89f46542102c1cd533976aa951b",
        "f5dc02be7ab5dcee4dd43b1b3b40f5bc4b4c6cb6e3153072cc7d434270404fb8",
        "ecd8f46266b8d5a4aa725b62465c473208a164b6d1ecd34affeedb483f649ff5",
    ),
    "scripts/public_eval/round_ledger.py": (
        "61c9abe03e19381924b2c376a2ac09a336aab7f6c1633ee72fb9fff7290d4242",
        "72d2cd05815014ff53e90514c56994d8c85295536f83ef566373d95c26754b32",
        "5c8f4c839abdef4de9dd7c0a7d04f4e667ed3a4c0fdee611ed7a1c85d9ae9480",
        "124449f3216cc902c9b5b2a5799ecf355e724201def70b20fccd25931df8fee1",
    ),
    "scripts/public_eval/scope_ledger.py": (
        "b9eb13afdaf0ba3f5d9daf3028f1addff590c6d4084f753434aca1bd8c7e3926",
        "0adb27e232d6141c87389fd1c96300ed81e7b0b3a694893b4378d19ef4f15025",
        "3971da0abcd7777a3011cf249451fa8672058e5cd566572340d63e2262b78c82",
        "928a0a022366601b8b7e31c503c82cee333960912ea2fe06b585c3cca1e78951",
    ),
    "scripts/public_eval/summit_ledger.py": (
        "c444d9bb19c1a9818647f9b16590d4c1b239271251d2ea26acd939d1dcdda237",
        "e1b998d8d3399ef61b2937c697715af4ac0e742bdf5d1ba9570dc32d4e38470a",
        "6e12a496318f3c1728cb1d4651d1c96a5e6eef9dbcb234336866196c1d312409",
        "fdb58bd3ae5e911f0746837ce3682928ef8a81a35d5f7a221f4a3438d9bb435e",
    ),
    "scripts/public_eval/trio_ledger.py": (
        "d8be69cb35269737ccd928f6236dd3190b1e1d5902d3499803bf1634ee2420f9",
        "282cfe82878e7e2bb474d0514c12384b23927449cd1684547617e779c9a07f8b",
        "2e52a7bec975a87b3804786f6ddae3deb063502989eb2c46d3a2f1b05cdf684e",
        "905a0e90fd90c9db7616b831a6d57d7c5437bcc6dfef8511903dadf58614bd45",
    ),
    "scripts/public_eval/turns_ledger.py": (
        "e1b032e52a8c70e010e46f01b5ba6e04f7fe1baed83ba176f49719d5b3a78921",
        "05c41a388cd305bdbced41c68fb72c1265c616c35b40c4090e6a756eb5b4d52c",
        "a045279c36d068af67cf24cf6f038d2a80ab01a3671d9a3faa156ed7392ab3ff",
        "29e605f525200894022550e3c369b1d7c797cba2bd2770cb33885e5293f496fc",
    ),
    "src/meeting_agent/studio/answer_isolation.py": (
        "ea5d69120f586ec7705ff00fd0eecba1a486893718fd81f5a8a370aaac20d1dd",
    ),
    "src/meeting_agent/studio/chain_review.py": (
        "1d8d74d821a167aafd2206f42cbb1ac2953ecd155cae03ef562c9d9d465205fb",
        "a7184b0b2d695d033c0e7911b9ce1e73e0b15809df4d1812e0a2e430baed7bfd",
        "6ce89583b8c00c4aa551dc0f1ac298d0c045a8b4294b0ed6dee8bd75989792f5",
        "644745ab202d4e336bd87f823e58320816effcc9aae78a18224fd96c6a26e0ad",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "fe8ab759522cff5a3d9975031b9670315405cba00735543f6b809e0920761c61",
        "fa18fcf7ecea8a99768a850d24d9291f313bc7e3447cd432eaaf627ccab683bf",
        "90453bbb0c4d30aae88bc725ab3234912472649a28ccb6fe1d65e910cd2ab4aa",
        "8296d547e846997ef0622382a5ac0e74ed1293ab8519f130a44e3c06ed3d4b15",
        "89b00f14c44ead57be2c523b8cbd73387afc52d597ae61156fda01cf858ac06d",
        "de6efcef98880c32018a4f7f5d09b0d13fe32b4d3af54d0076eb98d2e9caf43a",
        "02632c302e06721cc9ffa15d86597bf1760b1ca247886b0603217e1aafaeaebb",
        "b76ed4b517e74fb7d5572c49455ea520adb651948ab637d486b204627ebdad07",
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
        code.replace(FROZEN.encode(), b"UNSET_INDUSTRY", 1)
        .replace(
            b"sealed_source()",
            b'Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_INDUSTRY", 1)',
            1,
        )
        .replace(
            b"installed(name, sha(p.read_bytes()), expected)",
            b'require(sha(p.read_bytes()) in expected, "unregistered change " + name)',
            1,
        )
    )
