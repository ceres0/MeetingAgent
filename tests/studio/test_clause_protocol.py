"""Exact arithmetic and independent reader safeguards for the new mixed sample."""

from copy import deepcopy
from fractions import Fraction
from itertools import product

import pytest

from scripts.public_eval import clause_capacity as capacity
from scripts.public_eval import clause_gate as gate
from scripts.public_eval import clause_human as human
from scripts.public_eval import clause_independent as independent
from scripts.public_eval import clause_ledger as ledger
from scripts.public_eval import clause_report as report
from scripts.public_eval import exchange_human as ballot
from scripts.public_eval.enterprise_archive import load
from scripts.public_eval.semantic_runner import save


def data(label="R", decision="stop", previous="pass", model="small", refs=1, **kw):
    return (
        dict(
            label=label,
            other=label,
            model=model,
            source="company",
            refs=list(range(1, refs + 1)),
            question="role",
            old=previous,
            previous=previous,
            rank_only=decision,
            evidence=decision,
            ranked=decision,
            new_strict="stop",
        )
        | kw
    )


def test_quota_matching_and_recovery_are_separate():
    rows = [
        data("A", "pass"),
        data(refs=3),
        data("U", "pass", refs=2),
        data("A", "pass", "stop"),
        data("R", model="large", new_strict="pass"),
    ]
    seen = capacity.analysis(rows, "ranked")
    assert (seen["pool"], seen["quota"], seen["overflow"], seen["flexible"]) == (4, 2, 1, 1)
    assert seen["choice"] == seen["most"] == dict(A=0, R=2, U=0)
    assert seen["restored"] == dict(A=1, R=0, U=0)
    assert seen["fewest"] == seen["first"] == dict(A=1, R=1, U=0)
    assert seen["central95"] == [1, 2] and seen["at_least"] == round(1 / 3, 6)
    assert seen["random"]["R"] == round(4 / 3, 4)


def test_random_baseline_matches_explicit_cartesian_product():
    rows = [
        data(),
        data("U", "pass"),
        data("R", "pass"),
        data("A", model="large"),
        data("R", "pass", model="large"),
    ]
    observed = capacity.analysis(rows, "ranked")
    samples = [a + b for a, b in product((1, 0, 1), (0, 1))]
    assert observed["random"]["R"] == round(float(Fraction(sum(samples), len(samples))), 4)
    assert observed["at_least"] == round(sum(k >= 1 for k in samples) / len(samples), 6)
    assert capacity.analysis(rows, "previous")["central95"] == [0, 0]
    assert capacity.analysis([], "previous")["choice"] == dict(A=0, R=0, U=0)


def test_adversarial_disagreement_uses_opposite_labels_for_opposite_actions():
    rows = [
        data(),
        data("A", "pass", "stop"),
        data(other="A"),
        data("A", "pass", "stop", other="R"),
    ]
    out = capacity.sharp(rows, "ranked")
    assert out["error_reduction"] == [0, 4]
    assert out["risk_reduction"] == [0, 2]
    assert out["extra_wrong"] == [-2, 0]


@pytest.mark.parametrize(
    "state,actions",
    [
        ("partial", [1, 1]),
        ("partial", [0, 2]),
        ("partial", [0]),
        ("unverified_date", [1, 0]),
        ("ok", [True, 0]),
        ("ok", [4, 0]),
        ("ok", [1]),
    ],
)
def test_no_silent_statement_loss(state, actions):
    with pytest.raises(ValueError):
        ledger.check_action(state, actions, dict(statements=[{}, {}]))


def test_partial_is_never_a_complete_rejection_or_safe_by_default():
    row = dict(
        statements=[dict(label="R", grade="C", x="stop"), dict(label="R", grade="T", x="pass")],
        x="partial",
    )
    out = report.request_metrics([row], "x")
    assert out["partial_recovery"] == out["risk_visible"] == out["some_held"] == 1
    assert out["whole_failed"] == out["only_supported_and_useful"] == 0
    assert out["restored"] == {"R": 1}


def test_provider_cost_cannot_be_hidden_in_the_report():
    sheet = dict(calls=1, actions=[["ok", [0]]], ms=dict(p50=1, p95=1), additional=0, inferences=0)
    for k in ("calls", "inferences", "additional"):
        with pytest.raises(ValueError):
            ledger.reconcile([dict(statements=[{"state": "ok"}])], "v", sheet | {k: 2})


def exercise():
    a = dict(
        n=150,
        A=100,
        R=50,
        miss=25,
        errors=32,
        false=7,
        types={"主体": [5, 10], "暗因": [5, 10]},
        by_kind={"T": [10, 15], "C": [8, 20]},
    )
    improved = a | dict(miss=20, errors=29, false=9, by_kind={"T": [7, 15], "C": [6, 20]})
    scores = {m: deepcopy(improved if m in gate.CANDIDATES else a) for m in gate.PRIMARY}
    req = {
        m: dict(requests=100, risk_visible=12, only_supported_and_useful=40) for m in gate.PRIMARY
    }
    cost = {m: dict(calls=100, additional=0, inferences=0) for m in gate.PRIMARY}
    reg = {
        m: {
            k: dict(budget=True, recall=True, risk_requests=True, yield_ok=True)
            for k in (
                "first",
                "second",
                "third",
                "fourth",
                "fifth",
                "fourth_single",
                "fifth_single",
            )
        }
        for m in gate.CANDIDATES
    }
    return scores, req, deepcopy(scores), cost, reg


def test_order_and_exact_two_point_budget_no_rounding():
    a = exercise()
    assert gate.decide(*a)[1] == "evidence"
    a[2]["evidence"]["false"] += 1
    assert gate.decide(*a)[1] == "ranked"
    a[0]["ranked"]["types"]["暗因"][0] += 1
    assert gate.decide(*a)[1] == "rank_only"
    a[-1]["rank_only"]["fourth_single"]["budget"] = False
    assert gate.decide(*a)[1] == "previous"
    with pytest.raises(ValueError):
        del a[-1]["evidence"]["first"]
        gate.decide(*a)


def test_unchanged_focus_or_more_risky_requests_cannot_pass():
    args = exercise()
    args[0]["ranked"]["by_kind"] = args[0]["previous"]["by_kind"]
    args[1]["evidence"]["risk_visible"] += 1
    args[1]["rank_only"]["only_supported_and_useful"] -= 3
    assert gate.decide(*args)[1] == "previous"


def create_packet():
    secret = "hidden text"
    records = [
        dict(
            turns=[["maker", secret], ["client", "statement"]],
            refs=[2],
            claim=f"case{i}",
            question="position",
            rows=[i],
        )
        for i in range(2)
    ]
    rows = [data(slot=1), data("A", "pass", slot=2)]
    for row in rows:
        for m in gate.ALL:
            row[m + "_notice"] = False
            row.setdefault(m, "pass")
    return records, rows


def test_dispute_sheet_only_contains_disputed_statements_and_no_votes(tmp_path):
    records, rows = create_packet()
    a, b, c = [tmp_path / (x + ".json") for x in "abc"]
    supported = dict(code="A", basis="A", refs=[2], subtype="")
    dispute = dict(code="T", basis="I", refs=[1], subtype="主体")
    first = ballot.pack(records, True)
    assert all(set(r) == {"question", "turns", "claim", "refs"} for r in first["entries"])
    save(a, dict(fingerprint=first["fingerprint"], marks=[supported, supported]))
    save(b, dict(fingerprint=first["fingerprint"], marks=[dispute, supported]))
    pending = human.resolve(records, rows, [a, b], None, tmp_path)
    assert pending["disputed"] == 1 and "resolved" not in pending
    extra = load(tmp_path / pending["needs_separate_review"])
    assert extra["entries"] == first["entries"][:1]
    save(c, dict(fingerprint=extra["fingerprint"], marks=[dispute]))
    out = human.resolve(records, rows, [a, b], c, tmp_path)
    assert out["resolved"]["strategies"]["ranked"]["miss"] == 0
    assert out["resolved"]["strategies"]["previous"]["miss"] == 1
    with pytest.raises(ValueError):
        human.resolve(records, rows, [a, b], a, tmp_path)
    with pytest.raises(ValueError):
        human.resolve(records, rows, [a, a], None, tmp_path)
    with pytest.raises(ValueError):
        ballot.votes(
            extra, dict(fingerprint=extra["fingerprint"], marks=[supported | {"refs": [1]}])
        )
    assert "hidden text" not in str(out)


def test_third_reader_only_removes_the_speaker_never_adds_unquoted_context():
    row = {"turns": [("甲", "待答"), ("乙", "不在范围内"), ("甲", "留下")], "refs": [1, 3]}
    assert independent.versions(row) == (["〔甲〕待答", "〔甲〕留下"], ["待答", "留下"])
    assert independent.opinion(None) == "X"
    assert independent.opinion([0.5, 0.4, 0.1]) == "U"
    assert independent.opinion([0.2, 0.2, 0.6]) == "R"
    with pytest.raises(ValueError):
        independent.versions(row | {"refs": [1, 1]})


def test_length_or_neutral_abstention_cannot_be_counted_as_a_flip():
    a = dict(third="A", hidden="R", label="A", other="A")
    rows = [a, a | {"third": "X"}, a | {"hidden": "U"}, a | {"hidden": "A"}]
    stats = independent.view(rows)
    assert stats["n"] == 4 and stats["paired"] == 2 and stats["flips"] == 1
    assert stats["unanimous"] == 3 and stats["definite"]["total"] == 3
    tally = independent.interventions([["aim", 0], ["aim", 1]], ["AA", "RU"])
    assert tally["aim.speaker"]["both"] == 1 and tally["aim.hidden"]["both"] == 0
