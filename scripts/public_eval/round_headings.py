"""Post-hoc check for stand-alone headlines attached to an adjacent turn.

No original turn, rating, action or decision is modified. A paragraph's
formatting is a diagnostic, not a determination of who actually spoke.
"""

import argparse
import html
import re
from collections import Counter, defaultdict

from scripts.public_eval import round_boundaries, round_inputs, round_ledger, round_report
from scripts.public_eval.anchor_speakers import PARA, TAG, decode, scrub
from scripts.public_eval.clause_report import request_metrics
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "round-headings.json"
EMPHASIS = re.compile(
    r"<(?:strong|b)\b|font-weight\s*:\s*(?:bold|[6-9]00)|text-align\s*:\s*center", re.I
)
STRONG_END = re.compile(r"[?!？！。…；—.][）”'’》」]*$")


def features(text, paragraph):
    require(text == scrub(html.unescape(TAG.sub("", paragraph))), "different normalized paragraph")
    return [
        len(text),
        not bool(STRONG_END.search(text)),
        bool(EMPHASIS.search(paragraph)),
        text.endswith(("？", "?")),
    ]


def selected(entry):
    n, open_end, emphasis, question = entry
    require(
        type(n) is int
        and 0 < n <= 850
        and all(type(b) is bool for b in entry[1:])
        and not (open_end and question),
        "invalid continuation",
    )
    if open_end:
        return "unfinished"
    if n <= 64 and emphasis:
        return "emphasis"
    if n <= 64 and question:
        return "question"
    return "other"


def capture():
    data = load(round_inputs.SAMPLE)
    rows = []
    for i, (src, starts, *_) in enumerate(load(round_boundaries.OUT)["receipts"]):
        doc = round_inputs.pages.read(src)
        parts = round_inputs.speakers.parse(round_inputs.pages.urls()[src], doc)[1]
        lookup = iter(PARA.finditer(decode(doc)))
        raw = {}
        for j, p in enumerate(parts):
            if p == round_inputs.speakers.base.BREAK:
                continue
            match = next((m for m in lookup if scrub(html.unescape(TAG.sub("", m[1]))) == p), None)
            require(match is not None, "lost paragraph index")
            raw[j] = match[0]
        end = data["metadata"][i][-1][-1]
        for start, after in zip(starts, starts[1:] + [end], strict=True):
            for k in range(start + 1, after):
                rows.append(features(parts[k], raw[k]))
    return rows


def summarize(observed):
    meta = load(round_inputs.SAMPLE)["metadata"]
    locations = []
    direct = set()
    for i, (_, starts, *_) in enumerate(load(round_boundaries.OUT)["receipts"]):
        for k, (a, b) in enumerate(zip(starts, starts[1:] + [meta[i][-1][-1]], strict=True), 1):
            locations.extend((i, k) for j in range(a + 1, b))
    by_issue = defaultdict(list)
    for (i, k), state in zip(locations, observed, strict=True):
        tag = selected(state)
        if tag != "other":
            by_issue[tag].append([i + 1, k])
            if tag != "question":
                direct.add((i, k))
    replies = round_ledger.load_results()[0]
    labels = load(round_report.OUT)
    focus = {i for i, _ in direct}
    wider = focus | {i - 1 for i, _ in by_issue["question"]}
    out = {}
    for name, omit in [("exclude_titles", focus), ("exclude_questions_too", wider)]:
        keep = [q for q in replies if q["record"]["key"] not in omit]
        rows = [r for q in keep for r in q["statements"]]
        out[name] = dict(
            excluded=len(omit),
            windows=len(keep) // 2,
            scores={m: stats(rows, m) for m in labels["scores"]},
            requests={m: request_metrics(keep, m) for m in labels["scores"]},
        )
    touched = [
        r
        for q in replies
        for r in q["statements"]
        if any((q["record"]["key"], n) in direct for n in r["refs"])
    ]
    return dict(
        study=sha(round_report.OUT.read_bytes()),
        positions=sha(round_boundaries.OUT.read_bytes()),
        observed=observed,
        points=dict(by_issue),
        direct=dict(Counter(r["label"] for r in touched)),
        groups=out,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    if parser.parse_args().capture:
        save(OUT, summarize(capture()))
    obs = load(OUT)
    require(obs == summarize(obs["observed"]), "different continuation audit")
    print(len(obs["observed"]), {k: len(v) for k, v in obs["points"].items()})
