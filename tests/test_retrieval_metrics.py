"""MRR item relevance is not prefix-union completion; budget-free recall is explicit."""

import pytest

from meeting_agent.retrieval_metrics import aggregate, merge_spans, ranked_metrics


def test_partial_items_can_complete_recall_without_any_relevant_full_item():
    m = ranked_metrics([(0, 10)], [[(0, 5)], [(5, 10)]])
    assert m["at_k"]["5"]["recall"] == 1
    assert m["rr_full_item_at_20"] == 0
    assert m["prefix_first_complete_rr_at_20"] == 0.5
    assert m["rr_overlap_at_20"] == 1
    assert m["all_evidence_completion_rank"] == 2


def test_first_relevant_item_does_not_imply_all_evidence():
    m = ranked_metrics([(0, 2), (20, 22)], [[(0, 2)]])
    assert m["rr_full_item_at_20"] == 1
    assert m["at_k"]["20"]["recall"] == 0.5
    assert not m["at_k"]["20"]["all_evidence"]
    assert m["all_evidence_completion_rr_at_20"] == 0


def test_exact_source_dedup_does_not_compress_candidate_ranks():
    m = ranked_metrics([(20, 22)], [[(0, 10)], [(0, 10)], [(20, 30)]])
    assert m["rr_full_item_at_20"] == 1 / 3
    assert m["at_k"]["5"]["distinct_source_units"] == 2
    assert m["at_k"]["5"]["observed_items"] == 3
    assert m["at_k"]["5"]["unique_source_chars"] == 20


def test_parent_expansion_can_cover_more_than_child_without_budget_constraint():
    gold = [(100, 110), (7000, 7010)]
    child = ranked_metrics(gold, [[(100, 110)], [(6900, 6990)]])
    parent = ranked_metrics(gold, [[(0, 2000)], [(2000, 9000)]])
    assert child["at_k"]["20"]["recall"] == 0.5
    assert parent["at_k"]["20"]["all_evidence"]
    assert parent["at_k"]["20"]["unique_source_chars"] == 9000


def test_macro_micro_and_abstain_are_separate():
    rows = [
        ranked_metrics([(0, 2)], [[(0, 2)]]),
        ranked_metrics([(0, 2), (4, 6), (8, 10)], []),
        ranked_metrics([], []),
    ]
    result = aggregate(rows)
    assert result["answerable_count"] == 2 and result["excluded_no_gold_count"] == 1
    assert result["at_k"]["20"]["macro_recall"] == 0.5
    assert result["at_k"]["20"]["micro_recall"] == 0.25
    assert rows[-1]["rr_full_item_at_20"] is None


def test_unobserved_deeper_ranks_are_not_fabricated():
    m = ranked_metrics([(50, 60)], [[(0, 1)]] * 20 + [[(50, 60)]])
    assert m["observed_candidate_count"] == 20 and m["rr_full_item_at_20"] == 0
    assert m["evidence_completion_ranks"] == [None]


@pytest.mark.parametrize("span", [(-1, 1), (3, 3), (5, 4), (True, 2), (1.5, 2)])
def test_bad_coordinates_rejected(span):
    with pytest.raises(ValueError):
        merge_spans([span])


def test_duplicate_gold_and_invalid_cutoffs_rejected():
    with pytest.raises(ValueError):
        ranked_metrics([(0, 1), (0, 1)], [])
    with pytest.raises(ValueError):
        ranked_metrics([(0, 1)], [], ks=(40,))


def test_adjacent_source_pieces_form_exact_union():
    assert merge_spans([(2, 5), (0, 2), (1, 3)]) == [(0, 5)]
