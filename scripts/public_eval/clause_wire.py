"""Read only the current study's data. No product imports from another service version."""

import argparse
import json
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from unittest.mock import patch

from scripts.public_eval import clause_inputs as inputs
from scripts.public_eval import cross_wire, exchange_wire, link_wire, witness_wire
from scripts.public_eval.cross_assessment import THRESHOLD, codes
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = inputs.HOME
BIND = PUBLIC / "clause-binding.json"
LOCK = PUBLIC / "clause-freeze.json"
GRADE = PUBLIC / "clause-readings.json"
GEN = PUBLIC / "clause-generation.json"
SECOND = PUBLIC / "clause-secondary.json"
PACK = HOME / "cross-pack.json"
PAIRS = 8
REPEATS = 36


def calibrate():
    """Estimate an order effect using only previously collected development examples."""
    from scripts.public_eval.cross_assessment import record

    ratings, _ = record("dev")
    labels = "".join(load(exchange_wire.HOME / "dev-readings.json")["labels"])
    # Only use the two model log-odds for observations with known labels.
    known = [v for v, y in zip(ratings, labels, strict=True) if y in "ATCSO"]
    offset = median((a - b) / 2 for a, b in known)
    dev = {
        "offset": offset,
        "cut": THRESHOLD,
        "n": len(known),
        "sha": sha(canonical(known)),
        "raw_match": sum((a > 0) == (b > 0) for a, b in known),
        "debias_match": sum(
            (a - offset >= THRESHOLD) == (b + offset >= THRESHOLD) for a, b in known
        ),
    }
    save(
        BIND,
        {
            "input": load(inputs.SAMPLE)["material"],
            "pairs": PAIRS,
            "repeat": REPEATS,
            "questions": [sha(t.encode()) for t in (inputs.QUESTION_ROLE, inputs.QUESTION_EFFECT)],
            "dev": dev,
        },
    )
    print(dev)


@contextmanager
def session():
    # The archive engine is read-only and exists only during the CLI command.
    # Generation and packet reconstruction use exactly the same question function.
    with (
        patch.multiple(
            cross_wire, HOME=HOME, SAMPLE=BIND, DATA=inputs.DATA, LOCK=LOCK, GRADE=GRADE, GEN=GEN
        ),
        patch.object(exchange_wire, "question", inputs.question),
        patch.object(link_wire, "RETESTS", REPEATS),
        patch.object(witness_wire, "CHECKS", PAIRS),
    ):
        yield cross_wire


def slate():
    with session() as env:
        pack, _ = env.packet()
        docs = env.source("cross")
        natural, requests = witness_wire.statements(pack, docs)
        controls = witness_wire.targets(docs, {v["key"] for v in natural})
        order = link_wire.arrange(natural, controls)
    return pack, natural, requests, controls, order


def display():
    with session() as env:
        env.check()
        save(GEN, env.stats())
    pack, _, _, _, shown = slate()
    save(PACK, pack)
    index = {sha(canonical(r[-1])): r[4][-1] for r in load(inputs.DATA)}
    for number, card in enumerate(shown, 1):
        q = index[sha(canonical(card["turns"]))]
        print(
            json.dumps(
                [
                    number,
                    ("归属", "关系")[q],
                    *[str(i) + " " + s + " " + v for i, (s, v) in enumerate(card["turns"], 1)],
                    "".join(map(str, card["refs"])) + " " + card["claim"],
                ],
                ensure_ascii=False,
            )
        )


def seal():
    # Use the same private validation of the first vote, repeats, citation
    # subsets and subtype semantics as the previous whole-response study.
    with (
        session(),
        patch.multiple(
            witness_wire,
            study=session,
            roster=slate,
            HOME=HOME,
            LOCK=LOCK,
            GEN=GEN,
            DATA=inputs.DATA,
            RETESTS=REPEATS,
            GRADE=GRADE,
        ),
    ):
        witness_wire.seal()


def restore():
    pack, natural, links, controls, shown = slate()
    with session() as env:
        stats = env.stats()
        for key, ref in load(GEN).items():
            require(
                {k: v for k, v in stats[key].items() if k != "ms"}
                == {k: v for k, v in ref.items() if k != "ms"},
                "generation drift",
            )
    card = load(GRADE)
    require(
        card["generation"] == sha(GEN.read_bytes())
        and card["freeze"] == sha(LOCK.read_bytes())
        and card["pack"] == sha(canonical(pack))
        and card["order"] == sha(canonical(natural))
        and card["requests"] == links
        and card["screen"] == sha(canonical([x["key"] for x in shown])),
        "not the graded statements",
    )
    positions = {}
    for j, r in enumerate(shown):
        positions.setdefault(r["key"], []).append(j)
    gaps = [[n, j[1] - j[0]] for n, t in enumerate(natural, 1) if len(j := positions[t["key"]]) > 1]
    require(
        len(gaps) == REPEATS and gaps == [r[:2] for r in card["repeats"]], "changed retest schedule"
    )
    for (name, i, record), (k, j, _, n, refs) in zip(controls, card["controls"], strict=True):
        require(
            (k, j, n, refs) == (name, i, len(record["turns"]), record["refs"]), "wrong intervention"
        )
    save(PACK, pack)
    return [*natural, *(x for _, _, x in controls)]


def read(folder):
    from scripts.public_eval import exchange_second as llm
    from scripts.public_eval.cross_reader import prompt

    with session() as env:
        env.check()
    _, natural, _, controls, _ = slate()
    with patch.multiple(llm, HOME=HOME, prompt=prompt):
        llm.solve(folder, "clause", [*natural, *(x for _, _, x in controls)])


def secondary():
    items = restore()
    raw = load(HOME / "clause-review/result.json")
    require(
        [k for k, _, _ in raw["rows"]] == [r["key"] for r in items]
        and raw["calls"] == 2 * len(items),
        "different orders",
    )
    delta = load(BIND)["dev"]["offset"]
    pairs = [(a, b) for _, a, b in raw["rows"]]
    correction = [
        "".join("A" if v >= THRESHOLD else "R" for v in (a - delta, b + delta)) for a, b in pairs
    ]
    votes = dict(
        first=sha(GRADE.read_bytes()),
        codes=codes(pairs, THRESHOLD),
        calibrated=correction,
        cost={k: v for k, v in raw.items() if k != "rows"},
        cut=THRESHOLD,
        offset=delta,
    )
    if SECOND.exists():
        votes["cost"]["ms"] = load(SECOND)["cost"]["ms"]
    save(SECOND, votes)
    print("ordered review", len(items))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    for key in ("calibrate", "seal", "display", "secondary", "restore", "probe"):
        g.add_argument("--" + key, action="store_true")
    g.add_argument("--generate", choices=exchange_wire.SIZES)
    g.add_argument("--reader", type=Path)
    a = p.parse_args()
    if a.calibrate:
        calibrate()
    if a.probe:
        with session() as env, env.isolated() as engine:
            docs = engine.source("cross")
            require(
                all(engine.applies(engine.question(r), len(r[-1])) for r in docs),
                "ineligible question",
            )
            print(
                "company plus work", len(docs), "controls", len(witness_wire.targets(docs, set()))
            )
    if a.generate:
        with session() as env, env.isolated() as engine:
            env.check()
            engine.generate("cross", a.generate)
    if a.reader:
        read(a.reader)
    if a.display:
        display()
    if a.seal:
        seal()
    if a.secondary:
        secondary()
    if a.restore:
        print("verified", len(restore()))
