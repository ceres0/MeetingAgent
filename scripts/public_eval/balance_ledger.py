"""Reconcile claims, receipts and counters against the locked eighth study."""

from collections import Counter

from scripts.public_eval import balance_boundaries as boundaries
from scripts.public_eval import balance_gate as gate
from scripts.public_eval import balance_inputs as inputs
from scripts.public_eval import balance_service as service
from scripts.public_eval import balance_wire as wire
from scripts.public_eval import clause_ledger as previous
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require

FROZEN = "66b0c9ec3c6d2ba6eb5eade6bc56d5475b2e2261b37841b49b85fbf263bc81e6"
DISPATCH = service.DISPATCH

# Subsequent implementations are pinned individually. Never accept different
# intervention or action receipts for a historical sample.
SUCCESSORS = {
    "src/meeting_agent/studio/answer_isolation.py": (
        "4f692b9b807168ddb0093af20220c3f893abecfb8f7c503accbb9cf23efe4a82",
        "a6c263f3eeec15c8be39f5f5f5cfaeb0d2be8a12bbd4a6c173f8d4bc221b873d",
        "ea5d69120f586ec7705ff00fd0eecba1a486893718fd81f5a8a370aaac20d1dd",
    ),
    "scripts/public_eval/anchor_ledger.py": (
        "ed3387969f8527e2db73d90830cbbcff5b73ca41dd433bf0352dbd3a95af4096",
        "4a8f2e8cdf460be92a34362ff454206ccaf91ecb95ced1ff9451f7a9eee7d807",
        "baeb74fc7025b05e05c38c17c695edba708c26b660d49ad6fa7c5c397931705a",
        "c50b8d4f7c98cb85317288dd06d2de4ec4f3cf7e8d0416a6c6bd5a4120782753",
        "badc824943b0c6899045cb31e08d207a85f1dbc32f145c1ee3578a52aa71611b",
        "85658e7efb46dfc1df95bf1d249cf71ac7330c443bd4ba68bff157b463719dc8",
        "70b231cae060bda3857314e001a460f16d9329b4ac56b4ae9f928250ca2d2ea1",
        "df9db91040e70b9fcb3003987b0aa77c422f216c34d1127af2e66425c26d4dc0",
        "828725ac9607e63679d9825239a999a8ac114c4959f9140c1dfab591cb28bd2d",
        "5771910ab2699e6704f4b672b3504fa9bdfb833e3f336bc9ac077073e972db5d",
        "000fd0a503d4d8699c4e843e00bf418def1cfe6e23711f833e89286849d47ce6",
    ),
    "scripts/public_eval/clause_ledger.py": (
        "d4303e45b2822147be75760201ab99a0161f7be87cc23b746c0e01ec60a534c6",
        "d1947663c02cb5ff44fc0af5cc3e9e1053c7ae575a40a61dc74d9d561590e29d",
        "b14ea9ba20f13c8e456415df1b9a3ea118640e4100c3b483366444df7fd7debf",
        "46155a8e974323df452ce05ba8a71d1346eec5f85a5d9becc91dcc1e5204afc5",
        "5a319dc1b442aca2b61d053b9e03b1d85659a38031ab02b1c5001b31f349b6d5",
        "6f95320e4d62dcb913283f1d933d0da8d516baf546e1382b24fbe8df5b0e1225",
        "4b148ce65b3bf933489d7e20e41ffbb55421d64d817335e25278735c4fffac4c",
        "cd4371de6f7786fdac218558e9d214d518076e281307b0eae7e9d0f3cb3ce967",
        "843406d7a0d8a612d67402fe92719a6dcf0dbfc4b3dd89d43f297e9558772628",
        "a0c1c84e532f58927f24cf40928d866228aa3d4e9580e11fb110c65ae7443d23",
        "8619f0f4d907436d280c3bd976a5d4b0db43e0ed8dd7656f54feb0f270d959aa",
    ),
    "scripts/public_eval/enterprise_verify.py": (
        "aabdbb3bf49c7b156dc48aecae3fee2a9e409abf6a290df5e6836ca7eb129106",
        "5c3e7562269144f51c7c572c4b95b1e3a7c6988926b4472fb739dbb0374f1fd6",
        "2d4f0af5bb2a7d1f17e2e8dff4e020048fb4565c367c0dbf22ca0905b4583eec",
    ),
    "scripts/public_eval/link_ledger.py": (
        "3f949edad0d8c476f03e799cf279afbf70b2e09be789b3e90fa74a6735d2a83e",
        "37d6f24a7c0ff98b4432badb731811c08feccc3becd1ab40973f4d6932ae39cf",
        "bbaebbe79cb7aa7e3c41a05b9f5ad1a0c5d8986bea05ba5cfcc8e27b29718163",
    ),
    "scripts/public_eval/owner_report.py": (
        "2065f041b0171ebf8d456a1ed7f2500477a0d3336b1a95a46ca8ffe0d378d6cc",
        "930afc84d416d6173c14eaf3122620a16bbbb24d87a9e2add23ca4ab94afc721",
        "f999fa3c3216c9457cff34ac9d892f28fe7fc3522b927dea8ed5ee93089f746b",
    ),
    "scripts/public_eval/witness_ledger.py": (
        "0a94979cc0b44873ba9c0f7e799e5cb221c66b6757a8940b85842d73cbb2e6ed",
        "5a8c782a804d82b5de5d299582c982b7a43effb368aec55685d926fdf0b927df",
        "456a915192a6e690355d910a80040bb98acfb7cb9d54948065a3237ff1644f18",
    ),
    "src/meeting_agent/studio/claim_guard.py": (
        "b3906b9e0bb27e635176d14b6fac07dcacdee423aaa5b3c6791c888c7c9f2d0a",
        "1fa27ee7ff11b76a7a88a35db05a7e452f8cbed9dad1d05f796ef3cbc1694ddb",
        "be8643c045e71556f03d702283ce07df014a4e32e68268973a52f36957a4d1d3",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "08f76d068c5747f8a5117e9859e88c030c6719c03a17a13e37b4d142bee394ce",
        "5850ee3f30c452a1674935077e6cd1f2d8c4d9606621683510489e82ec7aeec5",
        "b92c4b0da1fc5259f788384dde2cd2f620913134c4217aa1323dea7185932069",
        "4c9a3dc8136e7d0e7f76771441997807cbb4fba6fab0bda3cb6094870b0ea2a9",
        "498e5eb25955f4462ac9c4df514cc478aff58b88781842dc37b5ae1dbe06a34e",
        "a5f75c751e73563f7b691075e3fe0b6a3ad35244e5c0faccadd3f7581d1aeeae",
        "933ef7f553fe3b436c29e9463313a35c565e991273b666d64ada83549b48b684",
        "ee4f23e965ee86ed368d95f1f8639bd5f8a650f126a26d0345ef98239d67f36f",
        "8b4da645ef137e6bae246fce021d1bb12abffc023fd05eac46dcec1aae3d2a8f",
        "5fad972ff0876abb6f67be265a0a54a9bc032bde5fd895d18caf0fcfd417cb9a",
        "75f9f225487810b88eaa7b1bad20c1ffc96e1e7568f7ab6ffe0b23c323fd7182",
        "562cdaab1acfe40f7ca67fdd61a1a25af97f85a8951c16ed423f2f96533d8426",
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


def verify(selected=None):
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "different registration")
    lock = load(wire.LOCK)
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
        source = p.read_bytes()
        # A mock-only regression test must exercise the archived service
        # even when pytest is run from a newer package. Validate every
        # original byte after undoing just this post-study fixture line.
        if name == "tests/studio/test_anchor_provenance.py":
            row = b'    monkeypatch.setattr(anchor_service, "__version__", "1.70.0")\n'
            anchor = b'    monkeypatch.setattr(runner, "replay", attempt)\n'
            source = source.replace(row + anchor, anchor, 1)
        require(
            sha(source) in (*expected, *SUCCESSORS.get(name, ())), "unregistered change " + name
        )
    sample = load(inputs.SAMPLE)
    schedule = sample["schedule"]
    pairing = load(wire.BIND)
    require(
        sample["material"] == pairing["input"] == lock["cohort"]
        and pairing == lock["pairing"]
        and pairing["questions"]
        == [sha(v.encode()) for v in (inputs.QUESTION_ROLE, inputs.QUESTION_EFFECT)]
        and pairing["pairs"] == wire.PAIRS
        and pairing["repeat"] == wire.REPEATS
        and sample["archives"]
        == {p.name: sha(p.read_bytes()) for p in (inputs.pdf.PINS, inputs.pages.OUT)}
        and sample["prior"] == sha(inputs.prior.SAMPLE.read_bytes()),
        "wrong pairing",
    )
    require(
        len(schedule) == sample["n"] == 185
        and set(t[-1] for t in schedule) == set(range(1, 146))
        and sample["clusters"] == 145
        and set(t[0] for t in schedule) == set(sample["sources"]) == set(inputs.USE)
        and len(sample["source_tags"]) == len(schedule)
        and all(
            4 <= w <= 8
            and 2 <= people <= w
            and all(type(v) is bool for v in (plain, cause, actor))
            and type(q) is int
            and type(g) is int
            for _, w, people, plain, cause, actor, q, g in schedule
        ),
        "different schedule",
    )
    for domain, total in (
        ("company", len(inputs.pdf.reader().archive())),
        ("panel", len(inputs.pages.archive())),
    ):
        part = [r for r in schedule if r[0] == domain]
        meta = sample["sources"][domain]
        require(
            len(part) == meta["n"] == meta["groups"]
            and len(part) <= inputs.USE[domain]
            and len(part) + sum(sample["losses"][domain].values()) == total
            and Counter(str(t[1]) for t in part) == meta["turns"]
            and sum(t[2] >= 3 for t in part) == meta["three_speakers"]
            and sum(t[3] for t in part) == meta["without_digits"]
            and sum(t[4] for t in part) == meta["causal_cue"]
            and sum(t[5] for t in part) == meta["participant_cue"]
            and [r[6] for r in part] == [i % 2 for i in range(len(part))],
            "changed source losses",
        )
    require(len(boundaries.verify()) == 10, "missing boundary review")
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
    names = ("alignments", "contrasts", "scores")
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
        and 0 <= observed["scores"] <= observed["alignments"] <= observed["contrasts"] <= limit,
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
