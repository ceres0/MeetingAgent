"""Extract evidence descriptors from the original two studies, excluding all later panels."""

from collections import Counter
from pathlib import Path

from meeting_agent import __version__
from meeting_agent.studio import claim_guard, exchange_check, joint_evidence
from scripts.public_eval import (
    cross_report,
    cross_wire,
    exchange_service,
    exchange_wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_wire import decode

FEATURES = PUBLIC / "link-features.json"


def groups():
    for stage in ("dev", "test", "cross"):
        module = cross_wire if stage == "cross" else exchange_wire
        batch = load(module.HOME / (stage + "-pack.json"))
        reading = load(module.HOME / "dev-readings.json" if stage == "dev" else module.GRADE)
        require(
            batch["generations"] == reading["generations"] and batch["input"] == reading["input"],
            "changed first replies",
        )
        if stage == "cross":
            labels = cross_report.read(True)
            tags = [r["grade"] for r in labels]
            checks = [r["base"] == "stop" for r in labels]
            attr = load(PUBLIC / "cross-subtypes.json")["types"]
            dialogue = module.source("cross")
        else:
            tags = list("".join(reading["labels"]))
            baseline = load(module.HOME / (stage + "-base-wire.json"))["rows"]
            checks = [r.get("daily", {}).get("decision") in ("stop", "invalid") for r in baseline]
            require(
                [r["id"] for r in baseline] == [r["id"] for r in batch["rows"]], "wrong baseline"
            )
            dialogue = module.source(stage)
            attr = [""] * len(tags)
        for i, (t, tag, base, sub) in enumerate(
            zip(batch["rows"], tags, checks, attr, strict=True)
        ):
            case = dialogue[i // (2 if stage == "cross" else 4)]
            require(t["id"].startswith(case[0] + "-"), "not paired")
            if tag in ("U", "X"):
                continue
            role = "A" if tag == "P" else tag
            cohort = "prior" if stage == "test" and t["id"].endswith("-prior") else stage
            yield cohort, case[2], t, role, base, sub


def features(t):
    rows = t["payload"]["turns"]
    status, ids, claim = decode(len(rows), t["raw"])
    require(status == "ok", "invalid generated input")
    turns = [dict(id=ref, speaker=s, text=val) for ref, s, val in rows]
    refs = [f"t{j}" for j in ids]
    near = exchange_check.nearby(turns, {v["id"]: i for i, v in enumerate(turns)}, refs)
    return joint_evidence.inspect(near, refs, claim)


def extract():
    require(
        __version__ == "1.62.0"
        and sha(Path(claim_guard.__file__).read_bytes())
        == "320d167c80237cb6b2be1b4c3e16e07d75f85081b14b7a3083324c959b04bd3b",
        "use the original 1.62 service",
    )
    records = []
    for cohort, group, item, tag, base, sub in groups():
        actual = exchange_service.run(item)
        stop = actual["decision"] in ("stop", "invalid")
        features_, chosen = ({}, None) if stop else features(item)
        records.append(
            {
                "set": cohort,
                "key": group,
                "tag": tag,
                "original": base,
                "base": stop,
                "diagnosis": sub,
                "hint": chosen.kind if chosen else "",
                "flags": {k: round(v, 6) for k, v in features_.items() if v},
            }
        )
    print(Counter(r["set"] for r in records), len(records), sha(canonical(records)))
    return records
