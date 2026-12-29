"""Reader sensitivity check by changing only the alphabet used for speaker IDs."""

import argparse
import re
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import cross_reader, exchange_second
from scripts.public_eval import round_wire as wire
from scripts.public_eval.cross_assessment import THRESHOLD, codes
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

TAG = re.compile("发言人[A-Z]")
BARE = re.compile(r"(?<![a-zA-Z0-9])[A-Z](?![a-zA-Z0-9])")
OUTPUT = PUBLIC / "round-rotated-reader.json"
STAGE = "speaker-shift"


def rotate(row):
    roster = {n for n, _ in row["turns"]}
    if not roster or not all(TAG.fullmatch(s) for s in roster):
        return None
    text = "\n".join([row["claim"], *(s for _, s in row["turns"])])
    if set(TAG.findall(text)) - roster or set(BARE.findall(TAG.sub(" ", text))) & {
        s[-1] for s in roster
    }:
        return None

    def change(v):
        return TAG.sub(lambda m: "发言人" + chr(65 + (ord(m[0][-1]) - 65 + 13) % 26), v)

    shifted = dict(
        turns=[[change(k), change(t)] for k, t in row["turns"]],
        refs=row["refs"],
        claim=change(row["claim"]),
    )
    require(
        [[change(k), change(t)] for k, t in shifted["turns"]] == row["turns"]
        and change(shifted["claim"]) == row["claim"],
        "nonreversible alias",
    )
    return shifted | dict(key=sha(canonical(shifted)))


def cases(engine):
    _, natural, _, controls, _ = engine.slate()
    cards = [*natural, *(q for _, _, q in controls)]
    orders = []
    modified = []
    for i, q in enumerate(cards):
        if other := rotate(q):
            orders.append(i)
            modified.append(other)
    return orders, modified


def read(folder):
    with wire.study() as run, run.session() as env:
        env.check()
        _, rows = cases(run)
    with patch.multiple(exchange_second, HOME=wire.HOME, prompt=cross_reader.prompt, BATCH=4):
        exchange_second.solve(folder, STAGE, rows)


def seal():
    with wire.study() as run:
        pos, rows = cases(run)
    v = load(wire.HOME / (STAGE + "-review") / "result.json")
    require(
        [k for k, _, _ in v["rows"]] == [r["key"] for r in rows] and len(rows) * 2 == v["calls"],
        "wrong reading order",
    )
    observations = codes([(a, b) for _, a, b in v["rows"]], THRESHOLD)
    save(
        OUTPUT,
        dict(
            original=sha(wire.SECOND.read_bytes()),
            cut=THRESHOLD,
            order=pos,
            scores=observations,
            cost={k: y for k, y in v.items() if k != "rows"},
        ),
    )
    print(len(pos), "alternate readings")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--reader", type=Path)
    g.add_argument("--seal", action="store_true")
    args = p.parse_args()
    if args.seal:
        seal()
    else:
        read(args.reader)
