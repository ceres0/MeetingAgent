"""Opt-in CPU reranking of a short lexical candidate list. No model downloads.

Only verified ONNX/tokenizer data files are used. Cache keys are text digests,
with a small memory-only LRU for vectors. The original transcript is never
retained by the index between requests.
"""

import hashlib
import threading
from collections import OrderedDict
from pathlib import Path

WEIGHTS = "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"
TOKENIZER = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
WIDTH = 12


def verified(path, expected):
    with path.open("rb") as f:
        value = hashlib.file_digest(f, "sha256").hexdigest()
    if value != expected:
        raise ValueError("local ranking model fingerprint mismatch")
    return str(path)


def combine(sparse, dense):
    """Equal-weight fusion, breaking near-equal results in original rank order."""

    def normalize(values):
        lo, hi = min(values), max(values)
        return [(v - lo) / max(1e-8, hi - lo) for v in values]

    a, b = normalize(sparse), normalize(dense)
    return sorted(range(len(a)), key=lambda i: -(a[i] + b[i]))


class LocalReranker:
    def __init__(self, root: Path):
        model = verified(root / "model_quantized.onnx", WEIGHTS)
        tokenizer = verified(root / "tokenizer.json", TOKENIZER)
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        ort.disable_telemetry_events()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self._session = ort.InferenceSession(
            model, sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self._tokenizer = Tokenizer.from_file(tokenizer)
        self._tokenizer.enable_truncation(max_length=256)
        self._np = np
        self._cache = OrderedDict()
        self._lock = threading.Lock()

    def _encode(self, texts):
        np = self._np
        keys = [hashlib.sha256(text.encode()).digest() for text in texts]
        missing = {k: text for k, text in zip(keys, texts, strict=True) if k not in self._cache}
        if missing:
            ids = [self._tokenizer.encode(s).ids for s in missing.values()]
            width = max(map(len, ids))
            tokens = np.ones((len(ids), width), dtype=np.int64)
            mask = np.zeros_like(tokens)
            for i, row in enumerate(ids):
                tokens[i, : len(row)] = row
                mask[i, : len(row)] = 1
            hidden = self._session.run(
                None,
                {
                    "input_ids": tokens,
                    "attention_mask": mask,
                    "token_type_ids": np.zeros_like(tokens),
                },
            )[0]
            pooled = (hidden * mask[:, :, None].astype("float32")).sum(axis=1) / mask.sum(axis=1)[
                :, None
            ]
            vec = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)
            if not np.isfinite(vec).all():
                raise ValueError("model produced an invalid vector")
            for k, v in zip(missing, vec, strict=True):
                self._cache[k] = v.copy()
        for key in keys:
            self._cache.move_to_end(key)
        while len(self._cache) > 512:
            self._cache.popitem(last=False)
        return np.stack([self._cache[key] for key in keys])

    def reorder(self, question, turns, order, scores):
        batch = order[:WIDTH]
        if len(batch) < 2:
            return order
        # Serialize CPU inference; separate encodes avoid changing a query's
        # quantization depending on the longest passage in the batch.
        with self._lock:
            q = self._encode(["query: " + question])[0]
            matrix = self._encode(
                [f"passage: {turns[i]['speaker'] or ''} {turns[i]['text']}" for i in batch]
            )
        ranking = combine([scores[i] for i in batch], (matrix @ q).tolist())
        return [batch[i] for i in ranking] + order[WIDTH:]
