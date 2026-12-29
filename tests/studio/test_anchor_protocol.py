"""Small counterexamples to false safety conclusions in the seventh study."""

import json
from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.public_eval import anchor_boundaries as edges
from scripts.public_eval import anchor_comparison as comparison
from scripts.public_eval import anchor_diagnosis as diagnosis
from scripts.public_eval import anchor_gate as gate
from scripts.public_eval import anchor_human as human
from scripts.public_eval import anchor_ledger as ledger
from scripts.public_eval import anchor_regression as regression
from scripts.public_eval import anchor_typeread as types
from scripts.public_eval import exchange_human as reader
from scripts.public_eval.semantic_runner import save


def score(fp, miss, actor, implied):
    return dict(
        n=140,
        R=40,
        A=100,
        miss=miss,
        false=fp,
        errors=miss + fp,
        by_kind={"T": [actor + 1, 12], "C": [implied + 2, 14]},
        types={"主体": [actor, 10], "暗因": [implied, 11]},
    )


def options():
    data = {m: score(5, 25, 9, 9) if m in gate.BASES else score(7, 19, 8, 7) for m in gate.METHODS}
    y = {m: dict(requests=100, risk_visible=15, only_supported_and_useful=39) for m in gate.METHODS}
    prices = {m: dict(calls=100, additional=0, inferences=0) for m in gate.METHODS}
    history = {
        m: {
            p: dict(
                budget_previous=True,
                budget_long=True,
                no_extra_misses=True,
                no_extra_exposed=True,
                usable=True,
            )
            for p in regression.PANELS
        }
        for m in gate.ARMS
    }
    return data, y, deepcopy(data), prices, history


def test_release_gate_counts_the_specified_subtypes_and_uses_both_budgets():
    args = options()
    assert gate.decide(*args)[1] == "aligned"
    args[0]["aligned"]["types"] = {"主体": [9, 10], "暗因": [9, 11]}
    assert gate.decide(*args)[1] == "guarded"
    args[2]["guarded"]["false"] += 1
    assert gate.decide(*args)[1] == "only_proofs"
    args[-1]["only_proofs"]["sixth_single"]["budget_long"] = False
    assert gate.decide(*args)[1] == "previous"
    args = options()
    args[0]["old"]["false"] -= 1
    assert gate.decide(*args)[1] == "previous"


def test_no_extra_model_requests_or_net_increase_in_exposed_answers():
    args = options()
    args[3]["aligned"]["additional"] = 1
    args[3]["guarded"]["inferences"] = 1
    args[1]["only_proofs"]["risk_visible"] += 1
    assert gate.decide(*args)[1] == "previous"
    args = options()
    del args[-1]["guarded"]["sixth_single"]
    with pytest.raises(ValueError):
        gate.decide(*args)


def test_two_dependent_claims_do_not_create_extra_resampling_units():
    a = {"key": 0, "cluster": 1}
    replies = [
        {
            "record": a,
            "statements": [
                dict(label="R", detail="主体", v="stop", w="pass"),
                dict(label="A", detail="", v="pass", w="stop"),
            ],
        },
        {"record": a, "statements": [dict(label="R", detail="暗因", v="stop", w="pass")]},
        {"record": {"key": 1, "cluster": 1}, "statements": []},
    ]
    with patch.object(comparison, "DRAWS", 80):
        stats = comparison.contrast(replies, "v", "w", group="cluster")
        single = comparison.contrast(replies, "v", "w")
    assert stats["groups"] == 1 and single["groups"] == 2
    for k in ("miss", "actor", "implied", "errors", "wrong", "focus"):
        assert stats[k]["interval"] == [100.0, 100.0] and stats[k]["valid"] == 80
    assert stats["requests"]["interval"] == [66.667, 66.667]


def test_explicit_proof_is_a_veto_and_threshold_relaxation_cannot_improve_recall():
    actions = dict.fromkeys(gate.METHODS, "pass")
    a = {"statements": [actions]} | dict.fromkeys(gate.METHODS, "ok")
    ledger.reconcile([a], None)
    for tag in ("only_proofs", "guarded", "uniform_high"):
        b = deepcopy(a)
        b["statements"][0][tag] = "stop"
        with pytest.raises(ValueError):
            ledger.reconcile([b], None)
    b = deepcopy(a)
    b["statements"][0].update(previous="stop", only_proofs="pass", aligned="stop")
    ledger.reconcile([b], None)


def test_positions_are_not_categories_and_the_third_attempt_can_abstain():
    target = "T"
    votes = [[float(k == target) * 3 for k in types.order(i)] for i in range(5)]
    assert types.decide(votes) == ["T", "TTTTT", 3.0]
    assert diagnosis.read(types.decide(votes)) == ("T", True)
    skew = types.decide([[3, 0, 0, 0, 0]] * 5)
    assert len(set(skew[1])) == 5 and not diagnosis.read(skew)[1]
    with pytest.raises(ValueError):
        diagnosis.read(["T", "TTTTT", float("nan")])
    with pytest.raises(ValueError):
        types.decide(votes[:4])


@pytest.mark.parametrize("correct", [8, 9])
def test_the_control_gate_does_not_round_up_a_failed_category(correct):
    values = [
        (target if j % 2 and j < 2 * correct else "A", True) for target in "VCOT" for j in range(24)
    ]
    counts, verdict = diagnosis.interventions(values)
    assert counts["T"]["both"] == correct
    assert verdict is (correct >= 9)


def sample():
    packets = []
    source = []
    for i in range(25):
        packets.append(
            dict(
                turns=[["询问", "问题"], ["答复", "合成回答"]],
                claim="改述" + str(i),
                question="说明事项",
                refs=[2],
                rows=[i],
            )
        )
        source.append(
            dict.fromkeys(gate.METHODS, "pass")
            | {m + "_notice": False for m in gate.METHODS}
            | dict(source="panel", label="R", grade="C", detail="暗因")
        )
    return packets, source


def test_repeats_cannot_replace_first_votes_and_arbitrator_sees_no_answers(tmp_path):
    records, rows = sample()
    correct = dict(refs=[2], code="A", basis="A", subtype="")
    risk = dict(refs=[2], code="T", basis="D", subtype="主体")
    inputs = []
    for key in ("one", "two"):
        slate, ids = human.pages(records, key)
        seen = set()
        marks = []
        for i in ids:
            marks.append(risk if (key == "two" and not i) or i in seen else correct)
            seen.add(i)
        assert len(seen) == 25 and len(marks) == 28
        path = tmp_path / (key + ".json")
        save(path, dict(marks=marks, fingerprint=slate["fingerprint"]))
        inputs.append(path)
    assert reader.load(inputs[0])["fingerprint"] != reader.load(inputs[1])["fingerprint"]
    with pytest.raises(ValueError):
        human.resolve(records, rows, inputs[::-1], None, tmp_path)
    todo = human.resolve(records, rows, inputs, None, tmp_path)
    assert todo["adjudications"] == 1 and todo["initial"]["same"] == 24
    assert "resolved" not in todo
    form = reader.load(tmp_path / todo["needs_separate_review"])
    assert len(form["entries"]) == 2 and all(
        set(x) == {"claim", "refs", "question", "turns"} for x in form["entries"]
    )
    third = tmp_path / "third.json"
    save(third, dict(fingerprint=form["fingerprint"], marks=[risk, risk]))
    result = human.resolve(records, rows, inputs, third, tmp_path)
    assert "合成回答" not in json.dumps(result, ensure_ascii=False)
    assert result["comparison_agree"] == 0
    assert result["resolved"]["strategies"]["aligned"]["R"] == 1
    assert result["resolved"]["strategies"]["previous"]["A"] == 24
    assert result["resolved"]["occurrences"] == 25


def test_boundary_cue_disambiguation_is_outside_the_frozen_sample():
    assert (
        edges.boundary(["答：采购已经完成。", "次页接着补充。"], 1, "采购已经完成。")
        == "continuation"
    )
    assert (
        edges.boundary(["答：采购已经完成。", "问：何时复盘？"], 1, "采购已经完成。")
        == "new-question"
    )
    with pytest.raises(ValueError):
        edges.boundary(["前一段。"], 1, "原句不存在")
