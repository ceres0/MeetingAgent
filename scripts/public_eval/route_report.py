"""Capture only decisions and scalar costs, or verify them offline from the release."""

import argparse
import json
import time
from collections import Counter

from meeting_agent.studio.evidence_router import CUTOFF, RELIABILITY, choose
from meeting_agent.studio.route_checks import investigate
from scripts.public_eval import route_pdf, route_web
from scripts.public_eval.blind_sources import ROOT
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_replay import quantiles
from scripts.public_eval.enterprise_verify import POLICY, require
from scripts.public_eval.route_analysis import FIELDS, analyze, decode
from scripts.public_eval.route_experiment import estimate
from scripts.public_eval.route_generate import BATCH, GENERATORS, GRADE, LOCK
from scripts.public_eval.route_history import MARGIN, fixed
from scripts.public_eval.route_inputs import HOME, SAMPLE_FILE

REPORT = PUBLIC / "route-evaluation.json"
FREEZE = "d160b66f8d7461090f0192225dc6232796c586dc9fda3cac114f97d5b9698ee4"
SAMPLE = "9d8ce4284d4a0d4d20b39db5dbd3c27c03c77de3f46417855fb5b180759e84d0"


def frozen():
    require(sha(LOCK.read_bytes()) == FREEZE, "candidate selection changed")
    spec = load(LOCK)
    require(
        (spec["batch"], spec["cutoff"], spec["fixed_threshold"]) == (BATCH, CUTOFF, MARGIN),
        "decision point changed",
    )
    for name, h in spec["files"].items():
        file = (ROOT / name).resolve()
        require(
            file.is_relative_to(ROOT) and sha(file.read_bytes()) == POLICY.get(name, h),
            "frozen file changed: " + name,
        )
    policy = load(PUBLIC / "route-calibration.json")
    require(
        policy["weights"] == estimate(policy["documents"]) == RELIABILITY, "unreproducible policy"
    )
    prior = load(PUBLIC / "route-baselines.json")["data"]
    for tag in ("initial", "expanded", "policy", "calibration"):
        data = load(PUBLIC / f"route-{tag}.json")
        require(
            data["data"] == prior and data["weights"] == estimate(data["documents"]),
            "different calibration material",
        )
    return spec


def sources():
    sample = load(SAMPLE_FILE)
    require(sha(canonical(sample)) == SAMPLE, "test roster changed after selection")
    for kind, pins, ids in [
        ("pdf", route_pdf.PINS, route_pdf.urls()),
        ("web", route_web.PINS, route_web.source_ids()),
    ]:
        rows = load(pins)
        c = sample["counts"][kind]
        require(
            set(rows) == set(ids) and sha(canonical(rows)) == sample["archive"][kind],
            "archive mismatch",
        )
        require(sum(c.values()) == 2 * c["total"] and len(ids) == c["total"], "selection loss")
        failures = Counter("unavailable_" + v for v in rows.values() if len(v) != 64)
        require(
            failures == {k: v for k, v in c.items() if k.startswith("unavailable_")},
            "source failures",
        )
    require(
        sum(k["selected"] for k in sample["counts"].values()) == sample["n"] + sample["reserve"],
        "reserve",
    )
    require(sum(sample["years"].values()) == sample["n"], "calendar total")
    return sample


def history():
    """Cross-check stored routing results against the prior version's outputs."""
    old = load(PUBLIC / "route-history.json")
    new = load(PUBLIC / "route-final-history.json")
    for stage, g in new.items():
        a, b = g["methods"]["before"], g["methods"]["auto"]
        require(a == old[stage]["methods"]["before"], "different earlier baseline")
        require(a["R"] == b["R"] and a["A"] == b["A"] and a["n"] == b["n"], "changed population")
        require(b["miss"] <= a["miss"] and b["false"] >= a["false"], "relaxed hard check")
        if stage in {"archive", "bridge", "sealed", "long"}:
            base = load(PUBLIC / f"enterprise-{stage}-1470.json")["all"]["default"]
            require(all(a[k] == v for k, v in base.items()), "1.47 default mismatch")
            require(
                100 * (g["grid"][str(MARGIN)][1] - a["false"]) <= 2 * a["A"], "fixed control budget"
            )
    for version, data in (("policy", old), ("calibration", new)):
        policy = load(PUBLIC / f"route-{version}.json")
        for key, block in policy["groups"].items():
            x, y = data[key]["methods"]["before"], data[key]["methods"]["auto"]
            require(
                block["trials"]["fitted"][str(CUTOFF)]
                == [
                    x["miss"] - y["miss"],
                    y["false"] - x["false"],
                    y["uncertain_blocked"] - x["uncertain_blocked"],
                ],
                "mismatch between classifier and product",
            )


def compact(old, new, ms):
    for k in (
        "id",
        "key",
        "domain",
        "layer",
        "model",
        "label",
        "source",
        "claim",
        "status",
        "copy",
        "short",
    ):
        require(old[k] == new[k], "different inputs to two servers")
    source, claim = old["source"], old["claim"]
    before, b_note, _ = old["normal"]
    after, a_note, report = new["normal"]
    simulated = before
    check = ""
    tried = []
    enabled = []
    mode = "blocked"
    if before == "pass":
        ops = investigate(source, claim)[0]
        enabled = sorted({o.tool for o in ops if RELIABILITY.get(o.family, 0) >= CUTOFF})
        tick = time.perf_counter_ns()
        select = choose(source, claim)
        elapsed = (time.perf_counter_ns() - tick) / 1e6
        if not old["copy"]:
            ms.append(elapsed)
        tried = list(select.attempts)
        simulated = fixed(old["strict"][0], source, claim)
        mode = "withhold" if after != "pass" else "remind" if a_note else "pass"
        if report:
            issue, action, check = report
            require(
                (issue, action, check) == (select.issue, select.action, select.check),
                "decision mismatch",
            )
        else:
            require(select.action == "pass", "missing routing metadata")
    return [
        old["domain"],
        old["layer"],
        old["model"],
        old["copy"],
        old["short"],
        before,
        b_note,
        old["strict"][0],
        after,
        a_note,
        new["strict"][0],
        mode,
        check,
        tried,
        enabled,
        simulated,
        old["local"],
        new["local"],
        old["nli"][0],
        new["nli"][0],
        old["attempts"],
        new["attempts"],
    ]


def generation(name):
    records = load(HOME / f"test-{name}.json")
    tokens = sum(x["in"] for x in records)
    prefix = records[0]["prefix"]
    return {
        "n": len(records),
        "input": tokens,
        "output": sum(x["out"] for x in records),
        "shared_prefix": prefix,
        "prefilled": tokens - prefix * (len(records) - 1),
        "wall_ms": round(sum(x["warm_ms"] + x["batch_ms"] for x in records), 2),
    }


def capture():
    from scripts.public_eval.route_generate import panel

    frozen()
    inputs = sources()
    readings = load(GRADE)
    digests, _ = panel()
    require(readings["generations"] == digests, "different generated text")
    costs = {
        "extra_model_calls": 0,
        "remote_calls": 0,
        "generation": {k: generation(k) for k in GENERATORS},
    }
    data = {}
    for k, version in [("baseline", "1.47.0"), ("candidate", "1.49.0")]:
        f = HOME / f"test-{k}.json"
        telemetry = load(HOME / (k + "-telemetry.json"))
        require(
            telemetry["identity"] == sha(f.read_bytes()) and telemetry["version"] == version,
            "installed policy mismatch",
        )
        costs[k] = telemetry
        data[k] = load(f)
    ms = []
    table = [
        compact(old, new, ms) for old, new in zip(data["baseline"], data["candidate"], strict=True)
    ]
    parsed = decode(table, readings, inputs)
    require([x["label"] for x in parsed] == [v["label"] for v in data["candidate"]], "wrong labels")
    costs["router_ms"] = quantiles(ms)
    result = {
        "format": list(FIELDS),
        "grade": sha(canonical(readings)),
        "sample": sha(canonical(inputs)),
        "summary": analyze(parsed, readings["basis_only"]),
        "cost": costs,
    }
    if REPORT.exists():
        result["cost"]["router_ms"] = load(REPORT)["cost"]["router_ms"]
    lines = ",\n".join("    " + json.dumps(row) for row in table)
    body = (
        json.dumps(result, sort_keys=True, indent=2)[:-2]
        + ',\n  "table": [\n'
        + lines
        + "\n  ]\n}\n"
    )
    require(json.loads(body) == dict(result, table=table), "unsafe serialization")
    if not REPORT.exists():
        with REPORT.open("x") as out:
            out.write(body)
    require(REPORT.read_text() == body, "frozen results changed")


def verify():
    frozen()
    history()
    sample = sources()
    readings = load(GRADE)
    result = load(REPORT)
    require(
        result["format"] == list(FIELDS)
        and result["grade"] == sha(canonical(readings))
        and result["sample"] == sha(canonical(sample)),
        "ledger mismatch",
    )
    require(
        readings["input"] == sample["input"] and set(readings["generations"]) == set(GENERATORS),
        "different evidence",
    )
    records = decode(result["table"], readings, sample)
    stats = analyze(records, readings["basis_only"])
    require(stats == result["summary"], "incorrect outcome or budget")
    costs = result["cost"]
    require(costs["extra_model_calls"] == costs["remote_calls"] == 0, "implicit model cost")
    require(
        costs["router_ms"]["n"] == sum(r["before"] == "pass" and not r["copy"] for r in records),
        "different cost denominator",
    )
    for tag, source in (("baseline", "calls_old"), ("candidate", "calls_auto")):
        timing = costs[tag]
        require(
            timing["calls"] == stats["inferences"][source] == timing["ms"]["n"] + timing["skipped"],
            "additional calls",
        )
    for size in GENERATORS:
        info = costs["generation"][size]
        require(
            info["n"] == sample["n"]
            and info["input"] - (sample["n"] - 1) * info["shared_prefix"] == info["prefilled"]
            and 0 < info["output"] <= 190 * sample["n"],
            "prefill accounting",
        )
    for key, m in stats["main"].items():
        print(key, m["miss"], m["R"], m["false"], m["A"], m["usable"])
    print(stats["gate"], stats["improvement_pp"])
    return stats


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        capture()
    verify()
