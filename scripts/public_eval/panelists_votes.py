"""Blind duplicate agreement, claim labels and source-only key point votes."""

import argparse
import re
from collections import Counter
from pathlib import Path

from scripts.public_eval import panelists_cards as cards
from scripts.public_eval.enterprise_archive import canonical, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.panelists_replay import VOTES
from scripts.public_eval.semantic_runner import save

VALID = re.compile(r"(?:A[0123]|[PSBCOU]0)")
TRUTH = [code for _, _, examples in cards.CONTROLS for _, _, code in examples]


def band(value):
    return "A" if value[0] in "AP" else "U" if value[0] == "U" else "R"


def label(votes, confirmed=False):
    if confirmed and band(votes[0]) != band(votes[1]):
        return "U0"
    counts = Counter(map(band, votes))
    if counts["R"] >= 2:
        s, c = (sum(v[0] in codes for v in votes) >= 2 for codes in ("SB", "CB"))
        return ("B" if s and c else "S" if s else "C" if c else "O") + "0"
    if counts["A"] < 2:
        return "U0"
    if sum(v[0] == "A" for v in votes) < 2:
        return "P0"
    covered = sum(bit for bit in (1, 2) if sum(bool(int(v[1]) & bit) for v in votes) >= 2)
    return "A" + str(covered)


def agreement(pairs):
    n = len(pairs)
    a, b = map(Counter, zip(*pairs, strict=True))
    same = sum(x == y for x, y in pairs)
    product = sum(a[k] * b[k] for k in a)
    return [
        same,
        n,
        round((n * same - product) / (n * n - product), 4) if n * n != product else None,
    ]


def quality(data):
    n = len(data["pairs"])
    require(n > 0 and set(data["audit"]) == {"left", "right"}, "missing reader")
    valid = True
    result = {}
    for name, audit in data["audit"].items():
        repeated = audit["repeat"]
        controls = audit["controls"]
        require(
            len(controls) == 6
            and len(repeated) == 12
            and len({k for k, _ in repeated}) == 12
            and all(0 <= k < n and VALID.fullmatch(v) for k, v in repeated)
            and all(VALID.fullmatch(v) for v in controls),
            "audit",
        )
        match = sum(band(data["pairs"][k][int(name == "right")]) == band(v) for k, v in repeated)
        known = sum(band(s) == band(t) for s, t in zip(controls, TRUTH, strict=True))
        result[name] = [match, known]
        valid &= match * 5 >= 4 * len(repeated) and known >= 5
    pairs = data["pairs"]
    require(
        all(
            len(v) == (2 if v[0] == v[1] else 3) and all(VALID.fullmatch(t) for t in v)
            for v in pairs
        ),
        "unadjudicated",
    )
    return dict(
        passed=valid,
        checks=result,
        third=sum(len(v) == 3 for v in pairs),
        band=agreement([(band(a), band(b)) for a, b, *_ in pairs]),
        label=agreement([(a[0], b[0]) for a, b, *_ in pairs]),
        points=agreement([(a[1], b[1]) for a, b, *_ in pairs]),
    )


def ballots(folder, name, sequence):
    lines = (folder / (name + ".votes")).read_text().split()
    require(len(lines) == len(sequence), name + " wrong count")
    by_id = {}
    for token in lines:
        i, code = token.split("=")
        require(
            i.isdigit()
            and 1 <= int(i) <= len(sequence)
            and int(i) not in by_id
            and VALID.fullmatch(code),
            "bad vote " + i,
        )
        by_id[int(i)] = code
    responses = {}
    extra = []
    for i, k in enumerate(sequence, 1):
        if k in responses:
            extra.append([k, by_id[i]])
        else:
            responses[k] = by_id[i]
    return responses, extra


def collect(folder, lock):
    unique, pack, costs = cards.bundle()
    pairs = [[] for _ in unique]
    audit = {}
    for name, seed in (("left", 2001), ("right", 2002)):
        text, order = cards.form(folder / "keys.json", seed)
        require((folder / (name + ".txt")).read_text() == text, "different packet")
        votes, repeat = ballots(folder, name, order)
        audit[name] = dict(
            repeat=repeat, controls=[votes[-i - 1] for i in range(6)], packet=sha(text.encode())
        )
        for k, row in enumerate(pairs):
            row.append(votes[k])
    selected = {i for i, (a, b) in enumerate(pairs) if a != b}
    text, order = cards.form(folder / "keys.json", 2003, selected)
    if not lock:
        (folder / "third.txt").write_text(text)
        print(len(order), "tie breaks")
        return
    require((folder / "third.txt").read_text() == text, "different tiebreak")
    votes, _ = ballots(folder, "third", order)
    for k in selected:
        pairs[k].append(votes[k])
    material = dict(
        freeze=sha(cards.trial.LOCK.read_bytes()),
        pack=sha(canonical(pack)),
        pairs=pairs,
        audit=audit,
        third=sha(text.encode()),
        costs=costs,
        ids={m: [row["ids"] for row in records] for m, records in pack.items()},
        lengths=[len(item["text"]) for _, item in unique],
        meetings=[i for i, _ in unique],
    )
    print(quality(material))
    save(folder / "replay.json", pack)
    save(VOTES, material)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--lock", action="store_true")
    args = p.parse_args()
    collect(args.folder, args.lock)
