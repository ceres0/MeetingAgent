"""Evaluate frozen chunk index context against original human discourse links."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from diagnose_chunking_context import CachedEmbedder

from meeting_agent.ami_dependencies import align_ami_dependencies, measure_dependency_context
from meeting_agent.boundary_evaluation import default_arms
from meeting_agent.chunk_context import enrich_child_context
from meeting_agent.semantic_chunking_evaluation import load_boundary_selection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("data/eval/ami-topic-boundaries-v1.manifest.json"))
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("runtime/chunk-boundary-embeddings.sqlite"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("Use a new dependency report output")
    config, selected = load_boundary_selection(args.selection)
    builder = default_arms(selected["configuration_family"])[selected["winner"]].builder
    manifest = json.loads(args.manifest.read_text())
    embedder = CachedEmbedder(args.cache, selected["embedding_identity"]["fingerprint"],
                              selected["embedding_identity"]["dimension"])
    report = {"protocol": "frozen-source-dependency-context-v1", "started_at": datetime.now(UTC).isoformat(),
              "selection": selected, "manifest_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
              "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "context_max_chars": 400, "source_labels_reach_algorithm": False,
              "parameter_selection_from_dependency_results": False, "meetings": [],
              "limitations": ["Original human discourse-link labels are not QA fact labels.",
                              "Measures referenced antecedent retention, not full semantic understanding.",
                              "No query or answer model, no network; exact cached BGE vectors only.",
                              "Target-child observations can repeat a pair when an act crosses child boundaries."]}
    try:
        for row in manifest["meetings"]:
            source = json.loads(Path(row["meeting_path"]).read_text())
            transcript = source["transcript"]
            assert hashlib.sha256(transcript.encode()).hexdigest() == row["transcript_sha256"]
            # Build before loading reference links, with source text only.
            hierarchy = builder(row["meeting_id"], transcript, config=config, embedder=embedder)
            contextual, context_trace = enrich_child_context(hierarchy, max_context_chars=400)
            assert [(c.chunk_id, c.char_start, c.char_end, c.text) for c in hierarchy.children] == [
                (c.chunk_id, c.char_start, c.char_end, c.text) for c in contextual.children]
            pairs, audit = align_ami_dependencies(Path(manifest["raw_root"]),
                                                  row["meeting_id"].removeprefix("ami-"), transcript)
            measurements = measure_dependency_context(contextual, pairs)
            report["meetings"].append({"meeting_id": row["meeting_id"], "split": row["benchmark_split"],
                                       "source_sha256": row["transcript_sha256"], "reference_audit": audit,
                                       "context": context_trace, "metrics": measurements})
        report["summary"] = {}
        for split in ("dev", "test"):
            records = [row["metrics"] for row in report["meetings"] if row["split"] == split]
            denominator = sum(row["target_child_observations"] for row in records)
            summary = {"meetings": len(records), "eligible_pairs": sum(row["eligible_source_pairs"] for row in records),
                       "target_child_observations": denominator,
                       "newly_full_context": sum(row["newly_full_context"] for row in records)}
            for variant in ("raw", "context"):
                counts = {kind: sum(row[variant][kind] for row in records) for kind in ("full", "partial", "none")}
                summary[variant] = counts | {"full_rate": counts["full"] / denominator if denominator else None}
            report["summary"][split] = summary
        report["cache"] = embedder.identity()
        report["status"] = "completed"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    finally:
        embedder.close()


if __name__ == "__main__":
    main()
