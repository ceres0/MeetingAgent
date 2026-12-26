"""Counterfactual numeric edits paired with unchanged public sentences.

Extraction below is independent of the product matcher. No model, query text,
user workspace, or production gateway is involved. Report *both* false alarms
on unmodified sentences and misses on constructed, one-factor edits.
"""

import argparse
import re
from collections import Counter
from itertools import combinations

from meeting_agent.studio.checks import check_draft
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from scripts.public_eval.field_archive import OUT
from scripts.public_eval.field_qa import corpus
from scripts.public_eval.score import build, fingerprint
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import write

UNITS = {
    "%": "‰",
    "％": "‰",
    "‰": "%",
    "个百分点": "%",
    "万元": "亿元",
    "亿元": "万元",
    "万亿元": "亿元",
    "万人": "人次",
    "万人次": "万人",
    "万户": "万家",
    "万家": "万户",
    "万吨": "吨",
    "亿吨": "万吨",
    "公里": "米",
    "千米": "米",
    "公顷": "平方公里",
    "万亩": "亩",
    "平方米": "平方公里",
    "毫克": "微克",
    "小时": "分钟",
    "分钟": "秒",
    "毫秒": "秒",
    "个月": "天",
    "天": "个月",
    "万件": "万项",
    "個百分點": "%",
    "億元": "萬元",
    "萬元": "億元",
    "萬人": "人次",
    "個月": "天",
}
DIRECTION = {
    "上升": "下降",
    "下降": "上升",
    "增长": "下降",
    "增加": "减少",
    "减少": "增加",
    "上涨": "下跌",
    "下跌": "上涨",
    "上漲": "下跌",
    "減少": "增加",
}
VALUE = re.compile(
    r"(?<![.0-9,+−-])(\d{1,8}(?:\.\d{1,5})?)\s*("
    + "|".join(sorted(UNITS, key=len, reverse=True))
    + ")"
)
MOTION = re.compile("(" + "|".join(DIRECTION) + r")了?\s*$")
GROUPS = [
    "history-test",
    "stats-train",
    "stats-dev",
    "stats-test",
    "environment",
    "briefing-dev",
    "briefing-test",
    "briefing-later",
    "earlier-test",
    "hk-test",
]
LIMIT = 5


def edits(text):
    amounts = list(VALUE.finditer(text))
    if not amounts:
        return
    first = amounts[0]
    # Preserve magnitude type and the last decimal place.
    current = first[1]
    value = current[:-1] + str((int(current[-1]) + 1) % 10)
    if not value.startswith("0") or len(value) == 1 or value.startswith("0."):
        yield "digit", text[: first.start(1)] + value + text[first.end(1) :]
    yield "unit", text[: first.start(2)] + UNITS[first[2]] + text[first.end(2) :]
    for amount in amounts:
        direction = MOTION.search(text[: amount.start()])
        if direction:
            yield (
                "direction",
                text[: direction.start()] + DIRECTION[direction[1]] + text[direction.end(1) :],
            )
            break
    for a, b in combinations(amounts, 2):
        if a[1] == b[1] or a[2] != b[2]:
            continue
        yield (
            "swap",
            text[: a.start(1)] + b[1] + text[a.end(1) : b.start(1)] + a[1] + text[b.end(1) :],
        )
        break


def examples(doc):
    candidates = {}
    seen = set()
    for t in doc["turns"]:
        for m in re.finditer(r"[^。！？!?\n]+[。！]?", t["text"]):
            claim = m[0].strip()
            if not 14 <= len(claim) <= 190 or claim in seen or re.match(r"\d+[、.]", claim):
                continue
            seen.add(claim)
            for key, edit in edits(claim):
                if edit == claim or any(edit in other["text"] for other in doc["turns"]):
                    continue
                candidates.setdefault(key, []).append((t, claim, edit))
    for key, rows in sorted(candidates.items()):
        for t, claim, edit in sorted(rows, key=lambda row: digest(row[1]))[:LIMIT]:
            yield key, t, claim, edit


def measure(doc, turn, text):
    try:
        check_values([{"text": text, "refs": [turn["id"]]}], {turn["id"]: turn})
        blocked = False
    except AgentError as exc:
        if str(exc) not in {
            "unverified_date",
            "unverified_number",
            "unverified_quantity",
            "unverified_relation",
        }:
            raise
        blocked = True
    result = check_draft(text, doc)["lines"]
    if len(result) != 1:
        raise ValueError("not one claim")
    line = result[0]
    if line["text"] != text:
        raise ValueError("claim was altered")
    issue = line.get("quantity_issues") or []
    return dict(
        guard=int(blocked),
        flag=int(line["kind"] == "conflict"),
        numeric=int(bool(issue)),
        retrieved=int(turn["id"] in line["refs"]),
        aligned=int(line["kind"] == "aligned"),
        repair=int(bool(line.get("suggestion")) and bool(issue)),
        replacement=line.get("suggestion", ""),
    )


def evaluate(source):
    data, _ = corpus(source)
    checks = []
    counts = {}
    originals = set()
    for r in data:
        doc, _ = build(r)
        cache = {}
        for key, t, claim, edit in examples(doc):
            hashes = [r.uid, t["id"], key, digest(claim), digest(edit)]
            checks.append(hashes)
            originals.add((r.uid, t["id"], hashes[-2]))
            counter = counts.setdefault(key, Counter())
            counter["pairs"] += 1
            for scenario, text in (("original", claim), ("edited", edit)):
                if (t["id"], text) not in cache:
                    cache[t["id"], text] = measure(doc, t, text)
                result = cache[t["id"], text]
                counter.update(
                    {scenario + "_" + k: v for k, v in result.items() if k != "replacement"}
                )
                if result["repair"]:
                    counter[scenario + "_exact_repair"] += int(result["replacement"] == claim)
    return {
        "code": fingerprint(),
        "signature": digest(str(checks)),
        "records": len(data),
        "with_probes": len({v[0] for v in originals}),
        "distinct_originals": len(originals),
        "kinds": {k: dict(v) for k, v in counts.items()},
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen")
    p.add_argument("--sets", choices=GROUPS, nargs="+", required=True)
    args = p.parse_args()
    locked = fingerprint()
    if not re.fullmatch(r"[\w-]{1,50}", args.run) or (
        any(k.endswith(("-test", "-later")) for k in args.sets) and locked != args.frozen
    ):
        p.error("choose a valid run and freeze before held-out evaluation")
    out = OUT / args.run
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for s in args.sets:
        result = evaluate(s)
        if result["code"] != locked:
            raise ValueError("product changed during scoring")
        write(out / f"numbers-{s}.json", result)
        print(
            s,
            result["distinct_originals"],
            {
                k: [
                    row["pairs"],
                    row["edited_guard"],
                    row["edited_flag"],
                    row["original_guard"],
                    row["original_flag"],
                ]
                for k, row in result["kinds"].items()
            },
            flush=True,
        )
