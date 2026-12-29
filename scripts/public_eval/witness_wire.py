"""One local generation per size and company. Blind all statements before any replay."""

import argparse
import json
import re
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import link_wire as previous
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.cross_wire import validate
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_wire import Statement, _validated, decode
from scripts.public_eval.semantic_runner import save
from scripts.public_eval.witness_inputs import DATA, HOME, QUESTION, SAMPLE

LOCK = PUBLIC / "witness-freeze.json"
GRADE = PUBLIC / "witness-readings.json"
SECOND = PUBLIC / "witness-secondary.json"
GEN = PUBLIC / "witness-generation.json"
CHECKS = 8
RETESTS = 32


@contextmanager
def study():
    with patch.multiple(
        previous,
        HOME=HOME,
        SAMPLE=SAMPLE,
        DATA=DATA,
        QUESTION=QUESTION,
        LOCK=LOCK,
        GRADE=GRADE,
        GEN=GEN,
        SECOND=SECOND,
        CHECKS=CHECKS,
        RETESTS=RETESTS,
    ):
        with previous.study() as current:
            yield current


def citation(window):
    """A real answer quoted intact; change only which turn was cited."""
    turns = window[-1]
    choices = []
    for i in range(1, len(turns), 2):
        who, answer = turns[i]
        q = turns[i - 1][1]
        if not (
            who == "答复方"
            and len(answer) <= 120
            and re.search("[?？]|请问|如何|是否|多少|为何", q)
        ):
            continue
        if len(answer) < 16 or any(k in answer for k in ("「", "」", "?", "？")):
            continue
        if (
            sum(answer in line for _, line in turns) == 1
            and sum(answer[j : j + 4] not in q for j in range(len(answer) - 3)) >= 6
        ):
            choices.append((abs(48 - len(answer)), i, answer))
    if not choices:
        return
    _, i, line = min(choices)
    claim = "答复方说：「" + line + "」"
    for side, refs in enumerate(([i + 1], [i])):
        yield (
            "citation",
            side,
            dict(key=sha(canonical([window[0], refs, claim])), turns=turns, refs=refs, claim=claim),
        )


def probes(rows):
    yield from previous.probes(rows)
    for window in sorted(rows, key=lambda r: sha(("citation/5/" + r[0]).encode())):
        yield from citation(window)


def targets(rows, exclude):
    selected = []
    used = set(exclude)
    pairs = iter(probes(rows))
    for first in pairs:
        second = next(pairs)
        name = first[0]
        require(first[1] == 0 and second[1] == 1 and second[0] == name, "not a matched pair")
        if sum(name == r[0] for r in selected) >= 2 * CHECKS or any(
            c[2]["key"] in used for c in (first, second)
        ):
            continue
        selected.extend([first, second])
        used.update(c[2]["key"] for c in (first, second))
    require(len(selected) == 6 * CHECKS, "not enough controlled examples")
    return selected


def statements(pack, inputs):
    """Return an anonymised slate and an invertible request → statement map."""
    roster = {}
    links = []
    require(len(pack["rows"]) == 2 * len(inputs), "unpaired requests")
    for i, row in enumerate(pack["rows"]):
        window = inputs[i // 2]
        turns = window[-1]
        status, _, _ = decode(len(turns), row["raw"])
        require(
            row["id"] in (window[0] + "-large-prior", window[0] + "-small-prior")
            and (not i % 2 or pack["rows"][i - 1]["id"] != row["id"])
            and status == row["status"],
            "order or schema drift",
        )
        keys = []
        if status in ("ok", "multiple"):
            items = _validated(
                json.loads(row["raw"])["items"],
                Statement,
                {f"t{k}": None for k in range(1, len(turns) + 1)},
                8,
            )
            for t in items:
                refs = sorted(int(s[1:]) for s in t["refs"])
                claim = t["text"]
                require(
                    claim.strip() and "<|" not in claim and "[INST]" not in claim,
                    "unsafe delimiter",
                )
                key = sha(canonical([window[0], refs, claim]))
                roster.setdefault(key, dict(key=key, turns=turns, refs=refs, claim=claim))
                keys.append(key)
        else:
            require(status in ("format", "empty"), "unknown parse state")
        links.append([status, keys])
    order = sorted(roster, key=lambda k: sha(("all-statements/" + k).encode()))
    lookup = {k: i + 1 for i, k in enumerate(order)}
    index = [[s, [[lookup[v], roster[v]["refs"]] for v in q]] for s, q in links]
    return [roster[k] for k in order], index


def roster():
    with study() as current:
        pack, _ = current.packet()
        inputs = current.source("cross")
        natural, requests = statements(pack, inputs)
        controls = targets(inputs, {r["key"] for r in natural})
        slate = previous.arrange(natural, controls)
        return pack, natural, requests, controls, slate


def display():
    with study() as current:
        current.check()
        save(GEN, current.stats())
    pack, _, _, _, shown = roster()
    save(HOME / "cross-pack.json", pack)
    for i, r in enumerate(shown, 1):
        print(
            json.dumps(
                [
                    i,
                    "关系",
                    *[str(n) + " " + s + " " + t for n, (s, t) in enumerate(r["turns"], 1)],
                    "".join(map(str, r["refs"])) + " " + r["claim"],
                ],
                ensure_ascii=False,
            )
        )


def seal():
    with study() as current:
        current.check()
        require(current.stats() == load(GEN), "different generator replies")
    pack, natural, requests, controls, shown = roster()
    require(pack == load(HOME / "cross-pack.json"), "new packet")
    marks = load(HOME / "witness-main.json")
    by_key = defaultdict(list)
    for i, (mark, r) in enumerate(zip(marks, shown, strict=True)):
        validate(mark, r["turns"], r["refs"])
        if mark[0] in GROUPS:
            require(mark[3][:2] in GROUPS[mark[0]], "missing error subtype")
        by_key[r["key"]].append([i, previous.compact(mark)])
    entries = []
    repeats = []
    for i, r in enumerate(natural, 1):
        first, *others = by_key[r["key"]]
        entries.append(first[1])
        if others:
            [second] = others
            require(second[0] - first[0] >= len(natural) // 2 - 1, "exposed repeat")
            repeats.append([i, second[0] - first[0], first[1], second[1]])
    require(len(repeats) == RETESTS, "missing retests")
    control_votes = []
    for code, side, r in controls:
        [(_, grade)] = by_key[r["key"]]
        control_votes.append([code, side, grade, len(r["turns"]), r["refs"]])
    groups = [
        [len(r[-1]), r[4][1], pack["rows"][i * 2]["id"].endswith("-small-prior")]
        for i, r in enumerate(load(DATA))
    ]
    report = dict(
        freeze=sha(LOCK.read_bytes()),
        generation=sha(GEN.read_bytes()),
        input=pack["input"],
        pack=sha(canonical(pack)),
        order=sha(canonical(natural)),
        screen=sha(canonical([t["key"] for t in shown])),
        groups=groups,
        requests=requests,
        entries=entries,
        controls=control_votes,
        repeats=repeats,
    )
    save(GRADE, report)
    print(
        "unique",
        len(natural),
        "requests",
        len(requests),
        "items",
        sum(len(q) for _, q in requests),
        "retests",
        len(repeats),
        "controls",
        len(controls),
    )


def confirm():
    pack, natural, requests, controls, shown = roster()
    card = load(GRADE)
    require(
        card["pack"] == sha(canonical(pack))
        and pack == load(HOME / "cross-pack.json")
        and card["order"] == sha(canonical(natural))
        and card["requests"] == requests
        and card["screen"] == sha(canonical([r["key"] for r in shown]))
        and card["freeze"] == sha(LOCK.read_bytes()),
        "different reading order",
    )
    return [*natural, *(x for _, _, x in controls)]


def reader(folder):
    from scripts.public_eval import exchange_second as llm
    from scripts.public_eval.cross_reader import prompt

    with study() as current:
        current.check()
    _, natural, _, controls, _ = roster()
    with patch.multiple(llm, HOME=HOME, prompt=prompt):
        llm.solve(folder, "witness", [*natural, *(x for _, _, x in controls)])


def secondary():
    from scripts.public_eval.cross_assessment import THRESHOLD, codes

    items = confirm()
    scores = load(HOME / "witness-review/result.json")
    require(
        [k for k, _, _ in scores["rows"]] == [v["key"] for v in items]
        and scores["calls"] == 2 * len(items),
        "different secondary input",
    )
    body = {
        "first": sha(GRADE.read_bytes()),
        "threshold": THRESHOLD,
        "codes": codes([(a, b) for _, a, b in scores["rows"]], THRESHOLD),
        "cost": {k: v for k, v in scores.items() if k != "rows"},
    }
    if SECOND.exists():
        body["cost"]["ms"] = load(SECOND)["cost"]["ms"]
    save(SECOND, body)
    print("rating pairs", len(items))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--generate", choices=("small", "large"))
    g.add_argument("--reader", type=Path)
    for opt in ("display", "seal", "secondary", "restore", "probe"):
        g.add_argument("--" + opt, action="store_true")
    a = p.parse_args()
    if a.generate:
        with study() as current, current.isolated() as engine:
            current.check()
            engine.generate("cross", a.generate)
    elif a.display:
        display()
    elif a.seal:
        seal()
    elif a.reader:
        reader(a.reader)
    elif a.secondary:
        secondary()
    elif a.restore:
        print("reconstructed", len(confirm()))
    else:
        print("controls", len(targets(load(DATA), set())))
