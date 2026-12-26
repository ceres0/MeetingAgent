"""Conservative scan identity and complete, source-grounded reconciliation ledgers."""

from copy import deepcopy

import pytest

from meeting_agent.action_reconciliation import (
    normalize_scan_candidates,
    validate_coalesced_actions,
)
from meeting_agent.evidence_units import build_evidence_units
from meeting_agent.full_scan import candidate_groups

REVISION = "generic-source-revision-1"


def source(*lines):
    evidence, offset = [], 0
    for index, line in enumerate(lines):
        text = line + ("\n" if index < len(lines) - 1 else "")
        evidence.append({
            "chunk_id": f"generic-chunk-{index}", "meeting_id": "generic-meeting",
            "workspace_id": "local", "source_revision": REVISION, "ordinal": index,
            "text": text, "char_start": offset, "char_end": offset + len(text),
            "line_start": index + 1, "line_end": index + 1,
        })
        offset += len(text)
    return evidence, build_evidence_units(evidence, max_unit_chars=400)


def action(unit, *, item_id="generated-action", phrase="检查东侧出口标识", title=None, **facts):
    citation = {key: value for key, value in unit.items() if key != "unit_id"}
    citation["evidence_id"] = unit["unit_id"]
    return {
        "item_id": item_id, "title": title or phrase, "source_action_quote": phrase,
        "owner": "小陈", "due_date": "2026-10-16", "condition": None,
        "condition_status": "unknown", "semantic_status": "confirmed",
        "citations": [citation], "related_item_ids": [], "supersedes_item_ids": [],
        "field_support": {}, **facts,
    }


def ledger(candidate, target, units, *, disposition="retained", reason="原文对应同一项工作"):
    return {
        "candidate_id": candidate["item_id"], "disposition": disposition,
        "target_item_id": target["item_id"],
        "evidence_ids": [unit["unit_id"] for unit in units], "reason": reason,
    }


def validate(outputs, candidates, evidence, units, **kwargs):
    return validate_coalesced_actions(
        outputs, candidates, evidence, REVISION, evidence_units=units, **kwargs,
    )


def test_same_source_action_and_facts_normalize_to_stable_identity_without_mutation():
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    candidates = [action(units[0], item_id="window-a"),
                  action(units[0], item_id="window-b", title="东侧出口标识检查")]
    original = deepcopy(candidates)
    normalized = normalize_scan_candidates(candidates, evidence, REVISION)
    repeated = normalize_scan_candidates(list(reversed(candidates)), evidence, REVISION)
    assert len(normalized["candidates"]) == 1
    identity = normalized["candidates"][0]["item_id"]
    assert identity == "window-a"
    repeated_identity = repeated["candidates"][0]["item_id"]
    assert repeated_identity == "window-b"
    assert repeated["identities"][repeated_identity] == normalized["identities"][identity]
    assert normalize_scan_candidates(normalized["candidates"], evidence, REVISION)["candidates"][0]["item_id"] == identity
    assert normalized["aliases"]["window-a"] == normalized["aliases"]["window-b"] == identity
    assert normalized["conflicts"] == []
    assert candidates == original


@pytest.mark.parametrize("difference", [
    {"owner": "小周"}, {"due_date": "2026-10-17"},
    {"semantic_status": "cancelled"}, {"condition": "安全负责人确认后", "condition_status": "unmet"},
])
def test_same_anchor_with_conflicting_facts_is_not_deduplicated(difference):
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    candidates = [action(units[0], item_id="first"), action(units[0], item_id="second", **difference)]
    normalized = normalize_scan_candidates(candidates, evidence, REVISION)
    assert len(normalized["candidates"]) == 2
    assert len({candidate["item_id"] for candidate in normalized["candidates"]}) == 2
    assert normalized["conflicts"]


def test_repeated_source_occurrences_and_generated_id_collisions_remain_distinct():
    evidence, units = source(
        "小陈：我在 2026-10-16 检查东侧出口标识。",
        "小陈：我在 2026-10-16 检查东侧出口标识。",
    )
    candidates = [action(unit, item_id="reused-model-id") for unit in units]
    normalized = normalize_scan_candidates(candidates, evidence, REVISION)
    assert len(normalized["candidates"]) == 2
    assert len({candidate["item_id"] for candidate in normalized["candidates"]}) == 2
    assert all(candidate["item_id"].startswith("sc_") for candidate in normalized["candidates"])
    assert "reused-model-id" in normalized["ambiguous_ids"]
    assert {candidate["citations"][0]["char_start"] for candidate in normalized["candidates"]} == {
        unit["char_start"] for unit in units
    }


def test_two_actions_in_one_source_sentence_are_not_collapsed_or_grouped_by_verb():
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识并检查灭火器压力。")
    east = action(units[0], item_id="east")
    extinguisher = action(units[0], item_id="extinguisher", phrase="检查灭火器压力")
    normalized = normalize_scan_candidates([east, extinguisher], evidence, REVISION)
    assert len(normalized["candidates"]) == 2
    groups = candidate_groups([east, extinguisher], evidence, REVISION)
    assert sorted(len(group) for group in groups) == [1, 1]


def test_rewritten_labels_for_the_same_source_action_and_explicit_relations_group():
    evidence, units = source(
        "小陈：我在 2026-10-16 检查东侧出口标识。",
        "小周：随后确认入口导向牌的位置。",
    )
    first = action(units[0], item_id="first", title="核验东侧出口的标识")
    rewritten = action(units[0], item_id="rewrite", title="东侧出口标识检查")
    related = action(units[1], item_id="related", phrase="确认入口导向牌的位置",
                     related_item_ids=["rewrite"], owner="小周")
    groups = candidate_groups([first, rewritten, related], evidence, REVISION)
    assert len(groups) == 1
    assert {candidate["item_id"] for candidate in groups[0]} == {"first", "rewrite", "related"}


def test_no_ledger_requires_every_candidate_even_when_output_claims_related_ids():
    evidence, units = source(
        "小陈：我在 2026-10-16 检查东侧出口标识。",
        "小陈：我在 2026-10-16 检查西侧出口标识。",
    )
    candidates = [action(units[0], item_id="east"),
                  action(units[1], item_id="west", phrase="检查西侧出口标识")]
    complete = validate(candidates, candidates, evidence, units)
    assert complete["errors"] == [] and complete["unexplained_candidate_ids"] == []
    incomplete = validate([{**candidates[0], "related_item_ids": ["west"]}], candidates, evidence, units)
    assert incomplete["errors"]
    assert incomplete["unexplained_candidate_ids"] == ["west"]
    forged_alias = validate([candidates[0]], candidates, evidence, units, aliases={"west": "east"})
    assert forged_alias["errors"]
    assert "west" in forged_alias["unexplained_candidate_ids"]


@pytest.mark.parametrize("confirmation_phrase", ["检查东侧出口标识", "核对东侧出口标识"])
def test_complete_grounded_ledger_allows_plausible_same_action_merge_for_semantic_review(confirmation_phrase):
    evidence, units = source(
        "小陈：我在 2026-10-16 检查东侧出口标识。",
        f"主持人：确认{confirmation_phrase}这项工作，负责人仍是小陈，截止 2026-10-16。",
    )
    first = action(units[0], item_id="initial")
    confirmation = action(units[1], item_id="confirmation", phrase=confirmation_phrase, title="核对东侧出口标识")
    output = {**first, "citations": first["citations"] + confirmation["citations"]}
    dispositions = [ledger(first, output, units[:1]),
                    ledger(confirmation, output, units[1:], disposition="merged")]
    result = validate([output], [first, confirmation], evidence, units, dispositions=dispositions)
    assert result["errors"] == []
    assert result["unexplained_candidate_ids"] == []
    assert [item["item_id"] for item in result["actions"]] == ["initial"]


@pytest.mark.parametrize("problem", ["missing_candidate", "duplicate_candidate", "unknown_candidate", "unknown_target", "unknown_unit", "invented_output_target"])
def test_ledger_cannot_invent_or_omit_candidate_target_or_evidence_references(problem):
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    candidate = action(units[0], item_id="actual")
    output = candidate
    dispositions = [ledger(candidate, candidate, units)]
    if problem == "missing_candidate":
        dispositions.clear()
    elif problem == "duplicate_candidate":
        dispositions.append(deepcopy(dispositions[0]))
    elif problem == "unknown_candidate":
        dispositions[0]["candidate_id"] = "invented-candidate"
    elif problem == "unknown_target":
        dispositions[0]["target_item_id"] = "invented-target"
    elif problem == "invented_output_target":
        output = {**candidate, "item_id": "invented-output"}
        dispositions[0].update(disposition="merged", target_item_id="invented-output")
    else:
        dispositions[0]["evidence_ids"] = ["eu_not_in_supplied_registry"]
    result = validate([output], [candidate], evidence, units, dispositions=dispositions)
    assert result["errors"]


@pytest.mark.parametrize("different_fact", [
    {"owner": "小周"}, {"due_date": "2026-10-17"}, {"semantic_status": "cancelled"},
])
def test_ledger_cannot_merge_conflicting_facts_at_the_same_exact_action_anchor(different_fact):
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    first = action(units[0], item_id="first")
    conflicting = action(units[0], item_id="conflicting-fact", **different_fact)
    dispositions = [ledger(first, first, units), ledger(conflicting, first, units, disposition="merged")]
    result = validate([first], [first, conflicting], evidence, units, dispositions=dispositions)
    assert result["errors"]


def test_equivalent_normalized_date_with_different_raw_and_support_reaches_semantic_review():
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识，也就是本周五完成检查。")
    first = action(units[0], item_id="explicit-date", due_raw="2026-10-16", owner_raw="小陈",
                   due_date_derivation="会议原文直接日期", field_support={"due_date": {
                       "origin": "meeting_explicit", "support": "supported", "raw_value": "2026-10-16",
                       "supporting_evidence_ids": [units[0]["unit_id"]],
                   }})
    other = action(units[0], item_id="relative-date", due_raw="本周五", owner_raw="我",
                   due_date_derivation="原文给出本周五对应的2026-10-16", field_support={"due_date": {
                       "origin": "meeting_inferred", "support": "insufficient", "raw_value": "本周五",
                       "derivation": "需结合会议日期复核", "supporting_evidence_ids": [units[0]["unit_id"]],
                   }})
    normalized = normalize_scan_candidates([first, other], evidence, REVISION)
    assert len(normalized["candidates"]) == 2  # Code alone cannot erase the different assessment.
    dispositions = [ledger(first, first, units), ledger(other, first, units, disposition="merged")]
    result = validate([first], [first, other], evidence, units, dispositions=dispositions)
    assert result["errors"] == []  # Only eligible for review, not proof that merging is correct.


def test_unknown_to_grounded_values_may_reach_semantic_review_without_hard_conflict():
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    first = action(units[0], item_id="grounded")
    incomplete = action(units[0], item_id="incomplete", owner=None, due_date=None, due_date_ambiguous=True)
    dispositions = [ledger(first, first, units), ledger(incomplete, first, units, disposition="merged")]
    assert validate([first], [first, incomplete], evidence, units, dispositions=dispositions)["errors"] == []


@pytest.mark.parametrize("resolved", ["fulfilled", "waived_by_human"])
def test_merge_cannot_hide_an_explicit_condition_execution_conflict(resolved):
    evidence, units = source("小陈：安全评审之后检查东侧出口标识，目前评审未通过。")
    first = action(units[0], item_id="unmet", condition="安全评审通过", condition_status="unmet")
    other = action(units[0], item_id="resolved", condition="安全评审通过", condition_status=resolved)
    dispositions = [ledger(first, first, units), ledger(other, first, units, disposition="merged")]
    assert "merged_conflicting_commitment_facts" in validate(
        [first], [first, other], evidence, units, dispositions=dispositions,
    )["errors"]


def test_ledger_cannot_merge_distinct_action_objects_even_inside_the_same_quote():
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识并检查西侧出口标识。")
    first = action(units[0], item_id="east")
    other = action(units[0], item_id="west", phrase="检查西侧出口标识")
    dispositions = [ledger(first, first, units), ledger(other, first, units, disposition="merged")]
    result = validate([first], [first, other], evidence, units, dispositions=dispositions)
    assert result["errors"]


def test_multi_action_source_quote_is_not_an_atomic_deduplication_identity():
    phrase = "检查东侧出口标识和检查西侧出口标识"
    evidence, units = source(f"小陈：我在 2026-10-16 {phrase}。")
    candidates = [action(units[0], item_id="east", phrase=phrase, title="检查东侧出口标识"),
                  action(units[0], item_id="west", phrase=phrase, title="检查西侧出口标识")]
    normalized = normalize_scan_candidates(candidates, evidence, REVISION)
    assert {candidate["item_id"] for candidate in normalized["candidates"]} == {"east", "west"}
    assert all(not identity["anchors"] for identity in normalized["identities"].values())
    repeated = normalize_scan_candidates(normalized["candidates"], evidence, REVISION)
    assert [candidate["item_id"] for candidate in repeated["candidates"]] == [
        candidate["item_id"] for candidate in normalized["candidates"]
    ]


def test_identical_parsed_record_without_action_quote_is_idempotent_across_windows():
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    candidate = action(units[0], item_id="stable-legacy-id", source_action_quote=None)
    original = deepcopy(candidate)
    first = normalize_scan_candidates([candidate, deepcopy(candidate)], evidence, REVISION)
    assert len(first["candidates"]) == 1
    assert first["candidates"][0]["item_id"] == "stable-legacy-id"
    second = normalize_scan_candidates([*first["candidates"], deepcopy(candidate)], evidence, REVISION)
    assert second["candidates"] == first["candidates"]
    assert candidate == original


@pytest.mark.parametrize("change", [
    {"item_id": "independently-labelled-occurrence"},
    {"owner": "小周"},
    {"field_support": {"owner": {"origin": "meeting_explicit", "support": "contradicted"}}},
])
def test_unquoted_record_dedup_requires_identical_identity_and_every_field(change):
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    first = action(units[0], source_action_quote=None)
    second = {**deepcopy(first), **change}
    result = normalize_scan_candidates([first, second], evidence, REVISION)
    assert len(result["candidates"]) == 2


def test_unquoted_record_with_ambiguous_repeated_source_action_remains_distinct():
    evidence, units = source("小陈：上午检查东侧出口标识，下午再检查东侧出口标识。")
    candidate = action(units[0], source_action_quote=None)
    result = normalize_scan_candidates([candidate, deepcopy(candidate)], evidence, REVISION)
    assert len(result["candidates"]) == 2


def test_unquoted_record_cannot_deduplicate_using_unverified_evidence():
    evidence, units = source("小陈：我在 2026-10-16 检查东侧出口标识。")
    candidate = action(units[0], source_action_quote=None)
    candidate["citations"][0]["source_revision"] = "forged-revision"
    result = normalize_scan_candidates([candidate, deepcopy(candidate)], evidence, REVISION)
    assert len(result["candidates"]) == 2
