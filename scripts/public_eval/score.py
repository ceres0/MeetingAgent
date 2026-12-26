"""Replay the released Studio path and score it against separate source annotations.

Example:
  python -m scripts.public_eval.score --run baseline --splits train dev --corpora academic committee mot vcsum
To replay another revision, point PYTHONPATH at its isolated src directory.
Detailed outputs are local. Use summarize.py for public numbers.
"""

import argparse
import hashlib
import json
import os
import re
import statistics
import sys
import time
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from pydantic import ValidationError

from meeting_agent import __version__
from meeting_agent.studio import minutes
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document
from scripts.public_eval.collect import HOME
from scripts.public_eval.sources import ALL, SPLITS, Record, digest, records, without_markers

LABELS = ("actions", "decisions")


def units(text, zh):
    return re.findall(r"[\u3400-\u9fff]|[a-z0-9]" if zh else r"[a-z0-9]+", text.casefold())


def overlap(hyp, ref, zh, order=2):
    def counts(text):
        parts = units(text, zh)
        return Counter(zip(*(parts[i:] for i in range(order)), strict=False))

    a, b = counts(hyp), counts(ref)
    matched = sum((a & b).values())
    return 2 * matched / max(1, sum(a.values()) + sum(b.values()))


def projection(record, doc, *, blind=False):
    # Map presentation IDs via source coordinates. Splitting a long utterance
    # into multiple chunks does not turn it into several gold utterances.
    starts = []
    source = []
    offset = 0
    for i, (_, text) in enumerate(record.turns):
        if not text.strip():
            continue
        if blind:
            text = without_markers(text)
            if not text.strip():
                continue
        starts.append(offset)
        source.append(i)
        offset += len(text) + 1
    mapping = {}
    for turn in doc["turns"]:
        idx = bisect_right(starts, turn["char_start"]) - 1
        if idx < 0:
            raise ValueError("presentation range precedes source")
        mapping[turn["id"]] = source[idx]
    return mapping


def build(record, *, blind=False):
    packet = Intake.model_validate(record.payload(blind=blind))
    m, parts = normalize(packet)
    doc = document(
        {**m.model_dump(mode="json"), "meeting_id": "evaluation", "source_revision": "0" * 64},
        parts,
        [],
    )
    mapping = projection(record, doc, blind=blind)
    if any(m.transcript[t["char_start"] : t["char_end"]] != t["quote"] for t in doc["turns"]):
        raise ValueError("document broke source integrity")
    return doc, mapping


def ref_scores(predicted, spans):
    positions = list(predicted)[:5]
    ranks = [n + 1 for n, pos in enumerate(positions) if any(a <= pos <= b for a, b in spans)]
    covered = sum(any(a <= pos <= b for pos in positions) for a, b in spans)
    return {
        "spans": len(spans),
        "hit1": int(1 in ranks),
        "hit5": int(bool(ranks)),
        "rr5": round(1 / ranks[0], 6) if ranks else 0.0,
        "span5": round(covered / len(spans), 6),
        "no_refs": int(not positions),
    }


def _local_model():
    from meeting_agent.studio.semantic import LocalCrossEncoder, LocalReranker

    if os.environ.get("STUDIO_EVAL_MODEL") == "cross":
        return LocalCrossEncoder(HOME / "models" / "cross")
    return LocalReranker(HOME / "models" / "e5")


def query_score(probe, doc, summary, mapping, zh):
    start = time.perf_counter()
    if os.environ.get("STUDIO_EVAL_MODEL") in {"e5", "cross"}:
        if not hasattr(_local_model, "instance"):
            _local_model.instance = _local_model()
        result = minutes.answer(doc, probe.question, summary, reranker=_local_model.instance)
    else:
        result = minutes.answer(doc, probe.question, summary)
    elapsed = time.perf_counter() - start
    ids = [r for item in result["items"] for r in item["refs"]]
    outputs = [mapping[ref] for ref in ids]
    got = " ".join(item["text"] for item in result["items"][:3])[:800]
    return {
        **ref_scores(outputs, probe.spans),
        "returned": len(ids),
        "reference_f1": round(overlap(got, probe.reference, zh, 1), 6) if probe.reference else None,
        "intent": result["intent"],
        "sources": outputs[:5],
        "ms": round(elapsed * 1000, 3),
        "shown_chars": len(got),
    }


def highlight_alignment(items, record, doc, mapping):
    # Character precision is diagnostic only. Match an exact displayed excerpt
    # back to its own turn, and exclude an artificial trailing ellipsis.
    if not record.highlights:
        return None
    doc_index = {t["id"]: t for t in doc["turns"]}
    heights = 0
    exact = 0
    budget = 420
    for item in items:
        if budget <= 0:
            break
        ref = item["refs"][0]
        pos = mapping[ref]
        original = record.turns[pos][1]
        fragment = item["text"][:budget].removesuffix("…")
        begin = original.find(fragment)
        if begin >= 0 and fragment in doc_index[ref]["text"] and original.count(fragment) == 1:
            heights += sum(record.highlights[pos][begin : begin + len(fragment)])
            exact += len(fragment)
        budget -= len(fragment) + 1
    return {"chars": exact, "highlighted": heights}


def labels(record, summary, mapping):
    stats = {}
    for kind in LABELS:
        seen = {mapping[ref] for item in summary[kind] for ref in item["refs"]}
        marked = record.labels[kind]
        stats[kind] = {"marked": len(marked), "hit": len(seen & marked), "found": len(seen)}
    proposed = record.labels.get("proposed", set())
    stats["proposed"] = {"marked": len(proposed), "misclassified": len(proposed & seen)}
    stats["owners"] = {
        "marked": len(record.owners),
        "hit": sum(
            any(
                (a.get("owner") or "").casefold() == name
                and source in {mapping[ref] for ref in a["refs"]}
                for a in summary["actions"]
            )
            for source, name in record.owners.items()
        ),
    }
    return stats


def one(record: Record):
    start = time.perf_counter()
    result = {
        "id": record.uid,
        "group": digest(record.corpus + ":" + record.group)[:18],
        "sha": record.text_hash,
        "turns": len(record.turns),
        "chars": sum(len(t[1]) for t in record.turns),
        "queries": len(record.queries),
    }
    if any(not t.strip() for _, t in record.turns):
        try:
            normalize(Intake.model_validate(record.payload(empty=True)))
            result["raw_failure"] = False
        except (SourceError, ValidationError):
            result["raw_failure"] = True
    try:
        doc, mapping = build(record)
    except (SourceError, ValidationError) as exc:
        result["error"] = getattr(exc, "code", "validation")
        result["qa"] = [
            {
                **ref_scores([], p.spans),
                "intent": "import_failed",
                "returned": 0,
                "reference_f1": 0 if p.reference else None,
            }
            for p in record.queries
        ]
        if record.labels:
            result["markers"] = result["masked"] = labels(
                record, {"actions": [], "decisions": []}, {}
            )
        if record.summary:
            result["summary_f1"] = 0
        return result
    result["mapped"] = len(set(mapping.values()))
    result["speaker_mismatch"] = sum(
        1
        for t in doc["turns"]
        if record.format != "text" and record.turns[mapping[t["id"]]][0] != t["speaker"]
    )
    result["parse_ms"] = round(1000 * (time.perf_counter() - start), 3)
    now = time.perf_counter()
    summary = minutes.local_minutes(doc)
    result["analysis_ms"] = round(1000 * (time.perf_counter() - now), 3)
    result["candidates"] = {
        key: len(summary[key])
        for key in ("actions", "decisions", "risks", "questions", "changes", "summary")
    }
    turns = {t["id"]: t for t in doc["turns"]}
    references = [
        ref for key in ("summary", *minutes.KINDS) for item in summary[key] for ref in item["refs"]
    ]
    result["refs"] = len(references)
    result["unknown_refs"] = sum(r not in turns for r in references)
    summary_items = summary["summary"]
    zh = record.corpus in {"mot", "vcsum"}
    shown = " ".join(item["text"] for item in summary_items)[: 420 if zh else 700]
    result["summary_chars"] = len(shown)
    result["summary_grounded"] = int(
        bool(summary_items)
        and all(
            item["text"].removesuffix("…") in turns[item["refs"][0]]["text"]
            for item in summary_items
        )
    )
    if record.summary:
        result["summary_f1"] = round(overlap(shown, record.summary, zh), 7)
        result["summary_unigram"] = round(overlap(shown, record.summary, zh, 1), 7)
    if record.highlights:
        result["highlights"] = highlight_alignment(summary_items, record, doc, mapping)
    if record.labels:
        result["markers"] = labels(record, summary, mapping)
        masked, blind_mapping = build(record, blind=True)
        result["masked"] = labels(record, minutes.local_minutes(masked), blind_mapping)
    result["qa"] = [query_score(p, doc, summary, mapping, zh) for p in record.queries]
    # Only IDs and numeric positions are kept. Evaluation functions never
    # receive the source's answers, labels, headlines or meeting identifiers.
    return result


def stats(rows):
    def avg(vals):
        return round(statistics.fmean(vals), 6) if vals else None

    total = len(rows)
    accepted = [r for r in rows if not r.get("error")]
    queries = [qa for r in rows for qa in r["qa"]]
    result = {
        "records": total,
        "groups": len({r["group"] for r in rows}),
        "imported": len(accepted),
        "raw_failures": sum(bool(r.get("error") or r.get("raw_failure")) for r in rows),
        "errors": dict(Counter(r["error"] for r in rows if r.get("error"))),
        "bad_refs": sum(r["unknown_refs"] for r in accepted),
        "refs": sum(r["refs"] for r in accepted),
        "actions": sum(r["candidates"]["actions"] for r in accepted),
        "decisions": sum(r["candidates"]["decisions"] for r in accepted),
        "summary_grounded": sum(r["summary_grounded"] for r in accepted),
        "speaker_mismatches": sum(r["speaker_mismatch"] for r in accepted),
    }
    if queries:
        result["queries"] = len(queries)
        for field in ("hit1", "hit5", "rr5", "span5", "no_refs", "reference_f1"):
            result[field] = avg([x[field] for x in queries if x.get(field) is not None])
        result["n_hit1"] = sum(q["hit1"] for q in queries)
        result["n_hit5"] = sum(q["hit5"] for q in queries)
        result["multi_span5"] = avg([q["span5"] for q in queries if q["spans"] > 1])
    if any("summary_f1" in r for r in rows):
        for field in ("summary_f1", "summary_unigram", "summary_chars"):
            result[field] = avg([r.get(field, 0) for r in rows])
        result["summary_f1_nonfailed"] = avg([r["summary_f1"] for r in accepted])
    if any("highlights" in r for r in accepted):
        chars = sum(r["highlights"]["chars"] for r in accepted)
        result["highlight_precision"] = round(
            sum(r["highlights"]["highlighted"] for r in accepted) / max(1, chars), 6
        )
        result["highlight_chars"] = chars
    if any("markers" in r for r in rows):
        for method in ("markers", "masked"):
            result[method] = {
                key: {
                    field: sum(r[method][key][field] for r in rows)
                    for field in rows[0][method][key]
                }
                for key in (*LABELS, "owners", "proposed")
            }
    for name, values in [
        ("parse", [r["parse_ms"] for r in accepted]),
        ("analysis", [r["analysis_ms"] for r in accepted]),
        ("query", [q["ms"] for q in queries if "ms" in q]),
    ]:
        if values:
            result[name + "_p50_ms"] = round(statistics.median(values), 3)
            result[name + "_p95_ms"] = sorted(values)[int(0.95 * (len(values) - 1))]
    return result


def fingerprint():
    root = Path(minutes.__file__).parent
    return hashlib.sha256(b"".join(p.read_bytes() for p in sorted(root.glob("*.py")))).hexdigest()


def run(args):
    os.environ["STUDIO_EVAL_MODEL"] = "e5" if args.e5 else "cross" if args.cross else "none"
    destination = HOME / "runs" / args.run
    destination.mkdir(exist_ok=True, parents=True, mode=0o700)
    revision = fingerprint()
    if "test" in args.splits and not args.frozen:
        raise SystemExit("Explicitly supply --frozen <code fingerprint> for the test partition.")
    if args.frozen and args.frozen != fingerprint():
        raise SystemExit("The evaluated source does not match the selected candidate.")
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for corpus in args.corpora:
            for split in args.splits:
                base = destination / f"{corpus}-{split}"
                result_file = base.with_suffix(".json")
                if result_file.exists():
                    if args.resume and json.loads(result_file.read_text())["code"] == fingerprint():
                        continue
                    raise SystemExit("Existing run; use a new name.")
                selection = [
                    r
                    for r in records(corpus, split)
                    if not args.pilot or int(r.uid[:4], 16) % args.pilot == 0
                ]
                if not selection:
                    raise SystemExit("No records found: " + corpus + " " + split)
                started = time.monotonic()
                rows = []
                with base.with_suffix(".jsonl").open("x", encoding="utf-8") as out:
                    for i, r in enumerate(pool.map(one, selection, chunksize=args.chunk), 1):
                        rows.append(r)
                        out.write(json.dumps(r, ensure_ascii=False) + "\n")
                        if i % 200 == 0:
                            out.flush()
                            print(
                                corpus,
                                split,
                                i,
                                len(selection),
                                round(time.monotonic() - started, 1),
                                flush=True,
                            )
                if fingerprint() != revision:
                    raise SystemExit("Product code changed while evaluating. Use a new run.")
                summary = stats(rows)
                meta = {
                    "version": __version__,
                    "code": fingerprint(),
                    "corpus": corpus,
                    "split": split,
                    "sample_modulo": args.pilot,
                    "e5": args.e5,
                    "cross": args.cross,
                    "python": sys.version.split()[0],
                    "manifest": digest("".join(r["id"] + r["sha"] for r in rows)),
                    "elapsed_seconds": round(time.monotonic() - started, 2),
                    "stats": summary,
                }
                with result_file.open("x") as out:
                    json.dump(meta, out, indent=2)
                print(corpus, split, summary, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument(
        "--corpora", nargs="+", choices=ALL, default=["academic", "committee", "mot", "vcsum"]
    )
    p.add_argument("--splits", nargs="+", choices=tuple(SPLITS), default=["train", "dev"])
    p.add_argument("--pilot", type=int, default=0)
    p.add_argument("--workers", type=int, default=3, choices=range(1, 7))
    p.add_argument("--chunk", type=int, default=4)
    p.add_argument("--frozen")
    p.add_argument("--resume", action="store_true")
    model = p.add_mutually_exclusive_group()
    model.add_argument("--e5", action="store_true")
    model.add_argument("--cross", action="store_true")
    args = p.parse_args()
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_-]{0,64}", args.run):
        p.error("unsafe name")
    run(args)


if __name__ == "__main__":
    main()
