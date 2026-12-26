"""Regression contracts for selecting evidence to review within long timed meetings."""

import pytest

from meeting_agent.studio import timed_evidence as clock
from meeting_agent.studio.evidence import EvidenceIndex
from meeting_agent.studio.minutes import answer
from scripts.public_eval.recording_qa import hit_metrics, union_coverage

Q = "What did we discuss about battery replacement cost?"


def recording():
    turns = [
        {
            "id": f"t{i}",
            "start": 5 * i,
            "end": 5 * i + 3,
            "part": 0,
            "speaker": None,
            "text": "Yes, so let us move on.",
        }
        for i in range(102)
    ]
    for i in (5, 6, 7, 8, 9, 45, 46, 73, 74, 99, 100):
        turns[i]["text"] = "Battery replacement cost."
    return turns


def test_timed_lookup_spreads_additional_matches_without_expanding_the_list():
    turns = recording()
    index = EvidenceIndex(turns)
    old, enough, _ = index.lookup(Q, 100)
    default, accepted, _ = index.lookup(Q, 100, use_clock=True)
    assert default == old
    new = index.other_times
    assert index.other_times and accepted and enough
    assert new[0] == old[0] == turns[7]
    assert all(t["start"] < 60 for t in old[:5])
    assert [t["start"] for t in new[:4]] == [35, 225, 365, 495]
    assert sorted(t["id"] for t in new) == sorted(t["id"] for t in old)
    assert len(new) == len({t["id"] for t in new}) == 11
    assert index.lookup(Q, 1, use_clock=True)[0] == [old[0]]
    assert index.lookup(Q, 100)[0] == old
    assert not index.other_times


def test_excerpts_mark_time_weighting_and_preserve_cautious_check():
    doc = {"turns": recording()}
    minutes = {"actions": []}
    normal = answer(doc, Q, minutes)
    cautious = answer(doc, Q, minutes, strict=True)
    assert normal["other_times"] and normal["intent"] == "excerpts"
    assert not cautious.get("other_times")
    assert normal["items"][0] == cautious["items"][0]
    assert normal["items"] == cautious["items"]
    assert normal["other_times"][1]["refs"] == ["t45"]
    assert cautious["items"][1]["refs"] == ["t6"]
    assert not answer(doc, "What is the expected assembly date?", minutes)["items"]


@pytest.mark.parametrize(
    "q",
    [
        "Nora, why battery replacement cost?",
        "What about battery replacement cost in 2030?",
        "What about " + '"battery replacement"' + " cost?",
        "battery replacement cost",
        "关于 battery replacement cost 的讨论？",
        "What about the packaging?",
    ],
)
def test_precise_speaker_date_literal_mixed_language_and_misses_are_unchanged(q):
    turns = recording()
    turns[2]["speaker"] = "Nora"
    index = EvidenceIndex(turns)
    assert index.lookup(q) == index.lookup(q, use_clock=True)
    assert not index.other_times


@pytest.mark.parametrize("kind", ["short", "missing", "inverted", "empty", "backwards"])
def test_incomplete_clocks_keep_original_order(kind):
    turns = recording()
    if kind == "short":
        turns = turns[:79]
    elif kind == "missing":
        del turns[1]["end"]
    elif kind == "backwards":
        turns[4]["start"] = 9
    else:
        turns[2]["end"] = turns[2]["start"] - int(kind == "inverted")
    assert not clock.eligible(turns, Q)
    index = EvidenceIndex(turns)
    assert index.lookup(Q) == index.lookup(Q, use_clock=True)
    assert not index.other_times


def test_time_support_does_not_cross_a_gap_or_change_of_recording():
    turns = recording()
    assert {n for n, _ in clock.neighbors(turns, 5)} == set(range(1, 10))
    turns[5]["end"] = 25.1
    turns[2]["part"] = 1
    assert {n for n, _ in clock.neighbors(turns, 5)} == {3, 4, 5}
    turns[6]["start"] = 25.05
    assert 6 in dict(clock.neighbors(turns, 5))


def test_equal_positions_across_two_files_are_not_one_occurrence():
    turns = recording()
    for t in turns[43:]:
        t.update(part=1, start=t["start"] - 200, end=t["end"] - 200)
    assert clock.eligible(turns, Q)
    index = EvidenceIndex(turns)
    index.lookup(Q, use_clock=True)
    new = index.other_times
    assert {v["part"] for v in new[:2]} == {0, 1}
    assert abs(new[0]["start"] - new[1]["start"]) < clock.SEPARATION


def test_question_scoring_counts_intervals_once_without_granting_a_sixth_try():
    refs = [(2, 5), (4, 10), None]
    assert union_coverage(refs, 20) == 0.4
    missing = hit_metrics([0, 1, 12, 14, 17, 4], refs, 20)
    assert missing["hit5"] == missing["span_hit"] == missing["rr5"] == 0
    assert missing["references"] == 5 and missing["spans"] == 3
    matched = hit_metrics([0, 4], refs, 20)
    assert matched["hit1"] == 0 and matched["hit5"] == 1
    assert matched["rr5"] == 0.5 and matched["span_hit"] == 2
    assert hit_metrics([], refs, 20)["no_refs"] == 1


def test_no_switch_when_all_alternates_repeat_the_same_time():
    doc = {"turns": recording()}
    for t in doc["turns"]:
        t.update(start=t["start"] / 20, end=t["end"] / 20)
    assert "other_times" not in answer(doc, Q, {"actions": []})


def test_new_time_is_measured_against_every_displayed_lead():
    turns = recording()
    assert not clock.distinct(turns, [5, 45], [5, 9, 46])
    assert clock.distinct(turns, [5, 45], [5, 9, 73])
    assert not clock.eligible(turns, "Cost in ２０２０?")


def test_cluster_interval_resamples_meetings_and_keeps_all_zero_differences():
    from scripts.public_eval.timed_report import band

    assert band([1, -1], [2, 2]) == [-50.0, 50.0]
    assert band([0] * 9, [6, 6, 3, 6, 4, 6, 6, 6, 6]) == [0, 0]
    assert band([1, 1], [5, 10]) == [10, 20]
