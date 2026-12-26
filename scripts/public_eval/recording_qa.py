"""Map QMSum's independent word spans into a public recording, then score actual citation times."""

import argparse
import hashlib
import json
import re
import time
from collections import Counter
from zipfile import ZipFile

from meeting_agent import __version__
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.speech_packet import Transcript
from meeting_agent.studio.transcript import document
from scripts.public_eval.sources import qmsum
from scripts.public_eval.speech_data import CHECKSUM, FILE, RATE, ROOT, english, sha
from scripts.public_eval.speech_drafts import DRAFTS, question_files

REPORT = ROOT / "scores/recording-qa"
MIN_ALIGNMENT = 0.50


def tokens(x):
    return re.findall(r"[a-z0-9]+", re.sub(r"\{[^{}]*\}", " ", x.lower()))


def timeline(rows, probe):
    from rapidfuzz.distance import Levenshtein

    left = []
    right = []
    positions = [0]
    clock = []
    for _, t in probe.turns:
        left.extend(tokens(t))
        positions.append(len(left))
    for n, r in enumerate(rows):
        items = tokens(r.text)
        right.extend(items)
        clock.extend([n] * len(items))
    at = [None] * len(left)
    for m in Levenshtein.opcodes(left, right):
        if m.tag == "equal":
            at[m.src_start : m.src_end] = clock[m.dest_start : m.dest_end]
    marks = []
    for q in probe.queries:
        spans = []
        for lo, hi in q.spans:
            indexes = at[positions[lo] : positions[hi + 1]]
            known = [v for v in indexes if v is not None]
            if not known or len(known) < len(indexes) * MIN_ALIGNMENT:
                spans.append(None)
                continue
            spans.append((min(rows[k].start for k in known), max(rows[k].end for k in known)))
        marks.append(spans)
    return marks, {
        "units": len(left),
        "matched": sum(v is not None for v in at),
        "mapped": sum(bool(item) for p in marks for item in p),
    }


def union_coverage(spans, duration):
    pos = total = 0.0
    for lo, hi in sorted(s for s in spans if s):
        end = min(duration, hi)
        total += max(0.0, end - max(pos, lo))
        pos = max(pos, end)
    return total / duration


def references(split):
    if sha(FILE) != CHECKSUM:
        raise ValueError("manual corpus mismatch")
    subset = {row["id"]: row for row, part, _ in question_files() if part["split"] == split}
    if len(subset) != 9:
        raise ValueError("unexpected sample size")
    with ZipFile(FILE) as zf:
        for probe in qmsum("academic", split):
            row = subset[probe.key]
            words = [t for t in sorted(english(zf, probe.key)) if t.end > t.start >= 0]
            marks, stats = timeline(words, probe)
            yield probe, row["frames"] / RATE, words, marks, stats


def load_doc(mode, key, duration, rows):
    if mode == "manual":
        tracks = sorted({r.track for r in rows})
        data = {
            "turns": [
                {
                    "speaker": "S" + str(tracks.index(r.track) + 1),
                    "text": r.text,
                    "timestamp_start": r.start,
                    "timestamp_end": r.end,
                }
                for r in rows
            ]
        }
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    else:
        path = DRAFTS / (key + "-" + mode + ".json")
        body = path.read_text("utf-8")
        draft = Transcript.model_validate_json(body)
        if draft.duration != duration or draft.mode != mode:
            raise ValueError("unexpected draft")
    packet = Intake(
        title="Meeting", parts=[{"name": "source.json", "format": "json", "content": body}]
    )
    m, p = normalize(packet)
    doc = document(m.model_dump(mode="json"), p, [])
    if mode != "manual" and doc["speakers"]:
        raise ValueError("speaker labels unavailable")
    return doc, hashlib.sha256(body.encode()).hexdigest()


def hit_metrics(positions, spans, duration):
    coverage = union_coverage(spans, duration)
    relevant = [any(v and v[0] <= pos <= v[1] for v in spans) for pos in positions[:5]]
    return {
        "hit1": int(any(relevant[:1])),
        "hit5": int(any(relevant)),
        "references": len(positions[:5]),
        "rr5": round(1 / (relevant.index(True) + 1), 6) if any(relevant) else 0.0,
        "spans": len(spans),
        "span_hit": sum(
            bool(v) and any(v[0] <= pos <= v[1] for pos in positions[:5]) for v in spans
        ),
        "no_refs": int(not positions),
        "random1": round(coverage, 6),
        "random5": round(1 - (1 - coverage) ** 5, 6),
    }


def evaluate(split, mode, model=None):
    results = []
    inventory = Counter()
    inputs = hashlib.sha256()
    gold = hashlib.sha256()
    for probe, duration, manual, ranges, stats in references(split):
        doc, stamp = load_doc(mode, probe.key, duration, manual)
        summary = local_minutes(doc)
        index = {t["id"]: t for t in doc["turns"]}
        inputs.update(stamp.encode())
        inventory.update(stats)
        inventory.update(files=1, turns=len(index))
        controls = []
        for number, (q, r) in enumerate(zip(probe.queries, ranges, strict=True)):
            gold.update(json.dumps([probe.uid, q.question, q.spans, r], sort_keys=True).encode())
            start = time.perf_counter()
            result = answer(doc, q.question, summary, reranker=model)
            elapsed = time.perf_counter() - start
            ids = list(dict.fromkeys(ref for b in result["items"] for ref in b["refs"]))
            times = [(index[k]["start"] + index[k]["end"]) * 0.5 for k in ids]
            metrics = hit_metrics(times, r, duration)
            alternative = result.get("other_times")
            other = list(dict.fromkeys(ref for b in alternative or [] for ref in b["refs"]))
            chosen = other or ids
            if len(chosen) != len(ids) or ids[:1] != chosen[:1]:
                raise ValueError("switch changed lead or quote budget")
            selected_times = [(index[k]["start"] + index[k]["end"]) * 0.5 for k in chosen]
            metrics2 = hit_metrics(selected_times, r, duration)
            record = {
                "offered": int(bool(alternative)),
                "switched_hit5": metrics2["hit5"],
                "extra5": len(set(chosen[:5]) - set(ids[:5])),
                "extra8": len(set(chosen[:8]) - set(ids[:8])),
                "old8": int(any(s and s[0] <= t <= s[1] for t in times[:8] for s in r)),
                "new8": int(any(s and s[0] <= t <= s[1] for t in selected_times[:8] for s in r)),
                "case": probe.uid + "-" + str(number),
                **metrics,
                "ms": round(elapsed * 1000, 2),
                "intent": result.get("intent"),
            }
            controls.append(record)
        results.extend(controls)
    if inventory["files"] != 9 or len(results) != {"test": 49, "dev": 45}[split]:
        raise ValueError("incomplete partition")
    return {
        "version": __version__,
        "input": inputs.hexdigest(),
        "reference": gold.hexdigest(),
        "inventory": dict(inventory),
        "rows": results,
    }


def summarize(rows):
    return {
        k: round(sum(v[k] for v in rows), 4)
        for k in ("hit1", "hit5", "span_hit", "spans", "no_refs", "random1", "random5", "ms")
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=["dev", "test"])
    p.add_argument("modes", nargs="+", choices=["auto", "en_plus", "manual"])
    p.add_argument("--label", required=True)
    p.add_argument("--engine", choices=["default", "cross"], default="default")
    args = p.parse_args()
    if not re.fullmatch("[0-9a-z]{1,24}", args.label):
        raise ValueError("label")
    model = None
    if args.engine == "cross":
        from meeting_agent.studio.semantic import LocalCrossEncoder
        from scripts.public_eval.collect import HOME

        model = LocalCrossEncoder(HOME / "models" / "cross")
    REPORT.mkdir(parents=True, exist_ok=True, mode=0o700)
    for mode in args.modes:
        dest = REPORT / (args.label + "-" + args.split + "-" + mode + ".json")
        if dest.exists():
            raise ValueError("prior result")
        result = evaluate(args.split, mode, model)
        with dest.open("x") as f:
            json.dump(result, f, indent=2)
        print(args.label, args.split, mode, summarize(result["rows"]), flush=True)


if __name__ == "__main__":
    main()
