"""Optional local E5 comparison. Model weights are never downloaded at runtime."""

import argparse
import time
from collections import defaultdict

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from scripts.public_eval.collect import HOME, sha
from scripts.public_eval.score import build, fingerprint, ref_scores
from scripts.public_eval.sources import digest, records

MODEL = HOME / "models/e5"


class Encoder:
    def __init__(self):
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self.session = ort.InferenceSession(
            str(MODEL / "model_quantized.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.tok = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
        self.tok.enable_truncation(max_length=256)
        self.model = sha(MODEL / "model_quantized.onnx")[:12]
        self.cache = HOME / "vectors" / self.model
        self.cache.mkdir(parents=True, exist_ok=True, mode=0o700)

    def encode(self, strings):
        unique = list(dict.fromkeys(strings))
        ids = [t.ids for t in self.tok.encode_batch(unique)]
        order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
        out = np.zeros((len(ids), 384), dtype=np.float32)
        for start in range(0, len(ids), 16):
            ix = order[start : start + 16]
            size = len(ids[ix[-1]])
            matrix = np.ones((len(ix), size), dtype=np.int64)
            mask = np.zeros_like(matrix)
            for i, idx in enumerate(ix):
                n = len(ids[idx])
                matrix[i, :n] = ids[idx]
                mask[i, :n] = 1
            features = self.session.run(
                None,
                {
                    "input_ids": matrix,
                    "attention_mask": mask,
                    "token_type_ids": np.zeros_like(matrix),
                },
            )[0]
            means = (
                np.sum(features * mask[:, :, None].astype("float32"), axis=1)
                / mask.sum(axis=1)[:, None]
            )
            out[ix] = means / np.maximum(np.linalg.norm(means, axis=1, keepdims=True), 1e-9)
        lookup = {t: i for i, t in enumerate(unique)}
        return out[[lookup[t] for t in strings]]

    def matrix(self, record, doc):
        passages = [f"passage: {t['speaker'] or ''} {t['text']}" for t in doc["turns"]]
        questions = ["query: " + p.question for p in record.queries]
        key = digest(repr([passages, questions]))
        cache = self.cache / (record.uid + "-" + key[:20] + ".npz")
        if not cache.exists():
            doc_vecs = self.encode(passages)
            question_vecs = self.encode(questions)
            with cache.open("xb") as f:
                np.savez(f, scores=question_vecs @ doc_vecs.T)
        with np.load(cache, allow_pickle=False) as f:
            return f["scores"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpora", nargs="+", default=["mot", "academic", "committee", "vcsum"])
    parser.add_argument("--splits", nargs="+", choices=["dev", "train", "test"], default=["dev"])
    parser.add_argument("--frozen")
    args = parser.parse_args()
    if "test" in args.splits and fingerprint() != args.frozen:
        parser.error("Freeze the candidate before evaluating test")
    encoder = Encoder()
    for split in args.splits:
        for domain in args.corpora:
            start = time.monotonic()
            scores = defaultdict(list)
            turns = 0
            for n, record in enumerate(records(domain, split), 1):
                doc, mapping = build(record)
                positions = [mapping[t["id"]] for t in doc["turns"]]
                turns += len(positions)
                for q, row in zip(record.queries, encoder.matrix(record, doc), strict=True):
                    predicted = [positions[j] for j in np.argsort(-row, kind="stable")[:5]]
                    values = ref_scores(predicted, q.spans)
                    for metric in ("hit1", "hit5", "rr5"):
                        scores[metric].append(values[metric])
                if n % 5 == 0:
                    print(
                        domain,
                        split,
                        "processed",
                        n,
                        "turns",
                        turns,
                        "sec",
                        round(time.monotonic() - start, 2),
                        flush=True,
                    )
            print(
                "RESULT",
                domain,
                split,
                len(scores["hit1"]),
                {k: round(sum(v) / len(v), 5) for k, v in scores.items()},
                turns,
                round(time.monotonic() - start, 2),
                flush=True,
            )


if __name__ == "__main__":
    main()
