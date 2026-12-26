"""Controlled load test on genuine annual records plus local-only simulated edits."""

import argparse
import hashlib
import json
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from meeting_agent.studio import archive_search
from meeting_agent.studio.continuity import Search, search
from meeting_agent.studio.transcript import Correction, correct
from scripts.public_eval.archive_search import RESULTS, SCOPE, Store, build, percentile

N = 417
TAKE = 16
WORD = "演练核对项"


def edit(store, rows, offset):
    for i, (mid, doc) in enumerate(rows, offset):
        t = max(doc["turns"], key=lambda r: len(r["text"]))
        change = Correction(
            kind="text",
            target=t["id"],
            value=t["text"] + f" · {WORD} QXZ-{12510 + i}",
            base_revision=doc["revision"],
            source_revision=doc["source_revision"],
            idempotency_key="case",
        )
        if correct(store, SCOPE, mid, change, "fixture")["revision"] != 1:
            raise ValueError("conflicting source")


def perf(store, rows, probes, edited):
    stats = Counter()
    elapsed = []
    digest = hashlib.sha256()
    actual = archive_search.read_document

    def counted(*args):
        stats["documents"] += 1
        return actual(*args)

    with patch.object(archive_search, "read_document", counted):
        for i in probes:
            mid, d = rows[i]
            digest.update(d["source_revision"].encode())
            token = f"QXZ-{12510 + i}"
            request = Search(query=token, mode="exact")
            start = time.perf_counter()
            response = search(store, SCOPE, request)
            elapsed.append((time.perf_counter() - start) * 1000)
            expected = [mid] if i < edited else []
            ids = [item["meeting_id"] for item in response["meetings"]]
            if ids != expected or response["checked"] != len(rows):
                raise ValueError("retrieval changed")
            if ids:
                text = response["meetings"][0]["hits"][0]["text"]
                if token not in text or WORD not in text:
                    raise ValueError("misplaced edit")
            stats.update(queries=1, matches=len(ids))
    return {
        "counts": dict(stats),
        "fingerprint": digest.hexdigest(),
        "median": round(statistics.median(elapsed), 2),
        "p95": percentile(elapsed, 0.95),
    }


def benchmark():
    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d) / "edited.sqlite")
        try:
            docs, _ = build(store)
            values = [(mid, doc) for mid, (_, doc) in docs.items()]
            if len(values) != N:
                raise ValueError("input size")
            probes = [(N - 1) * i // (TAKE - 1) for i in range(TAKE)]
            result = {}
            prev = 0
            for n in (0, 100, N):
                edit(store, values[prev:n], prev)
                prev = n
                result[str(n)] = perf(store, values, probes, n)
                print(n, result[str(n)]["counts"], result[str(n)]["median"], flush=True)
            return result
        finally:
            store.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=["initial", "filtered"])
    args = p.parse_args()
    RESULTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = RESULTS / f"edits-{args.label}.json"
    if dest.exists():
        raise ValueError("previous trial")
    d = benchmark()
    with dest.open("x") as f:
        json.dump(d, f, indent=2)


if __name__ == "__main__":
    main()
