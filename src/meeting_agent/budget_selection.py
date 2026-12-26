"""Select candidate-supported parent sets under the existing character/slot caps.

No reference evidence or answer labels enter this module. Utility is the sum
of reciprocal-rank weights of fully retained candidate children. Full-parent
selection uses a Pareto-pruned integer-cost knapsack. Optional final cropping
uses exactly the existing parent packer's anchor-based crop, never arbitrary
oracle clipping. Higher utility does not imply semantic evidence completeness.
"""

from __future__ import annotations

from meeting_agent.evidence_packing import _validate
from meeting_agent.parent_context import _around_hit, pack_parent_context

VERSION = "rank-supported-parent-budget-v1"


def _frontier(groups, costs, values, capacity, slots, excluded=None):
    states = [{0: (0, ())}] + [{} for _ in range(slots)]
    for index in range(len(groups)):
        if index == excluded:
            continue
        for count in range(slots, 0, -1):
            for used, (utility, chosen) in list(states[count - 1].items()):
                cost = used + costs[index]
                if cost > capacity:
                    continue
                value = (utility + values[index], chosen + (index,))
                previous = states[count].get(cost)
                if previous is None or (-value[0], value[1]) < (-previous[0], previous[1]):
                    states[count][cost] = value
            # At equal returned-unit count, lower cost and no less utility
            # dominates future full-parent additions. Ties favor lower cost.
            best = -1
            keep = {}
            for cost, value in sorted(states[count].items()):
                if value[0] > best:
                    keep[cost] = value
                    best = value[0]
            states[count] = keep
    return [(value, cost, ids) for layer in states for cost, (value, ids) in layer.items()]


def pack_budget_selection(
    hierarchy, candidates, question, *, policy="budget_whole", top_k=6, max_chars=6000
):
    if policy not in {"budget_whole", "budget_crop"}:
        raise ValueError("unknown budget selection policy")
    if type(top_k) is not int or type(max_chars) is not int or min(top_k, max_chars) < 1:
        raise ValueError("positive integer limits required")
    by_id = _validate(hierarchy, candidates)
    parents = {p.chunk_id: p for p in hierarchy.parents}
    cursor = 0
    for p in hierarchy.parents:
        if p.char_start != cursor:
            raise ValueError("nonoverlapping complete parent partition required")
        cursor = p.char_end
    if cursor != len(hierarchy.transcript):
        raise ValueError("complete parent source required")
    groups, lookup, seen = [], {}, set()
    for row in candidates:
        key = row["chunk_id"]
        if key in seen:
            continue
        seen.add(key)
        child = by_id[key]
        parent = parents.get(child.parent_id)
        if (
            parent is None
            or not parent.char_start <= child.char_start < child.char_end <= parent.char_end
        ):
            raise ValueError("B0 containing-parent mapping required")
        if parent.chunk_id not in lookup:
            lookup[parent.chunk_id] = len(groups)
            groups.append({"parent": parent, "hits": []})
        # Original deduplicated candidate order is authoritative; supplied scores
        # and rank fields are never mutated or recomputed for initial retrieval.
        rank = len(seen)
        groups[lookup[parent.chunk_id]]["hits"].append((child, 1_000_000 // (60 + rank), row))
    costs = [len(g["parent"].text) for g in groups]
    values = [sum(weight for _, weight, _ in g["hits"]) for g in groups]
    frontier = _frontier(groups, costs, values, max_chars, top_k)

    def key(option):
        value, cost, ids, tail = option
        return (-value, cost, len(ids) + (tail is not None), ids, tail or (-1, -1))

    options = [(value, cost, ids, None) for value, cost, ids in frontier]
    best = min(options, key=key)
    crop_trials = 0
    if policy == "budget_crop":
        for index, group in enumerate(groups):
            prefixes = _frontier(groups, costs, values, max_chars, top_k - 1, excluded=index)
            for value, cost, ids in prefixes:
                remaining = max_chars - cost
                if not 0 < remaining < costs[index]:
                    continue
                for anchor_index, (child, _, _) in enumerate(group["hits"]):
                    crop = _around_hit(group["parent"], child, question, remaining)
                    crop_trials += 1
                    gain = sum(
                        weight
                        for hit, weight, _ in group["hits"]
                        if crop.char_start <= hit.char_start < hit.char_end <= crop.char_end
                    )
                    if not gain or not crop.text.strip():
                        continue
                    option = (value + gain, cost + len(crop.text), ids, (index, anchor_index))
                    if key(option) < key(best):
                        best = option
    value, _, ids, tail = best
    ordered = [dict(groups[index]["hits"][0][2]) for index in ids]
    if tail is not None:
        index, anchor_index = tail
        ordered.append(dict(groups[index]["hits"][anchor_index][2]))
    returned, trace = pack_parent_context(
        hierarchy, ordered, question, top_k=top_k, max_chars=max_chars
    )
    # Recompute objective from actual returned intervals, not proposed costs.
    retained = [
        child.chunk_id
        for group in groups
        for child, _, _ in group["hits"]
        if any(c.char_start <= child.char_start < child.char_end <= c.char_end for c in returned)
    ]
    actual = sum(
        weight
        for group in groups
        for child, weight, _ in group["hits"]
        if child.chunk_id in retained
    )
    if actual != value:
        raise ValueError("selection and actual packer utility differ")
    trace.update(
        {
            "packer_version": VERSION,
            "packing_policy": policy,
            "initial_candidate_ranks": candidates,
            "selection_utility": value,
            "utility_description": "sum floor(1000000/(60+initial_rank)) for fully retained unique children",
            "selected_anchor_order": ordered,
            "retained_candidate_ids": retained,
            "group_count": len(groups),
            "full_frontier_states": len(frontier),
            "crop_trials": crop_trials,
            "optimality": "exact full-parent additive utility"
            if policy == "budget_whole"
            else "full-parent Pareto prefixes plus one original-anchor crop; not a proof of global crop optimum",
            "groups": [
                {
                    "parent_id": g["parent"].chunk_id,
                    "char_start": g["parent"].char_start,
                    "char_end": g["parent"].char_end,
                    "cost": costs[i],
                    "utility": values[i],
                    "candidate_ids": [c.chunk_id for c, _, _ in g["hits"]],
                    "returned_complete": any(
                        c.char_start <= g["parent"].char_start < g["parent"].char_end <= c.char_end
                        for c in returned
                    ),
                }
                for i, g in enumerate(groups)
            ],
            "model_calls": 0,
        }
    )
    return returned, trace
