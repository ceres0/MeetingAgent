"""Evidence scope must survive true paraphrases and repeated quantities."""

import pytest

from meeting_agent.studio import claim_limits as check


def turns(*utterances):
    return [dict(id=f"t{k}", text=s, speaker="报告方") for k, s in enumerate(utterances, 1)]


@pytest.mark.parametrize(
    "src,answer",
    [
        ("一季度国内销售占比超过50%。", "一季度国内销售占比超50%。"),
        ("一季度国内销售占比超过50%。", "一季度国内销售占比高于50%。"),
        ("园区的合格零件超过800件。", "园区的合格零件有800余件。"),
        ("园区的合格零件超过800件。", "园区的合格零件有800件以上。"),
        ("工厂总出货量接近8万吨。", "工厂总出货量近8万吨。"),
        ("抽样最大偏差为3%，最高达到28%。", "最高达28%。"),
        ("原定三期交付预计有60辆。", "原定三期预计交付60辆。"),
        ("原定三期交付预计有60辆。", "请问三期是否已经交付60辆？"),
        ("排产计划可能有20个工作日。", "按计划将有20个工作日。"),
        ("销售超过18亿元。", "海外销售预计将在17至18亿元。"),
        ("销售超过18亿元。", "公司销售收入118亿元。"),
    ],
)
def test_preserved_bound_is_not_a_conflict(src, answer):
    assert not check.dispute(turns(src), ["t1"], answer)


def test_an_independent_occurrence_can_only_clear_a_hold_if_cited():
    t = turns("二期预计在本月交付60辆。", "二期实际交付60辆。")
    claim = "二期已交付60辆。"
    assert not check.dispute(t, ["t1", "t2"], claim)
    assert check.dispute(t, ["t1"], claim)[0] == "forecast"


def test_hedge_on_an_effect_does_not_prove_its_input_fact():
    t = turns("目前累计停机十九个工作日，预计停机二十个工作日。")
    claim = "因连续停机二十个工作日，可能错过交付。"
    why, where = check.dispute(t, ["t1"], claim)
    assert why == "forecast"
    t2 = turns("本月已连续九个工作日低于2元，预计连续十个工作日低于2元。")
    assert check.dispute(t2, ["t1"], "因连续十个工作日低于2元，可能关闭项目。")[0] == "forecast"
    assert where["cited"] and where["ref"] == "t1"
    assert t[0]["text"][where["start"] : where["end"]] == "二十个工作日"


def test_lower_limit_is_not_an_exact_count():
    t = turns("第一季度在售超过850款，仍在扩充。")
    assert check.dispute(t, ["t1"], "第一季度在售850款。")[0] == "limit"
    assert not check.dispute(t, ["t1"], "第一季度在售超过850款。")
