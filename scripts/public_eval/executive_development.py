"""Paired mechanism checks on study twelve only. Never part of the new blind vote."""

import argparse
from unittest.mock import patch

from scripts.public_eval import (
    clause_ledger as previous,
)
from scripts.public_eval import (
    clause_report as answers,
)
from scripts.public_eval import (
    executive_regression as replay,
)
from scripts.public_eval import (
    executive_service as candidate,
)
from scripts.public_eval import (
    trio_ledger as cohort,
)
from scripts.public_eval import (
    trio_service as original,
)
from scripts.public_eval import (
    trio_wire as wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

RAW = PUBLIC / "executive-development-actions.json"
OUT = PUBLIC / "executive-development.json"
ARMS = ("attributed", "flat", "no_contrast", "no_recovery", "no_numeric")


def capture():
    candidate.check("candidate")
    pack = load(wire.PACK)
    primary = load(wire.GRADE)
    require(sha(canonical(pack)) == primary["pack"], "prior statements changed")
    engine = candidate.engine
    runs = {}
    for key in ARMS:
        with candidate.arm(key), patch.multiple(engine, INDEX=original.INDEX, RAW=original.RAW):
            actions = [
                engine.one(q, len(tags), key)
                for q, (_, tags) in zip(pack["rows"], primary["requests"], strict=True)
            ]
            controls = engine.probes(key)
        runs[key] = dict(
            calls=len(actions), additional=0, inferences=0, actions=actions, probes=controls
        )
        print(key, len(actions), len(controls), flush=True)
    save(
        RAW,
        dict(
            candidate=sha(candidate.LOCK.read_bytes()),
            history=sha(replay.DATA.read_bytes()),
            pack=primary["pack"],
            index=sha(original.INDEX.read_bytes()),
            runs=runs,
        ),
    )


def summarize():
    saved = load(RAW)
    replies, _, _, probes = cohort.load_results()
    require(
        saved["history"] == sha(replay.DATA.read_bytes())
        and saved["candidate"] == sha(candidate.LOCK.read_bytes())
        and saved["index"] == sha(original.INDEX.read_bytes())
        and saved["pack"] == load(wire.GRADE)["pack"]
        and set(saved["runs"]) == set(ARMS),
        "different development run",
    )
    original_count = len(replies)
    rows, runs = replay.expand()
    require(
        [v["panel"] for v in rows[-original_count:]] == ["twelfth"] * original_count
        and saved["runs"][ARMS[0]]["actions"] == runs[ARMS[0]][-original_count:],
        "does not reconcile with full history",
    )
    pairs = load(original.INDEX)["pairs"]
    for m, v in saved["runs"].items():
        require("ms" not in v, "timing not part of the development check")
        previous.reconcile(replies, m, v | {"ms": dict(p50=0, p95=0)})
        probes[m] = [(*pair, y) for pair, y in zip(pairs, v["probes"], strict=True)]
    labels = [r for q in replies for r in q["statements"]]
    outcomes = answers.controls(probes)

    def pair(m):
        return dict(
            scores=stats(labels, m),
            requests=answers.request_metrics(replies, m),
            controls=outcomes[m],
        )

    return dict(
        replay=sha(RAW.read_bytes()),
        methods={m: pair(m) for m in (*ARMS, "previous", "confirming")},
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    if a.capture:
        capture()
    data = summarize()
    if a.capture:
        save(OUT, data)
    require(data == load(OUT), "changed ablation")
    for m, row in data["methods"].items():
        z = row["scores"]
        print(
            m, z["miss"], z["false"], z["types"]["主体"], z["types"]["暗因"], row["controls"]["aim"]
        )
