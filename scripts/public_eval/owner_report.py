"""Offline recount and exact service and history checks for the participant challenge."""

import argparse
from collections import Counter, defaultdict

from scripts.public_eval import owner_pdf, owner_visits
from scripts.public_eval import owner_wire as wire
from scripts.public_eval.cross_report import action, record_decisions, set_mode, validate_reading
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, canonical, load, sha
from scripts.public_eval.enterprise_replay import quantiles
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_history import DEST
from scripts.public_eval.owner_inputs import SAMPLE
from scripts.public_eval.owner_metrics import METHODS, PRIMARY, TYPES, results, stats, within
from scripts.public_eval.owner_service import PROMPT, VERSIONS
from scripts.public_eval.semantic_runner import save

LOCK = "9387667573e5dc076b8b37c06d6db381d469c6bd23289ad0058754949a790e7f"
TABLE = PUBLIC / "owner-decisions.json"
REPORT = PUBLIC / "owner-evaluation.json"
LIVE = PUBLIC / "owner-delivery.json"
KEYS = (
    "group",
    "source",
    "turns",
    "people",
    "plain",
    "cause",
    "participant",
    "model",
    "state",
    "refs",
    "issue",
    *(m + "_calls" for m in PRIMARY),
    *METHODS,
)
PAIRS = (
    ("base", "daily"),
    ("current", "daily"),
    ("candidate", "daily"),
    ("base", "balanced"),
    ("base", "strict"),
    ("current", "strict"),
    ("candidate", "strict"),
    ("candidate", "balanced"),
    *((s, "nli") for s in PRIMARY),
)
LATER = {
    "scripts/public_eval/enterprise_verify.py": "0a95c4c3e7efa1608c91f62aa444c902b6b074678320a2aef952833e3a68e788",
    "src/meeting_agent/studio/claim_guard.py": "320d167c80237cb6b2be1b4c3e16e07d75f85081b14b7a3083324c959b04bd3b",
}


SUBSEQUENT = {
    "scripts/public_eval/enterprise_verify.py": [
        "68fd19af8f4bf3d31e27f048e097e635922927536fd7203823a0f250fe8f4803",
        "1f298b2ade1c04da3a856ceecc916b1c4d832cc4f1183f51049096f9c2365be3",
        "dd7037966d06f2d4567c2313c6f6f8532ccea1847d61198b26ab38825e8ed3d6",
        "4a5d554448d0ee2a645916b97b472f999b8cd0236efa95d3794739df9fa6d7a3",
        "5c8bbb1de757d9c1828b8fe301008f9a2ab693829d3a6bab687febde25ebd768",
        "93347f240895530b45fea3112eb6ff22daaff30b8e5e1009bb0c7261edc7fd70",
        "aabdbb3bf49c7b156dc48aecae3fee2a9e409abf6a290df5e6836ca7eb129106",
        "5c3e7562269144f51c7c572c4b95b1e3a7c6988926b4472fb739dbb0374f1fd6",
        "2d4f0af5bb2a7d1f17e2e8dff4e020048fb4565c367c0dbf22ca0905b4583eec",
    ],
    "src/meeting_agent/studio/claim_guard.py": [
        "80092a17be973e1a7d35fc83b64b111167075e1dbf17fb61c82732cc0b93b3e2",
        "4f7358ae0fda9fb22cce0c9da0c904afee684365bd914969b30c7f1e9ebf3c9b",
        "36e13c21626ddf3f310f2e703a15daf11706c89e5fee415a6d57ed34f58e2da8",
        "d7e1a0a4e2531d7316b900c2c38279590dfc0c2d6700292aeaad1f14736fc230",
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
    require(sha(wire.LOCK.read_bytes()) == LOCK, "wrong freeze")
    pins = load(wire.LOCK)
    for name, h in pins["files"].items():
        path = (ROOT / name).resolve()
        require(
            path.is_relative_to(ROOT)
            and sha(path.read_bytes()) in (h, LATER.get(name), *SUBSEQUENT.get(name, [])),
            "different file " + name,
        )
    source = load(SAMPLE)
    records = owner_pdf.reader().archive()
    require(
        source["input"] == pins["input"]
        and sha(owner_visits.OUT.read_bytes()) == source["visits"]
        and source["archive"] == sha(canonical(records))
        and pins["prompt"] == sha(wire.QUESTION.encode()),
        "sample drift",
    )
    lost = source["losses"]
    require(
        sum(v for k, v in lost.items() if not k.endswith("_no_window"))
        + source["sources"]["record"]["n"]
        == len(records),
        "missing forms",
    )
    raw = load(owner_visits.OUT)
    prior = {r[0] for r in load(PUBLIC / "exchange-visits.json")["records"]} | {
        r[0] for _, r in load(PUBLIC / "cross-visits.json")["sessions"]
    }
    seen = [r[0] for _, r, _ in raw["sessions"]]
    require(len(seen) == len(set(seen)) and not prior.intersection(seen), "duplicate transcript")
    for k in ("visit", "forum"):
        require(
            raw["counts"][k] == source["sources"][k]["groups"] + lost.get(k + "_no_window", 0),
            "dropped window",
        )
    require(sum(raw["counts"].values()) == 2 * raw["counts"]["titles"], "missing titles")
    return source


def replay(stage, pack):
    p = wire.HOME / f"owner-{stage}-wire.json"
    log = load(p)
    require(
        log["input"] == sha(canonical(pack)) and VERSIONS[log["version"]] == stage, "changed run"
    )
    for r, q in zip(log["rows"], pack["rows"], strict=True):
        require((r["id"], r["state"]) == (q["id"], q["status"]), "response order")
        if q["status"] == "ok":
            for m in ("daily", "strict", "balanced", "nli"):
                require(r[m]["prompt"] == PROMPT, "unregistered prompt")
    return log["rows"], sha(p.read_bytes())


def capture():
    with wire.study() as runner, runner.isolated() as generator:
        pack, order = runner.packet()
        hashes, panel = generator.panel("cross")
    key = load(wire.GRADE)
    require(
        sha(canonical(pack)) == key["pack"]
        and sha(canonical(order)) == key["order"]
        and hashes == key["generations"],
        "not the registered answers",
    )
    receipts = {}
    timings = defaultdict(list)
    stamps = {}
    for stage in PRIMARY:
        receipts[stage], stamps[stage] = replay(stage, pack)
    records = []
    groups = {}
    for source, answers in panel:
        _, domain, code, _, attrs, turns = source
        n = groups.setdefault((domain, code), len(groups) + 1)
        for name, _, state, refs, _ in answers:
            prefix = [n, domain, len(turns), *attrs, name.split("-")[0], state, refs]
            i = len(records)
            require(pack["rows"][i]["id"] == source[0] + "-" + name, "changed ordering")
            if state != "ok":
                records.append([*prefix, "", 0, 0, 0, *[1] * len(METHODS)])
                continue
            for k in PRIMARY:
                timings[k].append(receipts[k][i]["ms"])
            issue = receipts["candidate"][i]["daily"]["reason"]
            issue = issue if issue.startswith("exchange_") or issue == "parallel_roles" else ""
            costs = [receipts[k][i]["nli"]["attempts"] for k in PRIMARY]
            actions = [action(receipts[v][i][m]) for v, m in PAIRS]
            records.append([*prefix, issue, *costs, *actions])
    record_decisions(
        TABLE,
        {
            "columns": list(KEYS),
            "rows": records,
            "replays": stamps,
            "timing": {k: quantiles(v) for k, v in timings.items()},
            "grades": sha(wire.GRADE.read_bytes()),
            "kinds": sha(wire.TYPES.read_bytes()),
            "generation": sha(wire.GEN.read_bytes()),
        },
    )


def data():
    sample = verify()
    table = load(TABLE)
    primary = load(wire.GRADE)
    kinds = load(wire.TYPES)
    gen = load(wire.GEN)
    readers = load(wire.SECOND)
    require(
        table["columns"] == list(KEYS)
        and primary["input"] == sample["input"]
        and len(table["rows"]) == 2 * sample["n"],
        "unregistered rows",
    )
    require(
        table["grades"] == kinds["main"] == sha(wire.GRADE.read_bytes())
        and table["kinds"] == sha(wire.TYPES.read_bytes())
        and table["generation"] == sha(wire.GEN.read_bytes()),
        "changed labels",
    )
    require(
        primary["generations"]
        == readers["generations"]
        == {k + "-prior": v["digest"] for k, v in gen.items()}
        and readers["threshold"] == 1.75
        and readers["cost"]["calls"] == primary["unique"] * 2,
        "reader budget",
    )
    rows = []
    for values, tag, kind, read in zip(
        table["rows"], primary["grades"], kinds["types"], readers["codes"], strict=True
    ):
        r = dict(zip(KEYS, values, strict=True))
        require(
            r["source"] in TYPES
            and r["turns"] in (4, 5)
            and 2 <= r["people"] <= r["turns"]
            and type(r["group"]) is int
            and r["group"] > 0
            and all(type(r[k]) is bool for k in ("cause", "participant", "plain")),
            "unknown origin",
        )
        require(
            r["state"] in ("ok", "format", "empty", "multiple")
            and bool(r["refs"]) == (r["state"] == "ok")
            and len(set(r["refs"])) == len(r["refs"]) <= 5
            and all(type(v) is int and 1 <= v <= r["turns"] for v in r["refs"]),
            "invalid citation",
        )
        require(
            kind in GROUPS.get(tag[0], ("",))
            and r["issue"]
            in (
                "",
                "parallel_roles",
                "exchange_condition",
                "exchange_position",
                "exchange_speaker",
                "exchange_credit",
                "exchange_join",
            ),
            "diagnosis drift",
        )
        require(
            all(
                type(r[k + "_calls"]) is int and 0 <= r[k + "_calls"] <= int(r["state"] == "ok")
                for k in PRIMARY
            ),
            "invalid inference",
        )
        validate_reading(r, tag)
        require(
            (
                read == "XXXX"
                if tag[0] == "X"
                else len(read) == 4 and set(read) <= set("ARU") and read[1] in "AR"
            ),
            "impossible second label",
        )
        r.update(
            key=(r["source"], r["group"]),
            detail=kind,
            other=read[1],
            raw=read[0],
            stable=read[2] == read[3],
        )
        for k in METHODS:
            set_mode(r, k, r[k])
        require(
            r["candidate"] != "stop" or r["candidate_strict"] == "stop",
            "strict admitted an existing veto",
        )
        rows.append(r)
    require(
        0 < primary["unique"] <= sum(r["state"] == "ok" for r in rows)
        and len({r["key"] for r in rows}) == sample["groups"] == len({r["group"] for r in rows}),
        "lost group",
    )
    for i in range(0, len(rows), 2):
        a, b = rows[i : i + 2]
        require(
            {a["model"], b["model"]} == {"small", "large"} and all(a[k] == b[k] for k in KEYS[:7]),
            "not paired",
        )
    for k, info in gen.items():
        lines = [r for r in rows if r["model"] == k]
        require(
            Counter(r["state"] for r in lines) == info["state"]
            and len(lines) == info["requests"]
            and sum(len(r["refs"]) > 1 for r in lines) == info["multiple_refs"],
            "answer count",
        )
    for k, v in sample["sources"].items():
        lines = [r for r in rows[::2] if r["source"] == k]
        c = Counter(r["key"] for r in lines)
        require(
            len(c) == v["groups"]
            and len(lines) == v["n"]
            and max(c.values()) <= (1 if k == "record" else 2)
            and Counter(str(r["turns"]) for r in lines) == v["turns"]
            and sum(r["people"] >= 3 for r in lines) == v["three_speakers"]
            and sum(r["plain"] for r in lines) == v["without_digits"]
            and sum(r["participant"] for r in lines) == v["participant_cue"]
            and sum(r["cause"] for r in lines) == v["causal_cue"],
            "different samples",
        )
    return rows


def delivery(rows, choice, build=False):
    if build:
        pack = load(wire.HOME / "cross-pack.json")
        require(sha(canonical(pack)) == load(wire.GRADE)["pack"], "wrong inputs")
        run, signature = replay("release", pack)
        states = []
        for r in run:
            if r["state"] != "ok":
                states.append([1, 1, 1, 1, 0])
            else:
                states.append(
                    [action(r[k]) for k in ("daily", "strict", "balanced", "nli")]
                    + [r["nli"]["attempts"]]
                )
        record_decisions(
            LIVE,
            {
                "choice": choice,
                "replay": signature,
                "states": states,
                "timing": quantiles([r["ms"] for r in run if "ms" in r]),
            },
        )
    actual = load(LIVE)
    require(actual["choice"] == choice, "wrong default")
    for r, (day, strict, balanced, net, cost) in zip(rows, actual["states"], strict=True):
        for name, v in (
            ("shipped", day),
            ("shipped_strict", strict),
            ("shipped_balanced", balanced),
            ("shipped_net", net),
        ):
            set_mode(r, name, v)
        require(
            r["shipped"] == r[choice]
            and r["shipped_net"] == r[choice + "_net"]
            and cost == r[choice + "_calls"],
            "different delivery",
        )
    shipped = stats(rows, "shipped")
    require(within(shipped, stats(rows, choice)), "shipping drift")
    history = load(PUBLIC / "owner-regression.json")
    for cohort, v in load(DEST).items():
        actual_group = history[cohort]
        historical = v["proposal" if choice == "candidate" else "start"]
        require(
            all(actual_group["ship"][k] == historical[k] for k in historical if k != "warnings"),
            "historical actions changed",
        )
    return shipped


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    for k in ("capture", "release"):
        group.add_argument("--" + k, action="store_true")
    a = p.parse_args()
    if a.capture:
        capture()
    rows = data()
    result = results(rows, load(DEST))
    result.update(table=sha(TABLE.read_bytes()), secondary=sha(wire.SECOND.read_bytes()))
    if a.capture:
        save(REPORT, result)
    require(result == load(REPORT), "changed outcomes")
    for k, m in result["scores"].items():
        print(k, m["miss"], m["R"], m["false"], m["A"], m["by_kind"]["T"], m["by_kind"]["C"])
    print("gate", result["gate"], "choice", result["release"])
    if not a.capture:
        print("delivery", delivery(rows, result["release"], a.release))


if __name__ == "__main__":
    main()
