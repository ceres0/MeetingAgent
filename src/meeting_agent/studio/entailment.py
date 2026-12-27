"""Optional, local-only contradiction signal. A score can never authorize a write."""

import math
from threading import Lock

from meeting_agent.studio.semantic import verified

REPOSITORY = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
REVISION = "8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c"
WEIGHTS = "27c39e884c14b03cf46cfc5485971b6db70ff330220d93dfe729c63fde43af0e"
TOKENIZER = "3aca3ce69a0a35aeb144a52c4f1d41c4246b8785f8f398315cc8fb6b24057810"


class LocalEntailment:
    """One original pair per inference. Do not truncate or pick the best premise."""

    def __init__(self, root):
        weights = verified(root / "model_quantized.onnx", WEIGHTS)
        tokens = verified(root / "tokenizer.json", TOKENIZER)
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        ort.disable_telemetry_events()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        opts.logid = "studio-local"
        self.session = ort.InferenceSession(
            weights, sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.fields = {v.name for v in self.session.get_inputs()}
        self.tokenizer = Tokenizer.from_file(tokens)
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.lock = Lock()
        self.np = np

    def score(self, sources, claim):
        """Pinned label order: entailment, neutral, contradiction. None means too long."""
        premise = "\n".join(sources)
        if len(premise) + len(claim) > 2800:
            return None
        np = self.np
        with self.lock:
            pair = self.tokenizer.encode(premise, claim)
            if len(pair.ids) > 384:
                return None
            payload = {
                "input_ids": pair.ids,
                "attention_mask": pair.attention_mask,
                "token_type_ids": pair.type_ids,
            }
            values = self.session.run(
                None, {k: np.asarray([payload[k]], dtype=np.int64) for k in self.fields}
            )[0]
            if values.shape != (1, 3) or not np.isfinite(values).all():
                raise ValueError("invalid entailment model response")
            logits = values[0].tolist()
            weights = [math.exp(x - max(logits)) for x in logits]
            return [v / sum(weights) for v in weights]
