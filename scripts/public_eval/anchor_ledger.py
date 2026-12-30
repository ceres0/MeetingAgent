"""Rebuild the public test panels, enforcing the exact preregistered source and variant."""

from collections import Counter

from scripts.public_eval import anchor_gate as gate
from scripts.public_eval import anchor_inputs as inputs
from scripts.public_eval import anchor_service as service
from scripts.public_eval import anchor_wire as wire
from scripts.public_eval import clause_ledger as previous
from scripts.public_eval.enterprise_archive import ROOT, load, sha
from scripts.public_eval.enterprise_verify import require

FROZEN = "58ba7fc1322a0d6b10f02eeecceebf2cf3287f7fe55c8d42ebedb4b9d0e00da0"
DISPATCH = "src/meeting_agent/studio/clause_policy.py"

# Later implementations are individually pinned. The recorded runs still
# have to match the original candidate and the exact deployment switch.
SUCCESSORS = {
    "src/meeting_agent/studio/answer_isolation.py": (
        "4f692b9b807168ddb0093af20220c3f893abecfb8f7c503accbb9cf23efe4a82",
        "a6c263f3eeec15c8be39f5f5f5cfaeb0d2be8a12bbd4a6c173f8d4bc221b873d",
        "ea5d69120f586ec7705ff00fd0eecba1a486893718fd81f5a8a370aaac20d1dd",
    ),
    "scripts/public_eval/clause_ledger.py": (
        "136598df47bf08b59bde51e1d41fbd0e2845be676a2cecdad09ce951a9acb432",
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
        "93347f240895530b45fea3112eb6ff22daaff30b8e5e1009bb0c7261edc7fd70",
        "aabdbb3bf49c7b156dc48aecae3fee2a9e409abf6a290df5e6836ca7eb129106",
        "5c3e7562269144f51c7c572c4b95b1e3a7c6988926b4472fb739dbb0374f1fd6",
        "2d4f0af5bb2a7d1f17e2e8dff4e020048fb4565c367c0dbf22ca0905b4583eec",
    ),
    "scripts/public_eval/link_ledger.py": (
        "ae2c348f9abbc6285060ee6537b9c2150c6fd5c5d2f12b9f061a7406fdf24f67",
        "3f949edad0d8c476f03e799cf279afbf70b2e09be789b3e90fa74a6735d2a83e",
        "37d6f24a7c0ff98b4432badb731811c08feccc3becd1ab40973f4d6932ae39cf",
        "bbaebbe79cb7aa7e3c41a05b9f5ad1a0c5d8986bea05ba5cfcc8e27b29718163",
    ),
    "scripts/public_eval/owner_report.py": (
        "4f8fc3158ceef68af73d546059aa796cefa7bed368341a6570be9a90d6edcf60",
        "2065f041b0171ebf8d456a1ed7f2500477a0d3336b1a95a46ca8ffe0d378d6cc",
        "930afc84d416d6173c14eaf3122620a16bbbb24d87a9e2add23ca4ab94afc721",
        "f999fa3c3216c9457cff34ac9d892f28fe7fc3522b927dea8ed5ee93089f746b",
    ),
    "scripts/public_eval/witness_ledger.py": (
        "f8844364c17b2052f7ddcf1704f06d0e2641874a8f590e74a5fc26a41008d140",
        "0a94979cc0b44873ba9c0f7e799e5cb221c66b6757a8940b85842d73cbb2e6ed",
        "5a8c782a804d82b5de5d299582c982b7a43effb368aec55685d926fdf0b927df",
        "456a915192a6e690355d910a80040bb98acfb7cb9d54948065a3237ff1644f18",
    ),
    "src/meeting_agent/studio/claim_guard.py": (
        "61a199da3fae2e866c6af6a83b1b8c4e36ee3718bcfef5ee937bc16cc531014e",
        "b3906b9e0bb27e635176d14b6fac07dcacdee423aaa5b3c6791c888c7c9f2d0a",
        "1fa27ee7ff11b76a7a88a35db05a7e452f8cbed9dad1d05f796ef3cbc1694ddb",
        "be8643c045e71556f03d702283ce07df014a4e32e68268973a52f36957a4d1d3",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "19bc4eff4f846480a657a7f23a58ae69ccbd5f3c2df4dfe92befaaf642db281b",
        "f8946551b78c3e09869bb0052ff3f4c785b6f5e5e0e0bd56beb74234351f35e3",
        "68dd579300319f63db22cfad4be5971ed3772b4daf916514e02131ab81b74f9f",
        "095942fac8f2c36a024be273062e98e089a31220f85967a4a002026c1bd975a1",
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
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "unknown experiment")
    lock = load(wire.LOCK)
    require(
        set(lock["profiles"]) == set((*gate.ARMS, "previous"))
        and tuple(lock["order"]) == gate.ARMS
        and tuple(lock["profiles"].values()).count(lock["files"][DISPATCH]) == 1
        and lock["modes"] == {k: list(v) for k, v in service.MODES.items()},
        "changed choices",
    )
    if selected:
        require(selected in lock["profiles"], "unrecognized release")
    for name, digest in lock["files"].items():
        p = (ROOT / name).resolve()
        require(p.is_file() and p.is_relative_to(ROOT), "missing frozen input")
        ok = (
            [digest]
            if name != DISPATCH
            else [lock["profiles"][selected]]
            if selected
            else list(lock["profiles"].values())
        )
        require(
            sha(p.read_bytes()) in (*ok, *SUCCESSORS.get(name, ())), "unregistered change " + name
        )
    sample = load(inputs.SAMPLE)
    roster = sample["schedule"]
    require(
        sample["archives"]
        == {
            p.name: sha(p.read_bytes())
            for p in (inputs.pdf.PINS, inputs.pages.OUT, inputs.visits.OUT)
        }
        and lock["cohort"] == sample["material"] == load(wire.BIND)["input"]
        and load(wire.BIND) == lock["pairing"]
        and load(wire.BIND)["questions"]
        == [sha(v.encode()) for v in (inputs.QUESTION_ROLE, inputs.QUESTION_EFFECT)]
        and wire.PAIRS == lock["pairing"]["pairs"]
        and wire.REPEATS == lock["pairing"]["repeat"],
        "different inputs",
    )
    require(
        212 == len(roster) == sample["n"]
        and sample["clusters"] == 197
        and {s[-1] for s in roster} == set(range(1, sample["clusters"] + 1))
        and all(
            4 <= w <= 8 and 2 <= people <= w and all(type(v) is bool for v in (plain, cause, party))
            for _, w, people, plain, cause, party, _, _ in roster
        ),
        "invalid sequence",
    )
    counts = {
        "company": len(inputs.pdf.reader().archive()),
        "panel": len(inputs.pages.archive()),
        "visit": len(load(inputs.visits.OUT)["records"]),
    }
    require(set(sample["sources"]) == set(counts) == {s[0] for s in roster}, "missing source")
    for k, available in counts.items():
        part = [s for s in roster if s[0] == k]
        meta = sample["sources"][k]
        require(
            meta["n"] == meta["groups"] == len(part)
            and len(part) + sum(sample["losses"][k].values()) == available
            and Counter(str(r[1]) for r in part) == meta["turns"]
            and len(part) <= inputs.USE[k]
            and sum(r[2] >= 3 for r in part) == meta["three_speakers"]
            and sum(r[3] for r in part) == meta["without_digits"]
            and sum(r[4] for r in part) == meta["causal_cue"]
            and sum(r[5] for r in part) == meta["participant_cue"]
            and [r[6] for r in part] == [i % 2 for i in range(len(part))],
            "changed sample strata",
        )
    return sample


def ballots(selected=None):
    sample = verify(selected)
    grade = load(wire.GRADE)
    second = load(wire.SECOND)
    require(
        grade["freeze"] == FROZEN
        and grade["generation"] == sha(wire.GEN.read_bytes())
        and second["first"] == sha(wire.GRADE.read_bytes())
        and grade["input"] == sample["material"],
        "unregistered ratings",
    )
    with wire.study():
        return previous.items(grade, sample, load(wire.GEN), second)


def verify_build(side, run, selected):
    lock = load(wire.LOCK)
    if side == "old":
        expected = {
            "guard": "044eed377f9795501f51b7420b4e97acf675a91a256de893ff52b680889f8276",
            "service": "880b96dd71590dcf11ae79928417961da074a022024afb3e246e9818edc20146",
        }
    else:
        code = lock["files"]
        switch = {
            "previous": lock["prior_guard"],
            "candidate": code[DISPATCH],
            "delivery": lock["profiles"].get(selected),
        }
        expected = {
            "guard": code["src/meeting_agent/studio/claim_guard.py"],
            "service": code["src/meeting_agent/studio/intelligence.py"],
            "switch": switch[side],
        }
    require(run["code"] == expected, "mismatched product snapshot")


def measurements(side, test, run, answers):
    base = {k: run[k] for k in ("ms", "calls", "additional", "inferences")}
    if side not in ("candidate", "delivery"):
        return base | dict(alignments=0, tree_evaluations=0)
    cost = load(service.fees(side))
    require(
        cost["actions"] == sha(service.target(side).read_bytes())
        and set(cost["counts"]) == set(service.MODES[side]),
        "timing joined to different service",
    )
    observed = cost["counts"][test]
    count = observed.get("tree_evaluations", 0)
    calls = observed.get("alignments", 0)
    available = sum(len(r["statements"]) for r in answers if r[test] == "ok")
    require(
        observed["requests"] == len(answers) == base["calls"]
        and all(type(n) is int for n in (count, calls))
        and 0 <= count <= calls <= available
        and (test != "only_proofs" or count == 0),
        "unknown statistical check count",
    )
    return base | dict(alignments=calls, tree_evaluations=count)


def reconcile(answers, selected):
    for result in answers:
        require(
            all(result[m] == result["previous"] for m in gate.METHODS), "different upstream refusal"
        )
        for row in result["statements"]:
            # A certified release of a single local condition may be vetoed
            # by a separate unsupported attribution in the same sentence.
            # Direct proof of a new conflict, in contrast, must be respected.
            if row["only_proofs"] == "stop" and row["previous"] == "pass":
                require(
                    all(row[m] == row["only_proofs"] for m in (*gate.ARMS, *gate.FIXED[-2:])),
                    "proof overruled by ranker",
                )
            for a, b in (("aligned", "guarded"), ("uniform", "uniform_high")):
                require(row[b] != "stop" or row[a] == "stop", "wrong threshold direction")
            if selected:
                require(
                    row[selected] == row["delivery"]
                    and row[selected + "_notice"] == row["delivery_notice"],
                    "delivered action changed",
                )
        if selected:
            require(result[selected] == result["delivery"], "delivered status changed")


def load_results(selected=None):
    answers, unique = ballots(selected)
    grade = load(wire.GRADE)
    tests = load(service.INDEX)
    require(tests["pack"] == grade["pack"], "different probes")
    fees = {}
    probes = {}
    for version, side in service.PANELS.items():
        if not selected and side == "delivery":
            continue
        run = load(service.target(side))
        require(
            run["version"] == version
            and run["pack"] == grade["pack"]
            and run["readings"] == sha(wire.GRADE.read_bytes())
            and set(run["results"]) == set(service.MODES[side]),
            "different version or statement ledger",
        )
        verify_build(side, run, selected)
        for key, block in run["results"].items():
            previous.reconcile(answers, key, block)
            fees[key] = measurements(side, key, block, answers)
            probes[key] = [
                (k, j, code) for (k, j), code in zip(tests["pairs"], block["probes"], strict=True)
            ]
    reconcile(answers, selected)
    if selected:
        require(
            probes["delivery"] == probes[selected]
            and all(
                fees[selected][k] == fees["delivery"][k]
                for k in ("calls", "additional", "inferences", "alignments", "tree_evaluations")
            ),
            "different delivered controls or costs",
        )
    return answers, unique, fees, probes
