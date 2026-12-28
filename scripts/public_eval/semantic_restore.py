"""Restore anonymous historical labels for exact replays only. No relabeling."""

import argparse
from unittest.mock import patch

from scripts.public_eval import market_runner, selective_runner, semantic_runner
from scripts.public_eval.enterprise_archive import load
from scripts.public_eval.enterprise_verify import require


def restore(module):
    labels, types = load(module.GRADE), load(module.TYPES)
    gen = module.generator
    with patch.multiple(gen, HOME=module.HOME, SAMPLE_FILE=module.SAMPLE):
        signatures, rows = gen.panel()
    require(
        labels["input"] == load(module.SAMPLE)["input"] and labels["generations"] == signatures,
        "not the archived answers",
    )
    files = []
    for key, arm in (("p", "primary"), ("q", "second")):
        items = labels[arm]
        codes = types[arm]
        require(len(items) == len(rows) and len(codes) == len(rows) * 2, "wrong size")
        tags = [v if key == "p" else v[::-1] for v in items]
        kinds = {str((i if key == "p" else i ^ 1) + 1): v for i, v in enumerate(codes) if v != "-"}
        data = {
            "labels": tags,
            "kinds": kinds,
            "basis_only": labels["basis_only"] if key == "p" else [],
        }
        if module is not semantic_runner and key == "p":
            data["precision_only"] = load(module.NOTES)["precision_only"]
        path = module.HOME / f"test-{key}-labels.json"
        if path.exists():
            old = load(path)
            require(all(old.get(k) == v for k, v in data.items()), "existing reading differs")
        else:
            files.append((path, data))
    if module is not semantic_runner:
        cost = module.HOME / "second-cost.json"
        if not cost.exists():
            # Reuse the recorded telemetry, never claim a new model reading.
            files.append((cost, load(module.NOTES)["second_cost"]))
    for path, data in files:
        semantic_runner.save(path, data)
    print(len(rows), "matching pairs,", len(files), "restored files")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("semantic", "selective", "market"))
    restore(
        {"semantic": semantic_runner, "selective": selective_runner, "market": market_runner}[
            p.parse_args().stage
        ]
    )
