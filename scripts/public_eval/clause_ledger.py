"""Offline, text-free reconciliation for the mixed, multi-statement study."""

from collections import Counter

from scripts.public_eval import clause_pdf, clause_wire
from scripts.public_eval import clause_service as service
from scripts.public_eval.bullet_service import INVALID
from scripts.public_eval.cross_report import set_mode
from scripts.public_eval.enterprise_archive import ROOT, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.witness_ledger import read_entry, second

FROZEN = "a4c29936fdd9d19bb2e850c45e428da74be4d9d227499e9ad1cc895615421730"
SHIPPED = {
    "src/meeting_agent/studio/clause_policy.py": "8dd61d5ba5247ca5d630952ff2a1312fd7c0d3bffa27c004933c9f53b45127bb",
}

# Successor builds are diagnosed against their own frozen ledgers. Archived
# candidate and release measurements keep their original identities.
SUBSEQUENT = {
    "src/meeting_agent/studio/answer_isolation.py": (
        "4f692b9b807168ddb0093af20220c3f893abecfb8f7c503accbb9cf23efe4a82",
        "a6c263f3eeec15c8be39f5f5f5cfaeb0d2be8a12bbd4a6c173f8d4bc221b873d",
        "ea5d69120f586ec7705ff00fd0eecba1a486893718fd81f5a8a370aaac20d1dd",
    ),
    "scripts/public_eval/enterprise_verify.py": (
        "93347f240895530b45fea3112eb6ff22daaff30b8e5e1009bb0c7261edc7fd70",
        "aabdbb3bf49c7b156dc48aecae3fee2a9e409abf6a290df5e6836ca7eb129106",
        "5c3e7562269144f51c7c572c4b95b1e3a7c6988926b4472fb739dbb0374f1fd6",
        "2d4f0af5bb2a7d1f17e2e8dff4e020048fb4565c367c0dbf22ca0905b4583eec",
    ),
    "src/meeting_agent/studio/claim_guard.py": (
        "61a199da3fae2e866c6af6a83b1b8c4e36ee3718bcfef5ee937bc16cc531014e",
        "b3906b9e0bb27e635176d14b6fac07dcacdee423aaa5b3c6791c888c7c9f2d0a",
        "1fa27ee7ff11b76a7a88a35db05a7e452f8cbed9dad1d05f796ef3cbc1694ddb",
        "be8643c045e71556f03d702283ce07df014a4e32e68268973a52f36957a4d1d3",
    ),
    "scripts/public_eval/owner_report.py": (
        "4f8fc3158ceef68af73d546059aa796cefa7bed368341a6570be9a90d6edcf60",
        "2065f041b0171ebf8d456a1ed7f2500477a0d3336b1a95a46ca8ffe0d378d6cc",
        "930afc84d416d6173c14eaf3122620a16bbbb24d87a9e2add23ca4ab94afc721",
        "f999fa3c3216c9457cff34ac9d892f28fe7fc3522b927dea8ed5ee93089f746b",
    ),
    "scripts/public_eval/link_ledger.py": (
        "ae2c348f9abbc6285060ee6537b9c2150c6fd5c5d2f12b9f061a7406fdf24f67",
        "3f949edad0d8c476f03e799cf279afbf70b2e09be789b3e90fa74a6735d2a83e",
        "37d6f24a7c0ff98b4432badb731811c08feccc3becd1ab40973f4d6932ae39cf",
        "bbaebbe79cb7aa7e3c41a05b9f5ad1a0c5d8986bea05ba5cfcc8e27b29718163",
    ),
    "scripts/public_eval/witness_ledger.py": (
        "f8844364c17b2052f7ddcf1704f06d0e2641874a8f590e74a5fc26a41008d140",
        "0a94979cc0b44873ba9c0f7e799e5cb221c66b6757a8940b85842d73cbb2e6ed",
        "5a8c782a804d82b5de5d299582c982b7a43effb368aec55685d926fdf0b927df",
        "456a915192a6e690355d910a80040bb98acfb7cb9d54948065a3237ff1644f18",
    ),
    "src/meeting_agent/studio/clause_policy.py": (
        "8edb97fd5c39491b0d47ff022c5ef34aebcaedfa6d7e42398167e6a285ab8091",
        "e79231eeab67737576759ea235b1682d146453ffa390ef5f04fc3c292a94f529",
        "038619f383b9b05c511a09fc8e11283a199eacdc2716192b3dd058a518de5484",
        "3213084ab2dd1a915cd93b63cc4007c7cd205343a59f8b1d87f83cf8b781de2f",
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


def verify():
    require(sha(clause_wire.LOCK.read_bytes()) == FROZEN, "altered freeze")
    index = load(clause_wire.LOCK)
    for key, stamp in index["files"].items():
        p = (ROOT / key).resolve()
        require(
            p.is_relative_to(ROOT)
            and sha(p.read_bytes()) in (stamp, SHIPPED.get(key), *SUBSEQUENT.get(key, ())),
            "unregistered build " + key,
        )
    sample = load(clause_wire.inputs.SAMPLE)
    require(
        sample["archive"] == sha(canonical(clause_pdf.reader().archive()))
        and sample["material"] == index["cohort"] == load(clause_wire.BIND)["input"]
        and sample["n"]
        == sum(v["n"] for v in sample["sources"].values())
        == len(sample["schedule"]),
        "wrong sample",
    )
    require(
        sample["sources"]["company"]["n"] + sum(sample["company_losses"].values())
        == len(clause_pdf.urls())
        and sample["workshops"] == sha(clause_wire.inputs.workshops.PATH.read_bytes())
        and len(load(clause_wire.inputs.workshops.PATH)["files"])
        == sample["n"]
        - sample["sources"]["company"]["n"]
        + sum(sample["workshop_losses"].values()),
        "missing source exclusions",
    )
    require(
        set(r[-1] for r in sample["schedule"]) == set(range(1, sample["clusters"] + 1)),
        "cluster assignment",
    )
    for k, counts in sample["sources"].items():
        part = [v for v in sample["schedule"] if v[0] == k]
        require(
            len(part) == counts["groups"] == counts["n"]
            and Counter(str(v[1]) for v in part) == counts["turns"]
            and sum(v[2] >= 3 for v in part) == counts["three_speakers"]
            and sum(v[3] for v in part) == counts["without_digits"]
            and sum(v[4] for v in part) == counts["causal_cue"]
            and sum(v[5] for v in part) == counts["participant_cue"]
            and [v[6] for v in part] == [v % 2 for v in range(len(part))],
            "incorrect study strata",
        )
    return sample


def items(card, sample, gen, votes):
    total = sample["n"]
    require(len(card["groups"]) == total and len(card["requests"]) == 2 * total, "missing request")
    n = len(card["entries"])
    require(
        len(votes["codes"]) == len(votes["calibrated"]) == n + 6 * clause_wire.PAIRS
        and votes["cost"]["calls"] == 2 * len(votes["codes"]),
        "missing reader",
    )
    require(
        votes["cut"] == 1.75 and votes["offset"] == load(clause_wire.BIND)["dev"]["offset"] == 2.25,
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
                read_entry(width, refs, card["entries"][position - 1]) | fields | {"slot": position}
            )
            second(record, votes["codes"][position - 1])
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
            and 0 < m["output"] <= 210 * total
            and m["multiple_refs"]
            == sum(
                len(r["statements"][0]["refs"]) > 1 for r in subset if len(r["statements"]) == 1
            ),
            "generation receipts do not match",
        )
    return replies, unique


def ballots():
    sample = verify()
    primary = load(clause_wire.GRADE)
    votes = load(clause_wire.SECOND)
    require(
        primary["freeze"] == FROZEN
        and primary["input"] == sample["material"]
        and primary["generation"] == sha(clause_wire.GEN.read_bytes())
        and votes["first"] == sha(clause_wire.GRADE.read_bytes()),
        "unregistered readers",
    )
    return items(primary, sample, load(clause_wire.GEN), votes)


def check_action(status, vector, reply):
    require(
        len(vector) == len(reply["statements"])
        and all(type(v) is int and v in (0, 1, 2) for v in vector),
        "invalid per-statement action",
    )
    if status == "partial":
        require(0 < vector.count(1) < len(vector), "not partial")
    elif status == "ok":
        require(vector or reply["record"]["state"] == "empty", "success without a reviewed item")
    else:
        require(status in INVALID and all(x == 1 for x in vector), "unexplained survival")


def reconcile(replies, stage, run):
    require(
        len(replies) == run["calls"] == len(run["actions"])
        and run["additional"] == run["inferences"] == 0
        and 0 <= run["ms"]["p50"] <= run["ms"]["p95"],
        "model cost changed",
    )
    for r, (state, actions) in zip(replies, run["actions"], strict=True):
        check_action(state, actions, r)
        r[stage] = state
        for row, code in zip(r["statements"], actions, strict=True):
            set_mode(row, stage, code)


def load_results(selected=None):
    replies, unique = ballots()
    primary = load(clause_wire.GRADE)
    test = load(service.INDEX)
    require(test["pack"] == primary["pack"], "wrong controls")
    panels = {}
    probes = {}
    for version, side in service.PANELS.items():
        if not selected and side == "delivery":
            continue
        obj = load(service.target(side))
        require(
            obj["version"] == version
            and primary["pack"] == obj["pack"]
            and obj["readings"] == sha(clause_wire.GRADE.read_bytes())
            and set(obj["results"]) == set(service.MODES[side]),
            "unknown deployment",
        )
        if side in ("delivery", "candidate"):
            for label, mod in [("guard", "claim_guard"), ("service", "intelligence")]:
                path = "src/meeting_agent/studio/" + mod + ".py"
                # Both captured handlers were byte-identical. Check the archived
                # profile in both cases, not a newer working copy.
                target = load(clause_wire.LOCK)["files"][path]
                require(target == obj["code"][label], "unknown service digest")
        for m, data in obj["results"].items():
            reconcile(replies, m, data)
            panels[m] = {k: data[k] for k in ("calls", "ms", "additional", "inferences")}
            probes[m] = [
                (k, idx, code) for (k, idx), code in zip(test["pairs"], data["probes"], strict=True)
            ]
    if selected:
        require(probes["delivery"] == probes[selected], "controlled actions diverged")
    for reply in replies:
        state = reply["previous"]
        require(
            all(
                reply[k] == state for k in ("old", "balanced", "strict", "new_strict", "rank_only")
            ),
            "inconsistent precheck",
        )
        for k in ("ranked", "isolate", "evidence"):
            require(
                reply[k] == state
                or (
                    reply[k] == "partial"
                    and state
                    in {
                        "unverified_number",
                        "unverified_relation",
                        "unverified_date",
                        "unverified_quantity",
                    }
                ),
                "incorrect partial recovery",
            )
        for v in reply["statements"]:
            if state == "ok":
                require(
                    v["isolate"] == v["previous"] and v["rank_only"] == v["ranked"],
                    "non-numeric ablation drift",
                )
        if selected:
            require(
                reply["delivery"] == reply[selected]
                and all(
                    v["delivery" + s] == v[selected + s]
                    for v in reply["statements"]
                    for s in ("", "_notice")
                ),
                "released action changed",
            )
    return replies, unique, panels, probes
