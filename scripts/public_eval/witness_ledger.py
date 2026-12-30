"""Rebuild one public record per request and per cited statement, without storing any text."""

from collections import Counter

from scripts.public_eval import witness_pdf
from scripts.public_eval import witness_wire as wire
from scripts.public_eval.bullet_service import INVALID
from scripts.public_eval.cross_report import set_mode, validate_reading
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.enterprise_archive import ROOT, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.witness_gate import EXTRAS, PAIRED
from scripts.public_eval.witness_service import VERSIONS, path

FROZEN = "57a946c6ed0aecfa622fc5bb394a81eb0373dcfca703df09b5454503b30d13b0"
LATER = {
    "scripts/public_eval/enterprise_verify.py": "4a5d554448d0ee2a645916b97b472f999b8cd0236efa95d3794739df9fa6d7a3",
    "src/meeting_agent/studio/claim_guard.py": "d7e1a0a4e2531d7316b900c2c38279590dfc0c2d6700292aeaad1f14736fc230",
}
METHODS = (*PAIRED, *EXTRAS)


SUBSEQUENT = {
    "scripts/public_eval/enterprise_verify.py": [
        "5c8bbb1de757d9c1828b8fe301008f9a2ab693829d3a6bab687febde25ebd768",
        "93347f240895530b45fea3112eb6ff22daaff30b8e5e1009bb0c7261edc7fd70",
        "aabdbb3bf49c7b156dc48aecae3fee2a9e409abf6a290df5e6836ca7eb129106",
        "5c3e7562269144f51c7c572c4b95b1e3a7c6988926b4472fb739dbb0374f1fd6",
        "2d4f0af5bb2a7d1f17e2e8dff4e020048fb4565c367c0dbf22ca0905b4583eec",
    ],
    "src/meeting_agent/studio/claim_guard.py": [
        "031e7796e6b4c842af5bbd86630ea0ca139745e4bad567f89f7b28b38deb987f",
        "61a199da3fae2e866c6af6a83b1b8c4e36ee3718bcfef5ee937bc16cc531014e",
        "b3906b9e0bb27e635176d14b6fac07dcacdee423aaa5b3c6791c888c7c9f2d0a",
        "1fa27ee7ff11b76a7a88a35db05a7e452f8cbed9dad1d05f796ef3cbc1694ddb",
        "be8643c045e71556f03d702283ce07df014a4e32e68268973a52f36957a4d1d3",
    ],
    "src/meeting_agent/studio/intelligence.py": [
        "d2d5bdc8627844dec64befeaedca253f9c4647f3ab0900b72d20f495d16cdef7"
    ],
}


def verify():
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "unrecognized study")
    lock = load(wire.LOCK)
    for name, digest in lock["files"].items():
        p = (ROOT / name).resolve()
        require(
            p.is_relative_to(ROOT)
            and sha(p.read_bytes()) in (digest, LATER.get(name), *SUBSEQUENT.get(name, [])),
            "changed artifact " + name,
        )
    sources = load(wire.SAMPLE)
    require(
        sources["archive"] == sha(canonical(witness_pdf.reader().archive()))
        and len(witness_pdf.urls()) == sources["cohort"]["groups"] + sum(sources["losses"].values())
        and sources["input"] == lock["input"]
        and sha(wire.QUESTION.encode()) == lock["prompt"],
        "sources changed",
    )
    return sources["cohort"]


def read_entry(turns, citations, judgment):
    row = dict(turns=turns, refs=citations, state="ok")
    require(len(judgment) == 4 and judgment[3] in GROUPS.get(judgment[0], ("",)), "invalid subtype")
    require(
        isinstance(citations, list)
        and 1 <= len(citations) <= 5
        and all(type(i) is int and 1 <= i <= turns for i in citations)
        and sorted(set(citations)) == citations,
        "invalid citations",
    )
    validate_reading(row, judgment[:3])
    row.update(detail=judgment[3], where=judgment[2])
    return row


def second(row, vote):
    require(
        len(vote) == 4
        and vote[1] in "AR"
        and set(vote) <= set("ARU")
        and (vote[1] != "A" or vote[0] == "A"),
        "invalid secondary",
    )
    row.update(other=vote[1], raw=vote[0], stable=vote[2] == vote[3], first=vote[2], second=vote[3])


def create(card, votes, sample, gen):
    groups = card["groups"]
    requests = card["requests"]
    labels = card["entries"]
    require(
        all(
            type(n) is int and n in (4, 6) and type(plain) is bool and type(small) is bool
            for n, plain, small in groups
        )
        and len(groups) == sample["n"] == sample["groups"]
        and len(requests) == 2 * len(groups)
        and Counter(str(r[0]) for r in groups) == sample["turns"]
        and sum(r[1] for r in groups) == sample["without_digits"],
        "unregistered group",
    )
    require(
        set(gen) == {"small", "large"} and len(labels) + 6 * wire.CHECKS == len(votes), "not paired"
    )
    positions = {}
    answers = []
    for i, (state, parts) in enumerate(requests):
        n, plain, small = groups[i // 2]
        model = "small" if small == (i % 2 == 0) else "large"
        require(
            (state == "ok" and len(parts) == 1)
            or (state == "multiple" and 2 <= len(parts) <= 8)
            or (state in ("empty", "format") and not parts),
            "silent removal",
        )
        meta = dict(key=i // 2, plain=plain, model=model, turns=n, request=i)
        items = []
        for pos, refs in parts:
            require(type(pos) is int and 1 <= pos <= len(labels), "invalid slot")
            row = read_entry(n, refs, labels[pos - 1]) | meta | {"slot": pos}
            second(row, votes[pos - 1])
            positions.setdefault(pos, row)
            require(
                positions[pos]["key"] == row["key"] and positions[pos]["refs"] == refs,
                "mixed windows",
            )
            items.append(row)
        answers.append(dict(record=meta | {"state": state}, statements=items))
    require(len(positions) == len(labels), "missing vote")
    for size, v in gen.items():
        require(
            v["requests"] == len(groups)
            and v["state"]
            == Counter(p["record"]["state"] for p in answers if p["record"]["model"] == size)
            and v["input"] > 0
            and 0 < v["output"] <= 210 * len(groups),
            "generation footprint changed",
        )
    return answers, positions


def labels():
    sample = verify()
    card = load(wire.GRADE)
    reread = load(wire.SECOND)
    require(
        card["freeze"] == FROZEN
        and card["input"] == load(wire.LOCK)["input"]
        and card["generation"] == sha(wire.GEN.read_bytes())
        and reread["first"] == sha(wire.GRADE.read_bytes())
        and reread["threshold"] == 1.75
        and reread["cost"]["calls"] == 2 * len(reread["codes"]),
        "changed ballots",
    )
    return create(card, reread["codes"], sample, load(wire.GEN))


def attach(answers, mode, bundle):
    cost = {k: bundle[k] for k in ("requests", "nli", "extra_generation", "time_ms")}
    require(
        cost["requests"] == cost["time_ms"]["count"] == len(answers)
        and cost["nli"] == cost["extra_generation"] == 0
        and cost["time_ms"]["total"] > 0,
        "invalid run cost",
    )
    for r, (status, codes) in zip(answers, bundle["actions"], strict=True):
        require(
            (status == "ok" and (codes or r["record"]["state"] == "empty"))
            or (status in INVALID and all(c == 1 for c in codes)),
            "incorrect whole reply result",
        )
        r[mode] = status
        for x, c in zip(r["statements"], codes, strict=True):
            set_mode(x, mode, c)
    return cost


def results(release=None):
    answers, slots = labels()
    manifest = load(wire.GRADE)
    costs = {}
    controls = {}
    versions = {m: v for v, m in VERSIONS.items()} | {"safe": "1.65.0"}
    statuses = None
    expected = load(wire.LOCK)["files"]["src/meeting_agent/studio/claim_guard.py"]
    for stage in (*PAIRED, "release") if release else PAIRED:
        batch = load(path(stage))
        require(
            batch["label"] == stage
            and versions[stage] == batch["version"]
            and batch["primary"] == sha(wire.GRADE.read_bytes())
            and batch["pack"] == manifest["pack"],
            "unpaired result",
        )
        if stage in ("candidate", "safe"):
            require(batch["guard"] == expected, "not the candidate")
        if stage == "release":
            require(
                batch["guard"] == LATER["src/meeting_agent/studio/claim_guard.py"],
                "wrong release",
            )
        controls[stage] = batch["controls"]
        for key, data in batch["runs"].items():
            mode = stage if key == "daily" else key if stage == "base" else stage + "_" + key
            require(mode not in costs and mode in (*METHODS, "release"), "unexpected method")
            costs[mode] = attach(answers, mode, data)
            states = [v[mode] for v in answers]
            if statuses is None:
                statuses = states
            require(states == statuses, "inconsistent upstream rejection")
    require(set(costs) == set(METHODS) | ({"release"} if release else set()), "missing run")
    for r in answers:
        for item in r["statements"]:
            require(
                not (item["current"] == "pass" and item["safe"] == "stop")
                and not (item["safe"] == "stop" and item["candidate"] == "pass"),
                "broken ablation",
            )
            if release:
                require(
                    all(item["release" + s] == item[release + s] for s in ("", "_notice")),
                    "default changed",
                )
    if release:
        require(controls["release"] == controls[release], "control drift")
    return answers, slots, costs, controls
