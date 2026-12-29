"""Connect the immutable masked panel to the original wire after grading."""

import argparse
from collections import Counter

from scripts.public_eval.exchange_wire import (
    ARMS,
    BATCH,
    GRADE,
    HOME,
    PUBLIC,
    SAMPLE,
    SIZES,
    canonical,
    decode,
    digest_run,
    instruction,
    load,
    panel,
    payload,
    save,
    sha,
    source,
)


def generate(stage):
    labels = load(GRADE if stage == "test" else HOME / "dev-readings.json")
    hashes, items = panel(stage)
    if hashes != labels["generations"] or labels["input"] != load(SAMPLE)["groups"][stage]["input"]:
        raise ValueError("reading drift")
    systems = [sha(instruction(arm).encode()) for arm in ARMS]
    rows = []
    for (row, answers), tags in zip(items, labels["labels"], strict=True):
        for (name, raw, status, _refs, _claim), tag in zip(answers, tags, strict=True):
            if (tag == "X") != (status != "ok"):
                raise ValueError("answer changed")
            rows.append(
                {
                    "id": row[0] + "-" + name,
                    "payload": payload(row),
                    "raw": raw,
                    "permitted_systems": systems,
                    "status": status,
                }
            )
    obj = {"input": labels["input"], "generations": hashes, "rows": rows}
    save(HOME / f"{stage}-pack.json", obj)
    print(len(rows), sha(canonical(obj)))


def stats(stage):
    sample = source(stage)
    metrics = {}
    for size in SIZES:
        for arm in ("prior", "joint", "joint2") if stage == "dev" else ARMS:
            name = f"{stage}-{size}-{arm}"
            rows = load(HOME / (name + ".json"))
            outcomes = [
                decode(len(r[-1]), reply["text"]) for r, reply in zip(sample, rows, strict=True)
            ]
            counts = Counter(o[0] for o in outcomes)
            times = [load(HOME / f"{name}-{n}.json")["ms"] for n in range(0, len(rows), BATCH)]
            metrics[f"{size}-{arm}"] = {
                "state": dict(counts),
                "requests": len(rows),
                "input": sum(r["input"] for r in rows),
                "output": sum(r["output"] for r in rows),
                "saved": sum(r["prefix"] for r in rows[1:]),
                "multiple_refs": sum(len(refs) > 1 for _, refs, _ in outcomes),
                "digest": digest_run(rows),
                "ms": round(sum(times), 2),
            }
    return metrics


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("dev", "test"))
    p.add_argument("--cost", action="store_true")
    a = p.parse_args()
    if a.cost:
        info = stats(a.stage)
        save(PUBLIC / f"exchange-{a.stage}-generation.json", info)
        print({k: (v["state"], v["multiple_refs"]) for k, v in info.items()})
    else:
        generate(a.stage)
