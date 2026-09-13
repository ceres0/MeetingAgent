"""Fixed synthetic source intervals test the evaluator, not retrieval tuning."""

import copy
import hashlib
import json
from pathlib import Path

import pytest

from meeting_agent.config import Settings
from meeting_agent.hybrid_evaluation import (
    EvaluationDatasetError,
    _interval_coverage,
    _load_dataset,
    _score,
    evaluate_hybrid,
)
from meeting_agent.retrieval import chunk_transcript
from meeting_agent.schemas import Chunk


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sample_dataset():
    meetings = []
    cases = []
    for ordinal, (source_id, group, split, language) in enumerate([
        ("ami-ES2001a", "ami:ES2001", "dev", "en"),
        ("ami-ES2002d", "ami:ES2002", "test", "zh"),
    ]):
        text = f"Speaker {ordinal}: accepted option.\nSecond: pending budget.\n"
        meetings.append({"meeting_id": source_id, "source_record_id": source_id,
                         "group_id": group, "benchmark_split": split, "language": language,
                         "source_corpus": "ami", "title": "Synthetic evaluation fixture", "visibility": "synthetic",
                         "meeting_date": None, "transcript": text, "transcript_sha256": digest(text)})
        start = text.index("accepted")
        cases.append({"case_id": f"positive-{split}", "meeting_id": source_id,
                      "benchmark_split": split, "language": language, "tags": ["decision"],
                      "question": f"PRIVATE_QUESTION_{split}: what was accepted?",
                      "expected": {"type": "answer", "gold_spans": [
                          {"char_start": start, "char_end": start + len("accepted option"), "quote": "accepted option"},
                      ], "required_facts": ["PRIVATE_REQUIRED_FACT"]}})
        cases.append({"case_id": f"negative-{split}", "meeting_id": source_id,
                      "benchmark_split": split, "language": language, "tags": ["missing_detail"],
                      "question": f"PRIVATE_QUESTION_{split}: what is the warranty code?",
                      "expected": {"type": "abstain", "gold_spans": []}})
    return {"dataset_id": "synthetic-protocol-test", "meetings": meetings, "cases": cases,
            "human_verified": False, "annotation_provenance": "synthetic-test",
            "frozen_before_retrieval_results": True}


class FakeEmbedder:
    def __init__(self):
        self.cache = set()
        self.values = {"cache_hits": 0, "cache_misses": 0, "embedded_texts": 0, "model_requests": 0}
        self.fail_questions = False
        self.fail_info = False
        self.disable_cache = False
        self.calls = []

    def info(self):
        if self.fail_info:
            raise RuntimeError("SECRET_MODEL_METADATA")
        return {"model": "bge-m3-test", "digest": "known-model-digest", "dimension": 2,
                "fingerprint": "known-fingerprint", "cache_enabled": True,
                "private_provider_body": "SECRET_PROVIDER_BODY"}

    def embed(self, texts):
        self.calls.append(list(texts))
        if self.fail_questions and any("PRIVATE_QUESTION" in text for text in texts):
            raise RuntimeError("SECRET_EMBEDDING_FAILURE")
        for text in texts:
            if text in self.cache and not self.disable_cache:
                self.values["cache_hits"] += 1
            else:
                self.values["cache_misses"] += 1
                self.values["embedded_texts"] += 1
                self.values["model_requests"] += 1
                self.cache.add(text)
        return [[1.0, 0.0] for _ in texts]

    def stats(self):
        return dict(self.values)


class FakeRetrievalService:
    def __init__(self):
        self.embedder = FakeEmbedder()
        self.build_calls = []
        self.controlled_calls = []
        self.fail_build = False
        self.fail_mode = None
        self.tamper = None

    def index_meeting(self, workspace, meeting_id, chunks):
        self.build_calls.append((workspace, meeting_id, [chunk.chunk_id for chunk in chunks]))
        if self.fail_build:
            raise RuntimeError("SECRET_INDEX_FAILURE")
        return {"status": "ready", "index_version": "fixture-index-version", "chunk_count": len(chunks),
                "reused": False, "embedding_fingerprint": "known-fingerprint"}

    def controlled(self, workspace, meeting_id, chunks, question, planned_queries, *, mode, top_k, max_chars):
        self.controlled_calls.append({"workspace": workspace, "meeting_id": meeting_id,
                                      "question": question, "planned_queries": planned_queries,
                                      "mode": mode, "top_k": top_k, "max_chars": max_chars,
                                      "chunk_ids": [chunk.chunk_id for chunk in chunks]})
        if mode == self.fail_mode:
            raise RuntimeError("SECRET_RETRIEVAL_FAILURE")
        if mode != "bm25":
            self.embedder.embed([question])
        ids = [chunk.chunk_id for chunk in chunks[:20]]
        diagnostics = {
            "requested_mode": mode, "actual_mode": mode, "fallback": False,
            "profile": "controlled_common_packer", "exact": True, "candidate_limit": 20,
            "rrf_constant": 60, "candidate_ids": ids,
            "candidate_ranks": [{"chunk_id": key, "rank": rank, "score": 0.1}
                                for rank, key in enumerate(ids, start=1)],
            "query_routes": [{"query": question, "weight": 1.0, "bm25_ids": ids,
                              "dense_ids": ids if mode != "bm25" else []}],
            "unsafe_debug": "SECRET_DEBUG_BODY",
        }
        evidence = chunks[:top_k]
        if self.tamper:
            evidence, diagnostics = self.tamper(mode, evidence, diagnostics)
        return evidence, diagnostics

    def close(self):
        raise AssertionError("injected service is caller-owned")


@pytest.fixture
def fixture(tmp_path):
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(sample_dataset()))
    settings = Settings(_env_file=None, data_dir=tmp_path / "runtime", embedding_dimension=2)
    return path, tmp_path / "report.json", settings, FakeRetrievalService()


def run_fixture(fixture, **kwargs):
    path, output, settings, retriever = fixture
    return evaluate_hybrid(path, output, settings, retrieval_service=retriever,
                           progress_callback=lambda _: None, **kwargs)


def test_full_protocol_fixed_scoped_and_source_detail_stays_out_of_report(fixture):
    path, output, _, retriever = fixture
    report = run_fixture(fixture)
    assert report["status"] == "completed"
    assert report["workspace_id"] == "eval-" + hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    assert len(retriever.build_calls) == 2
    assert len(retriever.controlled_calls) == 12
    assert report["dataset"]["selected_case_count"] == 4
    for call in retriever.controlled_calls:
        assert call["workspace"] == report["workspace_id"]
        assert call["planned_queries"] == []
        assert call["top_k"] == 6
        assert call["max_chars"] == 6000
        assert set(call) == {"workspace", "meeting_id", "question", "planned_queries", "mode", "top_k", "max_chars", "chunk_ids"}
    for result in report["strategies"].values():
        summary = result["summary"]
        assert summary["candidate_macro_span_recall_at_20"] == 1
        assert summary["context_macro_span_recall"] == 1
        assert summary["context_all_evidence_rate"] == 1
        assert summary["first_complete_gold_mrr_at_20"] == 1
        assert summary["abstain_nonempty_context_rate"] == 1
        assert summary["error_count"] == 0
        assert summary["mean_warm_retrieval_ms"] is not None
        assert set(result["by_split"]) == {"dev", "test"}
        assert set(result["by_language"]) == {"en", "zh"}
        assert set(result["by_tag"]) == {"decision", "missing_detail"}
        assert result["by_tag"]["missing_detail"]["context_macro_span_recall"] is None
    serialized = output.read_text()
    for private in ("PRIVATE_QUESTION", "PRIVATE_REQUIRED_FACT", "SECRET_", "accepted option", "pending budget"):
        assert private not in serialized
    assert json.loads(serialized) == report
    assert report["embedding"]["digest"] == "known-model-digest"
    assert report["source_sha256"]["hybrid_evaluation.py"]
    assert report["paired_comparison"]["case_count"] == 4


def test_embedding_is_prewarmed_once_and_both_vector_arms_use_same_cache(fixture):
    report = run_fixture(fixture)
    for row in report["cases"]:
        assert row["query_embedding"]["cache_delta"]["cache_misses"] == 1
        assert row["query_embedding"]["query_embedding_ms"] >= 0
        for mode in ("dense", "hybrid"):
            assert row["arms"][mode]["warm_cache_verified"] is True
            assert row["arms"][mode]["cache_delta"]["cache_hits"] == 1
            assert row["arms"][mode]["cache_delta"]["model_requests"] == 0
    rerun = run_fixture(fixture)
    assert all(row["query_embedding"]["cache_delta"]["cache_hits"] == 1 for row in rerun["cases"])
    assert all(build["import_created"] is False for build in rerun["builds"])
    assert [build["runtime_meeting_id"] for build in report["builds"]] == [build["runtime_meeting_id"] for build in rerun["builds"]]


def test_no_cache_cannot_be_mislabeled_as_warm_retrieval(fixture):
    fixture[-1].embedder.disable_cache = True
    report = run_fixture(fixture)
    assert report["strategies"]["bm25"]["summary"]["success_count"] == 4
    for mode in ("dense", "hybrid"):
        assert report["strategies"][mode]["summary"]["error_count"] == 4
        assert report["strategies"][mode]["summary"]["mean_warm_retrieval_ms"] is None
        assert all(row["arms"][mode]["error_class"] == "EvaluationProtocolError" for row in report["cases"])


@pytest.mark.parametrize("failure", ["build", "query_embedding", "hybrid"])
def test_failures_are_separate_and_never_erase_bm25_or_count_as_hybrid_success(fixture, failure):
    retriever = fixture[-1]
    if failure == "build":
        retriever.fail_build = True
    elif failure == "query_embedding":
        retriever.embedder.fail_questions = True
    else:
        retriever.fail_mode = "hybrid"
    report = run_fixture(fixture)
    assert report["strategies"]["bm25"]["summary"]["success_count"] == 4
    failed = report["strategies"]["hybrid"]["summary"]
    assert failed["error_count"] == 4
    assert failed["evaluated_answerable_count"] == 0
    assert failed["context_macro_span_recall"] is None
    assert report["paired_comparison"]["case_count"] == 0
    assert "SECRET" not in fixture[1].read_text()


def test_missing_model_info_is_reported_but_does_not_prevent_bm25(fixture):
    fixture[-1].embedder.fail_info = True
    report = run_fixture(fixture)
    assert report["embedding"] is None
    assert report["embedding_error"] == "RuntimeError"
    assert report["strategies"]["bm25"]["summary"]["success_count"] == 4


@pytest.mark.parametrize("violation", ["fallback", "wrong_mode", "wrong_candidates", "duplicate", "wrong_rank", "wrong_exact", "changed_text", "wrong_scope", "extra_query"])
def test_protocol_and_source_tampering_fail_the_arm(fixture, violation):
    def tamper(mode, evidence, diagnostics):
        if mode != "hybrid":
            return evidence, diagnostics
        if violation == "fallback":
            diagnostics["fallback"] = True
        elif violation == "wrong_mode":
            diagnostics["actual_mode"] = "bm25"
        elif violation == "wrong_candidates":
            diagnostics["candidate_ids"] = ["foreign-chunk"]
        elif violation == "duplicate":
            diagnostics["candidate_ids"] *= 2
        elif violation == "wrong_rank":
            diagnostics["candidate_ranks"][0]["rank"] = 20
        elif violation == "wrong_exact":
            diagnostics["exact"] = False
        elif violation == "changed_text":
            evidence = [evidence[0].model_copy(update={"text": "fabricated"})]
        elif violation == "extra_query":
            diagnostics["query_routes"].append(copy.deepcopy(diagnostics["query_routes"][0]))
        else:
            evidence = [evidence[0].model_copy(update={"meeting_id": "other"})]
        return evidence, diagnostics

    fixture[-1].tamper = tamper
    report = run_fixture(fixture)
    assert report["strategies"]["bm25"]["summary"]["success_count"] == 4
    assert report["strategies"]["hybrid"]["summary"]["error_count"] == 4
    assert all(row["arms"]["hybrid"]["error_class"] == "EvaluationProtocolError" for row in report["cases"])


def make_chunk(identifier, start, text):
    return Chunk(chunk_id=identifier, meeting_id="meeting", ordinal=start, text=text,
                 line_start=1, line_end=1, char_start=start, char_end=start + len(text))


def test_cross_chunk_span_uses_union_and_completion_prefix_rank():
    chunks = [make_chunk("left", 0, "abcdefghij"), make_chunk("right", 10, "klmnopqrst")]
    case = {"expected": {"type": "answer", "gold_spans": [
        {"char_start": 7, "char_end": 14, "quote": "hijklmn"},
    ]}}
    scored = _score(case, list(reversed(chunks)), chunks)
    span = scored["gold_spans"][0]
    assert span["candidate"]["complete"] is True
    assert span["candidate"]["covered_intervals"] == [[7, 14]]
    assert span["candidate"]["complete_at_prefix_rank"] == 2
    assert scored["first_complete_gold_reciprocal_rank"] == 0.5
    assert scored["candidate_span_recall_at_20"] == 1
    assert scored["context_all_evidence"] is True


def test_repeated_quote_at_wrong_offsets_does_not_count_and_gaps_do_not_cover():
    first = make_chunk("first", 0, "same phrase")
    later = make_chunk("later", 40, "same phrase")
    case = {"expected": {"type": "answer", "gold_spans": [
        {"char_start": 40, "char_end": 51, "quote": "same phrase"},
    ]}}
    scored = _score(case, [first], [first])
    assert scored["candidate_span_recall_at_20"] == 0
    assert scored["context_span_recall"] == 0
    assert scored["first_complete_gold_reciprocal_rank"] == 0
    assert _score(case, [later], [first])["candidate_all_evidence"] is True
    gap = _interval_coverage(0, 51, [first, later])
    assert gap["complete"] is False
    assert gap["covered_chars"] == 22


def test_candidate_coverage_is_separate_from_context_budget_truncation():
    chunks = chunk_transcript("meeting", "A: accepted.\nB: blocked.\n", max_chars=15)
    case = {"expected": {"type": "answer", "gold_spans": [
        {"char_start": 3, "char_end": 11, "quote": "accepted"},
        {"char_start": 16, "char_end": 23, "quote": "blocked"},
    ]}}
    scored = _score(case, chunks, chunks[:1])
    assert scored["candidate_span_recall_at_20"] == 1
    assert scored["context_span_recall"] == 0.5
    assert scored["candidate_all_evidence"] is True
    assert scored["context_all_evidence"] is False


@pytest.mark.parametrize("mutation", [
    "duplicate_meeting", "same_ami_series", "forged_ami_group", "same_transcript", "wrong_hash",
    "wrong_case_split", "unknown_meeting", "missing_gold", "answer_without_gold", "abstain_with_gold",
    "wrong_gold_quote", "wrong_gold_offset", "duplicate_gold", "duplicate_case", "missing_type",
])
def test_dataset_isolation_and_annotation_errors_fail_before_any_api(fixture, mutation):
    path, output, settings, retriever = fixture
    data = sample_dataset()
    if mutation == "duplicate_meeting":
        data["meetings"].append(copy.deepcopy(data["meetings"][0]))
    elif mutation == "same_ami_series":
        data["meetings"][1].update({"meeting_id": "ami-ES2001d", "source_record_id": "ami-ES2001d", "group_id": "ami:ES2001"})
        for case in data["cases"][2:]:
            case["meeting_id"] = "ami-ES2001d"
    elif mutation == "forged_ami_group":
        data["meetings"][1]["group_id"] = "ami:forged-other-series"
    elif mutation == "same_transcript":
        data["meetings"][1]["transcript"] = data["meetings"][0]["transcript"]
        data["meetings"][1]["transcript_sha256"] = data["meetings"][0]["transcript_sha256"]
    elif mutation == "wrong_hash":
        data["meetings"][0]["transcript_sha256"] = "wrong"
    elif mutation == "wrong_case_split":
        data["cases"][0]["benchmark_split"] = "test"
    elif mutation == "unknown_meeting":
        data["cases"][0]["meeting_id"] = "unknown"
    elif mutation == "missing_gold":
        del data["cases"][0]["expected"]["gold_spans"]
    elif mutation == "answer_without_gold":
        data["cases"][0]["expected"]["gold_spans"] = []
    elif mutation == "abstain_with_gold":
        data["cases"][0]["expected"]["type"] = "abstain"
    elif mutation == "wrong_gold_quote":
        data["cases"][0]["expected"]["gold_spans"][0]["quote"] = "PRIVATE_WRONG_QUOTE"
    elif mutation == "wrong_gold_offset":
        data["cases"][0]["expected"]["gold_spans"][0]["char_start"] += 1
    elif mutation == "duplicate_gold":
        data["cases"][0]["expected"]["gold_spans"] *= 2
    elif mutation == "duplicate_case":
        data["cases"].append(copy.deepcopy(data["cases"][0]))
    else:
        del data["cases"][0]["expected"]["type"]
    path.write_text(json.dumps(data))
    with pytest.raises(EvaluationDatasetError) as caught:
        evaluate_hybrid(path, output, settings, retrieval_service=retriever)
    assert "PRIVATE" not in str(caught.value)
    assert retriever.build_calls == []
    assert retriever.controlled_calls == []
    assert not output.exists()


def test_split_selection_still_validates_other_split_and_builds_only_selected_meetings(fixture):
    report = run_fixture(fixture, split="test")
    assert len(report["builds"]) == 1
    assert len(report["cases"]) == 2
    assert set(report["strategies"]["bm25"]["by_split"]) == {"test"}
    assert report["dataset"]["total_case_count"] == 4
    data = sample_dataset()
    data["meetings"][0]["transcript_sha256"] = "corrupt-unselected-dev"
    fixture[0].write_text(json.dumps(data))
    with pytest.raises(EvaluationDatasetError):
        run_fixture(fixture, split="test")


def test_progress_snapshots_are_written_before_callback(fixture):
    path, output, settings, retriever = fixture
    snapshots = []

    def progress(message):
        state = json.loads(output.read_text())
        snapshots.append((message, len(state["builds"]), len(state["cases"])))

    evaluate_hybrid(path, output, settings, retrieval_service=retriever, progress_callback=progress)
    assert len(snapshots) == 6
    assert snapshots[0][1:] == (1, 0)
    assert snapshots[-1][1:] == (2, 4)
    assert json.loads(output.read_text())["status"] == "completed"


def test_actual_frozen_fixture_schema_validation_without_retrieval_or_answer_inspection():
    # Source validation executes the same immutable contract. It neither loads
    # labels into a retriever nor changes any parameters based on their values.
    path = Path("data/local/meeting-corpus/evaluation/hybrid-qa-v1.json")
    if not path.exists():
        pytest.skip("local corpus fixture is not distributed with the repository")
    data, file_digest = _load_dataset(path)
    assert len(file_digest) == 64
    assert data["frozen_before_retrieval_results"] is True
