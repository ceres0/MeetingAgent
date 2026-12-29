"""Methods for independent reading and offline paired replay with synthetic turns."""

from copy import deepcopy

import pytest

from scripts.public_eval import exchange_human as human
from scripts.public_eval import exchange_inputs as inputs
from scripts.public_eval import exchange_wire as wire
from scripts.public_eval.exchange_analysis import COLUMNS, METHODS, decode
from scripts.public_eval.exchange_anchors import direct
from scripts.public_eval.exchange_controls import causal
from scripts.public_eval.exchange_report import verify

ROW = [
    "opaque",
    "record",
    "industry",
    [1, 1],
    [2, True, False, True],
    [
        ["提问方", "合作安排是什么？"],
        ["答复方", "公司在华南地区设立了两个仓储中心。"],
        ["提问方", "进度如何？"],
        ["答复方", "配送团队完成产品交付。"],
    ],
]


def test_complete_blocks_must_be_adjacent_and_match_both_conversions():
    q1 = "问：企业的投产安排如何？"
    a1 = "答：华南小组正在核对全部物料，预计到本月底完成。"
    q2 = "问：产品测试由谁负责？"
    a2 = "答：研发中心负责产品测试，渠道团队协助处理交付。"
    text = q1 + a1 + q2 + a2
    whole = list(inputs.blocks([text], [text]))
    assert len(whole) == 1
    assert [r[0] for r in whole[0][1]] == ["提问方", "答复方"] * 2
    assert not list(inputs.blocks([text], [text.replace("物料", "资料")]))
    assert not list(inputs.blocks([text], [q1 + a1, q2 + a2]))
    gap = q1 + a1 + "问：后续联系方式是什么？答：省略。" + q2 + a2
    assert not list(inputs.blocks([gap], [gap]))


def test_quotation_and_causality_are_controlled_pairs_only():
    a, b = direct(ROW)
    assert a["refs"] == b["refs"] and a["claim"] != b["claim"] and a["correct"] and not b["correct"]
    x, y = causal(ROW)
    assert x["refs"] == y["refs"] == [2, 4]
    assert x["claim"].replace("。", "，因此", 1) == y["claim"]


def test_unscorable_output_cannot_be_a_saved_risk():
    assert wire.decode(4, '{"items":[]}')[0] == "empty"
    assert wire.decode(4, '{"items":[{"refs":["t2"],"text":"甲"}]}') == ("ok", [2], "甲")
    for value in [
        "{}",
        '{"items":[{"text":"甲"}]}',
        '{"items":[{"refs":["t5"],"text":"甲"}]}',
        '{"items":[{"refs":["t2","t2"],"text":"甲"}]}',
        "plain",
    ]:
        assert wire.decode(4, value)[0] == "format"


@pytest.fixture
def reader():
    item = {
        "turns": ROW[-1],
        "claim": "可核对的句子",
        "refs": [2, 4],
        "rows": [1],
        "model": "hidden",
        "label": "hidden",
    }
    data = human.pack([item])
    assert set(data["entries"][0]) == {"turns", "refs", "claim"}
    return data, {
        "fingerprint": data["fingerprint"],
        "marks": [{"code": "C", "basis": "I", "refs": [2, 4]}],
    }


def test_no_private_annotation_can_be_smuggled_into_ratings(reader):
    data, votes = reader
    out = human.votes(data, votes)
    assert not human.disputed(out, deepcopy(out))
    assert human.disputed(out, [{"refs": [1, 3], "basis": "I", "code": "C"}]) == [0]
    assert human.disputed(out, [{"refs": [2], "basis": "D", "code": "C"}]) == [0]
    for invalid in ({"fingerprint": "wrong"}, {"marks": []}, {"claim": "extra"}):
        with pytest.raises(ValueError):
            human.votes(data, votes | invalid)
    for invalid in (
        {"code": "A"},
        {"refs": []},
        {"refs": [2, 2]},
        {"refs": [7]},
        {"refs": [True]},
        {"text": "do not store"},
    ):
        with pytest.raises(ValueError):
            human.votes(data, votes | {"marks": [out[0] | invalid]})


def test_preserve_registered_denominators_and_typed_columns():
    summary = verify()
    groups = summary["groups"]["test"]
    assert groups["n"] == 155 and sum(z["groups"] for z in groups["sources"].values()) == 117
    assert len(set(COLUMNS)) == len(COLUMNS)
    assert {"base", "candidate", "all_checks"} <= set(METHODS)
    with pytest.raises(ValueError):
        decode({"order": []}, {"labels": []}, summary)
