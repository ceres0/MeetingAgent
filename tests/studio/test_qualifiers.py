"""Constructed boundary tests, never added to the measured enterprise population."""

import json

import pytest

from meeting_agent.studio.claim_guard import ClaimGuard, check_result
from meeting_agent.studio.qualifiers import review_change
from tests.studio.test_followups import PROD, import_meeting
from tests.studio.test_local_rewrite import Stub, draft

PLAN = ("工厂规划业务包括总装、维修与巡检。", "工厂业务包括总装、维修与巡检。")


@pytest.mark.parametrize(
    ("source", "claim", "kind", "focus"),
    [
        (*PLAN, "plan", "规划"),
        ("产品定位是成为优秀供应商。", "产品是优秀供应商。", "plan", "是成为"),
        ("公司预测未来收入和利润会增长。", "收入和利润增长。", "forecast", "未来"),
        ("工艺升级可有效减少返工次数。", "工艺升级减少了返工次数。", "capacity", "可"),
        ("装配中心的周期最多可达30天。", "装配周期为30天。", "bound", "最多可达"),
        ("合同有效时间约为30天。", "合同有效期30天。", "bound", "约为"),
        ("运营中心预计增加门店。", "运营中心增加门店。", "forecast", "预计"),
    ],
)
def test_changed_scope_and_pointer(source, claim, kind, focus):
    issue, span = review_change(source, claim)
    assert issue == "qualifier_" + kind
    assert source[slice(*span)] == focus


@pytest.mark.parametrize(
    ("source", "claim"),
    [
        (PLAN[0], PLAN[0]),
        ("工厂业务包括总装、维修与巡检。", PLAN[1]),
        ("设备使用寿命超过15年。", "设备寿命超15年。"),
        ("团队计划建设新工厂。", "团队拟建设新工厂。"),
        ("公司计划增建两个车间。仓库已经完成盘点。", "仓库已经完成盘点。"),
        ("工艺升级可有效减少返工次数。", "升级后可以减少返工次数。"),
        ("公司希望成为优质服务商。", "公司以成为优质服务商为目标。"),
        ("在虚拟环境中进行实训，提高应急能力。", "虚拟环境实训提高应急能力。"),
        ("明年会复查合同期限，原合同约为30天。", "明年复查合同。"),
        ("承诺" + "新" * 601, "承诺新"),
        ("承诺新", "承诺" + "新" * 801),
        ("", ""),
    ],
)
def test_preserved_or_inapplicable(source, claim):
    assert review_change(source, claim) == (None, None)


def test_early_exit_and_single_citation_scope():
    class Optional:
        def score(self, sources, claim):
            return (1.0, 0.0, 0.0)

    guard = ClaimGuard(Optional())
    source, claim = PLAN
    assert (
        guard.review(claim, [source], draft_answer=True, strict_evidence=True) == "qualifier_plan"
    )
    assert guard.calls == 0
    assert guard.focus == [2, 4]
    assert guard.review(claim, [source, claim], draft_answer=True) is None
    assert guard.focus is None
    assert guard.review(claim, [source]) is None
    assert guard.calls == 1
    assert (
        guard.review("运营中心增加门店。", ["运营中心预计增加门店。"], draft_answer=True)
        == "modality"
    )


def test_do_not_leak_rejected_rewrites_or_misplace_subsequent_evidence():
    source, claim = PLAN
    turns = [{"id": "t1", "text": "🧱" + source}, {"id": "t2", "text": "采购即将开始。"}]
    result = {
        "items": [{"refs": ["t1"], "text": claim}, {"refs": ["t2"], "text": "采购即将开始。"}]
    }
    check_result("ask", result, turns, strict_evidence=True)
    assert result["total"] == 1 and not result["insufficient"]
    assert result["withheld"][0]["source_span"] == [3, 5]
    assert result["items"][0]["refs"] == ["t2"]
    assert claim not in json.dumps(result, ensure_ascii=False)


def test_local_compression_uses_the_same_boundary_and_remaps_the_citation(client):
    project = client.post(PROD + "/projects", json={"name": "压缩验证"}).json()["project_id"]
    source, claim = PLAN
    url = import_meeting(client, project, "甲：检查入口。\n乙：" + source, "2026-04-23", "现场核对")
    doc = client.get(url).json()
    engine = client.app.state.rewriter = Stub(draft(claim))
    req = {"ref": "t2", "source_revision": doc["source_revision"], "base_revision": 0}
    reply = client.post(url + "/rewrite", json={**req, "strict_evidence": True}).json()
    assert reply["state"] == "source_only" and reply["code"] == "meaning"
    assert reply["withheld"][0]["refs"] == ["t2"]
    assert reply["withheld"][0]["source_span"] == [2, 4]
    assert engine.calls == [source]
    assert claim not in json.dumps(reply, ensure_ascii=False)
    assert client.get(url).json() == doc


def test_default_advice_is_visible_but_does_not_mask_earlier_checks():
    source, claim = "公司本月计提存货跌价准备约2亿元。", "公司计提存货跌价准备2亿元。"
    turns = [{"id": "t1", "text": source}]
    result = {"items": [{"text": claim, "refs": ["t1"]}]}
    check_result("ask", result, turns)
    assert result["items"][0]["text"] == claim
    assert result["strict_evidence"] is False
    assert result["claim_advice"][0]["issue"] == "qualifier_bound"
    assert result["claim_advice"][0]["source_span"] == [12, 13]
    assert result["claim_advice"][0]["route"]["action"] == "remind"
    assert not result.get("withheld")

    class Contradicts:
        def score(self, sources, claim):
            return (0.0, 0.0, 1.0)

    forced = {"items": [{"text": claim, "refs": ["t1"]}]}
    check_result("ask", forced, turns, Contradicts())
    assert forced["withheld"][0]["issue"] == "contradiction"
    assert "source_span" not in forced["withheld"][0]
    assert not forced.get("claim_advice")


@pytest.mark.parametrize(
    ("source", "claim", "expected"),
    [
        ("公司拟于5月9日披露的年度报告中列明清单。", "清单见年度报告。", None),
        ("公司拟于5月9日披露的年度报告中列明清单。", "清单见5月9日披露的年度报告。", "plan"),
        ("收购有增长预期的优质资产。", "收购优质资产。", None),
        ("维修时间可达6个月。", "维修时间达6个月。", "bound"),
        ("维修时间可达6个月。", "维修时间最长6个月。", None),
        ("合同金额大概是五万多元。", "合同金额五万多元。", None),
        ("合同金额大概是五万多元。", "合同金额五万元。", "forecast"),
        ("近几年对包装的要求越来越高。", "近三年包装要求提高。", "period"),
        ("过去几年在改造场地，过去三年均有降雨。", "过去三年均有降雨。", None),
        ("便携设备Q7（暂定名）支持快充。", "便携设备Q7支持快充。", "name"),
        ("便携设备Q7（暂定名）支持快充。", "暂用名Q7的设备支持快充。", None),
        ("便携设备Q7（暂定名）支持快充，Q70已下市。", "Q70已经下市。", None),
        ("便携设备Q7（暂定名）支持快充。", "该便携设备支持快充。", None),
    ],
)
def test_scope_before_withdrawal(source, claim, expected):
    issue, _ = review_change(source, claim)
    assert issue == ("qualifier_" + expected if expected else None)
