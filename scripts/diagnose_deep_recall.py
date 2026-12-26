"""Stage-five diagnosis: full cached rank positions, not a new retrieval policy."""

import json
from pathlib import Path

from diagnose_chunking_context import CachedEmbedder
from retrieval_progression_common import STUDY, load_sources
from trace_dependency_experiment import dump, reachable, score

from meeting_agent.hybrid_retrieval import lexical_ranking
from meeting_agent.retrieval_experiments import source_body_terms


def main():
    path = STUDY / "05-source-diagnosis"
    path.mkdir(parents=True, exist_ok=False)
    cases, hs = load_sources()
    routes = {
        r["question_id"]: r
        for r in map(json.loads, (STUDY / "01-depth/routes.jsonl").read_text().splitlines())
    }
    profile = json.loads(Path("reports/chunking-budget-passages/frozen-profile.json").read_text())
    cache = CachedEmbedder(
        Path("runtime/chunking-evaluation/embedding-cache.db"),
        profile["embedding_identity"]["fingerprint"],
        1024,
    )
    rows = []
    for c in cases:
        if not c["gold_spans"]:
            continue
        h = hs[c["meeting_id"]]
        coverage = score(c["gold_spans"], reachable(h, routes[c["question_id"]]["union40"]))
        if coverage["complete"]:
            continue
        vectors = cache.embed([c["question"]] + [x.text for x in h.children])
        qv = vectors[0]
        ordered = sorted(
            zip(h.children, vectors[1:], strict=True),
            key=lambda item: (
                -sum(a * b for a, b in zip(qv, item[1], strict=True)),
                item[0].chunk_id,
            ),
        )
        dense_ranks = {ch.chunk_id: i + 1 for i, (ch, _) in enumerate(ordered)}
        bm = lexical_ranking(h.children, c["question"], len(h.children))
        bm_ranks = {r["chunk_id"]: r["rank"] for r in bm}
        same40 = [ch.chunk_id for ch, _ in ordered[:40]] == [
            r["chunk_id"] for r in routes[c["question_id"]]["dense"]
        ]
        for i, (g, m) in enumerate(zip(c["gold_spans"], coverage["spans"], strict=True)):
            if m["complete"]:
                continue
            overlaps = [
                x
                for x in h.children
                if x.char_start < g["char_end"] and g["char_start"] < x.char_end
            ]
            rows.append(
                {
                    "question_id": c["question_id"],
                    "evidence_id": f"{c['question_id']}:e{i + 1}",
                    "question": c["question"],
                    "source_span": g,
                    "cached_dense_top40_matches_live": same40,
                    "scope": "offline full ranking of already indexed B0 source vectors; no top-k policy change",
                    "children": [
                        {
                            "chunk_id": ch.chunk_id,
                            "text": ch.text,
                            "char_start": ch.char_start,
                            "char_end": ch.char_end,
                            "full_dense_rank": dense_ranks[ch.chunk_id],
                            "full_bm25_rank": bm_ranks.get(ch.chunk_id),
                            "shared_query_terms": sorted(
                                source_body_terms(c["question"]) & source_body_terms(ch.text)
                            ),
                        }
                        for ch in overlaps
                    ],
                    "subject_missing_status": "requires source review; shared terms/ranks alone do not prove missing subject",
                    "auxiliary_index_or_embedding_replacement": "not implemented: no isolated evidence yet that source attribution is the cause",
                }
            )
    dump(path / "missing-source-evidence.json", rows)
    dump(path / "cache.json", cache.identity())
    cache.close()
    print(
        json.dumps(
            [
                {
                    "evidence_id": r["evidence_id"],
                    "ranks": [(c["full_dense_rank"], c["full_bm25_rank"]) for c in r["children"]],
                }
                for r in rows
            ]
        )
    )


if __name__ == "__main__":
    main()
