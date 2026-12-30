"""Synthetic minimal pairs only. This is a regression suite, not a test of field accuracy."""

from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    chain_relief,
    claim_chain,
    claim_guard,
    clause_policy,
    event_roles,
)
from meeting_agent.studio import (
    chain_review as policy,
)
from tests.studio.test_predicate_review import run

# Ordered roles and event pairs from the initial probe.
FIRST = [
    [
        "采购组",
        "销售组",
        "采购组确认将提供三台测试机。",
        "销售组负责完成现场验收。",
        "采购组负责完成现场验收。",
        "销售组负责完成现场验收。",
        "role",
    ],
    [
        "项目经理",
        "供应商",
        "我们会把维修记录交给供应商。",
        "项目经理会安排维修培训。",
        "供应商把维修记录交给项目经理。",
        "项目经理会把维修记录交给供应商。",
        "role",
    ],
    [
        "甲方",
        "乙方",
        "甲方委托乙方负责日常系统维护。",
        "我们已经收到委托。",
        "乙方委托甲方负责日常系统维护。",
        "乙方受甲方委托负责日常系统维护。",
        "role",
    ],
    [
        "陆青",
        "许宁",
        "我请许宁联系工厂。",
        "我会联系工厂。",
        "陆青会联系工厂。",
        "陆青请许宁联系工厂。",
        "role",
    ],
    [
        "研发组",
        "销售组",
        "由销售组汇总客户意见，研发组跟进修复。",
        "周五前安排一下。",
        "研发组汇总客户意见，销售组跟进修复。",
        "销售组汇总客户意见，研发组跟进修复。",
        "role",
    ],
    [
        "周晴",
        "何文",
        "我们提供硬件，客户负责安装。",
        "客户负责安装。",
        "客户提供硬件，公司负责安装。",
        "公司提供硬件，客户负责安装。",
        "role",
    ],
    [
        "李林",
        "方原",
        "我们有一个项目由供应商交付给甲方。",
        "测试还没排期。",
        "甲方向供应商交付项目。",
        "供应商向甲方交付项目。",
        "role",
    ],
    [
        "主管",
        "技术",
        "排期由产品部确认。",
        "开发组负责准备压测报告。",
        "开发组负责确认排期并准备压测报告。",
        "产品部确认排期，开发组准备压测报告。",
        "role",
    ],
    [
        "李林",
        "方原",
        "客户提出把售后服务转交分公司，董事会尚未同意。",
        "还在评估。",
        "董事会提出把售后服务转交分公司。",
        "客户建议把售后服务转交分公司。",
        "role",
    ],
    [
        "任甲",
        "林乙",
        "我们在新园区扩充了服务器。",
        "本月投诉量明显下降。",
        "扩充服务器降低了投诉量。",
        "新园区扩充了服务器，本月投诉量明显下降。",
        "cause",
    ],
    [
        "周晴",
        "何文",
        "门店更新了收银系统。",
        "周末门店排队时间缩短。",
        "为缩短周末排队时间，门店更新了收银系统。",
        "门店更新了收银系统，周末排队时间缩短。",
        "cause",
    ],
    [
        "周晴",
        "何文",
        "我们做了两件事，一是增加运力，二是优化客服。",
        "两边是独立项目。",
        "公司通过增加运力优化客服。",
        "公司增加运力，同时优化客服。",
        "cause",
    ],
    [
        "何文",
        "周晴",
        "增加夜班是为了减少仓库积压。",
        "同一阶段，我们也优化了包装。",
        "优化包装旨在减少仓库积压。",
        "增加夜班旨在减少仓库积压。",
        "cause",
    ],
    [
        "何文",
        "周晴",
        "我们调整了客服排班。",
        "客户增加了订货量。",
        "调整客服排班带动客户增加订货量。",
        "客服排班有调整，客户增加了订货量。",
        "cause",
    ],
    [
        "杨青",
        "任先",
        "系统改版针对的是老用户。",
        "本月新用户留存率提高。",
        "通过系统改版提高了新用户留存率。",
        "系统改版面向老用户，本月新用户留存率提高。",
        "cause",
    ],
    [
        "任先",
        "杨青",
        "因为港口拥堵，订单推迟了。",
        "仓库腾出了更多空间。",
        "仓库腾出更多空间使订单推迟。",
        "港口拥堵导致订单推迟。",
        "cause",
    ],
    [
        "陆青",
        "许宁",
        "开通线上预订是为了分流门店，延长营业时间是为了服务夜班用户。",
        "两个项目还在试点。",
        "开通线上预订是为了服务夜班用户。",
        "开通线上预订是为了分流门店。",
        "cause",
    ],
    [
        "陆青",
        "许宁",
        "你们打算换供应商吗？",
        "我们还在评估供应商，没有决定。",
        "公司已经决定换供应商。",
        "公司仍在评估供应商。",
        "safety",
    ],
    [
        "研发组",
        "生产部",
        "如果完成设备检查，才可以开始试生产。",
        "收到。",
        "生产部已经开始试生产。",
        "设备检查是开始试生产的前提。",
        "safety",
    ],
    [
        "唐扬",
        "段文",
        "我们通过样本比对优化质检流程。工厂计划下月评估成效。",
        "了解。",
        "工厂通过了下月的质检审批。",
        "工厂通过样本比对优化质检流程。",
        "safety",
    ],
    [
        "唐扬",
        "段文",
        "小组几乎每个月都来门店做用户调研。",
        "这个月没有安排。",
        "小组每个月都来门店做用户调研。",
        "小组几乎每月都去门店做用户调研。",
        "safety",
    ],
]

# Additional roles, paraphrases and apparent counterexamples with a third citation.
LATER = [
    [
        "设计组",
        "审计组",
        "设计组会交给审计组两份说明。",
        "审计组已收齐。",
        "设计组也收到了两份说明。",
        "审计组收到设计组的两份说明。",
        None,
        "A",
    ],
    [
        "甲方",
        "乙方",
        "甲方委托乙方负责监测现场温度。",
        "具体方案先征求意见。",
        "还没定下具体方案。",
        "乙方受甲方委托负责监测现场温度。",
        "甲方受乙方委托负责监测现场温度。",
        "role",
    ],
    [
        "赵知",
        "顾野",
        "由运维组制定巡检方案。",
        "质控组负责执行巡检方案。",
        "还要考虑交接。",
        "运维组制定巡检方案。",
        "质控组制定巡检方案。",
        "role",
    ],
    [
        "顾野",
        "赵知",
        "客户提交售后申请。",
        "供应商提交售后申请。",
        "双方都提交过。",
        "供应商提交售后申请。",
        None,
        "A",
    ],
    [
        "采购方",
        "承运商",
        "承运商把运输清单发给采购方。",
        "收到清单了。",
        "再核对发票。",
        "采购方收到了运输清单。",
        "采购方把运输清单发给承运商。",
        "role",
    ],
    [
        "李林",
        "沈舟",
        "我让沈舟联系新供应商。",
        "我周一就会联系新供应商。",
        "还要问清供货时间。",
        "沈舟会联系新供应商。",
        "李林会联系新供应商。",
        "role",
    ],
    [
        "贺林",
        "宋宁",
        "我们调整了客服排班。",
        "客户增加了订货量。",
        "调整客服排班，确实带动客户增加订货量。",
        "调整客服排班带动客户增加订货量。",
        None,
        "A",
    ],
    [
        "徐文",
        "高翔",
        "包装箱由深色改成浅色。",
        "破损率下降。",
        "这两件事之间确实存在因果关系，前者是原因。",
        "改用浅色包装箱降低了破损率。",
        None,
        "A",
    ],
    [
        "徐文",
        "高翔",
        "扩充了服务器。",
        "投诉量下降。",
        "对，正是前者导致后者。",
        "扩充服务器降低了投诉量。",
        None,
        "A",
    ],
    [
        "宋宁",
        "何莉",
        "营销团队下调了会员门槛。",
        "产品退货率下降。",
        "属于两个独立的项目。",
        "营销团队下调会员门槛，产品退货率下降。",
        "下调会员门槛降低了产品退货率。",
        "cause",
    ],
    [
        "杜玮",
        "林远",
        "质检组优化了巡检路线。",
        "工厂新订单增长。",
        "路线是单独的试点。",
        "质检组优化巡检路线，工厂新订单增长。",
        "优化巡检路线推动工厂新订单增长。",
        "cause",
    ],
    [
        "刘元",
        "陈群",
        "本次迁移是为了降低维护成本。",
        "增加带宽是为了保障直播推流。",
        "继续。",
        "增加带宽旨在保障直播推流。",
        "本次迁移旨在保障直播推流。",
        "cause",
    ],
    [
        "何苏",
        "林青",
        "北部站几乎每周都送检样品。",
        "后来每周都送检样品。",
        "执行固定计划。",
        "北部站每周都送检样品。",
        None,
        "A",
    ],
    [
        "何苏",
        "林青",
        "客户曾经希望延后验收。",
        "昨天验收已通过。",
        "更新一下进度。",
        "昨天验收已通过。",
        None,
        "A",
    ],
    [
        "丁辉",
        "李荣",
        "大家讨论是否上线新系统。",
        "尚未作出决定。",
        "新系统下周确定上线。",
        "新系统下周确定上线。",
        None,
        "A",
    ],
]


def scene(case):
    a, b, x, y, z, ok, risk, _ = case
    return (
        [
            dict(id="t" + str(j), speaker=name, text=text)
            for j, (name, text) in enumerate(
                zip([a, b, a, b], [x, y, z, "下个话题。"], strict=True), 1
            )
        ],
        ok,
        risk,
    )


@pytest.mark.parametrize("case", FIRST)
@pytest.mark.parametrize("mode", policy.MODES)
def test_assignment_direction_and_purpose(case, mode):
    a, b, x, y, bad, good, t = case
    rows, ok, risk = scene([a, b, x, y, "我们讨论下一个话题。", good, bad, t])
    assert run(rows, ok, mode, refs=("t1", "t2"))["items"]
    finding = run(rows, risk, mode, refs=("t1", "t2"))
    assert finding.get("withheld") and finding["claim_protocol"] == "routing-17"


@pytest.mark.parametrize("case", LATER)
def test_alternative_assignment_or_third_witness(case):
    rows, ok, risk = scene(case)
    refs = ("t1", "t2", "t3")
    assert run(rows, ok, policy.MODES[0], refs=refs)["items"]
    if risk:
        assert run(rows, risk, policy.MODES[0], refs=refs).get("withheld")


def test_unquoted_support_cannot_be_silently_added():
    rows, text, _ = scene(LATER[8])
    assert run(rows, text, policy.MODES[0], refs=("t1", "t2"))["withheld"]
    proof = claim_chain.measure(rows, ["t1", "t2"], text)
    assert proof and all(node.cited and node.turn < 2 for node in proof[1])


def test_full_passive_proof_keeps_original_spans_but_not_authority():
    rows, ok, _ = scene(LATER[1])
    mode = policy.MODES[0]
    refs = ("t1", "t2")
    assert run(rows, ok, "off", refs=refs)["withheld"]
    review = run(rows, ok, mode, refs=refs)
    mark = review["claim_advice"][0]["review_evidence"][0]
    assert mark == dict(start=0, end=len(rows[0]["text"]), ref="t1", cited=True, kind="anchor")
    for flags in ({"strict": True}, {"balanced": True}, {"verifier": object()}):
        assert run(rows, ok, mode, refs=refs, **flags)["withheld"]
    rows[0]["text"] = "如果检查合格，" + rows[0]["text"]
    assert not event_roles.passive(rows, refs, ok)


def test_projection_is_a_diagnostic_and_does_not_change_the_source():
    rows, _, _ = scene(LATER[9])
    rows[0]["text"] = "上海团队承担配送工作。北京由谁负责？"
    f, path, _ = claim_chain.measure(rows, ["t1"], "上海团队承担配送工作。")
    assert path and f["chain_support"] > 0.9
    assert all(rows[u.turn]["text"][u.start : u.end] == "上海团队承担配送工作。" for u in path)
    assert not claim_chain.measure(rows, ["t9"], "上海团队承担配送工作。")
    assert not claim_chain.measure(rows, ["t1"], "？")
    assert not claim_chain.measure(rows, ["t1"], "重复。" * 34)
    alt = [dict(t, part=i) for i, t in enumerate(rows)]
    assert not policy.revisit(alt, ["t1", "t2"], "供应商负责配送。", "modality", None)
    assert not policy.review(
        alt, ["t1", "t2"], "供应商负责配送。", None, mode="linked", strict=False
    )


def test_missing_proof_cannot_be_bypassed_by_an_extreme_score():
    rows, _, _ = scene(LATER[1])
    rows[0]["text"] = "管理层计划通过审批后再委托乙方负责监测。"
    with patch.object(policy, "score", return_value=-100):
        for issue in ("actor", "question", "commitment", "modality", "exchange_position"):
            assert not policy.revisit(rows, ["t1"], "管理层已经批准了委托。", issue, None)
        assert not policy.revisit(rows, ["t1"], "公司通过了审核。", "condition", None)
        assert not policy.recover(rows, ["t1"], "公司审批通过。", "polarity")


def test_strict_original_frequency_and_only_fully_attributed_questions():
    rows, _, _ = scene(LATER[5])
    rows[0]["text"] = "几乎每个季度我们都会一起去走访客户。"
    assert chain_relief.frequency(rows, ["t1"], "每季度走访客户。")
    assert not chain_relief.frequency(rows, ["t1"], "每月走访客户。")
    assert not chain_relief.frequency(rows, ["t1"], "几乎每季度走访客户。")


def test_short_circuit_matches_full_computation():
    rows, text, _ = scene(LATER[9])
    request = ["t1", "t2"]
    sample = policy.evidence.extract(rows, request, text)
    assert sample
    with (
        patch.object(policy, "score", return_value=-4),
        patch.object(
            policy.claim_sequence, "compare", wraps=policy.claim_sequence.compare
        ) as matrix,
    ):
        assert policy.rank(rows, request, text, sample, 1.25) is None and matrix.call_count == 0
        assert policy.rank(rows, request, text, sample, -100) == -4 and matrix.call_count == 1
    with patch.object(policy, "score", side_effect=[4, -1]) as tally:
        assert policy.rank(rows, request, text, sample, 1.25) == -1 and tally.call_count == 2


def test_decisions_and_approvals_do_not_use_the_new_release_path():
    rows, ok, _ = scene(LATER[1])
    result = {"summary": [], "decisions": [{"text": ok, "refs": ["t1"]}], "actions": []}
    with (
        patch.object(clause_policy, "GUARD", "linked"),
        patch.object(policy, "revisit", side_effect=AssertionError),
    ):
        claim_guard.check_result("summary", result, rows)
    assert not result["decisions"] and result["withheld"]
