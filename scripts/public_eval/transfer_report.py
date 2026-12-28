"""Apply the first blind comparison to a new independent roster and include the failed version."""

import argparse
import json
from unittest.mock import patch

from meeting_agent.studio import automatic_review as policy
from scripts.public_eval import (
    route_analysis as stats,
)
from scripts.public_eval import (
    route_pdf,
    route_web,
    transfer_inputs,
    transfer_pdf,
)
from scripts.public_eval import (
    route_report as base,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_replay import quantiles
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.route_experiment import estimate
from scripts.public_eval.transfer_runner import GRADE, HOME, LOCK, SAMPLE

REPORT = PUBLIC / "transfer-evaluation.json"
TOOLS = stats.TOOLS | {"binding", "attachment"}
DIGEST = "ea11258bd98140a391be5a25b2daa8cec534e305e0c48cf230fbc14e9296cdf0"


def frozen():
    require(sha(LOCK.read_bytes()) == DIGEST, "different release experiment")
    spec = load(LOCK)
    for name, digest in spec["files"].items():
        require(sha((base.ROOT / name).read_bytes()) == digest, "candidate changed: " + name)
    fit = load(PUBLIC / "transfer-fit.json")
    require(
        estimate(fit["documents"]) == fit["weights"] == policy.WEIGHTS
        and policy.MINIMUM == spec["threshold"] == fit["threshold"],
        "policy changed",
    )


def verify_sources():
    with (
        transfer_inputs.web_sources(),
        patch.multiple(
            base, SAMPLE_FILE=SAMPLE, route_pdf=transfer_pdf, SAMPLE=sha(canonical(load(SAMPLE)))
        ),
    ):
        sample = base.sources()
    require(
        not set(transfer_pdf.archive()) & set(route_pdf.archive()), "duplicate corporate filing"
    )
    require(not set(load(transfer_inputs.WEB)) & set(route_web.source_ids()), "duplicate session")
    return sample


def score(table, failed, labels, sample):
    with patch.object(stats, "TOOLS", TOOLS):
        rows = stats.decode(table, labels, sample)
        summary = stats.analyze(rows, labels["basis_only"])
    require(len(failed) == len(rows) and set(failed) <= set("01"), "invalid old candidate")
    extra = [
        dict(r, old="pass" if bit == "1" else "stop", old_notice=False)
        for bit, r in zip(failed, rows, strict=True)
    ]
    summary["main"]["failed"] = stats.compact(extra, "old")
    return summary


def capture():
    from scripts.public_eval.transfer_runner import cohort, generator

    frozen()
    sample = verify_sources()
    labels = load(GRADE)
    with cohort():
        require(generator.panel()[0] == labels["generations"], "modified model answers")
    costs = {"extra_model_calls": 0, "remote_calls": 0}
    with patch.object(base, "HOME", HOME):
        costs["generation"] = {k: base.generation(k) for k in base.GENERATORS}
    items = {}
    for tag, version in (("baseline", "1.47.0"), ("failed", "1.49.0"), ("candidate", "1.50.0")):
        file = HOME / f"test-{tag}.json"
        info = load(HOME / f"{tag}-telemetry.json")
        require(
            info["identity"] == sha(file.read_bytes()) and info["version"] == version,
            "wrong version",
        )
        costs[tag] = info
        items[tag] = load(file)
    elapsed = []
    table = []
    earlier = ""
    with patch.multiple(
        base,
        investigate=policy.find_all,
        choose=policy.choose,
        RELIABILITY=policy.WEIGHTS,
        CUTOFF=policy.MINIMUM,
    ):
        for old, fail, now in zip(
            items["baseline"], items["failed"], items["candidate"], strict=True
        ):
            require(old["id"] == fail["id"], "unpaired first candidate")
            table.append(base.compact(old, now, elapsed))
            earlier += "1" if fail["outcome"] == "pass" else "0"
    require(
        "".join(labels["primary"]) == "".join(x["label"] for x in items["candidate"]),
        "labels mismatch",
    )
    costs["router_ms"] = quantiles(elapsed)
    result = {
        "format": list(stats.FIELDS),
        "grade": sha(canonical(labels)),
        "failed": earlier,
        "sample": sha(canonical(sample)),
        "summary": score(table, earlier, labels, sample),
        "cost": costs,
    }
    if REPORT.exists():
        result["cost"]["router_ms"] = load(REPORT)["cost"]["router_ms"]
    body = (
        json.dumps(result, sort_keys=True, indent=2)[:-2]
        + ',\n  "table": [\n'
        + ",\n".join("    " + json.dumps(x) for x in table)
        + "\n  ]\n}\n"
    )
    require(json.loads(body) == dict(result, table=table), "failed serialization")
    if not REPORT.exists():
        with REPORT.open("x") as out:
            out.write(body)
    require(REPORT.read_text() == body, "replay drift")


def verify():
    frozen()
    sample = verify_sources()
    label = load(GRADE)
    info = load(REPORT)
    require(
        sha(canonical(label)) == info["grade"]
        and sha(canonical(sample)) == info["sample"]
        and label["input"] == sample["input"],
        "reading mismatch",
    )
    require(
        info["format"] == list(stats.FIELDS) and set(label["generations"]) == set(base.GENERATORS),
        "different schema",
    )
    summary = score(info["table"], info["failed"], label, sample)
    require(summary == info["summary"], "aggregate mismatch")
    c = info["cost"]
    require(c["extra_model_calls"] == c["remote_calls"] == 0, "unexpected model costs")
    for a, k in (("baseline", "calls_old"), ("candidate", "calls_auto")):
        require(
            c[a]["calls"] == summary["inferences"][k] == c[a]["ms"]["n"] + c[a]["skipped"],
            "wrong model usage",
        )
    for k in base.GENERATORS:
        t = c["generation"][k]
        require(
            t["n"] == sample["n"]
            and t["prefilled"] == t["input"] - (t["n"] - 1) * t["shared_prefix"]
            and 0 < t["output"] <= t["n"] * 190,
            "wrong tokens",
        )
    for k, v in summary["main"].items():
        print(k, v["miss"], v["R"], v["false"], v["A"], v["usable"])
    print(summary["gate"], summary["agreement"], summary["improvement_pp"])
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        capture()
    verify()
