import hashlib
import json

import pytest

from meeting_agent import evaluation
from meeting_agent.schemas import Chunk


def chunk(identifier, text, ordinal=0, start=0):
    return Chunk(
        chunk_id=identifier, meeting_id="m1", ordinal=ordinal, text=text,
        line_start=ordinal + 1, line_end=ordinal + 1,
        char_start=start, char_end=start + len(text),
    )


def case(quotes, answerable=True):
    return {
        "case_id": "c1", "meeting_id": "m1", "question": "计划发生了什么变化？",
        "tags": ["decision_change"], "answerable": answerable, "gold_quotes": quotes,
    }


def test_decision_change_requires_both_old_and_new_evidence():
    original = chunk("old", "初始安排全部开放。")
    changed = chunk("new", "最终改为测试租户。", ordinal=1, start=9)
    sample = case([original.text, changed.text])
    gold = evaluation._map_gold(sample, [original, changed])
    row = evaluation._score_case(sample, gold, [changed])
    assert row["recall_at_k"] == 0.5
    assert row["reciprocal_rank"] == 1.0
    assert row["hit"] is True
    assert row["all_evidence_hit"] is False
    assert row["quote_recall"] == 0.5
    assert evaluation._score_case(sample, gold, [changed, original])["all_evidence_hit"] is True


def test_clipped_chunk_id_does_not_count_missing_quote():
    original = chunk("same-id", "先讨论背景。最终负责人是陈明。")
    sample = case(["最终负责人是陈明。"])
    gold = evaluation._map_gold(sample, [original])
    clipped = original.model_copy(update={"text": "先讨论背景。", "char_end": 6})
    row = evaluation._score_case(sample, gold, [clipped])
    assert row["recall_at_k"] == 0
    assert row["hit"] is False
    assert row["quote_recall"] == 0


def test_two_quotes_in_one_chunk_require_both_for_chunk_recall():
    original = chunk("combined", "最初全量更新。最终增量更新。")
    sample = case(["最初全量更新。", "最终增量更新。"])
    gold = evaluation._map_gold(sample, [original])
    row = evaluation._score_case(
        sample, gold, [original.model_copy(update={"text": "最初全量更新。", "char_end": 7})]
    )
    assert row["relevant_chunk_count"] == 1
    assert row["recall_at_k"] == 0
    assert row["quote_recall"] == 0.5
    assert row["all_evidence_hit"] is False


@pytest.mark.parametrize("text", ["没有所需证据。", "重复片段。重复片段。"])
def test_missing_or_ambiguous_gold_is_not_silently_dropped(text):
    with pytest.raises(ValueError, match="must occur once"):
        evaluation._map_gold(case(["重复片段。"]), [chunk("a", text)])


def test_no_answer_cases_are_not_credited_as_retrieval_recall():
    absent = case([], answerable=False)
    accepted = evaluation._score_case(absent, [], [chunk("distractor", "这不是问题的答案。")])
    rejected = evaluation._score_case(absent, [], [])
    assert accepted["recall_at_k"] is None
    assert rejected["reciprocal_rank"] is None
    summary = evaluation._summarize([accepted, rejected])
    assert summary["recall_at_k"] is None
    assert summary["unanswerable_rejection_rate"] == 0.5
    assert summary["mean_context_chars"] == len("这不是问题的答案。") / 2


def test_fixed_dataset_runs_with_same_budget_and_records_reproducibility(tmp_path, monkeypatch):
    calls = []
    actual_retrieve = evaluation.retrieval.retrieve

    def capture(chunks, queries, **kwargs):
        calls.append((chunks, queries, kwargs))
        return actual_retrieve(chunks, queries, **kwargs)

    monkeypatch.setattr(evaluation.retrieval, "retrieve", capture)
    output = tmp_path / "report.json"
    report = evaluation.evaluate(output)
    dataset = json.loads(evaluation.DEFAULT_DATA_PATH.read_text())
    assert json.loads(output.read_text()) == report
    assert report["dataset_sha256"] == hashlib.sha256(evaluation.DEFAULT_DATA_PATH.read_bytes()).hexdigest()
    assert report["python_version"]
    assert report["generated_at_utc"].endswith("+00:00")
    assert len(dataset["cases"]) >= 24
    assert sum(not sample["answerable"] for sample in dataset["cases"]) >= 4
    assert sum(len(sample["gold_quotes"]) > 1 for sample in dataset["cases"]) >= 4
    assert len(calls) == 2 * len(dataset["cases"])
    for index, (chunks, queries, kwargs) in enumerate(calls):
        sample = dataset["cases"][index % len(dataset["cases"])]
        assert queries == [sample["question"]]
        assert all(item.meeting_id == sample["meeting_id"] for item in chunks)
        assert kwargs == {
            "top_k": dataset["config"]["top_k"],
            "max_chars": dataset["config"]["max_context_chars"],
            "strategy": "head" if index < len(dataset["cases"]) else "bm25",
        }
    for strategy in report["strategies"].values():
        assert strategy["summary"]["case_count"] == len(dataset["cases"])
        for row in strategy["cases"]:
            assert row["context_chars"] <= report["config"]["max_context_chars"]
            assert row["retrieved_chunk_count"] <= report["config"]["top_k"]
            assert bool(row["gold"]) == row["answerable"]


def test_custom_dataset_rejects_unanswerable_case_with_positive_label(tmp_path):
    data = json.loads(evaluation.DEFAULT_DATA_PATH.read_text())
    data["cases"][0]["answerable"] = False
    destination = tmp_path / "invalid.json"
    destination.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Answerability and gold labels disagree"):
        evaluation.evaluate(data_path=destination)
