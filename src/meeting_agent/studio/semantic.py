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
CROSS_WEIGHTS = "1825907d6c1a9001ff78124780bbde20a614a8c3df3b63409cf3c72c6fe5c8b4"
CROSS_TOKENIZER = "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626"
CROSS_REVISION = "1427fd652930e4ba29e8149678df786c240d8825"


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
    engine = "local_e5"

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


class LocalCrossEncoder:
    """Score question/passage pairs. Keep neither queries nor passages after the call."""

    engine = "local_cross"

    def __init__(self, root: Path):
        weights = verified(root / "model_qint8_arm64.onnx", CROSS_WEIGHTS)
        tokenizer = verified(root / "tokenizer.json", CROSS_TOKENIZER)
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        ort.disable_telemetry_events()
        self.session = ort.InferenceSession(
            str(weights), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.fields = {ix.name for ix in self.session.get_inputs()}
        self.tok = Tokenizer.from_file(str(tokenizer))
        self.tok.enable_truncation(max_length=256)
        self.tok.enable_padding(pad_id=1, pad_token="<pad>")
        self.np = np
        self.lock = threading.Lock()

    def encode(self, pairs):
        np = self.np
        encodings = self.tok.encode_batch(pairs)
        inputs = {
            "input_ids": np.asarray([s.ids for s in encodings], dtype=np.int64),
            "attention_mask": np.asarray([s.attention_mask for s in encodings], dtype=np.int64),
        }
        if "token_type_ids" in self.fields:
            inputs["token_type_ids"] = np.zeros_like(inputs["input_ids"])
        output = self.session.run(None, inputs)[0].reshape(-1)
        if len(output) != len(pairs) or not np.isfinite(output).all():
            raise ValueError("unexpected model response")
        return output.tolist()

    def score_pairs(self, question, turns, keys):
        from meeting_agent.studio.evidence import excerpt_for_question

        passages = [
            (
                question,
                f"{turns[i]['speaker'] or ''} {excerpt_for_question(turns[i], question, 360)}",
            )
            for i in keys
        ]
        with self.lock:
            try:
                return self.encode(passages)
            except Exception as exc:
                raise RuntimeError("local semantic scoring failed") from exc

    def reorder(self, question, turns, order, scored):
        keys = order[:WIDTH]
        if len(keys) < 2:
            return order
        similarities = self.score_pairs(question, turns, keys)
        permutation = combine([scored[i] for i in keys], similarities)
        return [keys[i] for i in permutation] + order[WIDTH:]
