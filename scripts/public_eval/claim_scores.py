"""Score complete, frozen pairs on CPU. Does not load the application or a workspace."""

import argparse
import hashlib
import json
import time
from pathlib import Path

from meeting_agent.studio.entailment import LocalEntailment

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data/local/inquiry-1227"
PUBLIC = ROOT / "docs/studio/field-validation"
KEYS = {"pairs": "pairs", "natural": "direct", "paraphrases": "paraphrases", "selected": "selected"}


def read(name):
    path = WORK / (name + ".json")
    ref = json.loads((PUBLIC / "claim-review.json").read_text())[KEYS[name]]
    if hashlib.sha256(path.read_bytes()).hexdigest() != ref:
        raise ValueError("evaluation source changed")
    return json.loads(path.read_text())


def data(source, split):
    for row in read(source):
        if source == "paraphrases":
            key, evidence, claim = row
            if split == "dev":
                yield key, [evidence], claim
        elif row[0] == split:
            _, _, key, evidence, claim = row
            if source == "pairs":
                yield key, [evidence], claim
                yield key + "+", [evidence], evidence
            else:
                yield key, evidence, claim


def run(split):
    nli = LocalEntailment(WORK)
    for source in KEYS:
        if source == "paraphrases" and split != "dev":
            continue
        dest = WORK / f"nli-{source}-{split}.json"
        if dest.exists():
            continue
        result = {}
        for key, sources, claim in data(source, split):
            tick = time.perf_counter()
            scores = nli.score(sources, claim)
            result[key] = [scores, round(1000 * (time.perf_counter() - tick), 3)]
            if len(result) % 200 == 0:
                print(source, len(result), flush=True)
        dest.write_text(json.dumps(result))
        print(source, len(result), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("split", choices=("dev", "test", "extra"))
    run(p.parse_args().split)
