"""Additional controlled audit. The original statement is copied, never generated.

Within one joint event, change only the employer in a quoted speaker's
signature. A second variant names a different representative. The natural
holdout, promotion decisions and label thresholds do not use these pairs.
"""

import argparse
import re
from collections import Counter
from unittest.mock import patch

from meeting_agent.studio import claim_guard, clause_policy
from scripts.public_eval import summit_service as service
from scripts.public_eval import summit_wire as wire
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "summit-affiliations.json"
TITLE = re.compile(r"(发言人[A-Z])（([^（）]+)）")
MODES = ("previous", "attributed", "investigate", "no_byline", "flat", "exhaustive")
STEPS = ("original", "firm", "voice")


def pairs(raw):
    rows = []
    for j, (actor, words) in enumerate(raw, 1):
        match = TITLE.fullmatch(actor)
        if (
            not match
            or len(words) > 680
            or "「" in words
            or "」" in words
            or any(words in v for i, (_, v) in enumerate(raw, 1) if j != i)
        ):
            continue
        candidates = [
            (idx, tag)
            for idx, (name, _) in enumerate(raw, 1)
            if (tag := TITLE.fullmatch(name)) and tag[2] != match[2] and tag[1] != match[1]
        ]
        if not candidates:
            continue
        k, rival = min(candidates, key=lambda p: (abs(j - p[0]), p[0]))
        claim = "说：「" + words + "」"
        variants = [actor, match[1] + "（" + rival[2] + "）", rival[0]]
        rows.append((j, k, [s + claim for s in variants]))
    return rows


def decide(turns, ref, claim):
    result = {"items": [dict(text=claim, refs=[ref])]}
    claim_guard.check_result("ask", result, turns)
    require(
        result["claim_checks"]["attempts"] == 0
        and bool(result["items"]) != bool(result.get("withheld")),
        "unexpected model or empty decision",
    )
    return int(not result["items"])


def capture():
    sample = load(wire.inputs.SAMPLE)
    require(
        sha(wire.inputs.DATA.read_bytes()) == sample["material"] and wire.GRADE.exists(),
        "wait for the primary evaluations",
    )
    service.check("candidate")
    pool = load(wire.inputs.DATA)
    outcomes = []
    for i, row in enumerate(pool):
        if not sample["metadata"][i][2]:
            continue
        turns = [dict(id=f"t{j}", speaker=k, text=v) for j, (k, v) in enumerate(row[-1], 1)]
        for j, k, batch in pairs(row[-1]):
            vector = []
            for mode in MODES:
                initial = (
                    mode
                    if mode in ("attributed",)
                    else "off"
                    if mode == "previous"
                    else service.ARMS[0]
                )
                with (
                    patch.multiple(clause_policy, GUARD=initial, RECOVER=initial != "off"),
                    service.arm(mode),
                ):
                    vector.append([decide(turns, f"t{j}", x) for x in batch])
            outcomes.append([i, j, k, sha(canonical(batch)), vector])
    return dict(
        seal=sha(wire.LOCK.read_bytes()), input=sample["material"], modes=list(MODES), rows=outcomes
    )


def verify(data):
    sample = load(wire.inputs.SAMPLE)
    require(
        data["seal"] == sha(wire.LOCK.read_bytes())
        and data["input"] == sample["material"]
        and data["modes"] == list(MODES),
        "invalid employer audit",
    )
    seen = set()
    votes = {k: Counter() for k in MODES}
    for i, j, k, digest, block in data["rows"]:
        row = sample["metadata"][i]
        size = sample["schedule"][i][1]
        require(
            0 <= i < len(sample["schedule"])
            and row[2]
            and 2 <= j <= size
            and 2 <= k <= size
            and j != k
            and j % 2 == k % 2 == 0
            and (i, j) not in seen
            and re.fullmatch("[0-9a-f]{64}", digest)
            and block[2] == block[-1],
            "invalid pair",
        )
        seen.add((i, j))
        for m, decisions in zip(MODES, block, strict=True):
            counter = votes[m]
            for action, verdict in zip(STEPS, decisions, strict=True):
                require(type(verdict) is int and verdict in (0, 1), "invalid verdict")
                counter[action + "_stopped"] += verdict
                if action != "original":
                    counter[action + "_separated"] += int(not decisions[0] and verdict)
    return dict(samples=len(seen), events=len({a for a, b in seen}), votes=votes)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        v = capture()
        save(OUT, v | dict(summary=verify(v)))
    v = load(OUT)
    require(verify(v) == v["summary"], "invalid employer counts")
    print(v["summary"])
