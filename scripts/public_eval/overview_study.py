"""Paired, equal-ceiling summary comparisons, including a longer lead control."""

import argparse
import json
import statistics
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

from meeting_agent.studio.overview import (
    _FORMAL,
    _PROCEDURE,
    _RECITAL,
    candidates,
    extract,
    polished,
)
from scripts.public_eval.collect import HOME
from scripts.public_eval.score import build, highlight_alignment, overlap
from scripts.public_eval.sources import records


def pick(candidates, *, strategy="coverage", budget=420, limit=3):
    if not candidates:
        return []
    order = {id(c): i for i, c in enumerate(candidates)}
    if strategy in ("surface", "lead_topic", "guarded"):
        pool = sorted(candidates, key=lambda c: -polished(c))[:120]
        early = [c for c in candidates[:12] if not c.logistical and len(c.features) >= 5]
        formal = [c for c in early if _FORMAL.search(c.text)]
        if strategy == "lead_topic" and early:
            pool.insert(0, early[0])
        elif strategy == "guarded" and formal:
            pool.insert(0, formal[0])
    elif strategy == "first":
        pool = list(candidates)
    else:
        pool = sorted(candidates, key=lambda c: -c.score)[:120]
    chosen = []
    covered = set()
    used = set()
    while pool and len(chosen) < limit:
        pool = [
            c
            for c in pool
            if len(c.text) <= budget and (not chosen or c.text not in {q.text for q in chosen})
        ]
        if not pool:
            break
        if strategy == "coverage":

            def utility(c):
                novelty = len(c.features - covered) / len(c.features)
                return c.score * (0.34 + 0.66 * novelty) * (0.72 if c.ref in used else 1.0)

            item = max(pool, key=utility)
        else:
            item = pool[0]
        pool.remove(item)
        if chosen and (item.logistical and strategy != "first" or len(item.features - covered) < 2):
            continue
        chosen.append(item)
        covered.update(item.features)
        used.add(item.ref)
        budget -= len(item.text) + 1
    return [{"text": c.text, "refs": [c.ref]} for c in sorted(chosen, key=lambda c: order[id(c)])]


def alternative(pool, zh, *, mode="outline"):
    budget = 420 if zh else 700
    if not pool:
        return []
    ordered = {id(c): i for i, c in enumerate(pool)}
    ranked = sorted(pool, key=lambda c: -polished(c))[:100]
    early = [c for c in pool[:10] if not c.logistical and not _PROCEDURE.search(c.text)]
    formal = next((c for c in early if _FORMAL.search(c.text)), None)
    selected = []
    if formal:
        pos = ordered[id(formal)]
        # Keep the actual motion and any contiguous clauses about its scope.
        selected.append(formal)
        for c in pool[pos + 1 : pos + 3]:
            if c.logistical or _PROCEDURE.search(c.text):
                break
            if not _RECITAL.search(c.text) and not selected[-1].text.endswith((",", ";")):
                break
            if sum(len(t.text) + 1 for t in selected) + len(c.text) > budget:
                break
            selected.append(c)
    critical = [c for c in pool if c.critical and not c.logistical]
    if critical:
        ranked.insert(0, critical[-1])
    goal = 3
    if formal and mode == "compact":
        goal = len(selected) + int(bool(critical))
    elif formal and mode == "outline":
        goal = max(2, len(selected))
    elif early and not zh and mode == "recital":
        if _RECITAL.search(early[0].text) and len(early[0].features) >= 5:
            selected.insert(0, early[0])
    for c in ranked:
        if len(selected) >= goal:
            break
        if c.logistical or _PROCEDURE.search(c.text) or any(c.text == s.text for s in selected):
            continue
        if any(len(c.features & s.features) / len(c.features) > 0.77 for s in selected):
            continue
        if sum(len(t.text) + 1 for t in selected) + len(c.text) > budget:
            continue
        selected.append(c)
    return [
        {"text": c.text, "refs": [c.ref]} for c in sorted(selected, key=lambda c: ordered[id(c)])
    ]


def compare(record):
    doc, mapping = build(record)
    zh = record.corpus == "vcsum"
    pool = candidates(doc["turns"], zh)
    budget = 420 if zh else 700
    scores = {}
    for mode in (
        "lead_full",
        "first",
        "frequency",
        "coverage",
        "surface",
        "lead_topic",
        "guarded",
        "outline",
        "compact",
        "recital",
    ):
        if mode in ("outline", "compact", "recital"):
            items = extract(pool, zh) if mode == "outline" else alternative(pool, zh, mode=mode)
        elif mode == "lead_full":
            items = []
            left = budget
            for t in doc["turns"]:
                items.append({"text": t["text"][:left], "refs": [t["id"]]})
                left -= len(t["text"]) + 1
                if left <= 0:
                    break
        else:
            items = pick(pool, strategy=mode, budget=budget)
        output = " ".join(it["text"] for it in items)[:budget]
        row = {
            "length": len(output),
            "bigram": overlap(output, record.summary, zh),
            "unigram": overlap(output, record.summary, zh, 1),
            "bigram_short": overlap(output[:160], record.summary, zh),
            "sources": len(set(it["refs"][0] for it in items)),
        }
        if zh:
            counts = highlight_alignment(items, record, doc, mapping)
            row.update(highlighted=counts["highlighted"], mapped=counts["chars"])
        scores[mode] = row
    return scores


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["train", "dev"], required=True)
    p.add_argument("--label", required=True)
    args = p.parse_args()
    output = {}
    with ProcessPoolExecutor(max_workers=3) as pool:
        for domain in ["vcsum", "bank"]:
            sums = defaultdict(list)
            for item in pool.map(compare, records(domain, args.split), chunksize=6):
                for k, v in item.items():
                    sums[k].append(v)
            output[domain] = {
                k: {
                    **{name: round(statistics.mean(r[name] for r in rows), 6) for name in rows[0]},
                    "count": len(rows),
                }
                for k, rows in sums.items()
            }
            print(domain, output[domain], flush=True)
    with (HOME / "runs" / f"overview-{args.label}-{args.split}.json").open("x") as f:
        json.dump(output, f, indent=2)


if __name__ == "__main__":
    main()
