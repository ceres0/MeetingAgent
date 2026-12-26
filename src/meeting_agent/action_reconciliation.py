"""Source identities and loss checks for a full-scan candidate ledger.

Only an identical, unambiguous source commitment with identical facts is folded
by code. Broader relationships are review groups, never a license to discard a
candidate. Model dispositions require a later semantic review of the complete
input ledger and its source evidence.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import defaultdict
from datetime import date

from meeting_agent.evidence_units import build_evidence_units

_VERBS = ("发送", "提交", "整理", "检查", "核对", "联系", "安排", "确认", "制作", "印制",
          "更新", "编写", "撰写", "发布", "记录", "完成", "采购", "测试", "修复", "测量",
          "复测", "安装", "清理", "验证", "审核", "准备", "通知", "上传", "下载", "搬运")
_VERB_RE = re.compile("|".join(_VERBS))
_STOP_OBJECT = re.compile(r"[，,。.!！?？;；：:\n\r（）()]|(?:必须|需要|最晚|截止|之前|之后|才能|不要|不再|并且|以及|然后|替代|改为|仍由|由|并|但|且|和|与|及)")
_FACT_FIELDS = ("owner", "owner_raw", "due_date", "due_raw", "due_date_derivation", "due_date_ambiguous", "semantic_status",
                "condition", "condition_status", "duplicate_resolution", "relation_type")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _facts(candidate):
    values = {key: candidate.get(key) for key in _FACT_FIELDS}
    values["semantic_status"] = candidate.get("semantic_status") or "confirmed"
    values["condition_status"] = candidate.get("condition_status") or "unknown"
    values["duplicate_resolution"] = candidate.get("duplicate_resolution") or "unresolved"
    values["due_date_ambiguous"] = bool(candidate.get("due_date_ambiguous", False))
    # Different provenance assessments must also survive for semantic review.
    values["support_assessments"] = {
        field: {key: support.get(key) for key in ("origin", "support", "raw_value", "derivation", "human_change_event_id")}
        for field, support in candidate.get("field_support", {}).items()
    }
    return values


def _verified_spans(candidate, evidence, source_revision):
    """Resolve exact source spans from server evidence, not model coordinates."""
    by_id = {item["chunk_id"]: item for item in evidence}
    spans = []
    for citation in candidate.get("citations", []):
        item = by_id.get(citation.get("chunk_id"))
        if item is None or item.get("source_revision") != source_revision:
            continue
        text, quote = item.get("text", ""), citation.get("quote", "")
        start = item.get("char_start")
        if not isinstance(start, int) or not quote or quote not in text:
            continue
        if any(citation.get(key) is not None and citation[key] != item.get(key)
               for key in ("source_revision", "workspace_id", "meeting_id")):
            continue
        offset = citation.get("char_start")
        if isinstance(offset, int) and start <= offset and text[offset - start:offset - start + len(quote)] == quote:
            positions = [offset - start]
        elif text.count(quote) == 1:
            positions = [text.index(quote)]
        else:
            # Repeated identical words with no reliable location are ambiguous.
            continue
        for position in positions:
            spans.append({"start": start + position, "end": start + position + len(quote), "text": quote,
                          "workspace_id": item.get("workspace_id"), "meeting_id": item.get("meeting_id")})
    return list({_digest(span): span for span in spans}.values())


def _phrases(text):
    """Conservative literal verb+object anchors; no semantic synonym matching."""
    phrases = []
    for match in _VERB_RE.finditer(text):
        tail = text[match.end():]
        tail = _STOP_OBJECT.split(tail, maxsplit=1)[0].strip()
        # Temporal clauses are not objects; remove only explicit trailing gates.
        tail = re.split(r"(?:在\s*\d|于\s*\d|后[，,]|前[，,])", tail, maxsplit=1)[0]
        tail = re.sub(r"(?:后|前)$", "", tail)
        if len(tail) < 2 or len(tail) > 40 or re.search(r"\d|[:：]", tail):
            continue
        if tail in _VERBS or any(verb in tail for verb in _VERBS):
            continue  # Two commitments in one clause cannot be one safe anchor.
        phrase = match.group() + tail
        phrases.append((match.start(), match.start() + len(phrase), phrase))
    return phrases


def source_identity(candidate, evidence, source_revision):
    """Return code-owned source identity; ambiguous anchors deliberately stay empty."""
    spans = _verified_spans(candidate, evidence, source_revision)
    raw = candidate.get("source_action_quote")
    anchors, source_quotes = [], []
    if isinstance(raw, str) and raw.strip():
        raw = raw.strip().strip("，,。.;；!！?？")
        for span in spans:
            if span["text"].count(raw) != 1:
                continue
            offset = span["start"] + span["text"].index(raw)
            source_quotes.append({"start": offset, "end": offset + len(raw), "text": raw})
            phrases = _phrases(raw)
            if len(phrases) == 1:
                left, right, phrase = phrases[0]
                anchors.append({"start": offset + left, "end": offset + right, "text": phrase,
                                "workspace_id": span["workspace_id"], "meeting_id": span["meeting_id"]})
    anchors = list({_digest(value): value for value in anchors}.values())
    source_quotes = list({_digest(value): value for value in source_quotes}.values())
    # Exactly one commitment occurrence is necessary for code-side deduplication.
    return {"source_revision": source_revision, "anchors": anchors if len(anchors) == 1 else [],
            "source_quotes": source_quotes, "citation_spans": spans, "facts": _facts(candidate)}


def _merge_citations(first, second):
    citations = {json.dumps(value, sort_keys=True, ensure_ascii=False): value
                 for value in [*first.get("citations", []), *second.get("citations", [])]}
    if len(citations) > 5:
        return None  # Do not silently drop citations to fit the Action schema.
    merged = copy.deepcopy(first)
    merged["citations"] = list(citations.values())
    for field, support in second.get("field_support", {}).items():
        target = merged.setdefault("field_support", {}).setdefault(field, copy.deepcopy(support))
        for key in ("supporting_evidence_ids", "contradicting_evidence_ids"):
            values = list(dict.fromkeys([*target.get(key, []), *support.get(key, [])]))
            if len(values) > 20:
                return None
            if values:
                target[key] = values
    for key in ("related_item_ids", "supersedes_item_ids"):
        merged[key] = list(dict.fromkeys([*first.get(key, []), *second.get(key, [])]))
        if len(merged[key]) > 30:
            return None
    return merged


def _exact_record_identity(item, identity):
    """Compatibility identity for repeated parsed records without an action quote.

    The same explicit ID and every parsed field must agree, all citations must
    resolve to immutable evidence, and the literal label must select one source
    occurrence. This does not infer aliases between differently named actions.
    """
    spans = identity["citation_spans"]
    if (not item.get("item_id") or not spans or len(spans) != len(item.get("citations", []))
            or item.get("source_action_quote")):
        return None
    title = item.get("title")
    if not isinstance(title, str) or not title:
        return None
    occurrences = set()
    for span in spans:
        for match in re.finditer(re.escape(title), span["text"]):
            occurrences.add((span["workspace_id"], span["meeting_id"], span["start"] + match.start(),
                             span["start"] + match.end()))
    if len(occurrences) != 1:
        return None
    return _digest({"record": item, "source_revision": identity["source_revision"],
                    "source_occurrence": sorted(occurrences, key=str)})


def normalize_scan_candidates(candidates, evidence, source_revision):
    """Assign stable source IDs, fold proven aliases, and expose all conflicts.

    A reused model ID may designate different actions. Such IDs are reported in
    ambiguous_ids instead of arbitrarily redirecting a relation to one action.
    """
    prepared, original_keys = [], defaultdict(set)
    for candidate in candidates:
        item = copy.deepcopy(candidate)
        identity = source_identity(item, evidence, source_revision)
        safe_anchor = identity["anchors"]
        fallback = {"source_quotes": identity["source_quotes"], "citation_spans": identity["citation_spans"],
                    "title": item.get("title"), "source_action_quote": item.get("source_action_quote")}
        key = {"source_revision": source_revision, "anchors": safe_anchor or fallback, "facts": identity["facts"]}
        fingerprint = _digest(key)
        prepared.append((item, identity, fingerprint))
        if item.get("item_id"):
            original_keys[item["item_id"]].add(fingerprint)
    collision_ids = {old for old, keys in original_keys.items() if len(keys) > 1}
    normalized, identities, originals, anchor_facts = {}, {}, defaultdict(set), defaultdict(list)
    exact, exact_records, occurrences = {}, {}, defaultdict(int)
    for item, identity, fingerprint in prepared:
        old_id = item.get("item_id")
        safe_anchor = identity["anchors"]
        ordinal = occurrences[fingerprint]
        occurrences[fingerprint] += 1
        record_identity = _exact_record_identity(item, identity)
        identifier = (exact.get(fingerprint) if safe_anchor
                      else exact_records.get(record_identity) if record_identity else None)
        if identifier is not None:
            # An unanchored occurrence is never folded merely because labels or
            # broad quotations coincide. Its identity still avoids ID collisions.
            merged = _merge_citations(normalized[identifier], item)
            if merged is not None:
                normalized[identifier] = merged
            else:
                identifier = None
        if identifier is None:
            # Keep stable explicit IDs for scripted ports and previous windows.
            # Reused model labels that designate different facts are not trusted.
            identifier = (old_id if old_id and old_id not in collision_ids and old_id not in normalized
                          else "sc_" + _digest([fingerprint, ordinal])[:32])
            normalized[identifier] = item
            if safe_anchor:
                exact.setdefault(fingerprint, identifier)
            elif record_identity:
                exact_records.setdefault(record_identity, identifier)
        normalized[identifier]["item_id"] = identifier
        identities[identifier] = source_identity(normalized[identifier], evidence, source_revision)
        if old_id:
            originals[old_id].add(identifier)
        originals[identifier].add(identifier)
        if safe_anchor:
            anchor_facts[_digest([source_revision, safe_anchor])].append(identifier)
    aliases = {old: next(iter(new)) for old, new in originals.items() if len(new) == 1}
    ambiguous = {old: sorted(new) for old, new in originals.items() if len(new) > 1}
    for item in normalized.values():
        for field in ("related_item_ids", "supersedes_item_ids"):
            item[field] = list(dict.fromkeys(aliases.get(old, old) for old in item.get(field, [])
                                            if aliases.get(old, old) != item["item_id"]))
    conflicts = []
    for ids in anchor_facts.values():
        ids = list(dict.fromkeys(ids))
        if len(ids) > 1:
            fields = [field for field in _FACT_FIELDS if len({_digest(identities[key]["facts"][field]) for key in ids}) > 1]
            if fields:
                conflicts.append({"candidate_ids": ids, "fields": fields})
    return {"candidates": list(normalized.values()), "aliases": aliases, "identities": identities,
            "conflicts": conflicts, "ambiguous_ids": ambiguous}


def _source_phrase_related(left, right, left_identity, right_identity):
    # Shared model prose is insufficient: the phrase must occur in both title
    # descriptions AND in each candidate's actually cited source.
    a, b = left.get("title", ""), right.get("title", "")
    left_source = "\n".join(span["text"] for span in (left_identity["anchors"] or left_identity["source_quotes"]))
    right_source = "\n".join(span["text"] for span in (right_identity["anchors"] or right_identity["source_quotes"]))
    for size in range(min(len(a), len(b), 32), 3, -1):
        for start in range(len(a) - size + 1):
            phrase = a[start:start + size]
            if phrase not in b or phrase not in left_source or phrase not in right_source:
                continue
            if re.search(r"\d|[:：]|\s", phrase):
                continue
            remainder = _VERB_RE.sub("", phrase)
            if len(remainder) >= 2 and remainder not in {"负责", "完成", "需要", "确认", "之前", "之后", "工作", "任务"}:
                return True
    return False


def group_scan_candidates(candidates, evidence=None, source_revision=None):
    """Broader source-grounded review groups; this function never deletes items."""
    evidence = evidence or []
    identities = [source_identity(item, evidence, source_revision) for item in candidates]
    parent = list(range(len(candidates)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i, left in enumerate(candidates):
        for j in range(i):
            right = candidates[j]
            related = (right.get("item_id") in [*left.get("related_item_ids", []), *left.get("supersedes_item_ids", [])]
                       or left.get("item_id") in [*right.get("related_item_ids", []), *right.get("supersedes_item_ids", [])])
            # Only action-quote intervals, never arbitrary long citation overlap.
            overlap = any(a["start"] < b["end"] and b["start"] < a["end"]
                          for a in identities[i]["source_quotes"] for b in identities[j]["source_quotes"])
            equal_title = left.get("title") == right.get("title")
            if related or overlap or equal_title or _source_phrase_related(left, right, identities[i], identities[j]):
                parent[root(i)] = root(j)
    grouped = defaultdict(list)
    for index, candidate in enumerate(candidates):
        grouped[root(index)].append(candidate)
    return list(grouped.values())


def _incompatible_commitment_fields(first, second):
    """Only mechanically incompatible concrete facts block a proposed merge.

    Normalization intentionally compares the full record; semantic reconciliation
    has a different job. Raw wording, provenance assessments and unknown-to-known
    completion must reach the mandatory review with both original candidates.
    """
    conflicts = []
    owners = [value.get("owner") for value in (first, second)]
    if all(isinstance(owner, str) and owner.strip() for owner in owners):
        if owners[0].strip() != owners[1].strip():
            conflicts.append("owner")
    dates = []
    for facts in (first, second):
        value = facts.get("due_date")
        try:
            parsed = date.fromisoformat(value) if isinstance(value, str) else None
        except ValueError:
            parsed = None
        # Do not turn ambiguous or relative raw strings into a concrete conflict.
        dates.append(parsed if parsed and parsed.isoformat() == value else None)
    if all(value is not None for value in dates) and dates[0] != dates[1]:
        conflicts.append("due_date")
    states = {first.get("condition_status"), second.get("condition_status")}
    if "unmet" in states and states & {"fulfilled", "waived_by_human"}:
        conflicts.append("condition_status")
    semantics = {first.get("semantic_status"), second.get("semantic_status")}
    if semantics & {"cancelled", "superseded"} and semantics & {"confirmed", "conditional"}:
        conflicts.append("semantic_status")
    return conflicts


def validate_coalesced_actions(actions, candidates, evidence, source_revision, aliases=None,
                               dispositions=None, evidence_units=None):
    """Check ledger accounting and clear identity contradictions, not semantics.

    A successful return still requires semantic review of candidates,
    dispositions and evidence. No keyword heuristic can prove a cancellation,
    changed owner, or a claimed same-task relationship.
    """
    aliases = aliases or {}
    by_id = {item.get("item_id"): item for item in candidates}
    output = {item.get("item_id"): item for item in actions}
    errors, missing = [], []
    if None in by_id or len(by_id) != len(candidates):
        errors.append("candidate_identity_invalid")
    if None in output or len(output) != len(actions):
        errors.append("output_identity_invalid")
    if set(output) - set(by_id):
        errors.append("output_identity_not_in_candidates")
    identities = {key: source_identity(value, evidence, source_revision) for key, value in by_id.items()}
    if dispositions is None:
        for identifier in by_id:
            if identifier in output:
                continue
            target = aliases.get(identifier)
            first, second = identities[identifier], identities.get(target, {})
            if (target not in output or not first["anchors"] or first["anchors"] != second.get("anchors")
                    or first["facts"] != second.get("facts")):
                missing.append(identifier)
        if missing:
            errors.append("unexplained_candidate_loss")
        return {"actions": actions, "errors": errors, "unexplained_candidate_ids": missing}
    if not isinstance(dispositions, list):
        return {"actions": actions, "errors": [*errors, "dispositions_invalid"],
                "unexplained_candidate_ids": list(by_id)}
    units = build_evidence_units(evidence, max_unit_chars=400) if evidence_units is None else evidence_units
    allowed_evidence = {item["unit_id"] for item in units}
    seen, represented = set(), set()
    for record in dispositions:
        if not isinstance(record, dict):
            errors.append("disposition_invalid")
            continue
        identifier, disposition, target = record.get("candidate_id"), record.get("disposition"), record.get("target_item_id")
        if identifier not in by_id or identifier in seen:
            errors.append("disposition_candidate_unknown_or_repeated")
            continue
        seen.add(identifier)
        cited = record.get("evidence_ids")
        if (not isinstance(cited, list) or not cited or any(not isinstance(ref, str) or ref not in allowed_evidence for ref in cited)
                or not isinstance(record.get("reason"), str) or not record["reason"].strip()):
            errors.append("disposition_evidence_or_reason_invalid")
        if disposition == "retained":
            if target != identifier or target not in output:
                errors.append("retained_target_invalid")
            else:
                represented.add(target)
        elif disposition in {"merged", "superseded"}:
            if target not in output or target not in by_id or target == identifier or identifier in output:
                errors.append("merged_target_invalid")
                continue
            represented.add(target)
            first, second = identities[identifier], identities[target]
            first_anchors, second_anchors = first["anchors"], second["anchors"]
            if disposition == "merged" and first_anchors and second_anchors:
                first_object = _VERB_RE.sub("", first_anchors[0]["text"], count=1)
                second_object = _VERB_RE.sub("", second_anchors[0]["text"], count=1)
                if first_object not in second_object and second_object not in first_object:
                    errors.append("merged_distinct_source_actions")
                if first_anchors == second_anchors and _incompatible_commitment_fields(first["facts"], second["facts"]):
                    errors.append("merged_conflicting_commitment_facts")
        elif disposition in {"cancelled", "not_action"}:
            if target is not None or identifier in output:
                errors.append("discard_target_invalid")
        else:
            errors.append("disposition_kind_invalid")
    missing = [identifier for identifier in by_id if identifier not in seen]
    if missing:
        errors.append("unexplained_candidate_loss")
    if set(output) - represented:
        errors.append("output_not_accounted_for")
    return {"actions": actions, "errors": list(dict.fromkeys(errors)), "unexplained_candidate_ids": missing}
