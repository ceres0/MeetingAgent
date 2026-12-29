"""Synthetic receipt, binding and denominator controls. No model or meeting data required."""

from copy import deepcopy

import pytest

from scripts.public_eval import exchange_human as human
from scripts.public_eval import link_ledger as ledger
from scripts.public_eval import link_metrics, link_wire
from scripts.public_eval.enterprise_archive import canonical, sha


def answers(count=50):
    facts = []
    for i in range(count + 3):
        good = i < count
        k = "A" if good else ("C" if i == count else "T")
        d = "暗因" if k == "C" else "主体" if k == "T" else ""
        r = {
            "label": "A" if good else "R",
            "grade": k,
            "other": "A" if good else "R",
            "state": "ok",
            "detail": d,
        }
        for stage in ("base", "current", "candidate"):
            r[stage + "_notice"] = False
            r[stage + "_calls"] = 0
            r[stage] = "stop" if stage == "candidate" and (i == 0 or not good) else "pass"
        facts.append(r)
    return facts


def priors():
    return {
        k: {"base": {"A": 100, "false": 0}, "candidate": {"A": 100, "false": 2}}
        for k in ("first", "second", "third")
    }


def test_exact_boundary_with_joint_readers_and_historical_limits():
    baseline = answers(50)
    assert link_metrics.decide(baseline, priors())["release"] == "candidate"
    assert link_metrics.decide(answers(49), priors())["release"] == "current"
    older = priors()
    older["second"]["candidate"]["false"] = 3
    assert not link_metrics.decide(baseline, older)["gate"]["earlier"]["second"]
    changed = deepcopy(baseline)
    changed[1]["other"] = "R"
    assert not link_metrics.decide(changed, priors())["gate"]["current"]["shared"]
    more = deepcopy(baseline)
    more[2]["candidate_calls"] = 1
    assert link_metrics.decide(more, priors())["release"] == "current"


def test_no_trading_implicit_relations_for_a_better_aggregate():
    cases = answers()
    cases[-2].update(grade="C", detail="显因")
    cases[-3].update(candidate="pass", current="stop")
    decision = link_metrics.decide(cases, priors())
    assert decision["gate"]["current"]["cause"]
    assert not decision["gate"]["current"]["implicit"]
    assert decision["release"] == "current"


def test_selected_turns_and_an_invented_call_are_detected():
    row = dict(state="ok")
    ledger.apply([row], [[2, 0, 1, 1, 1]], "current")
    assert row["current_notice"] and row["current"] == "pass" and row["current_net"] == "stop"
    for invalid in ([0, 0, 0, 0, 2], [1, 0, 0, 0, 1], [False, 0, 1, 0, 0], [0, 1, 0, 1]):
        with pytest.raises(ValueError):
            ledger.apply([dict(state="ok")], [invalid], "current")
    with pytest.raises(ValueError):
        ledger.apply([dict(state="format")], [[1, 1, 1, 1, 1]], "candidate")


def proposed(i):
    return dict(
        question="讨论的做法与效果是什么？",
        turns=[["郑", "上架样机。"], ["周", "通过初验。"]],
        refs=[1, 2],
        claim=f"第{i}项。",
        rows=[i],
        source="hidden",
        model="hidden",
    )


def test_review_packet_cannot_disclose_scores_or_mix_subtypes():
    original = human.pack([proposed(0)])
    task = human.pack([proposed(0)], True)
    assert task["schema"] == 2 and original["fingerprint"] != task["fingerprint"]
    assert task["fingerprint"] == sha(canonical([2, task["entries"]]))
    result = dict(
        fingerprint=task["fingerprint"],
        marks=[dict(code="C", basis="D", refs=[1, 2], subtype="暗因")],
    )
    a = human.votes(task, result)
    b = human.votes(task, result | {"marks": [result["marks"][0] | {"subtype": "显因"}]})
    assert human.agreement_record(a, b)["same_detail"] == 0
    assert human.disputed(a, b) == [0]
    assert "hidden" not in str(task)
    for tag in ("发言", "", None, "客人名字"):
        with pytest.raises(ValueError):
            human.votes(task, result | {"marks": [result["marks"][0] | {"subtype": tag}]})
    with pytest.raises(ValueError):
        human.votes(original, result)


def test_short_audit_never_combines_selected_votes_with_unseen_answers(monkeypatch):
    data = answers(70)
    for i, r in enumerate(data):
        r.update(balanced="pass", strict="stop", strict_notice=False, balanced_notice=False)
        if i < 40:
            r["other"] = "R"
        if i < 20:
            r["candidate"] = "stop"
    packets = [proposed(i) for i in range(len(data))]
    chosen = human.audit_sample(packets, data)
    assert len(chosen) == 32 and human.audit_sample(packets[::-1], data) == chosen
    assert len({i["rows"][0] for i in chosen}) == 32
    assert sum(r["rows"][0] < 20 for r in chosen) == 16
    assert len(human.pack(chosen, True)["entries"]) == 32
    monkeypatch.setattr(human, "load_cases", lambda _: deepcopy(data))
    votes = [dict(code="T", basis="D", subtype="主体", refs=[1, 2]) for _ in chosen]
    counts = human.results(chosen, votes, "link")
    assert counts["base"]["A"] == 0 and counts["base"]["R"] == 32
    assert counts["candidate"]["detail"]["主体"] == [counts["candidate"]["miss"], 32]


def test_new_batch_scope_does_not_change_an_earlier_question():
    from scripts.public_eval import exchange_wire as engine
    from scripts.public_eval import owner_wire

    before = (engine.question, engine.QUESTIONS, owner_wire.GRADE)
    with link_wire.study() as s:
        assert s.GRADE == link_wire.GRADE
        assert engine.question(None) == link_wire.QUESTION
        assert all(engine.applies(link_wire.QUESTION, n) for n in (4, 5))
    assert before == (engine.question, engine.QUESTIONS, owner_wire.GRADE)
