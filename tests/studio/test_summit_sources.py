"""No external network, transcript, or model is needed for this boundary check."""

from collections import Counter
from copy import deepcopy
from unittest.mock import patch

import pytest

from scripts.public_eval import (
    summit_boundaries as ledger,
)
from scripts.public_eval import (
    summit_inputs as sample,
)
from scripts.public_eval import (
    summit_joint as s,
)
from scripts.public_eval import (
    summit_speakers,
)
from scripts.public_eval.enterprise_archive import load


def box(klass, header, body):
    kind = f'class="{klass}"' if klass else 'style="border-bottom: 1px solid #eee"'
    return f'<div {kind}><h4>{header}</h4><div class="answer-question-box"><p>▲</p><div><pre>{body}</pre></div></div></div>'


def fixture():
    first, second = "白纸企业董事长 林一", "青瓦工厂总经理 王二"

    def turn(who, text):
        return box(
            "question",
            "匿名访客 问 <span>" + who + "</span>",
            "请问贵公司的供应链管理会采取哪些措施应对风险？" + text,
        ) + box(
            "answer",
            "<span>" + who + " </span>答",
            "企业计划升级产品质量检查，采用每班复核来降低漏记频率。" + text,
        )

    return (
        "<title>制造业联合业绩说明会</title>日期：2025年3月6日"
        + box("", "上证路演中心", "交流结束。")
        + turn(second, "区域业务计划仍未完成。")
        + turn(first, "海外业务进展还不明朗。")
        + box("", "上证路演中心", "欢迎各位。")
    )


def test_reverse_the_pairs_not_the_words_or_the_participants():
    raw = fixture().encode()
    day, _, parts = s.parse(raw)
    assert day == "2025-03-06"
    assert [p[1] for p in parts] == ["白纸企业", "青瓦工厂"]
    shown = s.render(parts)
    assert [x[0] for x in shown] == ["提问A", "发言人B（白纸企业）", "提问C", "发言人D（青瓦工厂）"]
    assert not any(v in str(shown) for v in ("访客", "林一", "王二"))
    assert "海外" in shown[1][1] and "区域" in shown[3][1]
    assert [v[0] for v in parts] == [3, 1]


def test_do_not_cross_a_gap_or_keep_mismatched_signatures():
    value = fixture()
    assert not s.parse(value.replace("交流结束", "内容更新").encode())
    assert not s.parse(value.replace("交流结束", "<em>交流结束</em>").encode())
    assert not s.parse(value.replace("3月6", "2月30").encode())
    assert s.parse(value.replace("王二", "林一", 1).encode())[-1][-1] is None
    changed = value.replace('</div><div class="question">', '</div>已更正<div class="question">')
    assert None in s.parse(changed.encode())[-1]
    assert s.repeated("贵司的市场销售策略会变吗？", "请问贵司的市场销售策略会变吗？谢谢。")
    assert not s.repeated("市场销售策略会变吗？", "用户体验会改善吗？")


def test_repeated_question_labels_do_not_make_a_verified_speaker_return():
    blocks = [(i, i + 1, k, "原话内容。") for i, k in enumerate(["提问", "林一", "提问", "王二"])]
    assert not summit_speakers.returns(blocks)
    assert not summit_speakers.returns(blocks[:2] * 2)
    assert summit_speakers.returns(blocks[:2] * 3)
    assert [u[0] for u in summit_speakers.discussion(blocks[:2] * 3)] == [
        "提问A",
        "发言人B",
        "提问C",
        "发言人B",
        "提问E",
        "发言人B",
    ]


def test_review_third_party_and_joint_membership_are_not_interchangeable():
    assert len(ledger.verify()) == 5
    rows = load(sample.SAMPLE)
    assert rows["n"] == 36 and rows["clusters"] == 33
    assert sum(z[1] for z in rows["schedule"]) == 217
    assert sum(z[2] for z in rows["metadata"]) == 12
    assert Counter(p[6] for p in rows["schedule"]) == {0: 18, 1: 18}
    bad = deepcopy(load(sample.REVIEW)["reviews"]["28"])
    bad[2] = [2]
    with pytest.raises(ValueError):
        sample.validate(dict(roles="qaqaqa", people=2, joint=True), bad)
    changed = deepcopy(rows)
    changed["schedule"][0][-1] = 44
    with (
        patch.object(
            ledger, "load", side_effect=lambda k: changed if k == sample.SAMPLE else load(k)
        ),
        pytest.raises(ValueError),
    ):
        ledger.verify()
