"""The holdout and conservative intersection rule must survive a public checkout."""

from copy import deepcopy

import pytest

from scripts.public_eval import exchange_wire, owner_report, owner_wire
from scripts.public_eval.cross_service import PROMPT
from scripts.public_eval.enterprise_archive import sha
from scripts.public_eval.owner_metrics import gate, within


def score(n=100, wrong=3, subjects=6, causes=7):
    return {
        "A": n,
        "n": 140,
        "miss": subjects + causes + 4,
        "false": wrong,
        "by_kind": {"T": [subjects, 9], "C": [causes, 12]},
        "errors": subjects + causes + 4 + wrong,
        "usable": n - wrong,
    }


def test_every_gate_can_stop_the_promotion():
    old = score()
    new = score(wrong=4, subjects=4)
    reference = {"candidate": new, "base": old, "current": old}
    agreement = {"current": score(50), "candidate": score(50, wrong=4)}
    previous = {"cohort": {"base": old, "proposal": new}}
    costs = {"base": 80, "candidate": 80, "current": 80}

    def check():
        return gate(reference, agreement, costs, previous)

    assert all(all(k.values()) for k in check().values())
    costs["candidate"] += 1
    assert not check()["current"]["neural"]
    costs["candidate"] -= 1
    reference["candidate"] = score(wrong=3, subjects=2, causes=8)
    assert not check()["base"]["C"] and check()["base"]["errors"]
    reference["candidate"] = score(wrong=2, subjects=6, causes=5)
    assert not check()["current"]["T"]
    reference["candidate"] = new
    agreement.update(current=score(49), candidate=score(49, wrong=4))
    assert not check()["shared"]["false_budget"]
    previous["cohort"]["proposal"] = score(wrong=6, subjects=0)
    assert not check()["history"]["cohort"]
    assert not within(score(0), score(0))
    with pytest.raises(ValueError):
        within(score(), score(99))


def test_registered_question_is_not_a_change_to_generation_policy():
    original = exchange_wire.QUESTIONS
    row = ["example", None, None, None, None, [["甲", "请说明。"], ["乙", "还在准备。"]]]
    with owner_wire.study() as engine, engine.isolated() as mod:
        payload = mod.payload(deepcopy(row))
        assert payload["question"] == owner_wire.QUESTION
        assert mod.ARMS == ("prior",) and mod.BATCH == 8
        assert sha(mod.instruction("prior").encode()) == PROMPT
        assert mod.HOME == owner_wire.HOME and mod.HOME.name == "owner-v1"
    assert exchange_wire.QUESTIONS == original
    base = owner_report.verify()
    assert (base["groups"], base["n"]) == (90, 126)
    assert sum(v["without_digits"] for v in base["sources"].values()) == 83
