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
    "src/meeting_agent/studio/answer_isolation.py": (
        "ea5d69120f586ec7705ff00fd0eecba1a486893718fd81f5a8a370aaac20d1dd",
    ),
    "scripts/public_eval/executive_ledger.py": (
        "16ed5b8a398b5d48108c4072913377b62863b56eec4f66af15c7063859a84ff4",
        "2bfe2644dacab8b16614a6801c622a3939d229ceb6453bbf1d21e5e8e2e5f826",
        "da3d1575d46cd016db6b754f758f45a5b59ce89f46542102c1cd533976aa951b",
        "f5dc02be7ab5dcee4dd43b1b3b40f5bc4b4c6cb6e3153072cc7d434270404fb8",
        "ecd8f46266b8d5a4aa725b62465c473208a164b6d1ecd34affeedb483f649ff5",
    ),
    "scripts/public_eval/trio_ledger.py": (
        "82020f3537df60cf8060a38ee25765ce7b90e7710faaf5df4d64844879b8e051",
        "d8be69cb35269737ccd928f6236dd3190b1e1d5902d3499803bf1634ee2420f9",
        "282cfe82878e7e2bb474d0514c12384b23927449cd1684547617e779c9a07f8b",
        "2e52a7bec975a87b3804786f6ddae3deb063502989eb2c46d3a2f1b05cdf684e",
        "905a0e90fd90c9db7616b831a6d57d7c5437bcc6dfef8511903dadf58614bd45",
    ),
    "scripts/public_eval/turns_ledger.py": (
        "20cbec3adfb9a5118c597d3cfa797f5d94b9bee89434e8ee05bcfd6ee01a5888",
        "e1b032e52a8c70e010e46f01b5ba6e04f7fe1baed83ba176f49719d5b3a78921",
        "05c41a388cd305bdbced41c68fb72c1265c616c35b40c4090e6a756eb5b4d52c",
        "a045279c36d068af67cf24cf6f038d2a80ab01a3671d9a3faa156ed7392ab3ff",
        "29e605f525200894022550e3c369b1d7c797cba2bd2770cb33885e5293f496fc",
    ),
    "src/meeting_agent/studio/chain_review.py": (
        "bfb56552fef4885ad75c19294f3af1f79bb12e5c7681b18d7d8d8a9cab4aff41",
        "1d8d74d821a167aafd2206f42cbb1ac2953ecd155cae03ef562c9d9d465205fb",
        "a7184b0b2d695d033c0e7911b9ce1e73e0b15809df4d1812e0a2e430baed7bfd",
        "6ce89583b8c00c4aa551dc0f1ac298d0c045a8b4294b0ed6dee8bd75989792f5",
        "644745ab202d4e336bd87f823e58320816effcc9aae78a18224fd96c6a26e0ad",
    ),
    "scripts/public_eval/round_ledger.py": (
        "d4af9032713d3a9e7ca487c263b9b8f01c6656aaf71bbe3257d75d7f238c91c8",
        "61c9abe03e19381924b2c376a2ac09a336aab7f6c1633ee72fb9fff7290d4242",
        "72d2cd05815014ff53e90514c56994d8c85295536f83ef566373d95c26754b32",
        "5c8f4c839abdef4de9dd7c0a7d04f4e667ed3a4c0fdee611ed7a1c85d9ae9480",
        "124449f3216cc902c9b5b2a5799ecf355e724201def70b20fccd25931df8fee1",
    ),
    "scripts/public_eval/scope_ledger.py": (
        "6bfa3ed1a99f04c83d71ded705455c16237df2e58c77a1056e0dc7cadcb2ddbc",
        "b9eb13afdaf0ba3f5d9daf3028f1addff590c6d4084f753434aca1bd8c7e3926",
        "0adb27e232d6141c87389fd1c96300ed81e7b0b3a694893b4378d19ef4f15025",
        "3971da0abcd7777a3011cf249451fa8672058e5cd566572340d63e2262b78c82",
        "928a0a022366601b8b7e31c503c82cee333960912ea2fe06b585c3cca1e78951",
    ),
    "scripts/public_eval/balance_ledger.py": (
        "7ce110398741d252979031825393fdd75e1a8c6d6899180feb25c5888e2639d2",
        "b63dc60c5b10c36999224880dcae9b90739891d99bdb8e11e5359b44d6b4e232",
        "e4e59806f2eabaf2021b0316d4337664827bd0743c1dbc25d6dd98b007c635c5",
        "137eb29fb51aa2cf0a55e16507f5388839333c06be0c8a615958a51b6d3f2d16",
        "24f106fb12ce5c4c13b5e5a29d49acda2001461f2b9a86d3f2c8922241d6b763",
    ),
    "scripts/public_eval/anchor_ledger.py": (
        "70b231cae060bda3857314e001a460f16d9329b4ac56b4ae9f928250ca2d2ea1",
        "df9db91040e70b9fcb3003987b0aa77c422f216c34d1127af2e66425c26d4dc0",
        "828725ac9607e63679d9825239a999a8ac114c4959f9140c1dfab591cb28bd2d",
        "5771910ab2699e6704f4b672b3504fa9bdfb833e3f336bc9ac077073e972db5d",
        "000fd0a503d4d8699c4e843e00bf418def1cfe6e23711f833e89286849d47ce6",
    ),
    "scripts/public_eval/clause_ledger.py": (
        "4b148ce65b3bf933489d7e20e41ffbb55421d64d817335e25278735c4fffac4c",
        "cd4371de6f7786fdac218558e9d214d518076e281307b0eae7e9d0f3cb3ce967",
        "843406d7a0d8a612d67402fe92719a6dcf0dbfc4b3dd89d43f297e9558772628",
        "a0c1c84e532f58927f24cf40928d866228aa3d4e9580e11fb110c65ae7443d23",
        "8619f0f4d907436d280c3bd976a5d4b0db43e0ed8dd7656f54feb0f270d959aa",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "d9add011f7e26b92ad26d66f4e0ca50498d89566e786f3462608817d23917098",
        "8db6dc39c7c1e2f68623ce1741e148f338bb62da0247b79a13a44bd417e301e9",
        "3bd10ca23ac827bde6beb3d44d8169d5708758c8cac55562ab206ef7aacce02d",
        "7a5f068b60f49d25315fa7dce58c825f082a5a07f01f3b85a7032dd3f87004f4",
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
