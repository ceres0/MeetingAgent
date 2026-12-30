"""Re-evaluate the purpose-pair format on the closed sixteenth study only."""

import argparse
import re
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import (
    dialogues_inputs as closed,
)
from scripts.public_eval import (
    exchange_second,
    industry_reader,
    roundtables_contrasts,
    roundtables_inputs,
)
from scripts.public_eval.cross_assessment import THRESHOLD, codes
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "roundtables-pilot.json"


def build(folder):
    require(
        sha(closed.DATA.read_bytes()) == load(closed.SAMPLE)["material"], "changed pilot sources"
    )
    examples = []
    for r in load(closed.DATA):
        for v in roundtables_contrasts.contrast(r):
            examples.append(
                dict(
                    key=sha(canonical([r[0], v["refs"], v["claim"]])),
                    turns=r[-1],
                    refs=v["refs"],
                    claim=v["claim"],
                )
            )
    with patch.multiple(
        exchange_second, HOME=roundtables_inputs.HOME, prompt=industry_reader.prompt, BATCH=4
    ):
        raw = exchange_second.solve(folder, "closed-dialogue", examples)
    require([j for j, a, b in raw["rows"]] == [row["key"] for row in examples], "wrong pilot order")
    return dict(
        codes=codes([(a, b) for _, a, b in raw["rows"]], THRESHOLD),
        cost={k: v for k, v in raw.items() if k != "rows"},
        form=sha(closed.SAMPLE.read_bytes()),
        cut=THRESHOLD,
    )


def inspect(results):
    votes = results["codes"]
    require(
        results["form"] == sha(closed.SAMPLE.read_bytes())
        and results["cut"] == THRESHOLD
        and len(votes) == 34
        and results["cost"]["calls"] == len(votes) * 2
        and all(re.fullmatch("[ARU][AR][ARU]{2}", v) for v in votes),
        "wrong controls",
    )
    first = [v[1] == "A" for v in votes[::2]]
    second = [v[1] == "R" for v in votes[1::2]]
    return dict(
        n=len(first),
        preserved=sum(first),
        changed=sum(second),
        pairs=sum(a and b for a, b in zip(first, second, strict=True)),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--assets", type=Path)
    args = p.parse_args()
    if args.assets:
        data = build(args.assets)
        if OUT.exists():
            data["cost"]["ms"] = load(OUT)["cost"]["ms"]
        data["summary"] = inspect(data)
        save(OUT, data)
    packet = load(OUT)
    require(inspect(packet) == packet["summary"], "pilot changed")
    print(packet["summary"])
