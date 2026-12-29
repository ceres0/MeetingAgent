"""Secondary slices for third-party summaries and actual multi-party discussions."""

import argparse

from scripts.public_eval import scope_forums as inputs
from scripts.public_eval import scope_gate as gate
from scripts.public_eval import scope_ledger, scope_report
from scripts.public_eval.clause_report import request_metrics
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "scope-focus.json"


def sets():
    b = inputs.bands()
    clean = b["three"] - b["business_calls"]
    plain = {i for i, g in enumerate(load(inputs.material.SAMPLE)["schedule"]) if g[3]}
    return dict(
        without_calls=(b["two"] | b["three"]) - b["business_calls"],
        multi_only=clean,
        careful=clean - b["organization"] - b["multiple_labels"],
        multi_plain=b["three"] & plain,
    )


def summarize():
    replies, _, _, _ = scope_ledger.load_results()
    result = {}
    for key, positions in sets().items():
        selected = [q for q in replies if q["record"]["key"] in positions]
        require(len(selected) == len(positions) * 2, "unmatched panel")
        rows = [r for q in selected for r in q["statements"]]
        result[key] = dict(
            windows=len(positions),
            series=len({q["record"]["cluster"] for q in selected}),
            results={m: stats(rows, m) for m in gate.METHODS},
            requests={m: request_metrics(selected, m) for m in gate.METHODS},
        )
    return dict(
        plan=sha(scope_report.SOURCE.read_bytes()),
        sample=sha(inputs.TAG.read_bytes()),
        report=sha(scope_report.OUT.read_bytes()),
        groups=result,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    data = summarize()
    if p.parse_args().write:
        save(OUT, data)
    require(load(OUT) == data, "changed supplementary evidence")
    print({k: v["windows"] for k, v in data["groups"].items()})
