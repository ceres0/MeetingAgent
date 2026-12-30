"""Independent reporting strata for the thirteenth cohort. Exclusions never affect selection."""

import argparse
from collections import Counter
from urllib.parse import urlsplit

from scripts.public_eval import (
    executive_boundaries as boundaries,
)
from scripts.public_eval import (
    executive_gate as gate,
)
from scripts.public_eval import (
    executive_inputs as sources,
)
from scripts.public_eval import (
    executive_ledger as ledger,
)
from scripts.public_eval import (
    executive_report as report,
)
from scripts.public_eval.clause_report import request_metrics
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "executive-slices.json"


def partitions():
    from scripts.public_eval import executive_questions

    distinct = executive_questions.check()
    sample = load(sources.SAMPLE)
    owner = load(boundaries.OUT)["receipts"]
    urls = sources.pages.urls()
    rows = sample["schedule"]
    all_ = set(range(len(rows)))

    def has(fn):
        return {i for i, w in enumerate(sample["checks"]) if fn(*w)}

    recent = {i for i, w in enumerate(sample["metadata"]) if w[1] >= "2023-01-01"}
    multi = has(lambda q, m, h, d: m >= 2)
    fresh = all_ - boundaries.verify()
    dense = has(lambda q, m, h, d: d)
    repeated = {i for i, check in enumerate(sample["checks"]) if check[0].count("q") > owner[i][3]}
    many = has(lambda q, m, h, d: q.count("q") >= 3)
    sites = {
        i
        for i, k in enumerate(sample["metadata"])
        if urlsplit(urls[k[0]]).hostname == sources.article.TECH
    }
    # All questions are retained. A repeated analyst does not by itself
    # mean a new topic or a genuine clarification of a previous answer.
    common = Counter(w[-1] for w in rows)
    top = {i for i, w in enumerate(rows) if common[w[-1]] == max(common.values())}
    plain = {i for i, w in enumerate(rows) if w[3]}
    require(
        len(all_) == 43
        and len(multi) == 31
        and len(fresh) == 23
        and len(repeated) == 5
        and len(plain) == 13,
        "changed distribution",
    )
    return dict(
        newer=recent,
        earlier=all_ - recent,
        unfamiliar=fresh,
        repeat_executive=all_ - fresh,
        no_phrase=distinct,
        other_questions=all_ - distinct,
        multiple_managers=multi,
        single_manager=all_ - multi,
        fresh_managers=multi & fresh,
        two_questions=all_ - many,
        three_or_more=many,
        followup_author=repeated,
        crowded=top,
        outside_crowded=all_ - top,
        dense=dense,
        sparse=all_ - dense,
        plain=plain,
        numeric=all_ - plain,
        tech=sites,
        finance=all_ - sites,
    )


def summarize():
    replies = ledger.load_results()[0]
    results = {}
    for name, group in partitions().items():
        records = [r for r in replies if r["record"]["key"] in group]
        require(len(records) == 2 * len(group), "incomplete group")
        rows = [z for r in records for z in r["statements"]]
        results[name] = dict(
            windows=len(group),
            clusters=len({r["record"]["cluster"] for r in records}),
            scores={k: stats(rows, k) for k in gate.METHODS},
            requests={k: request_metrics(records, k) for k in gate.METHODS},
        )
    return dict(
        source=sha(report.SOURCE.read_bytes()), study=sha(report.OUT.read_bytes()), groups=results
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    data = summarize()
    if p.parse_args().write:
        save(OUT, data)
    require(data == load(OUT), "unmatched strata")
    print("checked", len(data["groups"]), "overlapping subsets")
