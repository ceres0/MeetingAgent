"""Local cross-encoder scoring with immutable model provenance and a hash-only cache.

No network API, generated text, reference answer, or gold coordinates are used.
Heavy optional dependencies are imported only when a local scorer is created.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from pathlib import Path

VERSION = "local-cross-encoder-v1"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def rank_by_scores(candidates, scores, *, limit=20):
    if type(limit) is not int or limit < 1:
        raise ValueError("positive result limit required")
    ids = [r["chunk_id"] for r in candidates]
    if len(ids) != len(set(ids)) or set(ids) != set(scores):
        raise ValueError("exactly one score per authoritative unique candidate required")
    if any(
        isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s)
        for s in scores.values()
    ):
        raise ValueError("finite reranker scores required")
    order = sorted(range(len(candidates)), key=lambda i: (-scores[ids[i]], i))[:limit]
    return [
        {
            "chunk_id": ids[i],
            "rank": rank,
            "score": float(scores[ids[i]]),
            "initial_rank": candidates[i].get("rank", i + 1),
            "initial_score": candidates[i].get("score"),
        }
        for rank, i in enumerate(order, 1)
    ]


class LocalCrossEncoder:
    def __init__(self, model_directory, manifest_path, cache_path, *, batch_size=2):
        import torch
        import transformers
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("positive batch size required")
        directory = Path(model_directory)
        manifest = json.loads(Path(manifest_path).read_text())
        for name, record in manifest["files"].items():
            path = directory / name
            if Path(name).name != name:
                raise ValueError("invalid model manifest path")
            h = hashlib.sha256()
            with path.open("rb") as f:
                for block in iter(lambda: f.read(8 * 1024 * 1024), b""):
                    h.update(block)
            if h.hexdigest() != record["sha256"]:
                raise ValueError("local model file changed")
        if "model.safetensors" not in manifest["files"]:
            raise ValueError("verified safetensors weights required")
        torch.set_num_threads(4)
        torch.manual_seed(0)
        self.tokenizer = AutoTokenizer.from_pretrained(
            directory, local_files_only=True, trust_remote_code=False
        )
        self.model = AutoModelForSequenceClassification.from_pretrained(
            directory,
            local_files_only=True,
            trust_remote_code=False,
            use_safetensors=True,
            torch_dtype=torch.float32,
            attn_implementation="eager",
        )
        self.model.eval()
        self.model.to("cpu")
        self.torch = torch
        self.batch_size = batch_size
        self.maximum_tokens = min(
            int(self.tokenizer.model_max_length), int(self.model.config.max_position_embeddings) - 2
        )
        self.identity = {
            "version": VERSION,
            "repo_id": manifest["repo_id"],
            "revision": manifest["revision"],
            "files": manifest["files"],
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "device": "cpu",
            "dtype": "float32",
            "threads": 4,
            "seed": 0,
            "batch_size": batch_size,
            "max_pair_tokens": self.maximum_tokens,
            "truncation": False,
            "attention": "eager",
            "trust_remote_code": False,
        }
        self.fingerprint = digest(json.dumps(self.identity, sort_keys=True))
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(cache_path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS scores (fingerprint TEXT, query_hash TEXT, text_hash TEXT, score REAL, tokens INTEGER, PRIMARY KEY(fingerprint,query_hash,text_hash))"
        )
        self.stats = {"cache_hits": 0, "inferred_pairs": 0, "forward_calls": 0, "network_calls": 0}

    def score(self, query, texts):
        if (
            not isinstance(query, str)
            or not query.strip()
            or any(not isinstance(t, str) or not t.strip() for t in texts)
        ):
            raise ValueError("nonempty source query/text required")
        results = [None] * len(texts)
        misses = []
        unique = {}
        aliases = {}
        query_hash = digest(query)
        for i, text in enumerate(texts):
            text_hash = digest(text)
            if text_hash in unique:
                aliases[i] = unique[text_hash]
                continue
            unique[text_hash] = i
            row = self.db.execute(
                "SELECT score,tokens FROM scores WHERE fingerprint=? AND query_hash=? AND text_hash=?",
                (self.fingerprint, query_hash, digest(text)),
            ).fetchone()
            if row:
                if not math.isfinite(row[0]):
                    raise ValueError("nonfinite cached score")
                results[i] = {"score": row[0], "pair_tokens": row[1], "cached": True}
                self.stats["cache_hits"] += 1
            else:
                misses.append(i)
        for offset in range(0, len(misses), self.batch_size):
            indexes = misses[offset : offset + self.batch_size]
            encoded = self.tokenizer(
                [[query, texts[i]] for i in indexes],
                padding=True,
                truncation=False,
                return_tensors="pt",
            )
            lengths = encoded["attention_mask"].sum(dim=1).tolist()
            if max(lengths) > self.maximum_tokens:
                raise ValueError("reranker input exceeds capacity; refusing silent truncation")
            started = time.perf_counter()
            with self.torch.inference_mode():
                scores = self.model(**encoded, return_dict=True).logits.reshape(-1).float().tolist()
            elapsed = (time.perf_counter() - started) * 1000
            if len(scores) != len(indexes) or any(not math.isfinite(s) for s in scores):
                raise ValueError("invalid cross-encoder output")
            for i, s, n in zip(indexes, scores, lengths, strict=True):
                results[i] = {"score": s, "pair_tokens": n, "cached": False, "batch_ms": elapsed}
                self.db.execute(
                    "INSERT INTO scores VALUES(?,?,?,?,?)",
                    (self.fingerprint, query_hash, digest(texts[i]), s, n),
                )
            self.db.commit()
            self.stats["inferred_pairs"] += len(indexes)
            self.stats["forward_calls"] += 1
        for index, original in aliases.items():
            results[index] = dict(results[original], reused_duplicate=True)
        return results

    def close(self):
        self.db.close()
