"""Independent reporting strata for the eleventh cohort. Exclusions never affect selection."""

import argparse
from collections import Counter
from urllib.parse import urlsplit

from scripts.public_eval import (
    turns_boundaries as boundaries,
)
from scripts.public_eval import (
    turns_gate as gate,
)
from scripts.public_eval import (
    turns_inputs as sources,
)
from scripts.public_eval import (
    turns_ledger as ledger,
)
from scripts.public_eval import (
    turns_report as report,
)
from scripts.public_eval.clause_report import request_metrics
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "turns-slices.json"


def partitions():
    sample = load(sources.SAMPLE)
    schedule = sample["schedule"]
    info = sample["metadata"]
    urls = sources.pages.urls()
    all_ = set(range(len(schedule)))
    recent = {i for i, m in enumerate(info) if m[1] >= "2024-01-01"}
    conference = {i for i, m in enumerate(info) if m[2]}
    long_ = {i for i, m in enumerate(info) if m[4] > 790}
    three = {i for i, r in enumerate(schedule) if r[2] >= 3}
    four = {i for i, r in enumerate(schedule) if r[2] >= 4}
    plain = {i for i, r in enumerate(schedule) if r[3]}
    frequencies = Counter(x[-1] for x in schedule)
    top = frequencies.most_common(1)[0][0]
    others = {i for i, r in enumerate(schedule) if r[-1] != top}
    staff = boundaries.verify() | {26, 36, 45, 52}
    labels = {i: urlsplit(urls[m[0]]).hostname for i, m in enumerate(info)}
    by_source = {h: {i for i, k in labels.items() if k == h} for h in sorted(set(labels.values()))}
    require(len(by_source) == 7 and len(staff) == 41 and len(others) == 56, "changed source strata")
    return dict(
        newer=recent,
        earlier=all_ - recent,
        short=all_ - long_,
        long=long_,
        conference=conference,
        three=three,
        four=four,
        named=three & conference,
        precise=(three & conference) - staff,
        press=staff,
        unbranded=all_ - staff,
        two=all_ - three,
        group_text={4},
        no_group_text=all_ - {4},
        plain_three=three & plain - staff,
        unmarked=plain,
        three_plain=three & plain,
        recent_multi=recent & three,
        recent_forums=recent & three & conference,
        omit_top=others,
        omit_top_multi=others & three,
        top=all_ - others,
        **by_source,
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
