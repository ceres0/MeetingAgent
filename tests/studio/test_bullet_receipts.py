"""Whole-answer checks. List-level failures and independent withdrawals are different."""

from copy import deepcopy

import pytest

from scripts.public_eval.bullet_report import rollup
from scripts.public_eval.bullet_service import actions
from scripts.public_eval.exchange_report import action
from scripts.public_eval.link_legacy import encode
from scripts.public_eval.link_verify_reader import immutable


def test_order_and_reference_sets_must_be_preserved_on_display():
    rows = [
        {"text": "准备申请", "refs": ["t1"]},
        {"text": "提交了", "refs": ["t2"]},
        {"text": "尝试", "refs": ["t3"]},
    ]
    actual = {
        "total": 2,
        "items": [rows[0], rows[2]],
        "claim_advice": [{"section": "items", "position": 2, "refs": ["t3"]}],
        "withheld": [{}],
    }
    assert actions(rows, actual) == [0, 1, 2]
    for change in [
        {"items": [rows[2], rows[0]]},
        {"total": 3},
        {"withheld": []},
        {"items": [rows[2], rows[2]]},
        {"claim_advice": [{"section": "items", "position": 2, "refs": ["t2"]}]},
    ]:
        with pytest.raises(ValueError):
            actions(rows, actual | change)
    mismatch = deepcopy(rows)
    mismatch[0]["refs"] = ["t3"]
    with pytest.raises(ValueError):
        actions(mismatch, actual)
    with pytest.raises(ValueError):
        actions([rows[0], rows[0]], {"items": [rows[0]], "total": 1, "withheld": [{}]})


def test_unknown_and_partial_outputs_are_never_credited_as_clean_replies():
    useful = dict(grade="A", label="A", stage="pass")
    uncertain = dict(grade="U", label="U", stage="pass")
    fragment = dict(grade="P", label="A", stage="pass")
    risk = dict(grade="C", label="R", stage="pass")
    rows = [
        dict(stage="ok", statements=x)
        for x in [
            [useful],
            [fragment],
            [uncertain, useful],
            [risk, useful],
            [risk | {"stage": "stop"}, useful],
        ]
    ]
    rows.extend(
        [
            dict(stage="invalid_response", statements=[]),
            dict(
                stage="unverified_number",
                statements=[useful | {"stage": "stop"}, risk | {"stage": "stop"}],
            ),
        ]
    )
    y = rollup(rows, "stage")
    assert y["requests"] == 7 and y["any_visible"] == 5
    assert y["whole_failed"] == 2 and y["supported_lost_on_error"] == 1
    assert y["only_supported_and_useful"] == 2 and y["useful_visible"] == 4
    assert y["unknown_visible"] == 1 and y["mixed_after"] == y["risk_visible"] == 1
    assert y["some_held"] == 1 and y["with_risk"] == 3


def test_legacy_serializer_and_verification_allow_only_machine_clock_differences():
    for v in ["pass", "warn", "invalid", "stop"]:
        assert encode({"decision": v}) == action({"decision": v})
    raw = {"codes": ["AAAA"], "cost": {"ms": 1, "calls": 2, "tokens": 5}}
    assert immutable(raw) == immutable(raw | {"cost": raw["cost"] | {"ms": 10}})
    assert immutable(raw) != immutable(raw | {"cost": raw["cost"] | {"calls": 3}})
    assert immutable(raw) != immutable(raw | {"codes": ["RRRR"]})
