"""Source-only adjacency-pair reference alignment and child-context evaluation.

AMI adjacency labels describe support, objection, uncertainty, partial support
and elaboration. They are human discourse links, not a guarantee that every
referenced word is necessary for answering a question. These references belong
only in evaluation: never supply them to the segmentation/context algorithm.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from meeting_agent.ami_topics import _HREF, _NITE, _Source, align_ami_topics


def align_ami_dependencies(
    raw_root: Path, meeting_id: str, transcript: str, *, alignment_audit: dict | None = None,
) -> tuple[list[dict], dict]:
    """Project human source adjacency links onto verified source word intervals.

    Raw AMI identifiers (``ES2007d``) are required. Optional cached alignment is
    reverified, including every coordinate and source hash, before use; this
    deliberately trades a small XML reread for a verifiable evaluation input.
    Missing, ambiguous or unaligned endpoints are counted and excluded.
    """
    _, current = align_ami_topics(raw_root, meeting_id, transcript)
    if alignment_audit is not None:
        for key in ("meeting_id", "transcript_sha256", "raw_source_sha256",
                    "source_files_sha256", "word_alignments"):
            if alignment_audit.get(key) != current[key]:
                raise ValueError(f"stale or invalid AMI alignment audit: {key}")
    source = _Source(raw_root)
    acts_by_file: dict[str, set[str]] = {}
    for filename in current["source_files_sha256"]:
        if filename.startswith(f"dialogueActs/{meeting_id}.") and filename.endswith(".dialog-act.xml"):
            acts_by_file[Path(filename).name] = {
                element.get(f"{_NITE}id") for element in source.read(filename)
                if element.get(f"{_NITE}id")
            }
    ontology = source.read("ontologies/ap-types.xml")
    types = {element.get(f"{_NITE}id"): {
        "name": element.get("name"), "gloss": element.get("gloss")}
        for element in ontology.iter("ap-type") if element.get(f"{_NITE}id")}
    by_act: dict[str, list[dict]] = defaultdict(list)
    for word in current["word_alignments"]:
        by_act[word["dialogue_act_id"]].append({
            key: word[key] for key in ("char_start", "char_end", "word_id", "speaker",
                                       "timestamp_start", "timestamp_end")})

    def resolve(pointer) -> str:
        match = _HREF.fullmatch(pointer.get("href", ""))
        if match is None or match[3] is not None:
            raise ValueError("adjacency endpoint must reference one source dialogue act")
        filename, act_id = match[1], match[2]
        if filename not in acts_by_file or act_id not in acts_by_file[filename]:
            raise ValueError("adjacency endpoint outside known meeting dialogue acts")
        return act_id

    pairs = []
    skipped = []
    source_counts: Counter[str] = Counter()
    eligible_counts: Counter[str] = Counter()
    elements = list(source.read(f"dialogueActs/{meeting_id}.adjacency-pairs.xml"))
    id_counts = Counter(element.get(f"{_NITE}id") for element in elements)
    for element in elements:
        pair_id = element.get(f"{_NITE}id")
        pointers: dict[str, list] = defaultdict(list)
        for pointer in element.findall(f"{_NITE}pointer"):
            pointers[pointer.get("role", "")].append(pointer)
        type_id, type_name = None, "UNSPECIFIED"
        reason = None
        if not pair_id or id_counts[pair_id] > 1:
            reason = "ambiguous_pair_id"
        if len(pointers["type"]) > 1:
            reason = reason or "ambiguous_type"
        elif pointers["type"]:
            match = _HREF.fullmatch(pointers["type"][0].get("href", ""))
            if (match is None or match[1] != "ap-types.xml" or match[3]
                    or match[2] not in types):
                reason = reason or "invalid_type_reference"
            else:
                type_id = match[2]
                type_name = types[type_id]["name"] or type_id
        source_counts[type_name] += 1
        for role in ("source", "target"):
            if not pointers[role]:
                reason = reason or f"missing_{role}"
            elif len(pointers[role]) > 1:
                reason = reason or f"ambiguous_{role}"
        if reason:
            skipped.append({"pair_id": pair_id, "reason": reason, "type": type_name})
            continue
        try:
            source_id, target_id = resolve(pointers["source"][0]), resolve(pointers["target"][0])
        except ValueError as exc:
            skipped.append({"pair_id": pair_id, "reason": "invalid_endpoint_reference",
                            "type": type_name, "detail": str(exc)})
            continue
        if not by_act.get(source_id) or not by_act.get(target_id):
            skipped.append({"pair_id": pair_id, "reason": "unaligned_endpoint",
                            "type": type_name, "source_act_id": source_id,
                            "target_act_id": target_id})
            continue
        pairs.append({"pair_id": pair_id, "type": type_name, "type_id": type_id,
                      "source_act_id": source_id, "target_act_id": target_id,
                      "source_spans": by_act[source_id], "target_spans": by_act[target_id]})
        eligible_counts[type_name] += 1
    hashes = current["source_files_sha256"] | source.files
    hash_input = "\n".join(f"{path}:{digest}" for path, digest in sorted(hashes.items()))
    audit = {
        "version": "ami-source-dependencies-v1", "meeting_id": meeting_id,
        "transcript_sha256": current["transcript_sha256"],
        "raw_source_sha256": hashlib.sha256(hash_input.encode()).hexdigest(),
        "source_files_sha256": hashes, "ontology": types,
        "total_source_pairs": len(elements), "eligible_pairs": len(pairs),
        "skipped_pairs": len(skipped), "skipped_by_reason": dict(Counter(
            row["reason"] for row in skipped)), "skipped": skipped,
        "source_pairs_by_type": dict(source_counts), "eligible_pairs_by_type": dict(eligible_counts),
        "ambiguous_pairs": sum(row["reason"].startswith("ambiguous") for row in skipped),
        "alignment_method": current["alignment_method"],
        "exact_source_coordinate_verification": True,
        "reference_scope": "Human discourse adjacency links; scoring only, query independent; "
                           "not all antecedent words are necessarily required for an answer.",
    }
    return pairs, audit


def _intervals(spans) -> list[tuple[int, int]]:
    intervals = [(span["char_start"], span["char_end"])
                 if isinstance(span, dict) else (span.char_start, span.char_end)
                 for span in spans]
    if any(type(left) is not int or type(right) is not int for left, right in intervals):
        raise ValueError("dependency source coordinates must be integers")
    intervals.sort()
    merged = []
    for left, right in intervals:
        if left < 0 or right <= left:
            raise ValueError("invalid dependency source interval")
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    return merged


def _covered(reference, available) -> int:
    return sum(max(0, min(right, end) - max(left, start))
               for left, right in reference for start, end in available)


def _summary(rows: list[dict]) -> dict:
    denominator = len(rows)
    total_chars = sum(row["source_chars"] for row in rows)
    result: dict[str, Any] = {"target_child_observations": denominator}
    for arm in ("raw", "context"):
        counts = dict(Counter(row[arm] for row in rows))
        result[arm] = {key: counts.get(key, 0) for key in ("full", "partial", "none")}
        result[arm]["full_rate"] = counts.get("full", 0) / denominator if denominator else None
        result[arm]["source_char_recall"] = (sum(row[f"{arm}_covered_chars"] for row in rows)
                                              / total_chars if total_chars else None)
    parent_rows = [row for row in rows if row["split_parent"] is not None]
    split = sum(row["split_parent"] for row in parent_rows)
    result["parent_observations"] = len(parent_rows)
    result["split_parent_count"] = split
    result["split_parent_rate"] = split / len(parent_rows) if parent_rows else None
    result["newly_full_context"] = sum(row["raw"] != "full" and row["context"] == "full"
                                       for row in rows)
    return result


def measure_dependency_context(hierarchy, pairs: list[dict]) -> dict:
    """Score each target-overlapping child against its human-linked antecedent.

    Raw/context denominators are identical pair-child observations. ``full``
    requires every antecedent source-word character, ``partial`` some, ``none``
    zero; generated speaker prefixes and source whitespace do not enter recall.
    A split parent means the child's designated parent does not fully cover the
    antecedent. Multiple matching target children remain separate observations;
    pair-level any/all-child counts are also reported to expose fragmentation.
    """
    transcript = hierarchy.transcript
    parents = {parent.chunk_id: parent for parent in hierarchy.parents}
    for child in [*hierarchy.children, *hierarchy.parents]:
        if (child.char_start < 0 or child.char_end > len(transcript)
                or child.text != transcript[child.char_start:child.char_end]):
            raise ValueError("child body must be the exact source interval")
        if any(span.char_end > len(transcript) for span in child.search_context_spans):
            raise ValueError("search context exceeds transcript")
    rows = []
    unmatched = []
    pair_rows = []
    for pair in pairs:
        source, target = _intervals(pair["source_spans"]), _intervals(pair["target_spans"])
        if not source or not target or max(source[-1][1], target[-1][1]) > len(transcript):
            raise ValueError("dependency spans must be nonempty and inside transcript")
        source_chars = sum(right - left for left, right in source)
        children = [child for child in hierarchy.children if _covered(
            target, [(child.char_start, child.char_end)]) > 0]
        if not children:
            unmatched.append(pair["pair_id"])
            continue
        observations = []
        for child in children:
            raw = [(child.char_start, child.char_end)]
            context = _intervals([{"char_start": child.char_start, "char_end": child.char_end},
                                  *child.search_context_spans])
            parent = parents.get(child.parent_id)
            split_parent = None if parent is None else _covered(
                source, [(parent.char_start, parent.char_end)]) != source_chars
            row = {"pair_id": pair["pair_id"], "type": pair["type"],
                   "child_id": child.chunk_id, "source_chars": source_chars,
                   "split_parent": split_parent}
            for arm, available in (("raw", raw), ("context", context)):
                covered = _covered(source, available)
                row[f"{arm}_covered_chars"] = covered
                row[arm] = "full" if covered == source_chars else "partial" if covered else "none"
            rows.append(row)
            observations.append(row)
        pair_rows.append({"pair_id": pair["pair_id"], "target_child_count": len(children),
                          **{f"{arm}_{mode}_child_full": operation(row[arm] == "full"
                                                                  for row in observations)
                             for arm in ("raw", "context")
                             for mode, operation in (("any", any), ("all", all))}})
    return {"version": "ami-dependency-context-v1", "eligible_source_pairs": len(pairs),
            "matched_pairs": len(pair_rows), "unmatched_target_pairs": len(unmatched),
            "unmatched_target_pair_ids": unmatched, **_summary(rows),
            "by_type": {kind: _summary([row for row in rows if row["type"] == kind])
                        for kind in sorted({pair["type"] for pair in pairs})},
            "pair_level": {key: sum(row[key] for row in pair_rows)
                           for key in ("raw_any_child_full", "raw_all_child_full",
                                       "context_any_child_full", "context_all_child_full")},
            "pairs_with_multiple_target_children": sum(row["target_child_count"] > 1
                                                       for row in pair_rows),
            "observations": rows, "pair_observations": pair_rows,
            "interpretation": "Antecedent retention for human discourse links, not answer accuracy "
                              "or a complete test of semantic-unit quality."}
