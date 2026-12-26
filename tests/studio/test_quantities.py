"""Cited quantities, reversible local edits and adversarial offline model results."""

import pytest

from meeting_agent.studio.checks import check_draft, draft_lines
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.grounding import check_values
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from meeting_agent.studio.quantities import audit_quantities
from meeting_agent.studio.sources import Intake, normalize
from meeting_agent.studio.transcript import document

GOOD = "北区注册增长8%，南区注册增长12%。"
SWAP = "北区注册增长12%，南区注册增长8%。"


def transcript(*texts):
    packet, parts = normalize(Intake(parts=[{"content": "\n".join(texts)}]))
    return document(
        {**packet.model_dump(mode="json"), "meeting_id": "controlled", "source_revision": "a" * 64},
        parts,
        [],
    )


def check(text, *sources):
    rows = {f"t{i + 1}": {"text": s} for i, s in enumerate(sources)}
    check_values([{"text": text, "refs": list(rows)}], rows)


@pytest.mark.parametrize(
    ("actual", "bad", "kind"),
    [
        (GOOD, SWAP, "binding"),
        ("本月活跃用户增长2.5%。", "本月活跃用户下降2.5%。", "direction"),
        ("今年GDP增长了0.7%。", "今年GDP下降了0.7%。", "direction"),
        ("本月CPI上涨了0.7%。", "本月CPI下跌了0.7%。", "direction"),
        ("Store sales rose by 6%.", "Store sales fell by 6%.", "direction"),
        ("本期库存为15吨。", "本期库存为15件。", "unit"),
        ("首批共14个项目。", "首批共14家项目。", "unit"),
        ("本年度项目预算1,020万元。", "本年度项目预算1,020亿元。", "unit"),
        ("This fund allocated $14 billion.", "This fund allocated $14 million.", "unit"),
        ("預計增長了5個百分點。", "預計增長了5%。", "unit"),
        ("本期响应时长是80毫秒。", "本期响应时长是90毫秒。", "value"),
    ],
)
def test_single_sentence_repair_changes_only_the_conflicting_slots(actual, bad, kind):
    turns = [{"id": "t1", "text": "昨天已发公告。" + actual + "谢谢。"}]
    issues, revision = audit_quantities(bad, turns)
    assert issues and {v["kind"] for v in issues} == {kind}
    assert revision == actual
    for row in issues:
        a = row["location"]
        assert turns[0]["text"][a["start"] : a["end"]] == row["source"]
        assert bad[row["start"] : row["end"]] == row["claim"]
    with pytest.raises(AgentError):
        check(bad, actual)
    check(actual, actual)


def test_cross_citation_swap_blocked_but_whole_clause_reordering_and_aliases_work():
    source = ["北区注册增长8%。", "南区注册增长12%。"]
    check("南区注册增长12%，北区注册增长8%。", *source)
    with pytest.raises(AgentError, match="unverified_relation"):
        check(SWAP, *source)
    check(
        "本月活跃用户增长12.5%，注册增长1个百分点。",
        "本月活跃用户增长 １２.５ ％，注册增长1百分点。",
    )
    with pytest.raises(AgentError, match="unverified_quantity"):
        check("这个月交付14台。", "交付14套。")


def test_no_numeric_repair_on_ambiguity_or_revised_target():
    t = transcript("本期交付计划为50台。", "本期交付计划为30台。")
    row = check_draft("本期交付计划为40台。", t)["lines"][0]
    assert row["kind"] == "review" and row["quantity_issues"][0]["kind"] == "ambiguous"
    assert not row["suggestion"]
    d = transcript("本期交付计划为50台。", "更正，改为30台。")
    row = check_draft("本期交付计划为40台。", d)["lines"][0]
    assert row["kind"] == "changed" and row["refs"] == ["t1", "t2"] and not row["suggestion"]


def test_edit_offsets_keep_prefix_emoji_and_decimal_not_a_bullet():
    assert draft_lines("2.4版本先上线。")[0]["text"] == "2.4版本先上线。"
    line = "决定：🙂 " + SWAP
    r = check_draft("# 复盘\n- " + line, transcript("🙂 " + GOOD))["lines"][0]
    assert r["text"] == line and r["suggestion"] == "决定：🙂 " + GOOD
    assert all(line[i["start"] : i["end"]] == i["claim"] for i in r["quantity_issues"])


def test_unrelated_sentence_does_not_taint_a_literal_quote_but_missing_condition_survives():
    row = check_draft(GOOD, transcript(GOOD + "我建议明天再议工时。"))["lines"][0]
    assert row["kind"] == "aligned"
    row = check_draft("服务端向40%用户开放。", transcript("只有审核通过，服务端向20%用户开放。"))[
        "lines"
    ][0]
    assert row["kind"] == "condition" and not row["suggestion"]


class Fake:
    provider = "Controlled"
    endpoint = "local"
    available = True
    models = ["test"]

    def __init__(self, result):
        self.result = result

    def complete(self, *args):
        return self.result, 1


def generate_offline(kind, raw, **opts):
    doc = transcript(GOOD)
    fake = Fake(raw)
    req = ToolRequest(
        tool=kind, model="test", source_revision=doc["source_revision"], base_revision=0, **opts
    )
    return generate(fake, doc, req, prepare(doc, req, fake, "offline"), lambda _: None)


@pytest.mark.parametrize("key", ["summary", "risks", "changes", "actions", "decisions"])
def test_bad_quantity_in_any_minutes_section_cannot_be_published(key):
    response = {
        k: [] for k in ["decisions", "actions", "risks", "proposals", "questions", "changes"]
    }
    response["summary"] = [{"refs": ["t1"], "text": GOOD}]
    response[key] = [{"refs": ["t1"], "text": SWAP}]
    with pytest.raises(AgentError, match="unverified_relation"):
        generate_offline("minutes", response)


@pytest.mark.parametrize("masked", [True, False])
def test_model_review_cannot_clear_wrong_figures_or_offer_unsafe_repairs(masked):
    raw = {
        "lines": [
            {"id": "c1", "kind": "aligned", "reason": "一致", "refs": ["t1"]},
            {"id": "c2", "kind": "conflict", "reason": "修订", "suggestion": SWAP, "refs": ["t1"]},
        ]
    }
    a, b = generate_offline("verify", raw, draft=SWAP + "\n" + GOOD, mask_sensitive=masked)["lines"]
    assert a["kind"] == "review" and a["text"] == SWAP
    assert b["kind"] == "conflict" and not b["suggestion"]


def test_negated_increase_is_not_either_a_rise_or_a_fall():
    for verb in ["增长", "下降"]:
        with pytest.raises(AgentError, match="unverified_relation"):
            check(f"当季销售{verb}8%。", "当季销售没有增长8%。")
    check("当季销售没有增长8%。", "当季销售没有增长8%。")


def test_citing_two_sources_keeps_a_specific_label_separate_from_its_suffix():
    with pytest.raises(AgentError, match="unverified_relation"):
        check(
            "试点企业每月可处理90吨，企业每月可处理45吨。",
            "企业每月可处理90吨。",
            "试点企业每月可处理45吨。",
        )


def test_check_each_claimed_quantity_even_when_many_other_turns_rank_higher():
    a = "北区有效注册数量增长了25%，南区转化率增长8%。"
    lines = ["南区转化率提高了9%。" for _ in range(8)]
    lines.extend(["北区有效注册数量增长了25%。", "南区转化率增长8%。"])
    r = check_draft(a, transcript(*lines))["lines"][0]
    assert "quantity_issues" not in r and {"t9", "t10"} <= set(r["refs"])


def test_missing_quantity_uses_subject_and_time_window_to_find_its_source():
    d = transcript(
        "与本月相比提速0.4个百分点。",
        "本期产量增加。",
        *(["与本月相比提速0.5个百分点。"] * 6),
        "与年初相比提速0.4个百分点。",
    )
    row = check_draft("与年初相比提速0.5个百分点，与本月相比提速0.4个百分点。", d)["lines"][0]
    assert "t9" in row["refs"] and row["quantity_issues"]
    assert not row["suggestion"]


def test_concatenating_fragments_without_a_subject_needs_review_in_either_order():
    catalog = [
        {"id": "t1", "text": "北区的总计金额，比上期提高了2%。"},
        {"id": "t2", "text": "南区的总计金额，比上期提高8%。"},
    ]
    for text in ("比上期提高了2%，比上期提高8%。", "比上期提高了8%，比上期提高2%。"):
        issues, proposal = audit_quantities(text, catalog)
        assert all(x["kind"] == "ambiguous" for x in issues) and issues
        assert not proposal


def test_reversed_complete_sentences_are_checked_individually_and_edits_remain_manual():
    a = "首批试点窗口，持续3个月接收申请。"
    b = "总部的试验场，持续4个月进行演练。"
    check(b + a, a, b)
    wrong = b.replace("4", "3") + a.replace("3", "4")
    issues, proposal = audit_quantities(wrong, [{"id": "t1", "text": a}, {"id": "t2", "text": b}])
    assert len(issues) == 2 and not proposal
    assert all(wrong[row["start"] : row["end"]] == row["claim"] for row in issues)


def test_complete_numeric_source_is_available_when_another_speaker_restates_it():
    d = transcript("甲方：本季度线上订单增长7.2%。", "乙方：本季度线上订单增长7.2%，新增三家商户。")
    for text in ["本季度线上订单增长7.2%。", "本季度线上订单增长7.3%。"]:
        line = check_draft(text, d)["lines"][0]
        assert "t1" in line["refs"]
