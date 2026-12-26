"""Stress the citation guard on unchanged reference summaries and answers.

Use *all* annotated turns as a generous evidence pool, not retrieved text.
An annotation is not a gold label for literal support. The summary can add
context, interpret the discussion, convert units or contain an actual error.
"""

import argparse
import re
from collections import Counter

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from scripts.public_eval.field_archive import OUT
from scripts.public_eval.score import fingerprint
from scripts.public_eval.sources import digest, records
from scripts.public_eval.summarize import write

OBSERVATION = re.compile(
    r"\d[\d,.]*\s*(?:[%％‰]|个|家|万人?|亿|元|户|名|人|周|天|小时|分钟|吨|公里|米|"
    r"(?:percentage points?|percent|milliseconds?|minutes?|hours?|days?|million|billion|gb|ms|km)\b)",
    re.I,
)


def cases(split):
    for source in ("vcsum", "academic", "committee"):
        for d in records(source, split):
            for j, q in enumerate(d.queries):
                if not OBSERVATION.search(q.reference):
                    continue
                refs = sorted({i for a, b in q.spans for i in range(a, b + 1)})
                pool = {f"t{i + 1}": {"id": f"t{i + 1}", "text": d.turns[i][1]} for i in refs}
                yield source, d.uid, j, q.reference, pool


def verdict(claim, pool):
    try:
        check_values([{"text": claim, "refs": list(pool)}], pool)
    except AgentError as exc:
        return str(exc)
    return "pass"


def run():
    output = {}
    for split in ("train", "dev", "test"):
        counts = Counter()
        rows = []
        for source, uid, j, statement, pool in cases(split):
            key = digest(str([uid, j, statement, pool]))
            status = verdict(statement, pool)
            counts[status] += 1
            rows.append([key, source, status])
        output[split] = {"counts": dict(counts), "rows": rows}
        print(split, counts, flush=True)
    return {"code": fingerprint(), "sets": output}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen", required=True)
    opts = p.parse_args()
    if not re.fullmatch(r"[\w-]{1,50}", opts.run) or opts.frozen != fingerprint():
        p.error("pin the implementation")
    root = OUT / opts.run
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    result = run()
    if result["code"] != opts.frozen:
        raise ValueError("implementation changed")
    write(root / "natural.json", result)
