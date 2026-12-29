"""Supplementary reading of previously excluded list responses under the same question."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import link_wire as trial
from scripts.public_eval.cross_subtypes import GROUPS
from scripts.public_eval.cross_wire import validate
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_wire import Statement, _validated, decode
from scripts.public_eval.semantic_runner import save

READINGS = PUBLIC / "bullet-readings.json"
SECOND = PUBLIC / "bullet-secondary.json"
HOME = trial.HOME


def pack():
    batch = load(HOME / "cross-pack.json")
    require(
        sha(canonical(batch)) == load(trial.GRADE)["pack"], "do not alter the raw model replies"
    )
    return batch


def arrange():
    batch = pack()
    cards = {}
    observed = {}
    indices = []
    inputs = load(trial.DATA)
    require(sha(canonical(inputs)) == load(trial.GRADE)["input"], "unregistered windows")
    for i, r in enumerate(batch["rows"]):
        window = inputs[i // 2]
        turns = window[-1]
        status, _, _ = decode(len(turns), r["raw"])
        require(status == r["status"] and r["id"].startswith(window[0] + "-"), "content changed")
        if status == "format":
            indices.append([])
            continue
        require(status in {"ok", "multiple"}, "unknown outcome")
        clauses = _validated(
            json.loads(r["raw"])["items"],
            Statement,
            {f"t{j}": None for j in range(1, len(turns) + 1)},
            8,
        )
        refs = []
        for item in clauses:
            claim = item["text"]
            ids = sorted(int(s[1:]) for s in item["refs"])
            require(claim.strip() and "<|" not in claim, "reserved model delimiter")
            k = sha(canonical([window[0], ids, claim]))
            cards.setdefault(k, dict(key=k, turns=turns, refs=ids, claim=claim))
            if status == "ok":
                observed.setdefault(k, i)
            refs.append(k)
        indices.append(refs)
    unseen = sorted(set(cards) - set(observed), key=lambda k: sha(("list/review/" + k).encode()))
    roster = [cards[k] for k in unseen]
    # Positive positions point into the new slate. Negative positions reuse
    # one immutable original vote. Zero is never a valid position.
    lookup = {k: -(i + 1) for k, i in observed.items()} | {k: i + 1 for i, k in enumerate(unseen)}
    actions = [[[lookup[v], cards[v]["refs"]] for v in seq] for seq in indices]
    require(sum(len(q) for q in actions) == 475 and len(indices) == 328, "loss of content")
    return roster, actions


def display():
    for n, c in enumerate(arrange()[0], 1):
        print(
            json.dumps(
                [
                    n,
                    "关系",
                    *[str(i) + " " + who + " " + v for i, (who, v) in enumerate(c["turns"], 1)],
                    "".join(map(str, c["refs"])) + " " + c["claim"],
                ],
                ensure_ascii=False,
            )
        )


def seal():
    raw = load(HOME / "bullet-main.json")
    roster, links = arrange()
    grades = []
    for mark, card in zip(raw, roster, strict=True):
        validate(mark, card["turns"], card["refs"])
        if mark[0] in GROUPS:
            require(mark[3][:2] in GROUPS[mark[0]], "missing error subtype")
        grades.append(trial.compact(mark))
    save(
        READINGS,
        {
            "previous": sha(trial.GRADE.read_bytes()),
            "order": sha(canonical(roster)),
            "entries": grades,
            "requests": links,
        },
    )
    print("additional unique statements", len(grades), "paired requests", len(links))


def confirm():
    roster, links = arrange()
    card = load(READINGS)
    require(
        card["previous"] == sha(trial.GRADE.read_bytes())
        and card["requests"] == links
        and card["order"] == sha(canonical(roster)),
        "different extracts",
    )
    return roster


def reader(folder):
    from scripts.public_eval import exchange_second as llm
    from scripts.public_eval.cross_reader import prompt

    with patch.multiple(llm, HOME=HOME, prompt=prompt):
        llm.solve(folder, "bullet", arrange()[0])


def secondary():
    from scripts.public_eval.cross_assessment import THRESHOLD, codes

    roster = confirm()
    scores = load(HOME / "bullet-review/result.json")
    require(
        [k for k, _, _ in scores["rows"]] == [v["key"] for v in roster]
        and scores["calls"] == 2 * len(roster),
        "different secondary input",
    )
    body = {
        "first": sha(READINGS.read_bytes()),
        "threshold": THRESHOLD,
        "codes": codes([(a, b) for _, a, b in scores["rows"]], THRESHOLD),
        "cost": {k: v for k, v in scores.items() if k != "rows"},
    }
    if SECOND.exists():
        old = load(SECOND)
        body["cost"]["ms"] = old["cost"]["ms"]
    save(SECOND, body)
    print("second votes", len(roster))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--reader", type=Path)
    for opt in ("display", "seal", "secondary", "restore", "size"):
        g.add_argument("--" + opt, action="store_true")
    a = p.parse_args()
    if a.display:
        display()
    elif a.seal:
        seal()
    elif a.secondary:
        secondary()
    elif a.reader:
        reader(a.reader)
    elif a.restore:
        print("reconstructed", len(confirm()))
    else:
        print("new", len(arrange()[0]))
