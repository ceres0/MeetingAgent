import json

import pytest

from scripts.public_eval import anchor_aliases as aliases


def item(text="发言人A请发言人B检查资料。", question="核对安排"):
    t = [
        ["t1", "发言人A", "如果委托发言人B负责，请保持原有引用。"],
        ["t2", "发言人B", "会做核对。"],
    ]
    answer = {"items": [{"text": text, "refs": ["t1", "t2"]}, {"text": "待核对。", "refs": ["t2"]}]}
    return {"payload": {"turns": t, "question": question}, "raw": json.dumps(answer)}


def test_standin_names_follow_mentions_without_editing_citations_or_the_question():
    raw = item()
    mask, variants = aliases.variants(raw)
    assert len(variants) == 2 and mask == [True, False]
    for v in variants:
        assert v["payload"]["question"] == raw["payload"]["question"]
        a, b = [t[1] for t in v["payload"]["turns"]]
        assert a != b and b in v["payload"]["turns"][0][2]
        obj = json.loads(v["raw"])["items"]
        assert obj[0] == {"text": a + "请" + b + "检查资料。", "refs": ["t1", "t2"]}
        assert obj[1]["text"] == "待核对。"
    assert raw == item()


@pytest.mark.parametrize(
    ("claim", "reason"),
    [
        ("A请发言人B核对。", "bare"),
        ("发言人Y管理。", "someone_else"),
        ("本次由" + aliases.NAMES[0] + "管理。", "collision"),
    ],
)
def test_ambiguous_or_nonreversible_names_are_excluded(claim, reason):
    assert aliases.variants(item(claim)) == (reason, [])
    assert aliases.variants(item(question="发言人B的观点？")) == ("question", [])


def test_separate_notices_from_withdrawals():
    row = {"label": "R", "original": "pass", "notice": False}
    result = aliases.effects([(row, 2), (row, 1), (row | {"label": "A", "original": "stop"}, 0)])
    assert result["changes"] == 3 and result["decisions"] == 2
    assert (
        result["prior_miss"] == 2
        and result["miss"] == 1
        and result["prior_false"] == 1
        and result["false"] == 0
    )
