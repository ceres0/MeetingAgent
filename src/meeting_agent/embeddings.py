"""Strict Ollama dense embeddings and a rebuildable, content-addressed local cache.

The cache contains SHA-256 text hashes and vectors, never source text. It is still
derived meeting data and should receive the same filesystem protections. A tag is
checked even on a cache hit so replacing a local model cannot reuse old vectors.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import sqlite3
import struct
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

_OPTIONS = {"num_ctx": 8192}
_NORMALIZATION = "l2-float32-le-v1"
_REQUEST_VERSION = "ollama-api-embed-dense-v1"
_TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 3


class EmbeddingError(RuntimeError):
    """An operational failure whose public representation contains only a safe code."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _endpoint(value: str) -> str:
    try:
        if not isinstance(value, str) or any(ord(char) <= 32 for char in value):
            raise ValueError
        parsed = urlparse(value)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "?" in value
            or "#" in value
            or parsed.scheme not in {"http", "https"}
        ):
            raise ValueError
        # Accessing .port also validates malformed/out-of-range ports.
        _ = parsed.port
        local = parsed.hostname.lower() == "localhost"
        try:
            local = local or ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            pass
        if parsed.scheme == "http" and not local:
            raise ValueError
        return value.rstrip("/")
    except (ValueError, TypeError):
        raise EmbeddingError("EMBEDDING_ENDPOINT_INVALID") from None


class OllamaEmbedder:
    """Batch BGE-M3 dense inference with explicit model identity and no truncation.

    All public operations are serialized per instance. A caller-provided HTTP
    client remains caller-owned; this class always supplies its own timeout and
    disables redirects. Transient failures receive at most two bounded retries.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "bge-m3",
        dimension: int = 1024,
        timeout: float = 120,
        batch_size: int = 16,
        cache_path: Path | None = None,
        client: httpx.Client | None = None,
        *,
        num_gpu: int | None = None,
    ):
        self.base_url = _endpoint(base_url)
        if not isinstance(model, str) or not model or len(model) > 256 or any(
            char.isspace() for char in model
        ):
            raise EmbeddingError("EMBEDDING_MODEL_INVALID")
        if type(dimension) is not int or not 1 <= dimension <= 65536:
            raise EmbeddingError("EMBEDDING_DIMENSION_INVALID")
        if type(batch_size) is not int or not 1 <= batch_size <= 1024:
            raise EmbeddingError("EMBEDDING_BATCH_SIZE_INVALID")
        if num_gpu is not None and (type(num_gpu) is not int or num_gpu < 0):
            raise EmbeddingError("EMBEDDING_NUM_GPU_INVALID")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (float, int))
            or not math.isfinite(timeout)
            or not 0 < timeout <= 3600
        ):
            raise EmbeddingError("EMBEDDING_TIMEOUT_INVALID")
        self.model = model
        self.dimension = dimension
        self.timeout = timeout
        self.batch_size = batch_size
        self._options = dict(_OPTIONS)
        if num_gpu is not None:
            self._options["num_gpu"] = num_gpu
        self._lock = threading.RLock()
        self._digest: str | None = None
        self._fingerprint: str | None = None
        self._drifted = False
        self._closed = False
        self._owned_client = client is None
        self._client = client or httpx.Client(timeout=timeout, trust_env=False)
        self._cache: sqlite3.Connection | None = None
        self._stats: dict[str, int | float] = {
            "embed_calls": 0,
            "texts_requested": 0,
            "unique_texts_requested": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "cache_invalid_entries": 0,
            "embedded_texts": 0,
            "model_requests": 0,
            "metadata_requests": 0,
            "retries": 0,
            "embedding_seconds": 0.0,
            "metadata_seconds": 0.0,
            "cache_seconds": 0.0,
            "latency_seconds": 0.0,
            "model_total_duration_ns": 0,
            "prompt_eval_count": 0,
        }
        if cache_path is not None:
            try:
                path = Path(cache_path)
                path.parent.mkdir(parents=True, exist_ok=True)
                self._cache = sqlite3.connect(path, timeout=10, check_same_thread=False)
                self._cache.execute("PRAGMA journal_mode=WAL")
                self._cache.execute(
                    "CREATE TABLE IF NOT EXISTS embedding_cache ("
                    "fingerprint TEXT NOT NULL, text_hash TEXT NOT NULL, vector BLOB NOT NULL, "
                    "PRIMARY KEY (fingerprint, text_hash))"
                )
                self._cache.commit()
            except (OSError, sqlite3.Error, TypeError, ValueError):
                self.close()
                raise EmbeddingError("EMBEDDING_CACHE_ERROR") from None

    def _open(self) -> None:
        if self._closed:
            raise EmbeddingError("EMBEDDING_CLOSED")
        if self._drifted:
            raise EmbeddingError("EMBEDDING_MODEL_CHANGED")

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        model_request = path == "/api/embed"
        request_key = "model_requests" if model_request else "metadata_requests"
        duration_key = "embedding_seconds" if model_request else "metadata_seconds"
        for attempt in range(_MAX_ATTEMPTS):
            self._stats[request_key] += 1
            started = time.perf_counter()
            response = None
            try:
                response = self._client.request(
                    method,
                    self.base_url + path,
                    json=payload,
                    timeout=self.timeout,
                    follow_redirects=False,
                )
            except httpx.RequestError:
                if attempt == _MAX_ATTEMPTS - 1:
                    raise EmbeddingError("EMBEDDING_TRANSPORT_FAILED") from None
            finally:
                self._stats[duration_key] += time.perf_counter() - started
            if response is not None:
                if response.status_code == 200:
                    try:
                        data = response.json()
                    except (ValueError, UnicodeError):
                        raise EmbeddingError("EMBEDDING_RESPONSE_INVALID") from None
                    if not isinstance(data, dict):
                        raise EmbeddingError("EMBEDDING_RESPONSE_INVALID")
                    return data
                if response.status_code not in _TRANSIENT_STATUSES:
                    code = {
                        400: "EMBEDDING_INPUT_REJECTED",
                        401: "EMBEDDING_AUTH_FAILED",
                        403: "EMBEDDING_AUTH_FAILED",
                        404: "EMBEDDING_MODEL_UNAVAILABLE" if model_request else "EMBEDDING_API_UNSUPPORTED",
                    }.get(response.status_code, "EMBEDDING_HTTP_FAILED")
                    raise EmbeddingError(code)
                if attempt == _MAX_ATTEMPTS - 1:
                    raise EmbeddingError("EMBEDDING_SERVICE_UNAVAILABLE")
            self._stats["retries"] += 1
            time.sleep(0.1 * (2 ** attempt))
        raise EmbeddingError("EMBEDDING_TRANSPORT_FAILED")  # Defensive, unreachable.

    def _check_model(self) -> str:
        self._open()
        data = self._request("GET", "/api/tags")
        models = data.get("models")
        if not isinstance(models, list):
            raise EmbeddingError("EMBEDDING_RESPONSE_INVALID")
        # Ollama expands a missing tag to :latest, including names with registry ports.
        name = self.model if ":" in self.model.rsplit("/", 1)[-1] else self.model + ":latest"
        matches = [
            entry for entry in models
            if isinstance(entry, dict) and (entry.get("name") == name or entry.get("model") == name)
        ]
        if not matches:
            raise EmbeddingError("EMBEDDING_MODEL_UNAVAILABLE")
        digests = {entry.get("digest") for entry in matches if isinstance(entry.get("digest"), str)}
        if len(digests) != 1:
            raise EmbeddingError("EMBEDDING_RESPONSE_INVALID")
        digest = digests.pop()
        if not digest or len(digest) > 256 or any(char.isspace() for char in digest):
            raise EmbeddingError("EMBEDDING_RESPONSE_INVALID")
        if self._digest is not None and self._digest != digest:
            self._drifted = True
            raise EmbeddingError("EMBEDDING_MODEL_CHANGED")
        if self._digest is None:
            self._digest = digest
            identity = {
                "provider": "ollama",
                "model": name,
                "digest": digest,
                "dimension": self.dimension,
                "normalization": _NORMALIZATION,
                "truncate": False,
                "options": self._options,
                "request_version": _REQUEST_VERSION,
            }
            self._fingerprint = "ollama:" + hashlib.sha256(
                json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
        assert self._fingerprint is not None
        return self._fingerprint

    def fingerprint(self) -> str:
        with self._lock:
            return self._check_model()

    def info(self) -> dict:
        with self._lock:
            fingerprint = self._check_model()
            return {
                "provider": "ollama",
                "model": self.model,
                "digest": self._digest,
                "dimension": self.dimension,
                "fingerprint": fingerprint,
                "normalization": _NORMALIZATION,
                "truncate": False,
                "options": dict(self._options),
                "request_version": _REQUEST_VERSION,
                "cache_enabled": self._cache is not None,
            }

    def _normalize(self, vector: object) -> list[float]:
        if not isinstance(vector, (list, tuple)) or len(vector) != self.dimension:
            raise EmbeddingError("EMBEDDING_DIMENSION_MISMATCH")
        if any(type(value) not in (int, float) for value in vector):
            raise EmbeddingError("EMBEDDING_VECTOR_INVALID")
        try:
            values = [float(value) for value in vector]
        except (OverflowError, ValueError):
            raise EmbeddingError("EMBEDDING_VECTOR_INVALID") from None
        if not all(math.isfinite(value) for value in values):
            raise EmbeddingError("EMBEDDING_VECTOR_INVALID")
        scale = max(abs(value) for value in values)
        if scale == 0:
            raise EmbeddingError("EMBEDDING_VECTOR_INVALID")
        # Scaling avoids overflow/underflow when validating a provider response.
        scaled = [value / scale for value in values]
        norm = math.sqrt(math.fsum(value * value for value in scaled))
        normalized = [value / norm for value in scaled]
        return list(struct.unpack(f"<{self.dimension}f", struct.pack(f"<{self.dimension}f", *normalized)))

    def _cached(self, fingerprint: str, text_hash: str) -> list[float] | None:
        if self._cache is None:
            return None
        started = time.perf_counter()
        try:
            row = self._cache.execute(
                "SELECT vector FROM embedding_cache WHERE fingerprint=? AND text_hash=?",
                (fingerprint, text_hash),
            ).fetchone()
            if row is None:
                return None
            try:
                blob = row[0]
                if not isinstance(blob, bytes) or len(blob) != self.dimension * 4:
                    raise EmbeddingError("EMBEDDING_CACHE_ENTRY_INVALID")
                raw = list(struct.unpack(f"<{self.dimension}f", blob))
                self._normalize(raw)
                if not math.isclose(math.fsum(value * value for value in raw), 1, abs_tol=1e-5):
                    raise EmbeddingError("EMBEDDING_CACHE_ENTRY_INVALID")
                return raw
            except (EmbeddingError, struct.error):
                self._stats["cache_invalid_entries"] += 1
                self._cache.execute(
                    "DELETE FROM embedding_cache WHERE fingerprint=? AND text_hash=?",
                    (fingerprint, text_hash),
                )
                self._cache.commit()
                return None
        except sqlite3.Error:
            raise EmbeddingError("EMBEDDING_CACHE_ERROR") from None
        finally:
            self._stats["cache_seconds"] += time.perf_counter() - started

    def _store(self, fingerprint: str, records: list[tuple[str, list[float]]]) -> None:
        if self._cache is None:
            return
        started = time.perf_counter()
        try:
            with self._cache:
                self._cache.executemany(
                    "INSERT OR REPLACE INTO embedding_cache (fingerprint,text_hash,vector) VALUES (?,?,?)",
                    [
                        (fingerprint, text_hash, struct.pack(f"<{self.dimension}f", *vector))
                        for text_hash, vector in records
                    ],
                )
        except (sqlite3.Error, struct.error):
            raise EmbeddingError("EMBEDDING_CACHE_ERROR") from None
        finally:
            self._stats["cache_seconds"] += time.perf_counter() - started

    def embed(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            self._open()
            if not isinstance(texts, list) or any(not isinstance(text, str) or not text.strip() for text in texts):
                raise EmbeddingError("EMBEDDING_INPUT_INVALID")
            if not texts:
                return []
            started = time.perf_counter()
            self._stats["embed_calls"] += 1
            self._stats["texts_requested"] += len(texts)
            try:
                fingerprint = self._check_model()
                hashes: list[str] = []
                unique: dict[str, str] = {}
                for text in texts:
                    try:
                        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    except UnicodeError:
                        raise EmbeddingError("EMBEDDING_INPUT_INVALID") from None
                    hashes.append(text_hash)
                    unique.setdefault(text_hash, text)
                self._stats["unique_texts_requested"] += len(unique)
                vectors: dict[str, list[float]] = {}
                missing: list[str] = []
                for text_hash in unique:
                    cached = self._cached(fingerprint, text_hash)
                    if cached is None:
                        self._stats["cache_misses"] += 1
                        missing.append(text_hash)
                    else:
                        self._stats["cache_hits"] += 1
                        vectors[text_hash] = cached
                pending: list[tuple[str, list[float]]] = []
                for offset in range(0, len(missing), self.batch_size):
                    batch = missing[offset:offset + self.batch_size]
                    result = self._request("POST", "/api/embed", {
                        "model": self.model,
                        "input": [unique[text_hash] for text_hash in batch],
                        "truncate": False,
                        "options": dict(self._options),
                    })
                    name = self.model if ":" in self.model.rsplit("/", 1)[-1] else self.model + ":latest"
                    if result.get("model") not in {self.model, name}:
                        raise EmbeddingError("EMBEDDING_MODEL_MISMATCH")
                    embeddings = result.get("embeddings")
                    if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                        raise EmbeddingError("EMBEDDING_COUNT_MISMATCH")
                    normalized = [self._normalize(vector) for vector in embeddings]
                    # Detect a retag/replacement during inference before persisting anything.
                    self._check_model()
                    self._stats["embedded_texts"] += len(batch)
                    for key in ("total_duration", "prompt_eval_count"):
                        value = result.get(key)
                        if type(value) is int and value >= 0:
                            metric = "model_total_duration_ns" if key == "total_duration" else key
                            self._stats[metric] += value
                    for text_hash, vector in zip(batch, normalized, strict=True):
                        vectors[text_hash] = vector
                        pending.append((text_hash, vector))
                # A failed later batch must not leave a partially populated cache.
                self._store(fingerprint, pending)
                return [list(vectors[text_hash]) for text_hash in hashes]
            finally:
                self._stats["latency_seconds"] += time.perf_counter() - started

    def stats(self) -> dict:
        with self._lock:
            return dict(self._stats)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._cache is not None:
                self._cache.close()
                self._cache = None
            if self._owned_client:
                self._client.close()
