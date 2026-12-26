"""Small invariants whose counters/hashes guard the integrated paths."""

from copy import deepcopy

from test_refactor_semantics import fixture

from meeting_agent.full_scan import coverage, fingerprint, plan_windows


def test_coverage_uses_core_union_not_overlapping_context_lengths():
    """AT-006 L1: FX08 coverage counts union of successful cores, includes valid empty-action windows, never overlap twice."""
    source = fixture("FX08")["source_text"]
    windows = plan_windows(source, fingerprint(source), core_chars=800, overlap_chars=120)
    assert len(windows) >= 8
    assert sum(window["context_end"] - window["context_start"] for window in windows) > len(source)
    assert coverage(windows, len(source))["coverage_ratio"] == 0
    extracted = [{**window, "status": "extracted", "result": {"actions": []}} for window in windows]
    assert coverage(extracted, len(source))["coverage_ratio"] == 1
    assert coverage(extracted, len(source))["scan_complete"] is True
    duplicated = [*extracted, deepcopy(extracted[3])]
    assert coverage(duplicated, len(source))["processed_chars"] == len(source)
    failed = deepcopy(extracted)
    failed[3]["status"] = "failed"
    missing = failed[3]["core_end"] - failed[3]["core_start"]
    assert coverage(failed, len(source))["processed_chars"] == len(source) - missing
    assert coverage(failed, len(source))["scan_complete"] is False


def test_source_or_assembly_change_invalidates_stage_and_window_identity():
    """AT-015 L1: same question with changed source/prompt/assembly config never has the same cache input fingerprint."""
    source = fixture("FX05")["source_text"]
    request = {"question": "整理行动项", "source_revision": fingerprint(source),
               "prompt_version": "version-1", "assembly": {"max_chars": 6000}}
    original = fingerprint(request)
    assert fingerprint(deepcopy(request)) == original
    for change in ({"source_revision": fingerprint(source + "\n追加原文")},
                   {"prompt_version": "version-2"}, {"assembly": {"max_chars": 5999}}):
        assert fingerprint(request | change) != original
    before = plan_windows(source, request["source_revision"], core_chars=40, overlap_chars=12)
    after = plan_windows(source, fingerprint(source + "\n追加原文"), core_chars=40, overlap_chars=12)
    assert set(window["window_id"] for window in before).isdisjoint(window["window_id"] for window in after)
