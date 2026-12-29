"""Read-only check of local, independently reproduced secondary votes and the blind schedule."""

from collections import defaultdict
from unittest.mock import patch

from scripts.public_eval import link_wire as wire
from scripts.public_eval.enterprise_archive import canonical, load, sha
from scripts.public_eval.enterprise_verify import require


def immutable(v):
    return {**v, "cost": {k: x for k, x in v["cost"].items() if k != "ms"}}


def compare(output, calculated):
    require(output in (wire.SECOND, wire.CONTROL), "unexpected output")
    require(
        immutable(load(output)) == immutable(calculated), "different ordered votes, input or budget"
    )


def verify():
    card = load(wire.REPEAT)
    with wire.study() as current:
        shown, controls = wire.slate(current)
        pack, order = current.packet()
    require(
        load(wire.GRADE)["pack"] == sha(canonical(pack))
        and len(shown) == card["count"]
        and sha(canonical([s["key"] for s in shown])) == card["screen"],
        "changed study material",
    )
    positions = defaultdict(list)
    for i, item in enumerate(shown):
        positions[item["key"]].append(i)
    gaps = [
        [slots[0], positions[k][1] - positions[k][0]]
        for k, slots in order
        if len(positions[k]) == 2
    ]
    require(len(gaps) == wire.RETESTS and gaps == [v[:2] for v in card["repeats"]], "repeat layout")
    for (kind, side, sample), (name, j, grade) in zip(controls, card["controls"], strict=True):
        require(
            (name, j) == (kind, side) and len(positions[sample["key"]]) == 1, "different anchor"
        )
        turn_numbers = set(range(1, len(sample["turns"]) + 1))
        require(grade[2] and set(map(int, grade[2])) <= turn_numbers, "out of range control")
        if grade[0] in ("A", "P"):
            require(set(map(int, grade[2])) <= set(sample["refs"]), "uncited control support")
    # Compute but never save. A new device may change scores or wall time.
    with patch.object(wire.original, "save", compare), patch.object(wire, "save", compare):
        wire.secondary()
    print(
        len(order),
        "unique replies,",
        len(gaps),
        "repeats,",
        len(controls),
        "control votes verified",
    )


if __name__ == "__main__":
    verify()
