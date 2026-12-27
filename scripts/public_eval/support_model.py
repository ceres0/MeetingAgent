"""A direct supported/unsupported classifier, separate from natural language inference."""

import math
from threading import Lock

from meeting_agent.studio.semantic import verified

TOKENIZER = "6b99d3bf966298a637beb18cdd0ff760c73cc6e77bf5d354fd1ce14dd164f0ff"
WEIGHTS = {
    "small": (
        "de598b4cc414e19b3572160b1aa02e874a5b6a82",
        "d055ba5d7ca5e94a793a5b7457ea118d93036a176ae873789430780caae4a7ec",
    ),
    "base": (
        "f2b5fe364a78f7d4f171c08a534e998f98dc966f",
        "d8c3405cf752f5a92347929cbacaf638195bcb641fb2f8aabbe10a7c5f55874f",
    ),
}


class SupportModel:
    def __init__(self, root, size):
        weights = verified(root / (size + ".onnx"), WEIGHTS[size][1])
        tokens = verified(root / "tokenizer.json", TOKENIZER)
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self.net = ort.InferenceSession(weights, options, providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(tokens)
        self.tok.no_truncation()
        self.tok.no_padding()
        self.lock = Lock()
        self.np = np

    def score(self, source, draft):
        if len(source) + len(draft) > 2000:
            return None
        with self.lock:
            pair = self.tok.encode(source, draft)
            if len(pair.ids) > 512:
                return None
            result = self.net.run(
                ["logits"],
                {
                    k: self.np.asarray([v], dtype=self.np.int64)
                    for k, v in [("input_ids", pair.ids), ("attention_mask", pair.attention_mask)]
                },
            )[0]
            if result.shape != (1, 2) or not self.np.isfinite(result).all():
                raise ValueError("invalid support scores")
            no, yes = result[0].tolist()
            high = max(no, yes)
            return math.exp(yes - high) / (math.exp(yes - high) + math.exp(no - high))
