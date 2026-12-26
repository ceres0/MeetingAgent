"""A rebuildable Qdrant projection of authoritative, meeting-scoped source chunks.

Readiness lives in a small, separate SQLite manifest. It is deliberately not a
transaction with the application database or Qdrant: pending/failed versions
are never queried, and a completed upsert is checked by an exact scoped count.
Old source/model versions remain independent and can be removed by an explicit
maintenance operation. No source transcript or credentials enter the manifest.
"""

from __future__ import annotations

import fcntl
import hashlib
import ipaddress
import json
import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote, urlsplit
from uuid import NAMESPACE_URL, uuid5

import httpx

from meeting_agent.chunk_context import render_child_search_text
from meeting_agent.metadata_filters import filter_chunks
from meeting_agent.schemas import Chunk, RetrievalFilters, SourceContextSpan

INDEX_FORMAT_VERSION = "qdrant-source-chunks-v2"
# Actual chunk boundaries, ordinals and hashes are also part of every version,
# so changing the chunk size changes the version whenever it changes the input.
CHUNKER_CONTRACT = "metadata-aware-children-v2:python-char-half-open:source-chunks-only"
UPSERT_BATCH_SIZE = 64
_TRANSIENT_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


class VectorIndexError(RuntimeError):
    """A safe-to-log backend error, without provider bodies, URLs or credentials."""


class IndexNotReady(VectorIndexError):
    """No completed index exists for the current source and embedding version."""


class IndexIntegrityError(VectorIndexError):
    """A backend result cannot be reconciled with authoritative source chunks."""


class VectorConfigurationError(VectorIndexError):
    """The backend or embedding configuration is incompatible with this index."""


class _Embedder(Protocol):
    def fingerprint(self) -> str: ...

    def info(self) -> dict[str, Any]: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _search_context_manifest(chunks: list[Chunk]) -> dict[str, dict]:
    """Verify search-only context against the complete authoritative child source.

    A contextual input contains exactly the referenced source snippets followed
    by the original child, with deterministic provenance labels. No generated
    paraphrase, foreign-meeting text or uncited helper text can enter an embedding. Plain
    sources retain the v2 manifest and do not require a complete partition.
    """
    contextual = [chunk for chunk in chunks if chunk.search_text is not None
                  or chunk.search_context_spans or chunk.search_context_reason is not None]
    if not contextual:
        return {}
    ordered = sorted(chunks, key=lambda chunk: (chunk.char_start, chunk.char_end))
    previous_end = 0
    for chunk in ordered:
        if chunk.char_start != previous_end:
            raise IndexIntegrityError("Contextual search requires a complete non-overlapping source partition.")
        previous_end = chunk.char_end
    source = "".join(chunk.text for chunk in ordered)
    entries = {}
    for chunk in contextual:
        if not isinstance(chunk.search_text, str) or not chunk.search_text.strip():
            raise IndexIntegrityError("Contextual search requires nonempty search text.")
        if (chunk.search_context_reason is not None
                and (not isinstance(chunk.search_context_reason, str)
                     or not chunk.search_context_reason.strip())):
            raise IndexIntegrityError("Search context reason must be nonempty when provided.")
        context_end = 0
        for span in chunk.search_context_spans:
            # model_copy bypasses validation; verify even already-instantiated
            # spans before slicing source or sending anything to the embedder.
            if (not isinstance(span, SourceContextSpan)
                    or type(span.char_start) is not int or type(span.char_end) is not int
                    or not 0 <= span.char_start < span.char_end <= len(source)
                    or span.char_start < context_end
                    or (span.char_start < chunk.char_end and span.char_end > chunk.char_start)
                    or span.role not in {"antecedent", "question", "previous_clause"}):
                raise IndexIntegrityError("Search context spans must be ordered exact external source ranges.")
            context_end = span.char_end
        if chunk.search_text != render_child_search_text(chunk, source, chunk.search_context_spans):
            raise IndexIntegrityError("Search text does not match its authoritative source context and child.")
        entries[chunk.chunk_id] = {
            "search_text_sha256": _sha256(chunk.search_text),
            "search_context_spans": [span.model_dump(mode="json") for span in chunk.search_context_spans],
            "search_context_reason": chunk.search_context_reason,
        }
    return entries


def _validate_url(value: str) -> str:
    """Permit local HTTP or authenticated-by-TLS HTTPS; never URL credentials."""
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except (TypeError, ValueError):
        raise VectorConfigurationError("Invalid Qdrant base URL.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or "?" in value
        or "#" in value
        or any(character.isspace() for character in value)
        or "\\" in value
        or (port is not None and port < 1)
    ):
        raise VectorConfigurationError("Invalid Qdrant base URL.")
    if parsed.scheme == "http":
        try:
            loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = hostname.lower().rstrip(".") == "localhost"
        if not loopback:
            raise VectorConfigurationError("Qdrant HTTP requires a loopback address; use HTTPS otherwise.")
    return value.rstrip("/")


class QdrantIndex:
    """Use Qdrant's HTTP API, while treating SQLite chunks as the source of truth.

    An injected client is owned by its caller. Redirects are always disabled to
    avoid sending an API key to a different host. Build calls sharing one
    metadata path hold a local file lock (including during embedding), so a
    concurrent duplicate build reuses the first completed version. SQLite write
    transactions remain short and never span an HTTP request.
    """

    def __init__(
        self,
        base_url: str,
        collection: str,
        embedder: _Embedder,
        metadata_path: str | Path,
        dimension: int = 1024,
        timeout: float = 30,
        client: httpx.Client | None = None,
        api_key: Any = None,
    ) -> None:
        self.base_url = _validate_url(base_url)
        if not isinstance(collection, str) or not collection.strip():
            raise VectorConfigurationError("Qdrant collection must be a nonempty string.")
        if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension < 1:
            raise VectorConfigurationError("Embedding dimension must be a positive integer.")
        if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise VectorConfigurationError("Qdrant timeout must be positive and finite.")
        if str(metadata_path) == ":memory:":
            raise VectorConfigurationError("Vector metadata requires a persistent file path.")
        self.collection = collection
        self.embedder = embedder
        self.dimension = dimension
        self.timeout = timeout
        self.metadata_path = Path(metadata_path).expanduser().resolve()
        self.metadata_path.parent.mkdir(parents=True, exist_ok=True)
        self._collection_path = "/collections/" + quote(collection, safe="")
        self._service_key = _sha256(_canonical([self.base_url, collection, dimension]))
        self._owns_client = client is None
        self._client = client if client is not None else httpx.Client(timeout=timeout, trust_env=False)
        secret = api_key.get_secret_value() if hasattr(api_key, "get_secret_value") else api_key
        if secret is not None and not isinstance(secret, str):
            raise VectorConfigurationError("Qdrant API key must be a string or SecretStr.")
        self._headers = {"api-key": secret} if secret else {}
        with self._build_lock(), self._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS vector_index_builds (
                    service_key TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    meeting_id TEXT NOT NULL,
                    index_version TEXT NOT NULL,
                    embedding_fingerprint TEXT NOT NULL,
                    chunks_sha256 TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending', 'ready', 'failed')),
                    last_error TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(service_key, workspace_id, meeting_id, index_version)
                )
            """)

    def __repr__(self) -> str:
        return f"QdrantIndex(dimension={self.dimension})"

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.metadata_path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @contextmanager
    def _build_lock(self) -> Iterator[None]:
        with Path(str(self.metadata_path) + ".lock").open("a+b") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _request(
        self, method: str, suffix: str = "", *, body: dict | None = None,
        accepted: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        # Upsert is idempotent, query/count are reads, and create tolerates a
        # conflict. Thus exactly one transient retry is safe for these calls.
        for attempt in range(2):
            try:
                response = self._client.request(
                    method, self.base_url + self._collection_path + suffix,
                    json=body, headers=self._headers, timeout=self.timeout,
                    follow_redirects=False,
                )
            except httpx.RequestError:
                if attempt == 0:
                    continue
                raise VectorIndexError("Qdrant transport request failed after one retry.") from None
            if response.status_code in accepted:
                return response
            if attempt == 0 and response.status_code in _TRANSIENT_STATUSES:
                continue
            raise VectorIndexError(f"Qdrant request failed (HTTP {response.status_code}).")
        raise AssertionError("unreachable")

    @staticmethod
    def _result(response: httpx.Response) -> Any:
        try:
            body = response.json()
            if not isinstance(body, dict) or "result" not in body:
                raise ValueError
            if "status" in body and body["status"] != "ok":
                raise ValueError
            return body["result"]
        except (ValueError, TypeError):
            raise VectorIndexError("Qdrant returned an invalid response.") from None

    def _fingerprint(self) -> str:
        try:
            fingerprint = self.embedder.fingerprint()
        except Exception:
            raise VectorIndexError("Embedding model fingerprint is unavailable.") from None
        if not isinstance(fingerprint, str) or not fingerprint.strip():
            raise VectorConfigurationError("Embedding model fingerprint must be nonempty.")
        return fingerprint

    def _context(self, workspace_id: str, meeting_id: str, chunks: list[Chunk]) -> dict:
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise VectorConfigurationError("A nonempty workspace scope is required.")
        if not isinstance(meeting_id, str) or not meeting_id.strip():
            raise VectorConfigurationError("A nonempty meeting scope is required.")
        seen: set[str] = set()
        for chunk in chunks:
            if chunk.meeting_id != meeting_id or not chunk.chunk_id or chunk.chunk_id in seen:
                raise IndexIntegrityError("Source chunks must have unique IDs and match the meeting scope.")
            if (
                chunk.char_start < 0 or chunk.char_end - chunk.char_start != len(chunk.text)
                or chunk.line_start < 1 or chunk.line_end < chunk.line_start or chunk.ordinal < 0
            ):
                raise IndexIntegrityError("Source chunk offsets are invalid.")
            seen.add(chunk.chunk_id)
        ordered = sorted(chunks, key=lambda chunk: (chunk.ordinal, chunk.chunk_id))
        contextual_manifest = _search_context_manifest(ordered)
        manifest = [{
            "source_chunk_id": chunk.chunk_id, "text_sha256": _sha256(chunk.text),
            "ordinal": chunk.ordinal, "char_start": chunk.char_start, "char_end": chunk.char_end,
            "line_start": chunk.line_start, "line_end": chunk.line_end,
            "speaker": chunk.speaker, "speakers": chunk.speakers,
            "timestamp_start": chunk.timestamp_start, "timestamp_end": chunk.timestamp_end,
            "topic": chunk.topic,
            "segments": [segment.model_dump(mode="json") for segment in chunk.segments],
            "chunking_version": chunk.chunking_version,
            **contextual_manifest.get(chunk.chunk_id, {}),
            # Parent mapping is authoritative application state, never index
            # identity: changing return context must preserve child rankings.
        } for chunk in ordered]
        fingerprint = self._fingerprint()
        chunks_sha256 = _sha256(_canonical(manifest))
        index_version = _sha256(_canonical({
            "format": INDEX_FORMAT_VERSION, "chunker_contract": CHUNKER_CONTRACT,
            "dimension": self.dimension, "embedding_fingerprint": fingerprint,
            "chunks_sha256": chunks_sha256,
        }))
        return {
            "workspace_id": workspace_id, "meeting_id": meeting_id,
            "index_version": index_version, "embedding_fingerprint": fingerprint,
            "chunks_sha256": chunks_sha256, "chunk_count": len(chunks),
            "chunks": ordered, "manifest": manifest,
        }

    def _record(self, context: dict) -> dict | None:
        with self._connect() as connection:
            row = connection.execute("""
                SELECT status, last_error, updated_at FROM vector_index_builds
                WHERE service_key=? AND workspace_id=? AND meeting_id=? AND index_version=?
            """, (self._service_key, context["workspace_id"], context["meeting_id"],
                  context["index_version"])).fetchone()
        return dict(row) if row is not None else None

    def _save(self, context: dict, status: str, error: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO vector_index_builds (
                    service_key, workspace_id, meeting_id, index_version,
                    embedding_fingerprint, chunks_sha256, chunk_count, status, last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(service_key, workspace_id, meeting_id, index_version) DO UPDATE SET
                    status=excluded.status, last_error=excluded.last_error, updated_at=excluded.updated_at
            """, (
                self._service_key, context["workspace_id"], context["meeting_id"],
                context["index_version"], context["embedding_fingerprint"],
                context["chunks_sha256"], context["chunk_count"], status, error,
                datetime.now(UTC).isoformat(),
            ))

    def _summary(self, context: dict, record: dict | None) -> dict:
        return {
            **{key: context[key] for key in (
                "workspace_id", "meeting_id", "index_version", "embedding_fingerprint",
                "chunks_sha256", "chunk_count",
            )},
            "collection": self.collection, "dimension": self.dimension,
            "status": record["status"] if record else "missing",
            "last_error": record["last_error"] if record else None,
            "updated_at": record["updated_at"] if record else None,
        }

    def status(self, workspace_id: str, meeting_id: str, chunks: list[Chunk]) -> dict:
        """Read the local manifest for exactly this model/source version.

        This is the last build state, not a backend health probe. Build checks
        the remote count before reuse; search makes a fresh scoped request and
        raises if the service fails or any result fails source verification.
        """
        context = self._context(workspace_id, meeting_id, chunks)
        return self._summary(context, self._record(context))

    def _ensure_collection(self) -> None:
        response = self._request("GET", accepted=(200, 404))
        if response.status_code == 404:
            self._request("PUT", body={"vectors": {"size": self.dimension, "distance": "Cosine"}},
                          accepted=(200, 409))
            response = self._request("GET")
        result = self._result(response)
        try:
            vectors = result["config"]["params"]["vectors"]
            if (
                not isinstance(vectors, dict) or vectors.get("size") != self.dimension
                or vectors.get("distance") != "Cosine"
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise VectorConfigurationError(
                "Qdrant collection must use the configured dimension and unnamed Cosine vectors."
            ) from None
        # These fields are always set by the server-side adapter, never by a
        # caller-supplied filter. Indexes keep filtering practical at larger size.
        for field_name in ("workspace_id", "meeting_id", "index_version", "source_chunk_id"):
            self._result(self._request("PUT", "/index?wait=true", body={
                "field_name": field_name, "field_schema": "keyword",
            }))

    @staticmethod
    def _filter(context: dict) -> dict:
        return {"must": [{"key": key, "match": {"value": context[key]}}
                         for key in ("workspace_id", "meeting_id", "index_version")]}

    def _count(self, context: dict) -> int:
        result = self._result(self._request("POST", "/points/count", body={
            "filter": self._filter(context), "exact": True,
        }))
        count = result.get("count") if isinstance(result, dict) else None
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise VectorIndexError("Qdrant returned an invalid count.")
        return count

    def _embed(self, texts: list[str]) -> list[list[float]]:
        try:
            vectors = self.embedder.embed(texts)
        except Exception:
            raise VectorIndexError("Embedding request failed.") from None
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise VectorConfigurationError("Embedding output count does not match input count.")
        for vector in vectors:
            if (
                not isinstance(vector, (list, tuple)) or len(vector) != self.dimension
                or any(isinstance(value, bool) or not isinstance(value, (int, float))
                       or not math.isfinite(value) for value in vector)
                or not any(value != 0 for value in vector)
            ):
                raise VectorConfigurationError("Embedding vectors must be finite, nonzero and match the configured dimension.")
        return vectors

    def _point_id(self, context: dict, chunk_id: str) -> str:
        return str(uuid5(NAMESPACE_URL, _canonical([
            # Endpoint aliases must not create duplicate points in the same
            # collection. Logical identity does not depend on connection URL.
            INDEX_FORMAT_VERSION, context["workspace_id"], context["meeting_id"],
            context["index_version"], chunk_id,
        ])))

    @staticmethod
    def _payload(context: dict, entry: dict) -> dict:
        return {
            **entry,
            **{key: context[key] for key in (
                "workspace_id", "meeting_id", "index_version", "embedding_fingerprint",
            )},
            "index_format": INDEX_FORMAT_VERSION, "chunker_contract": CHUNKER_CONTRACT,
        }

    def _delete_version(self, context: dict) -> None:
        result = self._result(self._request("POST", "/points/delete?wait=true", body={
            "filter": self._filter(context),
        }))
        if not isinstance(result, dict) or result.get("status") != "completed":
            raise VectorIndexError("Qdrant did not confirm the completed version deletion.")

    def build(
        self, workspace_id: str, meeting_id: str, chunks: list[Chunk], *, force: bool = False,
    ) -> dict:
        """Publish one source/model version, or explicitly rebuild its projection.

        Default reuse checks the remote count, not every point's payload/vector;
        it must not be treated as an integrity repair. ``force=True`` first marks
        this version pending, then deletes only its workspace/meeting/version
        projection before republishing authoritative chunks. This repairs both
        same-count corruption and unexpected extra points without deleting other
        meetings or versions. Failed deletion/upsert/count checks remain failed.
        """
        if not isinstance(force, bool):
            raise VectorConfigurationError("Vector rebuild force must be a boolean.")
        with self._build_lock():
            context = self._context(workspace_id, meeting_id, chunks)
            record = self._record(context)
            # Validate the remote collection/count even when a previous process
            # completed the manifest; local readiness cannot detect a deleted DB.
            if not force and record and record["status"] == "ready":
                self._ensure_collection()
                if self._count(context) == context["chunk_count"]:
                    return {**self._summary(context, record), "reused": True, "forced": False}
            self._save(context, "pending")
            try:
                self._ensure_collection()
                if force:
                    self._delete_version(context)
                source_chunks = context["chunks"]
                for offset in range(0, len(source_chunks), UPSERT_BATCH_SIZE):
                    batch = source_chunks[offset:offset + UPSERT_BATCH_SIZE]
                    vectors = self._embed([
                        chunk.search_text if chunk.search_text is not None else chunk.text
                        for chunk in batch
                    ])
                    points = [{
                        "id": self._point_id(context, chunk.chunk_id), "vector": vector,
                        "payload": self._payload(context, entry),
                    } for chunk, vector, entry in zip(
                        batch, vectors, context["manifest"][offset:offset + UPSERT_BATCH_SIZE],
                        strict=True,
                    )]
                    result = self._result(self._request("PUT", "/points?wait=true", body={"points": points}))
                    if not isinstance(result, dict) or result.get("status") != "completed":
                        raise VectorIndexError("Qdrant did not confirm the completed upsert.")
                if self._fingerprint() != context["embedding_fingerprint"]:
                    raise VectorConfigurationError("Embedding model changed during index construction.")
                if self._count(context) != context["chunk_count"]:
                    raise IndexIntegrityError("Qdrant count does not match the complete source manifest.")
                self._save(context, "ready")
            except Exception as error:
                # Exception class is safe even when an embedder or transport
                # attaches secret data to its original error message.
                self._save(context, "failed", type(error).__name__)
                if isinstance(error, VectorIndexError):
                    raise
                raise VectorIndexError("Vector index construction failed.") from None
            return {**self._summary(context, self._record(context)), "reused": False, "forced": force}

    def search(
        self, workspace_id: str, meeting_id: str, chunks: list[Chunk], query: str,
        limit: int = 20, exact: bool = True, filters: RetrievalFilters | None = None,
    ) -> list[dict]:
        """Search a ready version, verifying every hit against authoritative chunks.

        Cosine scores are ranking signals, not evidence-sufficiency scores. Any
        scope, source or point-ID mismatch rejects the whole response rather than
        silently accepting a partly corrupted result set. Metadata constraints
        select eligible source IDs before top-k while the full source manifest
        still identifies the built version.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise VectorConfigurationError("Vector search limit must be a positive integer.")
        if not isinstance(exact, bool):
            raise VectorConfigurationError("Vector search exact must be a boolean.")
        if not isinstance(query, str) or not query.strip():
            raise VectorConfigurationError("Vector search query must be nonempty.")
        context = self._context(workspace_id, meeting_id, chunks)
        eligible_ids = {chunk.chunk_id for chunk in filter_chunks(chunks, filters)}
        if not eligible_ids:
            return []
        record = self._record(context)
        if not record or record["status"] != "ready":
            raise IndexNotReady("Vector index is not ready for the current source and embedding version.")
        vector = self._embed([query])[0]
        if self._fingerprint() != context["embedding_fingerprint"]:
            raise IndexNotReady("Embedding model changed during query embedding.")
        query_filter = self._filter(context)
        if filters is not None:
            query_filter["must"].append({
                "key": "source_chunk_id", "match": {"any": sorted(eligible_ids)},
            })
        result = self._result(self._request("POST", "/points/query", body={
            "query": vector, "filter": query_filter, "limit": limit,
            "params": {"exact": exact}, "with_payload": True, "with_vector": False,
        }))
        points = result.get("points") if isinstance(result, dict) else None
        if not isinstance(points, list) or len(points) > limit:
            raise VectorIndexError("Qdrant returned an invalid query response.")
        if not exact and not points:
            # A nonempty source/version with no score threshold must have a
            # neighbor even in ANN mode. Missing remote points are a backend
            # integrity failure, not a successful evidence-free dense result.
            raise IndexIntegrityError("Qdrant ANN search returned no points for a nonempty source manifest.")
        if exact and len(points) != min(limit, len(eligible_ids)):
            # With no score threshold, an exact query over a complete version
            # must return all requested neighbors. A vanished collection/point
            # must not look like a valid, evidence-free answer to the caller.
            raise IndexIntegrityError("Qdrant exact search returned fewer points than the source manifest requires.")
        authority = {entry["source_chunk_id"]: entry for entry in context["manifest"]}
        seen: set[str] = set()
        hits: list[dict] = []
        for point in points:
            payload = point.get("payload") if isinstance(point, dict) else None
            chunk_id = payload.get("source_chunk_id") if isinstance(payload, dict) else None
            if not isinstance(chunk_id, str) or chunk_id not in eligible_ids or chunk_id in seen:
                raise IndexIntegrityError("Qdrant returned a duplicate, ineligible or unknown source chunk.")
            expected = self._payload(context, authority[chunk_id])
            if any(key not in payload or type(payload[key]) is not type(value)
                   or _canonical(payload[key]) != _canonical(value)
                   for key, value in expected.items()):
                raise IndexIntegrityError("Qdrant result failed source, scope or version verification.")
            if point.get("id") != self._point_id(context, chunk_id):
                raise IndexIntegrityError("Qdrant result has an unexpected point ID.")
            score = point.get("score")
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
                raise IndexIntegrityError("Qdrant returned an invalid score.")
            seen.add(chunk_id)
            hits.append({"chunk_id": chunk_id, "score": float(score), "rank": len(hits) + 1})
        return hits
