"""Opt-in B1 return-boundary repair and B2 direct dependency expansion.

Indexed B0 children and candidate scores stay unchanged. B1 may intersect a
child with two return views, supported by the existing topic parent packer.
B2 returns exact source units via the existing deduplication/cropping packer.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace

from meeting_agent.chunking import _chunk, _merge_segments
from meeting_agent.local_dependencies import VERSION, extract_dependencies
from meeting_agent.parent_context import pack_parent_context


def _graph(hierarchy, relations=None):
    identifiers = {c.meeting_id for c in hierarchy.children + hierarchy.parents}
    if len(identifiers) != 1:
        raise ValueError("one authoritative meeting required")
    mid = next(iter(identifiers))
    segments = _merge_segments([s for p in hierarchy.parents for s in p.segments])
    cursor = 0
    for p in hierarchy.parents:
        if p.char_start != cursor or p.text != hierarchy.transcript[p.char_start : p.char_end]:
            raise ValueError("complete authoritative B0 source partition required")
        cursor = p.char_end
    if cursor != len(hierarchy.transcript):
        raise ValueError("source partition incomplete")
    for c in hierarchy.children:
        if c.text != hierarchy.transcript[c.char_start : c.char_end]:
            raise ValueError("child source changed")
    units, extracted, diag = extract_dependencies(mid, hierarchy.transcript, segments)
    by_id = {u.unit_id: u for u in units}
    accepted, rejected = [], []
    for r in extracted if relations is None else relations:
        a, b = by_id.get(r.antecedent_id), by_id.get(r.dependent_id)
        if (
            r.meeting_id != mid
            or r.source_sha256 != diag["source_sha256"]
            or a is None
            or b is None
            or a.region != b.region
            or r.necessity != "required_interpretation"
            or r.confidence != "high_rule_match_not_human_verified"
            or r.relation_source != VERSION
        ):
            rejected.append(
                {"relation_id": r.relation_id, "reason": "invalid_or_out_of_scope_relation"}
            )
        else:
            accepted.append(r)
    return mid, segments, by_id, accepted, diag | {"rejected": rejected}


def protect_return_boundaries(hierarchy, *, enabled=False):
    if not enabled:
        return hierarchy, {"enabled": False}
    mid, segments, units, relations, diag = _graph(hierarchy)
    edges = [p.char_start for p in hierarchy.parents] + [len(hierarchy.transcript)]
    macro = {s["char_start"] for s in hierarchy.diagnostics.get("logical_region_spans", [])}
    required = [
        (
            min(units[r.antecedent_id].start, units[r.dependent_id].start),
            max(units[r.antecedent_id].end, units[r.dependent_id].end),
            r.relation_id,
        )
        for r in relations
    ]
    natural = sorted({u.start for u in units.values()} | {u.end for u in units.values()})

    def broken(edge):
        return [key for low, high, key in required if low < edge < high]

    changes, unclosed = [], []
    for i in range(1, len(edges) - 1):
        old = edges[i]
        links = broken(old)
        if not links:
            continue
        if old in macro:
            unclosed.append({"edge": old, "relations": links, "reason": "immutable_macro_boundary"})
            continue
        left, right = edges[i - 1], edges[i + 1]
        options = [
            e
            for e in natural
            if left < e < right
            and e - left <= 1500
            and right - e <= 1500
            and len(broken(e)) < len(links)
        ]
        if not options:
            unclosed.append(
                {"edge": old, "relations": links, "reason": "cannot_close_under_1500_cap"}
            )
            continue
        new = min(
            options,
            key=lambda e: (
                len(broken(e)),
                abs(e - left - 1000) + abs(right - e - 1000),
                abs(e - old),
                e,
            ),
        )
        edges[i] = new
        changes.append({"before": old, "after": new, "protected_relations": links})
    parents = []
    for i, (low, high) in enumerate(zip(edges, edges[1:], strict=False)):
        assert 0 < high - low <= 1500
        p = _chunk(mid, hierarchy.transcript, low, high, i, segments, "p")
        key = hashlib.sha256(f"b1-return-v1:{mid}:{low}:{high}".encode()).hexdigest()[:24]
        parents.append(
            p.model_copy(
                update={"chunk_id": "p_b1_" + key, "chunking_version": "dependency-return-v1"}
            )
        )
    # Preserve exact index children, including their B0 parent provenance.
    # Topic packer resolves by source intersection, not parent_id.
    diagnostics = {
        "enabled": True,
        "changed_boundaries": changes,
        "unclosed": unclosed,
        "required_relations": len(relations),
        "unresolved_cues": len(diag["unresolved"]),
        "internal_units_scanned": len(units),
        "natural_positions_considered": len(natural),
        "missed_boundary_policy": "all internal sentence units scanned; no new topic/return split without a diagnosed dependency; macro topics unchanged",
        "children_crossing_new_return_edges": sum(
            any(c.char_start < e < c.char_end for e in edges[1:-1]) for c in hierarchy.children
        ),
    }
    return replace(
        hierarchy, parents=parents, diagnostics=hierarchy.diagnostics | {"B1": diagnostics}
    ), diagnostics


def expand_dependency_returns(
    hierarchy,
    candidates,
    question,
    *,
    enabled=False,
    top_k=6,
    max_chars=6000,
    allowed_source_spans=None,
    relations=None,
):
    if not enabled:
        return pack_parent_context(
            hierarchy, candidates, question, top_k=top_k, max_chars=max_chars
        )
    mid, segments, units, links, graph = _graph(hierarchy, relations)
    by_id = {c.chunk_id: c for c in hierarchy.children}
    if any(row["chunk_id"] not in by_id for row in candidates):
        raise ValueError("candidate is outside authoritative scope")
    allowed = (
        allowed_source_spans
        if allowed_source_spans is not None
        else [(0, len(hierarchy.transcript))]
    )
    parents = list(hierarchy.parents)
    children = list(hierarchy.children)
    queue = []
    additions = []
    seen = set()
    for row in candidates:
        child = by_id[row["chunk_id"]]
        parent = next((p for p in hierarchy.parents if p.chunk_id == child.parent_id), None)
        if (
            parent is None
            or not parent.char_start <= child.char_start < child.char_end <= parent.char_end
        ):
            raise ValueError("B2 requires unchanged B0 child-parent mapping")
        for link in links:
            dependent, antecedent = units[link.dependent_id], units[link.antecedent_id]
            if not (dependent.start < child.char_end and child.char_start < dependent.end):
                continue
            if parent.char_start <= antecedent.start and antecedent.end <= parent.char_end:
                continue
            item = {
                "relation_id": link.relation_id,
                "relation_type": link.relation_type,
                "trigger_chunk_id": child.chunk_id,
                "source": "dependency_expansion",
                "source_spans": [{"char_start": antecedent.start, "char_end": antecedent.end}],
            }
            if not any(low <= antecedent.start < antecedent.end <= high for low, high in allowed):
                additions.append(item | {"status": "rejected_scope"})
                continue
            if antecedent.end - antecedent.start > 1500:
                additions.append(item | {"status": "rejected_oversize_unclosed"})
                continue
            if antecedent.unit_id in seen:
                additions.append(item | {"status": "deduplicated"})
                continue
            seen.add(antecedent.unit_id)
            p = _chunk(
                mid,
                hierarchy.transcript,
                antecedent.start,
                antecedent.end,
                len(parents),
                segments,
                "p",
            )
            p = p.model_copy(update={"chunk_id": "p_dep_" + antecedent.unit_id})
            c = p.model_copy(
                update={"chunk_id": "c_dep_" + antecedent.unit_id, "parent_id": p.chunk_id}
            )
            parents.append(p)
            children.append(c)
            # Direct antecedent before its trigger, no recursive expansion.
            queue.append({"chunk_id": c.chunk_id, "source": "dependency_expansion", "score": None})
            additions.append(item | {"status": "scheduled", "expansion_chunk_id": c.chunk_id})
        queue.append(dict(row))
    view = replace(
        hierarchy,
        parents=parents,
        children=children,
        config=replace(hierarchy.config, parent_strategy="window"),
    )
    returned, packing = pack_parent_context(view, queue, question, top_k=top_k, max_chars=max_chars)
    from meeting_agent.parent_context import _uncovered

    selected_expansion_ids = {
        s["anchor_chunk_id"]
        for s in packing["selected"]
        if s["anchor_chunk_id"].startswith("c_dep_")
    }
    for item in additions:
        low, high = item["source_spans"][0]["char_start"], item["source_spans"][0]["char_end"]
        item["fully_returned"] = not _uncovered(low, high, returned)
        if item["status"] == "scheduled":
            item["status"] = (
                "returned" if item["fully_returned"] else "budget_or_slots_rejected_or_partial"
            )
    # Report all triggered required links, including those initially in the same
    # B0 parent but possibly lost to final cropping.
    dependency_status = []
    for link in links:
        a, b = units[link.antecedent_id], units[link.dependent_id]
        if any(
            b.start < by_id[r["chunk_id"]].char_end and by_id[r["chunk_id"]].char_start < b.end
            for r in candidates
        ):
            dependency_status.append(
                {
                    "relation_id": link.relation_id,
                    "dependent_fully_returned": not _uncovered(b.start, b.end, returned),
                    "antecedent_fully_returned": not _uncovered(a.start, a.end, returned),
                }
            )
    for selected in packing["selected"]:
        selected["source"] = (
            "dependency_expansion"
            if selected["anchor_chunk_id"].startswith("c_dep_")
            else "initial_candidate"
        )
    packing["B2"] = {
        "enabled": True,
        "graph_version": VERSION,
        "expansions": additions,
        "expansion_returned_units": len(selected_expansion_ids),
        "expansion_returned_chars": sum(
            s["char_end"] - s["char_start"]
            for s in packing["selected"]
            if s["source"] == "dependency_expansion"
        ),
        "required_dependency_status": dependency_status,
        "unresolved_cue_count": len(graph["unresolved"]),
        "rejected_relations": graph["rejected"],
        "semantic_error_rate": None,
        "max_depth": 1,
        "initial_candidate_ranks": candidates,
        "model_calls": 0,
    }
    return returned, packing
