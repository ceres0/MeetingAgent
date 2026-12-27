"""Local support score of each unchanged generation. No access to verdicts or reader labels."""

import argparse
import json
import time

from scripts.public_eval.blind_read import packet
from scripts.public_eval.blind_sources import WORK
from scripts.public_eval.support_model import WEIGHTS, SupportModel

STAGES = ("pilot", "transfer", "support", "retest")


def run(size, stages):
    net = SupportModel(WORK / "support", size)
    for stage in stages:
        target = WORK / f"{stage}-support-{size}.json"
        if target.exists():
            raise ValueError("retain first evaluation")
        signature, examples = packet(stage)
        results = {}
        for key, source, pair in examples:
            for generator, state, claim in pair:
                if state != "ok":
                    continue
                start = time.perf_counter()
                value = net.score(source, claim)
                if value is None:
                    raise ValueError("pair over limit")
                results[key + generator] = [value, round(1000 * (time.perf_counter() - start), 3)]
        with target.open("x") as f:
            json.dump({"input": signature, "revision": WEIGHTS[size][0], "scores": results}, f)
        print(size, stage, len(results), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("size", choices=WEIGHTS)
    p.add_argument("stages", choices=STAGES, nargs="+")
    a = p.parse_args()
    run(a.size, a.stages)
