"""Prioritize candidate-supported source dependency pairs before parent packing.

This wrapper changes only parent priority. Source context supplies conservative
link hints; it is never emitted as new evidence. Both endpoints must already be
supported by ranked candidates, and the unchanged parent packer applies all
source, unit and character budgets. Pairing is disjoint, never transitive.
"""

from __future__ import annotations

from typing import Any

from meeting_agent.chunking import ChunkHierarchy
from meeting_agent.cross_parent_context import build_model_contexts
from meeting_agent.evidence_packing import _validate
from meeting_agent.parent_context import pack_parent_context
from meeting_agent.schemas import Chunk

LINKED_SELECTION_VERSION = "candidate-supported-linked-parents-v1"
MAX_PARENT_CHARS = 1500


def _coverage(start: int, end: int, selected: list[Chunk]) -> dict[str, Any]:
    """Measure only the source ranges actually emitted by the parent packer."""
    spans: list[list[int]] = []
    for chunk in sorted(selected, key=lambda item: item.char_start):
        low, high = max(start, chunk.char_start), min(end, chunk.char_end)
        if low < high:
            if spans and low <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], high)
            else:
                spans.append([low, high])
    covered = sum(high - low for low, high in spans)
    return {
        "char_start": start, "char_end": end, "source_chars": end - start,
        "returned_source_chars": covered, "returned_spans": spans,
        "status": "full" if covered == end - start else "partial" if covered else "absent",
    }


def pack_linked_parent_context(
    hierarchy: ChunkHierarchy, candidates: list[dict], question: str, *,
    top_k: int = 6, max_chars: int = 6000,
) -> tuple[list[Chunk], dict]:
    """Group disjoint, source-linked candidate parents ahead of fixed packing.

    An edge requires a cross-parent context hint from a dependent candidate to
    an original candidate intersecting the full first substantive context span
    in its immediate preceding canonical parent. Rank priority uses the first
    occurrence of each distinct input candidate; arbitrary score/rank payloads
    are preserved but never used for pairing. Unsupported neighbors are excluded.
    """
    if type(top_k) is not int or not 1 <= top_k <= 6:
        raise ValueError("linked selection top_k must be an integer between 1 and 6")
    if type(max_chars) is not int or not 1 <= max_chars <= 6000:
        raise ValueError("linked selection max_chars must be an integer between 1 and 6000")
    by_id = _validate(hierarchy, candidates)
    # This also verifies canonical parent/child partitions, metadata, explicit
    # source topic fences and genuinely observed time gaps before any linking.
    contexts, context_diagnostics = build_model_contexts(
        hierarchy, allow_cross_parent=True, max_context_chars=400,
    )
    if any(len(parent.text) > MAX_PARENT_CHARS for parent in hierarchy.parents):
        raise ValueError("linked selection requires budget passage parents of at most 1500 characters")
    parents = {parent.chunk_id: parent for parent in hierarchy.parents}
    parent_positions = {parent.chunk_id: index for index, parent in enumerate(hierarchy.parents)}
    distinct = list(dict.fromkeys(row["chunk_id"] for row in candidates))
    ranks = {chunk_id: index + 1 for index, chunk_id in enumerate(distinct)}
    parent_hits: dict[str, list[str]] = {}
    for chunk_id in distinct:
        parent_hits.setdefault(by_id[chunk_id].parent_id, []).append(chunk_id)
    parent_best = {parent_id: ranks[hits[0]] for parent_id, hits in parent_hits.items()}
    original_parent_order = list(parent_hits)
    edges: dict[tuple[str, str], dict] = {}
    rejected: list[dict] = []
    for chunk_id in distinct:
        child, context = by_id[chunk_id], contexts[chunk_id]
        if not context["crossed_parent_boundary"] or not context["source_spans"]:
            continue
        first = context["source_spans"][0]
        dependent = parents[child.parent_id]
        position = parent_positions[dependent.chunk_id]
        antecedent = hierarchy.parents[position - 1] if position else None
        support = {
            "dependent_child_id": chunk_id, "dependent_original_rank": ranks[chunk_id],
            "dependent_source_span": {"char_start": child.char_start, "char_end": child.char_end},
            "reason": context["reason"], "source_context_spans": [dict(span) for span in context["source_spans"]],
            "antecedent_source_span": dict(first), "timestamp_status": context["timestamp_status"],
        }
        if antecedent is None or not (
            antecedent.char_start <= first["char_start"] < first["char_end"] <= antecedent.char_end
        ):
            rejected.append({"dependent_parent_id": dependent.chunk_id, **support,
                             "rejected_reason": "antecedent_not_in_immediate_previous_parent"})
            continue
        support["antecedent_candidate_ids"] = [hit for hit in parent_hits.get(antecedent.chunk_id, [])
            if by_id[hit].char_start < first["char_end"] and by_id[hit].char_end > first["char_start"]]
        if not support["antecedent_candidate_ids"]:
            rejected.append({"antecedent_parent_id": antecedent.chunk_id,
                             "dependent_parent_id": dependent.chunk_id, **support,
                             "rejected_reason": "antecedent_span_has_no_original_candidate"})
            continue
        pair = antecedent.chunk_id, dependent.chunk_id
        edge = edges.setdefault(pair, {
            "antecedent_parent_id": pair[0], "dependent_parent_id": pair[1],
            "antecedent_parent_span": {"char_start": antecedent.char_start, "char_end": antecedent.char_end},
            "dependent_parent_span": {"char_start": dependent.char_start, "char_end": dependent.char_end},
            "parent_best_ranks": {parent_id: parent_best[parent_id] for parent_id in pair},
            "supports": [],
        })
        edge["supports"].append(support)
    ordered_edges = sorted(edges.values(), key=lambda edge: (
        min(edge["parent_best_ranks"].values()), max(edge["parent_best_ranks"].values()),
        edge["antecedent_parent_span"]["char_start"], edge["dependent_parent_span"]["char_start"],
    ))
    linked, paired = [], set()
    groups: list[list[str]] = []
    for edge in ordered_edges:
        pair = [edge["antecedent_parent_id"], edge["dependent_parent_id"]]
        if any(parent_id in paired for parent_id in pair):
            rejected.append({**edge, "rejected_reason": "parent_already_paired",
                             "conflicting_parent_ids": [parent_id for parent_id in pair if parent_id in paired]})
            continue
        paired.update(pair)
        groups.append(sorted(pair, key=parent_best.__getitem__))
        linked.append(edge)
    groups.extend([parent_id] for parent_id in original_parent_order if parent_id not in paired)
    groups.sort(key=lambda group: min(parent_best[parent_id] for parent_id in group))
    parent_priority = [parent_id for group in groups for parent_id in group]
    # Preserve exact baseline order and trace when no edge survives. In the
    # linked path, preserve all original rows and their intra-parent order,
    # including duplicate rows and any supplied rank/score fields.
    reordered = ([row for parent_id in parent_priority for row in candidates
                  if by_id[row["chunk_id"]].parent_id == parent_id] if linked else candidates)
    selected, trace = pack_parent_context(hierarchy, reordered, question, top_k=top_k, max_chars=max_chars)
    for edge in linked:
        for support in edge["supports"]:
            antecedent_span = support["antecedent_source_span"]
            dependent_span = support["dependent_source_span"]
            support["antecedent_returned"] = _coverage(antecedent_span["char_start"], antecedent_span["char_end"], selected)
            support["dependent_returned"] = _coverage(dependent_span["char_start"], dependent_span["char_end"], selected)
    trace["linked_selection"] = {
        "version": LINKED_SELECTION_VERSION, "parent_packer_version": trace["packer_version"],
        "initial_candidates": [dict(row) for row in candidates],
        "original_candidate_ranks": [{"chunk_id": chunk_id, "rank": ranks[chunk_id],
                                      "parent_id": by_id[chunk_id].parent_id} for chunk_id in distinct],
        "candidate_count": len(candidates), "distinct_candidate_count": len(distinct),
        "original_parent_priority": original_parent_order, "packing_parent_priority": parent_priority,
        "candidate_priority": [row["chunk_id"] for row in reordered],
        "groups": groups, "linked_pairs": linked, "rejected_links": rejected,
        "applied": bool(linked), "priority_changed": parent_priority != original_parent_order,
        "source_context_policy": context_diagnostics["policy"],
        "source_context_diagnostics": context_diagnostics,
        "max_parent_chars": MAX_PARENT_CHARS, "source_context_is_returned_evidence": False,
    }
    return selected, trace
