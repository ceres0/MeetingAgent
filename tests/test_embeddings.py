import hashlib
import json
import math
import sqlite3
import struct

import httpx
import pytest

from meeting_agent.embeddings import EmbeddingError, OllamaEmbedder


class OllamaFixture:
    def __init__(self, dimension=3, digest="a" * 64):
        self.dimension = dimension
        self.digest = digest
        self.requests = []
        self.embed_batches = []
        self.embedding_response = None

    def handle(self, request):
        self.requests.append(request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{
                "name": "bge-m3:latest", "model": "bge-m3:latest", "digest": self.digest,
            }]})
        assert request.url.path == "/api/embed"
        payload = json.loads(request.content)
        self.embed_batches.append(payload)
        if self.embedding_response is not None:
            return self.embedding_response(request)
        return httpx.Response(200, json={
            "model": "bge-m3:latest",
            "embeddings": [
                [float(len(text)), 2.0] + [0.0] * (self.dimension - 2)
                for text in payload["input"]
            ],
            "total_duration": 1000,
            "prompt_eval_count": len(payload["input"]) * 4,
        })

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handle))


def test_explicit_wire_contract_batches_order_deduplication_and_statistics():
    fixture = OllamaFixture()
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3, batch_size=2, timeout=12)
        vectors = embedder.embed(["alpha", "中文", "alpha", "charlie", "d"])
        assert [batch["input"] for batch in fixture.embed_batches] == [
            ["alpha", "中文"], ["charlie", "d"],
        ]
        for batch in fixture.embed_batches:
            assert batch == {
                "model": "bge-m3", "input": batch["input"], "truncate": False,
                "options": {"num_ctx": 8192},
            }
        assert vectors[0] == vectors[2]
        assert vectors[0] is not vectors[2]
        assert [vector[0] for vector in vectors] == pytest.approx([
            length / math.sqrt(length * length + 4) for length in [5, 2, 5, 7, 1]
        ])
        for vector in vectors:
            assert len(vector) == 3
            assert math.fsum(value * value for value in vector) == pytest.approx(1)
        assert all(request.extensions["timeout"]["read"] == 12 for request in fixture.requests)
        stats = embedder.stats()
        assert stats["model_requests"] == 2
        assert stats["metadata_requests"] == 3
        assert stats["cache_misses"] == 4
        assert stats["texts_requested"] == 5
        assert stats["unique_texts_requested"] == 4
        assert stats["embedded_texts"] == 4
        assert stats["model_total_duration_ns"] == 2000
        assert stats["prompt_eval_count"] == 16
        assert stats["latency_seconds"] > 0
        stats["model_requests"] = 123
        assert embedder.stats()["model_requests"] == 2
        embedder.close()
        assert not client.is_closed


def test_cache_restart_fingerprint_isolation_and_no_source_text(tmp_path):
    fixture = OllamaFixture()
    path = tmp_path / "derived" / "vectors.sqlite3"
    source = "confidential meeting wording never stored as plaintext"
    with fixture.client() as client:
        first = OllamaEmbedder(client=client, dimension=3, cache_path=path)
        original = first.embed([source, "第二段"])
        fingerprint = first.fingerprint()
        again = first.embed(["第二段", source, source])
        assert again == [original[1], original[0], original[0]]
        assert first.stats()["cache_hits"] == 2
        assert len(fixture.embed_batches) == 1
        first.close()

        second = OllamaEmbedder(client=client, dimension=3, cache_path=path)
        assert second.embed([source]) == [original[0]]
        assert second.fingerprint() == fingerprint
        assert second.stats()["model_requests"] == 0
        second.close()

        fixture.digest = "b" * 64
        replacement = OllamaEmbedder(client=client, dimension=3, cache_path=path)
        assert replacement.fingerprint() != fingerprint
        assert replacement.embed([source]) == [original[0]]
        assert replacement.stats()["model_requests"] == 1
        replacement.close()

        fixture.dimension = 4
        fourth = OllamaEmbedder(client=client, dimension=4, cache_path=path)
        assert len(fourth.embed([source])[0]) == 4
        assert fourth.stats()["model_requests"] == 1
        fourth.close()

    with sqlite3.connect(path) as db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(embedding_cache)")]
        assert columns == ["fingerprint", "text_hash", "vector"]
        rows = db.execute("SELECT fingerprint,text_hash,vector FROM embedding_cache").fetchall()
    assert len(rows) == 4
    assert hashlib.sha256(source.encode()).hexdigest() in {row[1] for row in rows}
    assert source.encode() not in path.read_bytes()


def test_cpu_options_are_shared_by_document_and_query_requests_without_fallback(tmp_path):
    fixture = OllamaFixture()
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3, num_gpu=0,
                                 cache_path=tmp_path / "vectors.db")
        embedder.embed(["中文会议文档。", "Document source."])
        embedder.embed(["会议的最终决定是什么？"])
        assert len(fixture.embed_batches) == 2
        assert all(batch["options"] == {"num_ctx": 8192, "num_gpu": 0}
                   for batch in fixture.embed_batches)
        assert embedder.info()["options"] == {"num_ctx": 8192, "num_gpu": 0}
        # Metadata callers cannot mutate the options used for subsequent inputs.
        info = embedder.info()
        info["options"]["num_gpu"] = 7
        assert embedder.info()["options"]["num_gpu"] == 0
        embedder.close()


def test_execution_options_isolate_cache_and_default_fingerprint_stays_compatible(tmp_path):
    fixture = OllamaFixture()
    path = tmp_path / "vectors.db"
    fingerprints = {}
    with fixture.client() as client:
        for num_gpu in (None, 0, 1):
            embedder = OllamaEmbedder(client=client, dimension=3, num_gpu=num_gpu, cache_path=path)
            fingerprints[num_gpu] = embedder.fingerprint()
            embedder.embed(["same source across execution profiles"])
            assert embedder.stats()["cache_hits"] == 0
            assert embedder.stats()["model_requests"] == 1
            embedder.close()
        assert len(set(fingerprints.values())) == 3
        previous_identity = {
            "provider": "ollama", "model": "bge-m3:latest", "digest": fixture.digest,
            "dimension": 3, "normalization": "l2-float32-le-v1", "truncate": False,
            "options": {"num_ctx": 8192}, "request_version": "ollama-api-embed-dense-v1",
        }
        old_fingerprint = "ollama:" + hashlib.sha256(json.dumps(
            previous_identity, sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest()
        assert fingerprints[None] == old_fingerprint
        cpu_restart = OllamaEmbedder(client=client, dimension=3, num_gpu=0, cache_path=path)
        cpu_restart.embed(["same source across execution profiles"])
        assert cpu_restart.fingerprint() == fingerprints[0]
        assert cpu_restart.stats()["cache_hits"] == 1
        assert cpu_restart.stats()["model_requests"] == 0
        cpu_restart.close()
    assert [batch["options"] for batch in fixture.embed_batches] == [
        {"num_ctx": 8192}, {"num_ctx": 8192, "num_gpu": 0}, {"num_ctx": 8192, "num_gpu": 1},
    ]


@pytest.mark.parametrize("num_gpu", [-1, True, False, 0.0, "0", [], float("nan")])
def test_num_gpu_rejects_invalid_values_safely(num_gpu):
    with pytest.raises(EmbeddingError, match="EMBEDDING_NUM_GPU_INVALID"):
        OllamaEmbedder(num_gpu=num_gpu)


def test_model_tag_drift_rejects_even_cache_hits_and_permanently_poisoned_instance(tmp_path):
    fixture = OllamaFixture()
    path = tmp_path / "vectors.db"
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3, cache_path=path)
        embedder.embed(["existing"])
        fixture.digest = "b" * 64
        with pytest.raises(EmbeddingError, match="EMBEDDING_MODEL_CHANGED"):
            embedder.embed(["existing"])
        fixture.digest = "a" * 64
        with pytest.raises(EmbeddingError, match="EMBEDDING_MODEL_CHANGED"):
            embedder.fingerprint()
        assert len(fixture.embed_batches) == 1
        embedder.close()


def test_model_change_during_inference_never_writes_cache(tmp_path):
    fixture = OllamaFixture()

    def replaced_model(request):
        fixture.digest = "b" * 64
        return httpx.Response(200, json={"model": "bge-m3", "embeddings": [[1, 2, 3]]})

    fixture.embedding_response = replaced_model
    path = tmp_path / "vectors.db"
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3, cache_path=path)
        with pytest.raises(EmbeddingError, match="EMBEDDING_MODEL_CHANGED"):
            embedder.embed(["new"])
        embedder.close()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM embedding_cache").fetchone()[0] == 0


@pytest.mark.parametrize(("vectors", "code"), [
    ([[1, 2]], "EMBEDDING_DIMENSION_MISMATCH"),
    ([[1, 2, 3, 4]], "EMBEDDING_DIMENSION_MISMATCH"),
    ([[0, 0, 0]], "EMBEDDING_VECTOR_INVALID"),
    ([[float("nan"), 2, 3]], "EMBEDDING_VECTOR_INVALID"),
    ([[float("inf"), 2, 3]], "EMBEDDING_VECTOR_INVALID"),
    ([[True, 2, 3]], "EMBEDDING_VECTOR_INVALID"),
    ([["1", 2, 3]], "EMBEDDING_VECTOR_INVALID"),
    ([], "EMBEDDING_COUNT_MISMATCH"),
    ([[1, 2, 3], [1, 2, 3]], "EMBEDDING_COUNT_MISMATCH"),
    ("invalid", "EMBEDDING_COUNT_MISMATCH"),
])
def test_invalid_model_vectors_are_not_cached(vectors, code, tmp_path):
    fixture = OllamaFixture()
    fixture.embedding_response = lambda request: httpx.Response(200, content=json.dumps({
        "model": "bge-m3", "embeddings": vectors,
    }).encode())
    path = tmp_path / "vectors.db"
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3, cache_path=path)
        with pytest.raises(EmbeddingError) as raised:
            embedder.embed(["sensitive text"])
        assert raised.value.code == code
        assert "sensitive" not in str(raised.value)
        embedder.close()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM embedding_cache").fetchone()[0] == 0


def test_normalization_handles_extreme_finite_input():
    fixture = OllamaFixture()
    fixture.embedding_response = lambda request: httpx.Response(200, json={
        "model": "bge-m3", "embeddings": [[1e308, 1e308, 0], [1e-310, 0, 0]],
    })
    with fixture.client() as client:
        vectors = OllamaEmbedder(client=client, dimension=3).embed(["huge", "tiny"])
    assert vectors[0] == pytest.approx([2 ** -0.5, 2 ** -0.5, 0])
    assert vectors[1] == [1, 0, 0]


@pytest.mark.parametrize("blob", [
    b"wrong-dimension", struct.pack("<3f", float("nan"), 0, 0),
    struct.pack("<3f", 0, 0, 0), struct.pack("<3f", 3, 4, 0),
])
def test_corrupt_cache_is_validated_and_rebuilt(blob, tmp_path):
    fixture = OllamaFixture()
    path = tmp_path / "vectors.db"
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3, cache_path=path)
        expected = embedder.embed(["cached"])
        with sqlite3.connect(path) as db:
            db.execute("UPDATE embedding_cache SET vector=?", (blob,))
        assert embedder.embed(["cached"]) == expected
        assert embedder.stats()["cache_invalid_entries"] == 1
        assert embedder.stats()["cache_hits"] == 0
        assert embedder.stats()["model_requests"] == 2
        embedder.close()


def test_failure_in_later_batch_does_not_commit_earlier_batch(tmp_path):
    fixture = OllamaFixture()

    def second_bad(request):
        count = len(fixture.embed_batches)
        return httpx.Response(200, json={
            "model": "bge-m3", "embeddings": [[1, 2, 3]] if count == 1 else [[0, 0, 0]],
        })

    fixture.embedding_response = second_bad
    path = tmp_path / "vectors.db"
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3, cache_path=path, batch_size=1)
        with pytest.raises(EmbeddingError, match="EMBEDDING_VECTOR_INVALID"):
            embedder.embed(["first", "second"])
        embedder.close()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM embedding_cache").fetchone()[0] == 0


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 302])
def test_permanent_http_errors_are_safe_and_never_retried(status):
    fixture = OllamaFixture()
    fixture.embedding_response = lambda request: httpx.Response(
        status, text="sk-secret private transcript provider-error",
        headers={"location": "https://attacker.example/private"},
    )
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3)
        with pytest.raises(EmbeddingError) as raised:
            embedder.embed(["private transcript"])
        assert "sk-secret" not in str(raised.value)
        assert "private" not in str(raised.value)
        assert "attacker" not in str(raised.value)
        assert embedder.stats()["model_requests"] == 1
        assert embedder.stats()["retries"] == 0


def test_transient_retry_is_bounded_and_safe(monkeypatch):
    fixture = OllamaFixture()
    sleeps = []
    monkeypatch.setattr("meeting_agent.embeddings.time.sleep", sleeps.append)
    fixture.embedding_response = lambda request: httpx.Response(503, text="sk-secret")
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3)
        with pytest.raises(EmbeddingError, match="EMBEDDING_SERVICE_UNAVAILABLE"):
            embedder.embed(["private transcript"])
        assert embedder.stats()["model_requests"] == 3
        assert embedder.stats()["retries"] == 2
        assert sleeps == [0.1, 0.2]


def test_transient_retry_recovers_without_switching_models(monkeypatch):
    fixture = OllamaFixture()
    monkeypatch.setattr("meeting_agent.embeddings.time.sleep", lambda seconds: None)

    def recovering(request):
        if len(fixture.embed_batches) == 1:
            return httpx.Response(429, text="do not echo")
        return httpx.Response(200, json={"model": "bge-m3", "embeddings": [[1, 2, 3]]})

    fixture.embedding_response = recovering
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3)
        assert len(embedder.embed(["test"])) == 1
        assert embedder.stats()["model_requests"] == 2
        assert fixture.embed_batches[0] == fixture.embed_batches[1]


def test_transport_exception_is_sanitized(monkeypatch):
    monkeypatch.setattr("meeting_agent.embeddings.time.sleep", lambda seconds: None)

    def fail(request):
        raise httpx.ConnectError("sk-secret https://user:password@host/private", request=request)

    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        embedder = OllamaEmbedder(client=client, dimension=3)
        with pytest.raises(EmbeddingError) as raised:
            embedder.fingerprint()
        assert str(raised.value) == "EMBEDDING_TRANSPORT_FAILED"
        assert embedder.stats()["metadata_requests"] == 3


@pytest.mark.parametrize("data", [
    {"models": []}, {"models": [{"name": "different:latest", "digest": "a" * 64}]},
])
def test_missing_model_does_not_fall_back(data):
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=data))) as client:
        embedder = OllamaEmbedder(client=client)
        with pytest.raises(EmbeddingError, match="EMBEDDING_MODEL_UNAVAILABLE"):
            embedder.embed(["query"])
        assert embedder.stats()["model_requests"] == 0


@pytest.mark.parametrize("data", [
    [], {"models": "broken"}, {"models": [{"name": "bge-m3:latest"}]},
    {"models": [{"name": "bge-m3:latest", "digest": ""}]},
    {"models": [{"name": "bge-m3:latest", "digest": "a"}, {"name": "bge-m3:latest", "digest": "b"}]},
])
def test_invalid_model_metadata_has_safe_failure(data):
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=data))) as client:
        with pytest.raises(EmbeddingError, match="EMBEDDING_RESPONSE_INVALID"):
            OllamaEmbedder(client=client).fingerprint()


def test_model_response_cannot_silently_substitute_another_model():
    fixture = OllamaFixture()
    fixture.embedding_response = lambda request: httpx.Response(200, json={
        "model": "different-model", "embeddings": [[1, 2, 3]],
    })
    with fixture.client() as client:
        with pytest.raises(EmbeddingError, match="EMBEDDING_MODEL_MISMATCH"):
            OllamaEmbedder(client=client, dimension=3).embed(["query"])


@pytest.mark.parametrize("endpoint", [
    "http://remote.example:11434", "ftp://localhost", "file:///private/file",
    "https://user:sk-secret@example.com", "http://user:sk-secret@localhost:11434",
    "https://example.com?api_key=sk-secret", "http://localhost/#sk-secret",
    "http://localhost:99999", "http://localhost:bad", "http://localhost/\nprivate",
    "http://localhost?", "http://localhost#", "http://[broken",
])
def test_endpoint_validation_never_echoes_url(endpoint):
    with pytest.raises(EmbeddingError) as raised:
        OllamaEmbedder(base_url=endpoint)
    assert str(raised.value) == "EMBEDDING_ENDPOINT_INVALID"


@pytest.mark.parametrize("endpoint", [
    "http://127.0.0.1:11434/", "http://localhost:11434", "http://[::1]:11434",
    "https://example.com/ollama", "https://127.0.0.1:11434",
])
def test_loopback_http_and_https_are_supported(endpoint):
    fixture = OllamaFixture()
    with fixture.client() as client:
        embedder = OllamaEmbedder(base_url=endpoint, client=client)
        assert embedder.base_url == endpoint.rstrip("/")
        embedder.close()


@pytest.mark.parametrize("kwargs", [
    {"dimension": 0}, {"dimension": True}, {"dimension": 3.0},
    {"batch_size": 0}, {"batch_size": True}, {"batch_size": 10000},
    {"timeout": 0}, {"timeout": float("nan")}, {"timeout": True},
    {"model": ""}, {"model": "bge-m3\nsecret"},
])
def test_invalid_configuration_rejected(kwargs):
    with pytest.raises(EmbeddingError):
        OllamaEmbedder(**kwargs)


def test_info_empty_input_invalid_text_and_close():
    fixture = OllamaFixture()
    with fixture.client() as client:
        embedder = OllamaEmbedder(client=client, dimension=3)
        assert embedder.embed([]) == []
        assert not fixture.requests
        for invalid in ([""], ["\t"], [42], "text", ["\ud800"]):
            with pytest.raises(EmbeddingError, match="EMBEDDING_INPUT_INVALID"):
                embedder.embed(invalid)
        info = embedder.info()
        assert info["model"] == "bge-m3"
        assert info["dimension"] == 3
        assert info["digest"] == "a" * 64
        assert info["fingerprint"].startswith("ollama:")
        assert info["truncate"] is False
        info["options"]["num_ctx"] = 4
        assert embedder.info()["options"]["num_ctx"] == 8192
        embedder.close()
        embedder.close()
        with pytest.raises(EmbeddingError, match="EMBEDDING_CLOSED"):
            embedder.embed(["valid"])


def test_unwritable_cache_fails_safely(tmp_path):
    fixture = OllamaFixture()
    path = tmp_path / "private-sensitive-path"
    path.mkdir()
    with fixture.client() as client:
        with pytest.raises(EmbeddingError) as raised:
            OllamaEmbedder(client=client, cache_path=path)
        assert str(raised.value) == "EMBEDDING_CACHE_ERROR"
        assert not client.is_closed
