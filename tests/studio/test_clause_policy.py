"""Public synthetic counterexamples, independent of the untouched mixed sample."""

import json
from unittest.mock import patch

import pytest

from meeting_agent.studio import claim_guard, proposition
from meeting_agent.studio import clause_policy as policy
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from tests.studio.test_exchange_check import turns
from tests.studio.test_qa_guard import Fake, fixture_doc


def topic(answer="公司已经完成产品包装调整。", question="请问刘总，产品有什么变化？"):
    return turns(
        ("提问方", question),
        ("答复方", answer),
        ("提问方", "研发部门提交了申请吗？"),
        ("答复方", "研发部门完成材料清点。"),
    )


def review(local, claim, refs=("t2",), strict=False, balanced=False):
    row = {"items": [{"text": claim, "refs": list(refs)}]}
    with patch.object(policy, "GUARD", "ranked"):
        claim_guard.check_result(
            "ask", row, local, strict_evidence=strict, balanced_evidence=balanced
        )
    assert row["claim_checks"]["attempts"] == 0
    for v in row.get("withheld", []) + row.get("claim_advice", []):
        assert claim not in str(v)
        for point in v.get("review_evidence", []):
            line = next(t for t in local if t["id"] == point["ref"])
            assert 0 <= point["start"] < point["end"] <= len(line["text"])
            assert point["cited"] == (point["ref"] in refs)
    return row


def test_do_not_infer_authorship_from_a_greeting_and_do_not_add_the_question_to_refs():
    data = topic()
    claim = "刘总表示，公司已经完成产品包装调整。"
    held = review(data, claim)["withheld"][0]
    assert "署名" in held["route"]["detail"] and held["refs"] == ["t2"]
    assert [(v["ref"], v["cited"]) for v in held["review_evidence"]] == [
        ("t1", False),
        ("t2", True),
    ]
    data[1]["speaker"] = "刘总"
    assert review(data, claim)["items"]


@pytest.mark.parametrize("form", ["旨在", "意图", "以期"])
def test_trace_proposed_goal_and_distinguish_a_real_explanation(form):
    doc = topic("公司逐步提升仓库自动化水平。", "你们怎样限制仓储成本？")
    claim = "公司提升仓库自动化水平，" + form + "限制仓储成本。"
    assert review(doc, claim)["withheld"][0]["issue"] == "exchange_join"
    doc[1]["text"] = "为控制仓储成本，公司逐步提升仓库自动化水平。"
    assert review(doc, claim)["items"]


def test_distinguish_an_external_change_from_the_action_taken_by_a_firm():
    claim = "公司通过降低原材料价格提高企业利润。"
    doc = topic("今年原材料价格有所下降，企业利润提高。", "利润为何增长？")
    note = review(doc, claim)["withheld"][0]
    assert note["issue"] == "exchange_speaker" and "主动" in note["route"]["detail"]
    doc[1]["text"] = claim
    assert review(doc, claim)["items"]
    assert review(
        topic("控股股东承诺完成项目验收后向本公司转让股份。"), "公司承诺完成项目验收后转让股份。"
    )["withheld"]


def test_the_qualifying_clause_must_apply_to_the_same_event():
    claim = "公司目前没有搬迁计划。"
    data = topic("公司目前没有搬迁计划，未来若有相关安排另行公告。")
    item = review(data, claim)
    assert item["items"] and item["claim_advice"][0]["issue"] == "condition"
    assert review(data, claim, strict=True)["withheld"]
    assert review(data, claim, balanced=True)["withheld"]
    assert not proposition.independent_status(
        claim, [dict(id="t", speaker="经理", text="如果园区建成，公司目前没有搬迁计划。")]
    )
    for bad in ("公司目前有搬迁计划。", "子公司目前没有搬迁计划。", "公司没有搬迁计划。"):
        assert not proposition.independent_status(bad, [data[1]])
    data[3]["text"] = "更正，公司目前已经确定搬迁计划。"
    assert review(data, claim)["withheld"]


SAFE = "研发团队已经完成机器检验。"
BAD = "设备到货数量为75473台。"


def call(statements, *, sources=None, strict=False, balanced=False, mask=False, model=None):
    doc = fixture_doc()
    doc["turns"] = sources or turns(
        ("咨询", "实验有何进展？"),
        ("研发", SAFE),
        ("采购", "总计收到多少设备？"),
        ("库房", "设备到货数量为两台。"),
    )
    gw = Fake({"items": [{"text": line, "refs": r} for line, r in statements]})
    arg = ToolRequest(
        model="test",
        tool="ask",
        question="讨论了什么？",
        source_revision=doc["source_revision"],
        base_revision=0,
        mask_sensitive=mask,
        strict_evidence=strict,
        balanced_evidence=balanced,
    )
    plan = prepare(doc, arg, gw, "fixture", model)
    try:
        with patch.object(policy, "RECOVER", True):
            return generate(gw, doc, arg, plan, lambda _: None, model)
    finally:
        assert gw.calls == 1


@pytest.mark.parametrize("first", [False, True])
def test_exact_sibling_can_survive_without_promoting_the_failed_item(first):
    statements = [(SAFE, ["t2"]), (BAD, ["t4"])]
    data = call(statements[::-1] if first else statements)
    assert data["items"] == [{"text": SAFE, "refs": ["t2"]}]
    assert data["total"] == data["requests"] == 1 and data["insufficient"] is False
    assert data["partial_validation"] == {"visible": 1, "original": 2, "numeric": 1}
    assert data["withheld"][0]["original_position"] == (1 if first else 2)
    assert data["withheld"][0]["refs"] == ["t4"]
    assert BAD not in json.dumps(data, ensure_ascii=False) and "75473" not in str(data)


def test_unverified_siblings_remain_absent_and_a_late_bad_ref_invalidates_everything():
    secondary = "公司已确认开展新业务。"
    data = call([(SAFE, ["t2"]), (BAD, ["t4"]), (secondary, ["t1", "t2"])])
    assert data["items"] == [{"text": SAFE, "refs": ["t2"]}]
    assert secondary not in str(data) and [entry["issue"] for entry in data["withheld"]] == [
        "unverified_number",
        "related_statement",
    ]
    with pytest.raises(AgentError, match="invalid_citation"):
        call([(BAD, ["t4"]), (SAFE, ["t2"]), ("这句话见t6。", ["t3"])])
    with pytest.raises(AgentError, match="invalid_citation"):
        call([(BAD, ["t4"]), (SAFE, ["t12"])])


@pytest.mark.parametrize(
    "line,sentence",
    [
        ("如果通过验收，" + SAFE, SAFE),
        ("仅为假设。" + SAFE, SAFE),
        (SAFE + "但这一消息不准确。", SAFE),
        ("上述团队已经完成机器检验。", "上述团队已经完成机器检验。"),
        (SAFE, "团队已经完成机器检验。"),
        ("公司已经完成资料检查，仍需等待审批。", "公司已经完成资料检查。"),
        ("公司将在验收之后交付。", "公司将交付。"),
    ],
)
def test_no_boundary_or_dependent_statement_leak(line, sentence):
    source = topic(line)
    with pytest.raises(AgentError):
        call([(sentence, ["t2"]), (BAD, ["t4"])], sources=source)


@pytest.mark.parametrize("opts", [{"strict": True}, {"balanced": True}])
def test_existing_comparison_policies_keep_whole_numeric_rejection(opts):
    with pytest.raises(AgentError, match="unverified_number"):
        call([(SAFE, ["t2"]), (BAD, ["t4"])], **opts)


def test_verifier_cost_and_cross_file_isolation():
    class Never:
        def score(self, *_):
            raise AssertionError("no additional model calls")

    recovered = call([(SAFE, ["t2"]), (BAD, ["t4"])], model=Never())
    assert recovered["claim_checks"]["attempts"] == 0
    data = topic(SAFE)
    data[3]["part"] = 4
    with pytest.raises(AgentError, match="unverified_number"):
        call([(SAFE, ["t2"]), (BAD, ["t4"])], sources=data)


def test_score_needs_a_witness_and_support_across_all_training_sources():
    x = {"action_question": 0.4}
    weights = [dict(offset=4), dict(offset=3)]
    assert policy.choice("premise", x, "ranked", weights, 2)
    assert not policy.choice("premise", x, "ranked", weights, 3.1)
    assert not policy.choice("fragment", x, "ranked", weights, 1)
    assert not policy.choice("premise", x, "direct", weights, 1)
    assert not policy.choice("premise", x | {"reported": 1}, "ranked", weights, 1)
