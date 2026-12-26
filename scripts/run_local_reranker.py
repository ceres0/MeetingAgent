"""Score a frozen source-only job file locally; all remote access is disabled."""

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
os.environ["DO_NOT_TRACK"] = "1"

from meeting_agent.local_reranker import LocalCrossEncoder  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", type=Path, default=Path("runtime/models/bge-reranker-v2-m3"))
    parser.add_argument(
        "--manifest", type=Path, default=Path("reports/reranker-v1/model-manifest.json")
    )
    parser.add_argument("--cache", type=Path, default=Path("runtime/reranker-scores.sqlite"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    scorer = LocalCrossEncoder(args.model, args.manifest, args.cache)
    identity = {
        "identity": scorer.identity,
        "fingerprint": scorer.fingerprint,
        "jobs_sha256": hashlib.sha256(args.jobs.read_bytes()).hexdigest(),
        "scorer_sha256": hashlib.sha256(
            Path(
                __import__("meeting_agent.local_reranker", fromlist=["__file__"]).__file__
            ).read_bytes()
        ).hexdigest(),
    }
    (args.output / "identity.json").write_text(json.dumps(identity, indent=2) + "\n")
    jobs = json.loads(args.jobs.read_text())
    started = time.perf_counter()
    with (args.output / "scores.jsonl").open("x") as out:
        for n, job in enumerate(jobs["jobs"], 1):
            begin = time.perf_counter()
            scores = scorer.score(job["query"], [d["text"] for d in job["documents"]])
            row = {
                "question_id": job["question_id"],
                "query_sha256": hashlib.sha256(job["query"].encode()).hexdigest(),
                "pairs": [
                    {
                        "chunk_id": d["chunk_id"],
                        "text_sha256": hashlib.sha256(d["text"].encode()).hexdigest(),
                        **s,
                    }
                    for d, s in zip(job["documents"], scores, strict=True)
                ],
                "elapsed_ms": (time.perf_counter() - begin) * 1000,
            }
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(
                f"{n}/{len(jobs['jobs'])} {job['question_id']}: {len(scores)} pairs, {row['elapsed_ms']:.0f}ms",
                flush=True,
            )
    (args.output / "summary.json").write_text(
        json.dumps(
            {
                "status": "completed",
                "stats": scorer.stats,
                "elapsed_seconds": time.perf_counter() - started,
            },
            indent=2,
        )
        + "\n"
    )
    scorer.close()


if __name__ == "__main__":
    main()
