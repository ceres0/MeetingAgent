"""Every answer about a written decision must name and cite the right record."""

import pytest

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document

EXAMPLE = """# 例会
## 议题
议题1、蓝桥系统接入
议题2、调度日志
## 会议纪要
**议题一、蓝桥系统接入**
汇报人：林雨
会议结论：
1、原则上同意接入。
2、需要先补充测试，未通过前保持关闭。
遗留问题：
复查测试报告。
**议题2、调度日志**
报告人：王志
结论：
暂缓，下次再讨论。
遗留问题：无。
"""


def make(*parts, edits=None):
    m, p = normalize(
        Intake(parts=[{"content": t, "name": f"file{i}.md"} for i, t in enumerate(parts)])
    )
    d = document({**m.model_dump(mode="json"), "source_revision": "a" * 64}, p, edits or [])
    return d, local_minutes(d)


def lookup(q, *parts, strict=False):
    d, m = make(*(parts or [EXAMPLE]))
    return answer(d, q, m, strict=strict)


def test_content_before_heading_and_conditions_retained():
    d, m = make(EXAMPLE)
    assert not d["speakers"] and not m["actions"]
    first, second = m["agenda"]
    assert first["ref"] == "t6" and first["number"] == 1
    assert first["caveats"] == ["t9", "t10"] and second["explicit_empty"]
    assert "未通过" in m["summary"][0]["text"]
    assert not m["decisions"]
    result = answer(d, "议题一的结论和遗留事项是什么？", m, strict=True)
    assert result["retrieval"] == "agenda" and not result["insufficient"]
    assert result["items"][0]["refs"] == ["t9", "t6", "t8"]
    assert result["items"][1]["refs"][0] == "t12"
    assert "调度" not in str(result["items"])
    assert result["cautious"]


@pytest.mark.parametrize(
    "q",
    [
        "议题2的结果",
        "第2个议题的会议结论是什么？",
        "「调度日志」的决定",
        "调度日志的结论是什么？",
        "议题二「调度日志」通过了吗？",
        "Topic 2 decision?",
    ],
)
def test_exact_variants(q):
    result = lookup(q)
    assert result["items"][0]["refs"][0] == "t16"
    assert result["items"][0]["text"].startswith("暂缓")


@pytest.mark.parametrize(
    "q", ["议题1和议题2分别有什么结论？", "议题1、2的结论", "第一项议题和第2项议题的结果"]
)
def test_two_subjects_do_not_crowd_out_one_another(q):
    result = lookup(q)
    assert [v["refs"][0] for v in result["items"][:2]] == ["t9", "t16"]


def test_mismatch_absence_unknown_and_part_ambiguity():
    for reason, result in [
        ("conflict", lookup("议题2「蓝桥系统接入」的结论是什么？")),
        ("missing", lookup("议题888的会议结论是什么？")),
        ("ambiguous", lookup("议题2有什么结论？", EXAMPLE, EXAMPLE)),
        ("empty", lookup("议题2的会议结论是什么？", EXAMPLE.replace("暂缓，下次再讨论。", ""))),
        ("missing", lookup("「未知主题」的结论？")),
    ]:
        assert result["insufficient"] and not result["items"] and result["agenda_gap"] == reason


def test_raw_identifiers_remain_distinct_and_space_is_a_boundary():
    a = "# 会议纪要\n**议题1、引入 client-tools 模块**\n会议结论：先验证\n"
    b = "**议题2、引入 client-tools-next 模块**\n会议结论：暂缓"
    assert lookup("「client-tools」的结论", a)["items"][0]["text"] == "先验证"
    assert lookup("「client-tools」的结论", b)["insufficient"]
    assert lookup("「client-tools」的结论", a + b)["agenda_gap"] == "ambiguous"


def test_unmarked_row_or_nondecision_table_is_never_a_conclusion():
    header = "| 议题编号 | 议题名称 | 会议纪要 |\n| --- | --- | --- |\n"
    data = header + "| No12 | 预算 | 征求两方意见<br>另行安排 |\n"
    result = lookup("No12 的会议纪要里写了什么？", data)
    assert result["items"] == [
        {
            "text": "征求两方意见 另行安排",
            "refs": ["t3", "t1"],
            "agenda_number": 12,
            "field": "notes",
        }
    ]
    assert lookup("No12 的结论", data)["insufficient"]
    assert not make("| 时间 | 议题 | 发言人 |\n| 11 | 预算 | 甲 |")[1].get("agenda")
    assert not make("林雨：议题1、要测试什么？\n顾宁：会议结论：没有。")[1].get("agenda")


def test_cross_file_and_later_heading_end_a_field():
    one = "**议题1、登记审核**\n会议结论：\n原结论已撤回。\n## 参会人员\n其他备注"
    second = "相邻文件的文字不能作为第一份材料的结论。"
    result = lookup("议题1结论", one, second)
    assert len(result["items"]) == 1 and "撤回" in result["items"][0]["text"]
    d, m = make(
        one,
        edits=[{"kind": "text", "target": "t3", "revision": 1, "value": "改为延期，仍待评审。"}],
    )
    assert "延期" in m["agenda"][0]["outcome"][0]["text"]
    assert d["turns"][2]["quote"] == "原结论已撤回。"


def test_markdown_opt_in_and_masked_copy_cover_extra_fields():
    d, _ = make(
        EXAMPLE.replace("复查测试报告。", "请林雨复查蓝桥细节 https://example.test/discussion")
    )

    def export(**kw):
        return export_document(
            d,
            None,
            [],
            Export(base_revision=0, source_revision=d["source_revision"], format="markdown", **kw),
        )["content"]

    assert "逐项记录" not in export()
    assert "逐项记录" in export(include_agenda=True)
    hidden = export(
        include_agenda=True, include_evidence=True, mask_sensitive=True, private_terms=["蓝桥"]
    )
    assert "逐项记录" in hidden and "暂缓" in hidden
    assert "林雨" not in hidden and "蓝桥" not in hidden and "example.test" not in hidden


def test_qualifying_language_does_not_fire_in_the_middle_of_a_noun_phrase():
    d, m = make(
        "**议题1、提示音**\n会议结论：沿用当前提示音。\n**议题2、上线**\n会议结论：前提是完成测试。"
    )
    before, after = m["agenda"]
    assert not before["caveats"] and after["caveats"] == ["t4"]
