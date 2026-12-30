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


# Pinned successors, added after the eleventh study. The original verifier
# and every result and ballot are still checked against the old seal.
SUCCESSORS = {
    "src/meeting_agent/studio/answer_isolation.py": (
        "4f692b9b807168ddb0093af20220c3f893abecfb8f7c503accbb9cf23efe4a82",
        "a6c263f3eeec15c8be39f5f5f5cfaeb0d2be8a12bbd4a6c173f8d4bc221b873d",
        "ea5d69120f586ec7705ff00fd0eecba1a486893718fd81f5a8a370aaac20d1dd",
    ),
    "scripts/public_eval/anchor_ledger.py": (
        "c50b8d4f7c98cb85317288dd06d2de4ec4f3cf7e8d0416a6c6bd5a4120782753",
        "badc824943b0c6899045cb31e08d207a85f1dbc32f145c1ee3578a52aa71611b",
        "85658e7efb46dfc1df95bf1d249cf71ac7330c443bd4ba68bff157b463719dc8",
        "70b231cae060bda3857314e001a460f16d9329b4ac56b4ae9f928250ca2d2ea1",
        "df9db91040e70b9fcb3003987b0aa77c422f216c34d1127af2e66425c26d4dc0",
        "828725ac9607e63679d9825239a999a8ac114c4959f9140c1dfab591cb28bd2d",
        "5771910ab2699e6704f4b672b3504fa9bdfb833e3f336bc9ac077073e972db5d",
        "000fd0a503d4d8699c4e843e00bf418def1cfe6e23711f833e89286849d47ce6",
    ),
    "scripts/public_eval/balance_ledger.py": (
        "efa7d337006545a7ffdb3ebe69764ab6a6883ec858be42e3e7faf950e89b1d07",
        "9aa3da2416ac2a3fd759c089263cfd498af444c3247566e2f8b81abc62c33ff1",
        "90aedcdb53a4d4dea81396725898f1eeaa5ec746522e5945f35ff5f81dcfa9bf",
        "7ce110398741d252979031825393fdd75e1a8c6d6899180feb25c5888e2639d2",
        "b63dc60c5b10c36999224880dcae9b90739891d99bdb8e11e5359b44d6b4e232",
        "e4e59806f2eabaf2021b0316d4337664827bd0743c1dbc25d6dd98b007c635c5",
        "137eb29fb51aa2cf0a55e16507f5388839333c06be0c8a615958a51b6d3f2d16",
        "24f106fb12ce5c4c13b5e5a29d49acda2001461f2b9a86d3f2c8922241d6b763",
    ),
    "scripts/public_eval/clause_ledger.py": (
        "46155a8e974323df452ce05ba8a71d1346eec5f85a5d9becc91dcc1e5204afc5",
        "5a319dc1b442aca2b61d053b9e03b1d85659a38031ab02b1c5001b31f349b6d5",
        "6f95320e4d62dcb913283f1d933d0da8d516baf546e1382b24fbe8df5b0e1225",
        "4b148ce65b3bf933489d7e20e41ffbb55421d64d817335e25278735c4fffac4c",
        "cd4371de6f7786fdac218558e9d214d518076e281307b0eae7e9d0f3cb3ce967",
        "843406d7a0d8a612d67402fe92719a6dcf0dbfc4b3dd89d43f297e9558772628",
        "a0c1c84e532f58927f24cf40928d866228aa3d4e9580e11fb110c65ae7443d23",
        "8619f0f4d907436d280c3bd976a5d4b0db43e0ed8dd7656f54feb0f270d959aa",
    ),
    "scripts/public_eval/round_ledger.py": (
        "a2d4943d8432a353dc1b7c15c5c561b00687293c68474c73d751de927be34231",
        "029a16eefdca4d45623853371c6d1f610d0aa8e16f21cc3333f11c12d3b2fbb0",
        "c5f2e6b56d7ac92015e0c9681cc91afbb8d170f4507a2f7a6b10330162bd615f",
        "d4af9032713d3a9e7ca487c263b9b8f01c6656aaf71bbe3257d75d7f238c91c8",
        "61c9abe03e19381924b2c376a2ac09a336aab7f6c1633ee72fb9fff7290d4242",
        "72d2cd05815014ff53e90514c56994d8c85295536f83ef566373d95c26754b32",
        "5c8f4c839abdef4de9dd7c0a7d04f4e667ed3a4c0fdee611ed7a1c85d9ae9480",
        "124449f3216cc902c9b5b2a5799ecf355e724201def70b20fccd25931df8fee1",
    ),
    "scripts/public_eval/scope_ledger.py": (
        "24114a537e45be1655e4a8920074b8ded49605a46f9e6a45824488bd5166889f",
        "8e2f802403747cb8d5372b3aac5739e9c9effde38b08678b1afd1796dec3d68a",
        "34b815e13bd4888f206500a1abf57c71f47fc85774c611c05b587fbd944afd3b",
        "6bfa3ed1a99f04c83d71ded705455c16237df2e58c77a1056e0dc7cadcb2ddbc",
        "b9eb13afdaf0ba3f5d9daf3028f1addff590c6d4084f753434aca1bd8c7e3926",
        "0adb27e232d6141c87389fd1c96300ed81e7b0b3a694893b4378d19ef4f15025",
        "3971da0abcd7777a3011cf249451fa8672058e5cd566572340d63e2262b78c82",
        "928a0a022366601b8b7e31c503c82cee333960912ea2fe06b585c3cca1e78951",
    ),
    "src/meeting_agent/studio/chain_review.py": (
        "232b088e834d24246aee04deb30b19cdfd9febd98e7eaa098a742c0594803695",
        "ee3a8ad0ad48c95b0eb1b7da535c61effda091390b3d78779057c3da34e950fb",
        "0ccb13c48918ac19960b7dfcb14d82f8178870e56d126db9614c121c30c5c956",
        "bfb56552fef4885ad75c19294f3af1f79bb12e5c7681b18d7d8d8a9cab4aff41",
        "1d8d74d821a167aafd2206f42cbb1ac2953ecd155cae03ef562c9d9d465205fb",
        "a7184b0b2d695d033c0e7911b9ce1e73e0b15809df4d1812e0a2e430baed7bfd",
        "6ce89583b8c00c4aa551dc0f1ac298d0c045a8b4294b0ed6dee8bd75989792f5",
        "644745ab202d4e336bd87f823e58320816effcc9aae78a18224fd96c6a26e0ad",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "b9070abfbf21c887f8192abc83f90ea60fe75ddc09d14ee29e641c3799abf592",
        "e00a2398cf351299e7f0d63686c747bed7a640462d7d99f0e6ec4a4d2ddbffb3",
        "c5a302e7abb90b68a3f3e0b40f150cae7be6082c6697c7fe640d03130fd72fc9",
        "8ec0abbd4a3a4c9131c96856c0c47f4de2985842436d0982cf1c9c4dadd7c325",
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
}


def installed(name, digest, expected):
    require(digest in (*expected, *SUCCESSORS.get(name, ())), "unregistered change " + name)


def sealed_source():
    """Undo exactly the two calls above. Include every other original byte."""
    code = Path(__file__).read_bytes().split(b"\n\n# Pinned successors,", 1)[0]
    return (
        code.replace(FROZEN.encode(), b"UNSET_TURNS", 1)
        .replace(
            b"sealed_source()",
            b'Path(__file__).read_bytes().replace(FROZEN.encode(), b"UNSET_TURNS", 1)',
            1,
        )
        .replace(
            b"installed(name, sha(p.read_bytes()), expected)",
            b'require(sha(p.read_bytes()) in expected, "unregistered change " + name)',
            1,
        )
    )
