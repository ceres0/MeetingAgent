"""Auxiliary provenance tests. Inputs are real turns, outcomes use controlled transformations."""

import argparse
import json
import re
from itertools import combinations

from meeting_agent.studio.claim_guard import check_result
from scripts.public_eval.blind_sample import key
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.exchange_index import HOME
from scripts.public_eval.semantic_runner import save

REPORT = PUBLIC / "exchange-pairs.json"
LABELS = {"actor": ("original", "reassigned"), "causal": ("parallel", "linked")}
# Purely a probe filter. Do not infer that unmentioned causes are false.
RELATED = re.compile(
    "因为|因為|因此|导致|導致|所以|促使|得益|由於|由于|从而|從而|基于|基於|原因|透過|通过|造成|引发|引發|使得|提[升高]|影[響响]|以致|如果|假如|一旦|前提|[?？]|意味著|如果|可以|可能|要是|预计|預計"
)
SEGMENT = re.compile(r"(?:^|(?<=[。；;？！!?]))([^。；;？！!?\n]{6,80})(?=[。；;]|$)")


def causal(row):
    choices = []
    turns = row[-1]
    for (i, (actor, a)), (j, (other, b)) in combinations(enumerate(turns, 1), 2):
        if (actor == other and actor != "答复方") or actor == "提问方" or other == "提问方":
            continue
        for x in SEGMENT.findall(a):
            for y in SEGMENT.findall(b):
                if not all(len(re.findall("[一-鿿]", p)) >= 6 for p in (x, y)):
                    continue
                if RELATED.search(x + y) or re.search("您好|谢谢|謝謝|关注|感謝|感谢|[:：]", x + y):
                    continue
                if any(
                    v in x + y
                    for v in [
                        "我們",
                        "我们",
                        "我",
                        "你",
                        "他",
                        "她",
                        "您",
                        "可能",
                        "请",
                        "請",
                        "目前只有",
                    ]
                ):
                    continue
                if any(x in z for n, (_, z) in enumerate(turns, 1) if n != i) or any(
                    y in z for n, (_, z) in enumerate(turns, 1) if n != j
                ):
                    continue
                if any(x[k : k + 3] in y for k in range(len(x) - 2)):
                    continue
                choices.append((key(x + "/" + y), [i, j], x, y))
    if choices:
        _, refs, x, y = min(choices)
        for marker, valid in (("。", True), ("，因此", False)):
            yield {"claim": x + marker + y + "。", "refs": refs, "correct": valid}


def generate():
    from scripts.public_eval.exchange_anchors import direct
    from scripts.public_eval.exchange_wire import source

    records = []
    for row in source("test"):
        for kind, probe in [("actor", direct), ("causal", causal)]:
            for candidate in probe(row):
                records.append(
                    [
                        kind,
                        row[0],
                        candidate["correct"],
                        candidate["claim"],
                        candidate["refs"],
                        row[-1],
                    ]
                )
    return records


def run(rows):
    from meeting_agent import __version__

    results = []
    for n, (kind, _key, gold, claim, refs, values) in enumerate(rows):
        if gold != (n % 2 == 0):
            raise ValueError("unpaired controls")
        turns = [
            {"id": f"t{i}", "text": v, "speaker": who, "part": 0}
            for i, (who, v) in enumerate(values, 1)
        ]
        response = {"items": [{"text": claim, "refs": [f"t{n}" for n in refs]}]}
        check_result("ask", response, turns)
        tag = (
            "stop"
            if response.get("withheld")
            else "warn"
            if response.get("claim_advice")
            else "pass"
        )
        results.append([kind, tag])
    file = HOME / f"test-audit-{__version__}.json"
    save(file, {"data": sha(canonical(rows)), "outcomes": results})
    print(__version__, len(rows))


def summarize(output):
    totals = {}
    for k, modes in LABELS.items():
        stats = {}
        for j, t in enumerate(modes):
            sample = [v for category, v in output[j::2] if category == k]
            if not all(v in ("stop", "warn", "pass") for v in sample):
                raise ValueError("bad audit")
            stats[t] = {
                "n": len(sample),
                "stop": sample.count("stop"),
                "warn": sample.count("warn"),
            }
        if stats[modes[0]]["n"] != stats[modes[1]]["n"]:
            raise ValueError("audit pairs")
        totals[k] = stats
    return totals


def report():
    values = {v: load(HOME / f"test-audit-{v}.json") for v in ("1.56.0", "1.57.0", "1.58.0")}
    if len({rec["data"] for rec in values.values()}) != 1:
        raise ValueError("data changed")
    info = {v: summarize(rec["outcomes"]) for v, rec in values.items()}
    save(REPORT, {"input": values["1.56.0"]["data"], "summary": info})
    print(json.dumps(info))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", action="store_true")
    p.add_argument("--build", action="store_true")
    args = p.parse_args()
    if args.report:
        report()
    elif args.build:
        runs = generate()
        save(HOME / "audit-cases.json", runs)
        print("separate controls", len(runs))
    else:
        run(load(HOME / "audit-cases.json"))
