"""Search context is an auditable index representation, never citation authority."""

import hashlib
import json

import httpx
import pytest
from pydantic import ValidationError
from test_vector_index import FakeEmbedder, FakeQdrant

from meeting_agent.chunk_context import render_child_search_text
from meeting_agent.schemas import Chunk, RetrievalFilters, SourceContextSpan
from meeting_agent.vector_index import IndexIntegrityError, IndexNotReady, QdrantIndex


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture
def context_index(tmp_path):
    backend = FakeQdrant()
    embedder = FakeEmbedder()
    client = httpx.Client(transport=httpx.MockTransport(backend))
    index = QdrantIndex("http://localhost:6333", "context", embedder,
                        tmp_path / "manifest.sqlite3", dimension=2, client=client)
    texts = ["Alice: Which battery should we use?\n", "Bob: This option lasts two days.\n",
             "Carol: Budget stays at twenty euros.\n"]
    chunks = []
    offset = 0
    for ordinal, text in enumerate(texts):
        chunks.append(Chunk(chunk_id=f"child-{ordinal}", meeting_id="meeting", ordinal=ordinal,
                            text=text, char_start=offset, char_end=offset + len(text),
                            line_start=ordinal + 1, line_end=ordinal + 1,
                            speaker=["Alice", "Bob", "Carol"][ordinal],
                            topic="battery" if ordinal < 2 else "cost",
                            timestamp_start=ordinal * 10, timestamp_end=ordinal * 10 + 5))
        offset += len(text)
    yield index, backend, embedder, chunks
    index.close()
    client.close()


def _contextualize(chunks):
    source = "".join(chunk.text for chunk in chunks)
    span = SourceContextSpan(char_start=chunks[0].char_start, char_end=chunks[0].char_end,
                             role="question")
    child = chunks[1]
    contextual = child.model_copy(update={
        "search_text": render_child_search_text(child, source, [span]),
        "search_context_spans": [span], "search_context_reason": "deictic_opening",
    })
    return [chunks[0], contextual, *chunks[2:]]


def test_context_embeddings_preserve_source_bodies_and_keep_manifest_text_free(context_index):
    index, backend, embedder, plain = context_index
    chunks = _contextualize(plain)
    original = plain[1].model_dump()
    built = index.build("workspace", "meeting", chunks)
    assert embedder.calls == [[plain[0].text, chunks[1].search_text, plain[2].text]]
    assert chunks[1].search_text.endswith(plain[1].text)
    for field in ("text", "char_start", "char_end", "line_start", "line_end", "speaker", "topic",
                  "timestamp_start", "timestamp_end", "parent_id"):
        assert chunks[1].model_dump()[field] == original[field]
    payloads = {point["payload"]["source_chunk_id"]: point["payload"]
                for point in backend.points.values()}
    contextual_payload = payloads[plain[1].chunk_id]
    assert contextual_payload["text_sha256"] == _hash(plain[1].text)
    assert contextual_payload["search_text_sha256"] == _hash(chunks[1].search_text)
    assert contextual_payload["search_context_spans"] == [
        span.model_dump() for span in chunks[1].search_context_spans]
    for payload in payloads.values():
        assert "search_text" not in payload and "text" not in payload
        assert all(chunk.text not in _canonical(payload) for chunk in chunks)
    assert "search_text_sha256" not in payloads[plain[0].chunk_id]
    assert index.status("workspace", "meeting", chunks)["index_version"] == built["index_version"]


def test_plain_manifest_and_identity_are_byte_identical_to_legacy_v2(context_index):
    index, _, embedder, chunks = context_index
    # Independent copy of the pre-context v2 wire contract. New optional model
    # fields must not silently force every existing index to rebuild.
    legacy_manifest = [{
        "source_chunk_id": chunk.chunk_id, "text_sha256": _hash(chunk.text),
        "ordinal": chunk.ordinal, "char_start": chunk.char_start, "char_end": chunk.char_end,
        "line_start": chunk.line_start, "line_end": chunk.line_end,
        "speaker": chunk.speaker, "speakers": chunk.speakers,
        "timestamp_start": chunk.timestamp_start, "timestamp_end": chunk.timestamp_end,
        "topic": chunk.topic, "segments": [], "chunking_version": chunk.chunking_version,
    } for chunk in chunks]
    expected_hash = _hash(_canonical(legacy_manifest))
    expected_version = _hash(_canonical({
        "format": "qdrant-source-chunks-v2",
        "chunker_contract": "metadata-aware-children-v2:python-char-half-open:source-chunks-only",
        "dimension": 2, "embedding_fingerprint": embedder.fingerprint(),
        "chunks_sha256": expected_hash,
    }))
    context = index._context("workspace", "meeting", chunks)
    assert _canonical(context["manifest"]) == _canonical(legacy_manifest)
    assert context["chunks_sha256"] == expected_hash
    assert context["index_version"] == expected_version
    assert all(chunk.search_text is None and chunk.search_context_spans == []
               and chunk.search_context_reason is None for chunk in chunks)


def test_context_versions_change_while_source_hash_and_parent_independence_remain(context_index):
    index, backend, embedder, plain = context_index
    baseline = index.build("workspace", "meeting", plain)
    chunks = _contextualize(plain)
    assert index.status("workspace", "meeting", chunks)["status"] == "missing"
    with pytest.raises(IndexNotReady):
        index.search("workspace", "meeting", chunks, "Which battery?")
    enriched = index.build("workspace", "meeting", chunks)
    assert enriched["index_version"] != baseline["index_version"]
    original_points = set(backend.points)
    updated = [chunk.model_copy(update={"parent_id": "another-parent"}) for chunk in chunks]
    assert index.build("workspace", "meeting", updated)["reused"] is True
    assert set(backend.points) == original_points
    assert len(embedder.calls) == 2
    original_context = index._context("workspace", "meeting", chunks)
    changed_reason = [chunks[0], chunks[1].model_copy(update={"search_context_reason": "previous_clause"}),
                      *chunks[2:]]
    changed = index._context("workspace", "meeting", changed_reason)
    assert changed["index_version"] != original_context["index_version"]
    assert [entry["text_sha256"] for entry in changed["manifest"]] == [
        entry["text_sha256"] for entry in original_context["manifest"]]
    span = chunks[1].search_context_spans[0].model_copy(update={"role": "antecedent"})
    updated[1] = chunks[1].model_copy(update={
        "search_context_spans": [span],
        "search_text": render_child_search_text(chunks[1], "".join(c.text for c in chunks), [span]),
    })
    assert index._context("workspace", "meeting", updated)["index_version"] != enriched["index_version"]


@pytest.mark.parametrize("filters,expected", [
    (RetrievalFilters(speaker="Alice"), ["child-0"]),
    (RetrievalFilters(speaker="Bob"), ["child-1"]),
    (RetrievalFilters(timestamp_end=5), ["child-0"]),
    (RetrievalFilters(topic="cost"), ["child-2"]),
])
def test_context_cannot_expand_exact_metadata_filter_eligibility(context_index, filters, expected):
    index, _, _, plain = context_index
    chunks = _contextualize(plain)
    index.build("workspace", "meeting", chunks)
    hits = index.search("workspace", "meeting", chunks, "Which battery?", filters=filters)
    assert [hit["chunk_id"] for hit in hits] == expected
    assert all(set(hit) == {"chunk_id", "rank", "score"} for hit in hits)


@pytest.mark.parametrize("mutation", [
    "foreign_meeting", "foreign_text", "missing_child", "missing_span", "overlap", "out_of_range",
    "string_range", "blank", "missing_search_text", "source_gap", "duplicate_source", "forged_label",
])
def test_invalid_context_fails_before_any_embedding_or_network(context_index, mutation):
    index, backend, embedder, plain = context_index
    chunks = _contextualize(plain)
    contextual = chunks[1]
    span = contextual.search_context_spans[0]
    update = {}
    if mutation == "foreign_meeting":
        chunks[0] = chunks[0].model_copy(update={"meeting_id": "foreign"})
    elif mutation == "foreign_text":
        update["search_text"] = contextual.search_text.replace(plain[0].text, "FOREIGN PRIVATE SOURCE")
    elif mutation == "missing_child":
        update["search_text"] = contextual.search_text.replace(contextual.text, "")
    elif mutation == "missing_span":
        update["search_context_spans"] = []
    elif mutation == "overlap":
        update["search_context_spans"] = [span, span]
    elif mutation == "out_of_range":
        update["search_context_spans"] = [span.model_copy(update={"char_end": 10000})]
    elif mutation == "string_range":
        update["search_context_spans"] = [span.model_copy(update={"char_start": "0"})]
    elif mutation == "blank":
        update["search_text"] = "\n "
    elif mutation == "missing_search_text":
        update["search_text"] = None
    elif mutation == "source_gap":
        chunks[0] = chunks[0].model_copy(update={"char_start": 1, "text": chunks[0].text[1:]})
    elif mutation == "duplicate_source":
        chunks.append(chunks[0].model_copy(update={"chunk_id": "overlapping-source"}))
    else:
        update["search_text"] = contextual.search_text.replace("Current utterance:", "Alice said:")
    chunks[1] = contextual.model_copy(update=update)
    with pytest.raises(IndexIntegrityError):
        index.build("workspace", "meeting", chunks)
    assert backend.requests == []
    assert embedder.calls == []


@pytest.mark.parametrize("field,value", [
    ("search_text_sha256", "forged"), ("search_context_reason", "different"),
    ("search_context_spans", []),
])
def test_context_payload_tampering_rejects_results(context_index, field, value):
    index, backend, _, plain = context_index
    chunks = _contextualize(plain)
    index.build("workspace", "meeting", chunks)

    def tamper(points):
        for point in points:
            if point["payload"]["source_chunk_id"] == "child-1":
                point["payload"][field] = value
        return points

    backend.query_transform = tamper
    with pytest.raises(IndexIntegrityError):
        index.search("workspace", "meeting", chunks, "Which battery?")


@pytest.mark.parametrize("fields", [
    {"char_start": -1, "char_end": 2}, {"char_start": 1, "char_end": 1},
    {"char_start": 2, "char_end": 1}, {"char_start": 0, "char_end": 0},
    {"char_start": True, "char_end": 2}, {"char_start": 0, "char_end": 2.0},
    {"char_start": "0", "char_end": 2}, {"char_start": 0, "char_end": 2, "role": "summary"},
    {"char_start": 0, "char_end": 2, "text": "invented"},
])
def test_source_context_span_contract_rejects_invalid_or_coerced_ranges(fields):
    with pytest.raises(ValidationError):
        SourceContextSpan.model_validate({"role": "question", **fields})


@pytest.mark.parametrize("search_text", ["", " ", "\n\t"])
def test_blank_search_representation_rejected_at_schema_boundary(context_index, search_text):
    _, _, _, chunks = context_index
    with pytest.raises(ValidationError, match="search_text must contain text"):
        Chunk.model_validate({**chunks[0].model_dump(), "search_text": search_text})
