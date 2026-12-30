"""Verify the paired action ledger from anonymous data; capture additionally requires local inputs."""

from collections import Counter

from scripts.public_eval import link_pdf
from scripts.public_eval import link_wire as wire
from scripts.public_eval.cross_inputs import facts
from scripts.public_eval.cross_report import record_decisions, set_mode, validate_reading
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.enterprise_archive import PUBLIC, ROOT, canonical, load, sha
from scripts.public_eval.enterprise_replay import quantiles
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_report import action
from scripts.public_eval.link_inputs import DISCUSSIONS
from scripts.public_eval.link_service import PROMPT, VERSIONS
from scripts.public_eval.owner_metrics import PRIMARY

FROZEN = "fce16866f79eaadd6b809b08b01424362fd8854ad36954e0223eb31277b22e8f"
TABLE = PUBLIC / "link-decisions.json"
LIVE = PUBLIC / "link-delivery.json"
MODES = ("daily", "balanced", "strict", "nli")
NAMES = ("", "_balanced", "_strict", "_net")
COLS = (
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
)
LATER = {
    "scripts/public_eval/enterprise_verify.py": "1f298b2ade1c04da3a856ceecc916b1c4d832cc4f1183f51049096f9c2365be3",
    "src/meeting_agent/studio/claim_guard.py": "4f7358ae0fda9fb22cce0c9da0c904afee684365bd914969b30c7f1e9ebf3c9b",
}


def method(stage, suffix):
    return suffix[1:] if stage == "base" and suffix in ("_balanced", "_strict") else stage + suffix


SUBSEQUENT = {
    "scripts/public_eval/enterprise_verify.py": [
        "dd7037966d06f2d4567c2313c6f6f8532ccea1847d61198b26ab38825e8ed3d6",
        "4a5d554448d0ee2a645916b97b472f999b8cd0236efa95d3794739df9fa6d7a3",
        "5c8bbb1de757d9c1828b8fe301008f9a2ab693829d3a6bab687febde25ebd768",
        "93347f240895530b45fea3112eb6ff22daaff30b8e5e1009bb0c7261edc7fd70",
        "aabdbb3bf49c7b156dc48aecae3fee2a9e409abf6a290df5e6836ca7eb129106",
        "5c3e7562269144f51c7c572c4b95b1e3a7c6988926b4472fb739dbb0374f1fd6",
        "2d4f0af5bb2a7d1f17e2e8dff4e020048fb4565c367c0dbf22ca0905b4583eec",
    ],
    "src/meeting_agent/studio/claim_guard.py": [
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
    require(sha(wire.LOCK.read_bytes()) == FROZEN, "changed protocol")
    lock = load(wire.LOCK)
    for name, expected in lock["files"].items():
        path = (ROOT / name).resolve()
        require(
            path.is_relative_to(ROOT)
            and sha(path.read_bytes()) in (expected, LATER.get(name), *SUBSEQUENT.get(name, [])),
            "unrecognized revision: " + name,
        )
    sample = load(wire.SAMPLE)
    require(
        sha(wire.QUESTION.encode()) == lock["prompt"]
        and sample["input"] == lock["input"]
        and sha(DISCUSSIONS.read_bytes()) == sample["discussions"]
        and sample["archive"] == sha(canonical(link_pdf.reader().archive())),
        "changed cohort",
    )
    loss = sample["losses"]
    require(
        len(link_pdf.urls())
        == sum(v for k, v in loss.items() if k != "discussion_no_window")
        + sample["sources"]["briefing"]["groups"]
        and sample["sources"]["discussion"]["groups"] + loss["discussion_no_window"]
        == len(load(DISCUSSIONS)["blobs"]),
        "lost a discussion or briefing",
    )
    return sample


def replay(stage, pack):
    f = wire.HOME / f"link-{stage}-wire.json"
    report = load(f)
    require(
        report["input"] == sha(canonical(pack)) and VERSIONS[report["version"]] == stage,
        "wrong run",
    )
    actions = []
    times = []
    for raw, observed in zip(pack["rows"], report["rows"], strict=True):
        require((raw["id"], raw["status"]) == (observed["id"], observed["state"]), "out of order")
        if raw["status"] != "ok":
            actions.append([1, 1, 1, 1, 0])
            continue
        require(
            all(observed[m]["prompt"] == PROMPT for m in MODES)
            and not any(observed[m]["attempts"] for m in MODES[:-1]),
            "model cost changed",
        )
        times.append(observed["ms"])
        actions.append([action(observed[m]) for m in MODES] + [observed["nli"]["attempts"]])
    return actions, quantiles(times), sha(f.read_bytes())


def metadata():
    with wire.study() as session, session.isolated() as engine:
        pack, ordering = session.packet()
        hashes, observations = engine.panel("cross")
    seal = load(wire.GRADE)
    require(
        seal["pack"] == sha(canonical(pack))
        and seal["order"] == sha(canonical(ordering))
        and hashes == seal["generations"]
        and len(ordering) == seal["unique"],
        "different candidates",
    )
    groups = {}
    out = []
    for source, answers in observations:
        key, domain, code, _, flags, turns = source
        group = groups.setdefault((domain, code), len(groups) + 1)
        for name, _, state, refs, _ in answers:
            response = pack["rows"][len(out)]
            require(
                response["id"] == key + "-" + name and state == response["status"], "unpaired reply"
            )
            out.append([group, domain, len(turns), *flags, name.split("-")[0], state, refs])
    return out, pack


def record(path, shipping=False):
    rows, pack = metadata()
    body = {
        "states": {},
        "timing": {},
        "replays": {},
        "labels": sha(wire.GRADE.read_bytes()),
        "subtypes": sha(wire.TYPES.read_bytes()),
    }
    if not shipping:
        body.update(columns=list(COLS), metadata=rows)
    else:
        require(load(TABLE)["metadata"] == rows, "different shipped inputs")
    for stage in ("release",) if shipping else PRIMARY:
        body["states"][stage], body["timing"][stage], body["replays"][stage] = replay(stage, pack)
    record_decisions(path, body)


def apply(rows, actions, stage):
    for r, values in zip(rows, actions, strict=True):
        require(len(values) == 5, "missing action")
        for suffix, v in zip(NAMES, values[:4], strict=True):
            set_mode(r, method(stage, suffix), v)
        calls = values[-1]
        require(
            type(calls) is int and 0 <= calls <= int(r["state"] == "ok"),
            "invalid optional inference",
        )
        r[stage + "_calls"] = calls
        require(r[stage] != "stop" or r[method(stage, "_strict")] == "stop", "strict veto lost")


def data():
    sample = verify()
    primary, reader, types, gen, ledger = map(
        load, (wire.GRADE, wire.SECOND, wire.TYPES, wire.GEN, TABLE)
    )
    require(
        primary["input"] == sample["input"]
        and ledger["columns"] == list(COLS)
        and ledger["labels"] == types["main"] == sha(wire.GRADE.read_bytes())
        and ledger["subtypes"] == sha(wire.TYPES.read_bytes())
        and set(ledger["states"]) == set(PRIMARY)
        and len(ledger["metadata"]) == 2 * sample["n"],
        "wrong paired ledger",
    )
    require(
        primary["generations"]
        == reader["generations"]
        == {n + "-prior": d["digest"] for n, d in gen.items()}
        and reader["threshold"] == 1.75
        and reader["cost"]["calls"] == primary["unique"] * 2,
        "different generators or secondary sample",
    )
    rows = []
    for values, tag, detail, votes in zip(
        ledger["metadata"], primary["grades"], types["types"], reader["codes"], strict=True
    ):
        r = dict(zip(COLS, values, strict=True))
        require(
            r["source"] in ("briefing", "discussion")
            and r["turns"] in (4, 5)
            and 2 <= r["people"] <= r["turns"]
            and type(r["group"]) is int
            and r["group"] >= 1
            and all(type(r[k]) is bool for k in ("plain", "cause", "participant")),
            "lost source",
        )
        require(
            r["state"] in ("ok", "format", "empty", "multiple")
            and bool(r["refs"]) == (r["state"] == "ok")
            and len(set(r["refs"])) == len(r["refs"]) <= 5
            and all(type(p) is int and 1 <= p <= r["turns"] for p in r["refs"]),
            "bad references",
        )
        validate_reading(r, tag)
        require(detail in GROUPS.get(tag[0], ("",)), "bad diagnosis")
        require(
            (
                votes == "XXXX"
                if r["state"] != "ok"
                else len(votes) == 4 and set(votes) <= set("ARU") and votes[1] in "AR"
            ),
            "invalid secondary vote",
        )
        r.update(
            key=(r["source"], r["group"]),
            detail=detail,
            other=votes[1],
            raw=votes[0],
            stable=votes[2] == votes[3],
        )
        rows.append(r)
    for stage in PRIMARY:
        apply(rows, ledger["states"][stage], stage)
    require(
        0 < primary["unique"] <= sum(r["state"] == "ok" for r in rows)
        and len({r["key"] for r in rows}) == sample["groups"] == len({r["group"] for r in rows}),
        "panel count",
    )
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        require(
            {a["model"], b["model"]} == {"small", "large"} and all(a[k] == b[k] for k in COLS[:7]),
            "different samples by model",
        )
    for k, info in gen.items():
        batch = [r for r in rows if r["model"] == k]
        require(
            Counter(r["state"] for r in batch) == info["state"]
            and len(batch) == info["requests"]
            and sum(len(r["refs"]) > 1 for r in batch) == info["multiple_refs"],
            "answer coverage",
        )
    for k, v in sample["sources"].items():
        part = [r for r in rows[::2] if r["source"] == k]
        summary = facts(
            [
                [
                    None,
                    k,
                    r["key"],
                    None,
                    [r["people"], r["plain"], r["cause"], r["participant"]],
                    [None] * r["turns"],
                ]
                for r in part
            ]
        )
        require(
            summary == v
            and max(Counter(x["key"] for x in part).values()) <= (1 if k == "briefing" else 3),
            "different mix of turns",
        )
    return rows
