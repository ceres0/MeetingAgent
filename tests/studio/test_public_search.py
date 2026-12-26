import pytest

from meeting_agent.studio.evidence import EvidenceIndex, excerpt_for_question
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.semantic import LocalReranker, combine
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document


def doc(text):
    m, parts = normalize(Intake(parts=[{"content": text}]))
    return document(m.model_dump(mode="json"), parts, [])


def test_specific_summary_searches_the_full_record_and_centers_a_long_quote():
    text = "A: We decided to move the review to Friday.\nB: " + ("We had a discussion. " * 19)
    text += "The acoustic echo filter delayed the test by two days. A patch is ready."
    current = doc(text)
    result = answer(
        current, "Summarize the discussion about the acoustic echo filter", local_minutes(current)
    )
    assert "acoustic echo filter" in result["items"][0]["text"]
    assert result["items"][0]["refs"] == ["t2"]
    assert result["items"][0]["text"].strip("…") in current["turns"][1]["text"]


def test_shared_background_words_are_not_sufficient():
    current = doc(
        "Rita: The team will discuss the software prototype in the morning.\nJo: The team is here."
    )
    result = answer(
        current,
        "What did the team discuss about fuel consumption, turbine reliability and coastal geology?",
        local_minutes(current),
    )
    assert result["insufficient"] and result["items"] == []
    assert len(result["related"]) <= 2 and result["related"][0]["refs"]


def test_attribution_specificity_and_order_are_stable():
    current = doc(
        "Grad C: The printer is waiting.\nGrad A: The printer is ready.\nGrad B: The printer was delivered."
    )
    ix = EvidenceIndex(current["turns"])
    assert ix.search("What did A say about the printer?")[0]["speaker"] == "Grad A"
    assert ix.search("Which printer?") == ix.search("Which printer?")


def test_explicit_owner_and_unrelated_topic():
    current = doc("王琪：我负责更新日程，明天完成。\n林悦：活动预算待确认。")
    result = answer(current, "王琪需要做什么？", local_minutes(current))
    assert result["items"][0]["refs"] == ["t1"]
    assert answer(current, "咖啡设备的供应商是谁？", local_minutes(current))["insufficient"]


def test_requesting_optional_model_cannot_download_or_call_a_cloud_provider(client, tmp_path):
    with pytest.raises(FileNotFoundError):
        LocalReranker(tmp_path)
    (tmp_path / "model_quantized.onnx").write_bytes(b"not a model")
    with pytest.raises(ValueError, match="fingerprint"):
        LocalReranker(tmp_path)
    path = "/v1/studio/meetings/sample"
    value = client.get(path).json()
    packet = {
        "question": "安卓设备风险",
        "source_revision": value["source_revision"],
        "base_revision": 0,
        "semantic": True,
    }
    response = client.post(path + "/ask", json=packet)
    assert response.status_code == 422 and response.json()["code"] == "semantic_unavailable"

    class Broken:
        def reorder(self, *a):
            raise RuntimeError("unavailable")

    client.app.state.semantic = Broken()
    result = client.post(path + "/ask", json=packet).json()
    assert result["semantic_fallback"] and result["retrieval"] == "lexical"
    assert client.get(path).json()["recent_jobs"] == []


def test_local_fusion_is_bounded_and_does_not_create_unrelated_candidates():
    assert combine([2, 2], [0.1, 0.1]) == [0, 1]
    assert combine([1, 1, 1], [0.1, 0.8, 0.5]) == [1, 2, 0]

    class Disabled:
        def reorder(self, *args):
            pytest.fail("weak evidence must not invoke any model")

    t = doc("李红：主要安排是整理指南。")["turns"]
    assert not EvidenceIndex(t).search("支付清单供应商发票的归档", reranker=Disabled())
    assert excerpt_for_question(t[0], "主要安排") == t[0]["text"]


def test_optional_pairwise_cpu_model_is_checked_and_cannot_expand_the_shortlist(tmp_path):
    from threading import Lock

    from typer.testing import CliRunner

    from meeting_agent.cli import app
    from meeting_agent.studio.semantic import LocalCrossEncoder

    (tmp_path / "model_qint8_arm64.onnx").write_bytes(b"unapproved")
    with pytest.raises(ValueError, match="fingerprint"):
        LocalCrossEncoder(tmp_path)
    result = CliRunner().invoke(
        app, ["studio", "--offline", "--cross-dir", str(tmp_path), "--e5-dir", str(tmp_path)]
    )
    assert result.exit_code == 2
    calls = []
    encoder = object.__new__(LocalCrossEncoder)
    encoder.lock = Lock()

    def encode(pairs):
        calls.append(pairs)
        return list(range(len(pairs)))

    encoder.encode = encode
    turns = [{"id": f"t{i}", "speaker": "A", "text": f"Review group {i}"} for i in range(20)]
    order = encoder.reorder("review group", turns, list(range(20)), [1.0] * 20)
    assert order[:12] == list(reversed(range(12))) and order[12:] == list(range(12, 20))
    assert len(calls) == 1 and len(calls[0]) == 12
    assert all(query == "review group" for query, _ in calls[0])
    assert encoder.reorder("review group", turns, [1], [1.0] * 20) == [1] and len(calls) == 1


def test_semantic_cpu_choice_is_explicit_and_stored_questions_are_not_required(client):
    class Head:
        engine = "local_cross"

        def reorder(self, q, turns, order, scores):
            return order

    client.app.state.semantic = Head()
    info = client.get("/v1/studio/library").json()
    assert info["semantic_available"] and info["semantic_engine"] == "local_cross"
    path = "/v1/studio/meetings/sample"
    d = client.get(path).json()
    q = {"source_revision": d["source_revision"], "base_revision": 0, "question": "安卓适配"}
    assert client.post(path + "/ask", json=q).json()["retrieval"] == "lexical"
    assert (
        client.post(path + "/ask", json={**q, "semantic": True}).json()["retrieval"]
        == "local_cross"
    )
    assert client.get(path).json()["recent_jobs"] == []
