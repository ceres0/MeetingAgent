"""Do not convert a failed batch into valid facts or navigation links."""

import json

import pytest

from meeting_agent.studio.intelligence import POLICY, QUESTION
from scripts.public_eval import industry_checks, industry_streams, round_formats, turns_length
from scripts.public_eval.enterprise_archive import load, sha


def fixture(items):
    return {
        "status": "format",
        "raw": json.dumps(dict(items=items)),
        "permitted_systems": [sha((POLICY + QUESTION).encode())],
        "payload": {"turns": [[f"t{k}", "演示", "测试"] for k in range(1, 9)]},
    }


def test_multiple_fields_cannot_navigate_by_the_first_items_ids():
    row = dict(text="汇总", refs=[f"t{k}" for k in range(1, 7)])
    ordinary = dict(text="另一个工作组负责。", refs=["t1"])
    assert (
        round_formats.navigation(fixture([row])) == industry_streams.navigation(fixture([row])) == 6
    )
    with industry_streams.diagnosis():
        assert turns_length.state(fixture([row, ordinary]), 8, 99, 420) == "invalid"
        assert turns_length.state(fixture([ordinary, row]), 8, 99, 420) == "invalid"
        assert turns_length.state(fixture([row]), 8, 99, 420) == "long_refs"
        assert turns_length.state(fixture([ordinary]), 8, 99, 420) == "ok"
        with pytest.raises(ValueError):
            industry_streams.navigation(fixture([ordinary | {"refs": []}]))
        with pytest.raises(ValueError):
            industry_streams.navigation(fixture([row, ordinary]) | {"permitted_systems": []})
    assert turns_length.navigation is round_formats.navigation


def test_limits_use_the_same_generation_and_denominators():
    with industry_checks.session():
        industry_checks.lengths(False)
    summary = load(industry_checks.STREAMS)["groups"]["all"]
    assert summary["requests"] == 120 and summary["changes"] == 37
    assert summary["complete"]["invalid"] == summary["prefix"]["invalid"] == 1
    assert (
        summary["new"] == 35
        and summary["lost"] == 0
        and summary["short_budget"] < summary["output"]
    )
