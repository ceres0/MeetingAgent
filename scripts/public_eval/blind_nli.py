"""Score hidden-order generations only after the first reading is recorded."""

import argparse
import json
import time
from pathlib import Path
from unittest.mock import patch

from meeting_agent.studio import entailment
from meeting_agent.studio.semantic import verified
from scripts.public_eval.blind_read import STAGES, labeled
from scripts.public_eval.blind_sources import PUBLIC, WORK, load

FULL = "7d39629484bdad052176a0cff26ffe408d8c2b69c7abd242716fee320badd661"
MODELS = WORK.parent / "inquiry-1227"


def model(mode):
    if mode == "int8":
        return entailment.LocalEntailment(MODELS)

    # Same revision, tokenizer, runtime, pair order and window bound.
    def asset(path: Path, expected):
        if path.name == "model_quantized.onnx":
            return verified(WORK / "full.onnx", FULL)
        return verified(path, expected)

    with patch.object(entailment, "verified", asset):
        return entailment.LocalEntailment(MODELS)


def evaluate(stage, mode):
    dest = WORK / f"{stage}-{mode}.json"
    if dest.exists():
        raise FileExistsError("keep earlier scores")
    net = model(mode)
    rows = {}
    for _, _, key, src, name, status, claim, _ in labeled(stage):
        if status != "ok":
            continue
        t = time.perf_counter()
        scores = net.score([src], claim)
        rows[key + name] = [scores, round(1000 * (time.perf_counter() - t), 3)]
    stamp = load(PUBLIC / f"blind-{stage}-review.json")["generations"]
    dest.write_text(json.dumps({"generations": stamp, "rows": rows}))
    print(stage, mode, len(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=STAGES)
    p.add_argument("mode", choices=["int8", "full"], nargs="+")
    args = p.parse_args()
    for choice in args.mode:
        evaluate(args.stage, choice)
