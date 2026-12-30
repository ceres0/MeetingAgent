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
    "scripts/public_eval/turns_ledger.py": (
        "493b9002a3f9d742c4dd0353e1b913bdbf1c4ce0801cd9567c979e5f475a3403",
        "12c6ac8886cfbc17b43ede5c32ebd1840a931ae2a70fce6bc7d341774574fabd",
        "20cbec3adfb9a5118c597d3cfa797f5d94b9bee89434e8ee05bcfd6ee01a5888",
        "e1b032e52a8c70e010e46f01b5ba6e04f7fe1baed83ba176f49719d5b3a78921",
        "05c41a388cd305bdbced41c68fb72c1265c616c35b40c4090e6a756eb5b4d52c",
        "a045279c36d068af67cf24cf6f038d2a80ab01a3671d9a3faa156ed7392ab3ff",
        "29e605f525200894022550e3c369b1d7c797cba2bd2770cb33885e5293f496fc",
    ),
    "src/meeting_agent/studio/chain_review.py": (
        "ee3a8ad0ad48c95b0eb1b7da535c61effda091390b3d78779057c3da34e950fb",
        "0ccb13c48918ac19960b7dfcb14d82f8178870e56d126db9614c121c30c5c956",
        "bfb56552fef4885ad75c19294f3af1f79bb12e5c7681b18d7d8d8a9cab4aff41",
        "1d8d74d821a167aafd2206f42cbb1ac2953ecd155cae03ef562c9d9d465205fb",
        "a7184b0b2d695d033c0e7911b9ce1e73e0b15809df4d1812e0a2e430baed7bfd",
        "6ce89583b8c00c4aa551dc0f1ac298d0c045a8b4294b0ed6dee8bd75989792f5",
        "644745ab202d4e336bd87f823e58320816effcc9aae78a18224fd96c6a26e0ad",
    ),
    "scripts/public_eval/round_ledger.py": (
        "029a16eefdca4d45623853371c6d1f610d0aa8e16f21cc3333f11c12d3b2fbb0",
        "c5f2e6b56d7ac92015e0c9681cc91afbb8d170f4507a2f7a6b10330162bd615f",
        "d4af9032713d3a9e7ca487c263b9b8f01c6656aaf71bbe3257d75d7f238c91c8",
        "61c9abe03e19381924b2c376a2ac09a336aab7f6c1633ee72fb9fff7290d4242",
        "72d2cd05815014ff53e90514c56994d8c85295536f83ef566373d95c26754b32",
        "5c8f4c839abdef4de9dd7c0a7d04f4e667ed3a4c0fdee611ed7a1c85d9ae9480",
        "124449f3216cc902c9b5b2a5799ecf355e724201def70b20fccd25931df8fee1",
    ),
    "scripts/public_eval/scope_ledger.py": (
        "8e2f802403747cb8d5372b3aac5739e9c9effde38b08678b1afd1796dec3d68a",
        "34b815e13bd4888f206500a1abf57c71f47fc85774c611c05b587fbd944afd3b",
        "6bfa3ed1a99f04c83d71ded705455c16237df2e58c77a1056e0dc7cadcb2ddbc",
        "b9eb13afdaf0ba3f5d9daf3028f1addff590c6d4084f753434aca1bd8c7e3926",
        "0adb27e232d6141c87389fd1c96300ed81e7b0b3a694893b4378d19ef4f15025",
        "3971da0abcd7777a3011cf249451fa8672058e5cd566572340d63e2262b78c82",
        "928a0a022366601b8b7e31c503c82cee333960912ea2fe06b585c3cca1e78951",
    ),
    "scripts/public_eval/balance_ledger.py": (
        "9aa3da2416ac2a3fd759c089263cfd498af444c3247566e2f8b81abc62c33ff1",
        "90aedcdb53a4d4dea81396725898f1eeaa5ec746522e5945f35ff5f81dcfa9bf",
        "7ce110398741d252979031825393fdd75e1a8c6d6899180feb25c5888e2639d2",
        "b63dc60c5b10c36999224880dcae9b90739891d99bdb8e11e5359b44d6b4e232",
        "e4e59806f2eabaf2021b0316d4337664827bd0743c1dbc25d6dd98b007c635c5",
        "137eb29fb51aa2cf0a55e16507f5388839333c06be0c8a615958a51b6d3f2d16",
        "24f106fb12ce5c4c13b5e5a29d49acda2001461f2b9a86d3f2c8922241d6b763",
    ),
    "scripts/public_eval/anchor_ledger.py": (
        "badc824943b0c6899045cb31e08d207a85f1dbc32f145c1ee3578a52aa71611b",
        "85658e7efb46dfc1df95bf1d249cf71ac7330c443bd4ba68bff157b463719dc8",
        "70b231cae060bda3857314e001a460f16d9329b4ac56b4ae9f928250ca2d2ea1",
        "df9db91040e70b9fcb3003987b0aa77c422f216c34d1127af2e66425c26d4dc0",
        "828725ac9607e63679d9825239a999a8ac114c4959f9140c1dfab591cb28bd2d",
        "5771910ab2699e6704f4b672b3504fa9bdfb833e3f336bc9ac077073e972db5d",
        "000fd0a503d4d8699c4e843e00bf418def1cfe6e23711f833e89286849d47ce6",
    ),
    "scripts/public_eval/clause_ledger.py": (
        "5a319dc1b442aca2b61d053b9e03b1d85659a38031ab02b1c5001b31f349b6d5",
        "6f95320e4d62dcb913283f1d933d0da8d516baf546e1382b24fbe8df5b0e1225",
        "4b148ce65b3bf933489d7e20e41ffbb55421d64d817335e25278735c4fffac4c",
        "cd4371de6f7786fdac218558e9d214d518076e281307b0eae7e9d0f3cb3ce967",
        "843406d7a0d8a612d67402fe92719a6dcf0dbfc4b3dd89d43f297e9558772628",
        "a0c1c84e532f58927f24cf40928d866228aa3d4e9580e11fb110c65ae7443d23",
        "8619f0f4d907436d280c3bd976a5d4b0db43e0ed8dd7656f54feb0f270d959aa",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "57824001b69df90c177a82720276aafe9b1e8854479e8887464c5a9afecf24fa",
        "b6c523da7b6e494e269f26be98e9730370b08b3a50be1e5eb67c1ebb149ba513",
        "3a58c69e8567b4fa754c7289b84275b2c22c687ca77b6724ef4a8959f7ad2e70",
        "0a19a8532a33ba8fd22448cae8442a3a3f34fe8f39c031d199d7b88d43e9400a",
        "5316fda95d53cf4665dc365bfe3fa203285246f9b54b07c1eab0951eb45ecdf6",
        "d58fff75469c8fa2c7211234456707b08f189ad02e29f15531e0a4663ea9095e",
        "4a8da575db7b31d6c92d8255403fe9a6af0dedc9cdd2372f810c2ca151009ab2",
        "ab7cfb127643c68fd9299110ce7e65806348a5a26afea4949e5806d2c8b88943",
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
    "src/meeting_agent/studio/answer_isolation.py": (
        "4f692b9b807168ddb0093af20220c3f893abecfb8f7c503accbb9cf23efe4a82",
        "a6c263f3eeec15c8be39f5f5f5cfaeb0d2be8a12bbd4a6c173f8d4bc221b873d",
        "ea5d69120f586ec7705ff00fd0eecba1a486893718fd81f5a8a370aaac20d1dd",
    ),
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
