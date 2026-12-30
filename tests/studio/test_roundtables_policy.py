"""Independent contrast pairs and evidence-path invariants. No evaluation excerpts."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    claim_guard,
    clause_policy,
)
from meeting_agent.studio import (
    responsibility_table as table,
)
from meeting_agent.studio import (
    slot_alignment as match,
)
from meeting_agent.studio import (
    slot_router as policy,
)
from meeting_agent.studio import (
    speech_scope as words,
)
from scripts.public_eval import (
    roundtables_contrasts as pairs,
)
from scripts.public_eval import (
    roundtables_service as replay,
)


def meeting(second=None):
    transcript = (
        ("提问A", "谁负责本月的两项服务？"),
        ("发言人B", second or "石桥负责培训连锁商户。云杉负责设备回收。"),
        ("提问C", "本季度上线新工具吗？"),
        ("发言人D", "还不是，目前仍在讨论试点。"),
    )
    return [
        dict(id=f"t{i}", part=0, speaker=who, text=line)
        for i, (who, line) in enumerate(transcript, 1)
    ]


def render(rows, claim, ids, mode="traced", strict=False):
    content = dict(items=[dict(refs=ids[:], text=claim)])
    old = deepcopy(rows)
    with patch.multiple(clause_policy, GUARD=mode, RECOVER=True):
        claim_guard.check_result("ask", content, rows, strict_evidence=strict)
    assert rows == old and content["claim_checks"]["attempts"] == 0
    return content


@pytest.mark.parametrize("size", [2, 4])
@pytest.mark.parametrize(
    "claim",
    [
        "石桥和云杉负责培训连锁商户。",
        "云杉负责培训连锁商户。",
        "培训连锁商户由云杉负责。",
        "石桥负责设备回收。",
    ],
)
def test_disjoint_assignments_reach_service_even_without_a_prior_rank(size, claim):
    rows = meeting()[:size]
    with patch.object(policy, "general", side_effect=AssertionError):
        result = render(rows, claim, ["t2"])
    assert not result["items"] and claim not in str(result)
    note = result["withheld"][0]
    if claim.startswith(("云杉负责", "石桥负责")):
        # An earlier direct actor conflict must retain its original reason.
        assert note["issue"] == "actor"
    else:
        assert note["issue"] == "exchange_speaker" and note["route"]["check"] == "participant"
    proof = table.check(rows, ["t2"], claim, False)[1]
    assert len(proof["review_evidence"]) == 2
    assert {rows[1]["text"][m["start"] : m["end"]] for m in proof["review_evidence"]} == {
        "石桥负责培训连锁商户。",
        "云杉负责设备回收。",
    }


@pytest.mark.parametrize(
    "text",
    [
        "石桥与云杉负责设备回收。",
        "石桥负责设备回收。云杉负责设备回收。",
        "石桥负责设备回收。",
        "石桥负责设备回收。云杉负责设备回收与维修。",
        "如果云杉负责接待，石桥负责设备回收。",
        "原定云杉负责接待，现已取消。石桥负责设备回收。",
    ],
)
def test_overlap_and_qualified_tasks_are_not_competing_assignments(text):
    assert not table.check(meeting(text), ["t2"], "云杉负责设备回收。", False)


def test_purpose_pair_uses_real_code_points_and_never_borrows_a_background_turn():
    rows = meeting("📌本周简报。水位探头用于汛情监控。气压探头用于台风预警。")
    answer = "水位探头用于台风预警。"
    result = render(rows, answer, ["t2"])
    note = result["withheld"][0]
    assert note["issue"] == "exchange_join" and note["route"]["check"] == "joint"
    assert all(p["cited"] and p["start"] >= 6 and p["ref"] == "t2" for p in note["review_evidence"])
    rows[1]["text"] = "水位探头用于汛情监控。"
    rows[3]["text"] = "气压探头用于台风预警。"
    assert not table.check(rows, ["t2"], answer, False)
    assert table.check(rows, ["t2", "t4"], answer, False)
    rows[3]["part"] = 1
    assert not table.check(rows, ["t2", "t4"], answer, False)


def test_denial_can_challenge_a_question_but_never_import_another_ref():
    rows = meeting()
    text = "本季度上线新工具已经确认。"
    r = match.examine(rows, ["t4"], text)
    assert r.channel == "denial" and policy.sensitive(rows, ["t4"], text)
    assert [(p["ref"], p["cited"]) for p in r.points] == [("t4", True), ("t3", False)]
    result = render(rows, text, ["t4"])
    note = result["withheld"][0]
    assert note["refs"] == ["t4"] and text not in str(result)
    assert not match.examine(rows, ["t4"], "本季度上线新工具尚未确认。").values.get(
        "high_denied_premise"
    )
    rows[2]["speaker"] = rows[3]["speaker"]
    assert not match.examine(rows, ["t4"], text).values.get("high_denied_premise")


def test_speaking_convention_is_not_an_operational_condition():
    rows = meeting("如果用一句话来概括验收办法，我认为是先查设备再清点库存。")
    claim = "验收办法是先查设备再清点库存。"
    candidate = words.reconsider(rows, ["t2"], claim, "condition", None)
    assert candidate and candidate[1]["route"]["action"] == "remind"
    assert not words.reconsider(
        rows, ["t2"], claim, "condition", ("x", {"route": {"action": "withhold"}})
    )
    rows[1]["text"] = "如果库管同意验收办法，先查设备再清点库存。"
    assert not words.reconsider(rows, ["t2"], claim, "condition", None)
    rows[1]["text"] = "如果用一句话来概括验收办法，我认为不是先查设备再清点库存。"
    assert not words.reconsider(rows, ["t2"], claim, "condition", None)


def test_a_question_can_only_restore_an_exact_information_gap():
    rows = meeting()
    rows[3].update(speaker="提问D", text="如何调整培训地点？")
    good = "怎么调整培训地点的问题尚未明确回答。"
    assert words.reconsider(rows, ["t4"], good, "question", None)
    for bad in [
        good.replace("培训", "采购"),
        good.replace("尚未明确回答", "已确认安排"),
        "培训地点仍在考虑。",
    ]:
        assert not words.reconsider(rows, ["t4"], bad, "question", None)
    rows.append(dict(id="t5", part=0, speaker="发言人E", text="改到大堂。"))
    assert not words.reconsider(rows, ["t4"], good, "question", None)


def test_no_ambiguity_between_approximate_values_and_hard_limits():
    msg = "公司本月采购支出{}18万元，详见表格。"
    text = "公司本月采购支出18万元。"
    for qualifier in ("至多", "低于", "大于", "超", "至少"):
        rows = meeting(msg.format(qualifier))
        assert words.amount_policy(rows, ["t2"], text, False)[0] == "qualifier_bound"
    assert words.amount_policy(meeting(msg.format("约")), ["t2"], text, True)
    assert words.amount_policy(
        meeting("本月采购支出约18万元，另有5万元预算。"), ["t2"], text, False
    )


def test_bridged_pair_is_not_pruned_by_a_better_unrelated_pair():
    def unit(i, bridge):
        return SimpleNamespace(
            turn=i, position=0, body="有联系" if bridge else "独立", bridge=bridge
        )

    features = match.pair(
        [0, 1], 1.0, 1.0, [1.0, 0.7], [1.0, 0.8], 0, 0, [unit(0, False), unit(1, True)]
    )
    assert features["link_loss"] == 0.25 and features["coherent"] == 0.75


@pytest.mark.parametrize(
    "text",
    [
        "发言人ABC介绍业务。",
        "发言人A表示，校验客户清单。",
        "你们打算什么时候发布？",
        "可以" * 400,
        "",
        "王森和方新负责仓储清点。",
    ],
)
def test_unusual_headers_and_maximum_size_have_finite_bounded_values(text):
    reading = match.examine(meeting(), ["t2", "t4"], text)
    if reading:
        assert all(0 <= v <= 1 for v in reading.values.values())
        assert any(p["cited"] for p in reading.points)
        assert set(p["ref"] for p in reading.points) <= {"t1", "t2", "t3", "t4"}


def test_values_without_identity_or_action_labels():
    reading = policy.inspect(meeting(), ["t2"], "石桥负责培训连锁商户。", "role", 2.4, 2.0, 1.75)
    assert isinstance(policy.general(reading), float) and isinstance(
        policy.corroborate(reading), float
    )
    assert "石桥" not in str(reading.values)
    reduced = policy.structure(reading.values)
    assert "raw" not in reduced and not any(k.startswith(("kind_", "focus_")) for k in reduced)
    assert "which" not in reduced and all(type(n) is float for n in reduced.values())


@pytest.mark.parametrize("score", [None, -2.0, 0.145, 0.15, 0.23, 0.25, 0.50, 1.0, 1.75, 2.0, 4.0])
def test_early_exit_matches_forced_search_for_actions_and_advice(score):
    rows = meeting("分区盘点可以提高登记速度。")
    claim = "分区盘点提高了入库效率，降低售后成本。"
    params = dict(
        mode="traced",
        strict=False,
        kind="edge",
        assessment=SimpleNamespace(points=[], values={}),
        rank=lambda *_: score,
        gap=0.35,
    )
    prompt = rows, ["t2"], claim, None
    partial = policy.review(*prompt, **params)
    with patch.multiple(
        policy, only_direct=lambda *_: False, needed=lambda *_: True, should_confirm=lambda *_: True
    ):
        full = policy.review(*prompt, **params)
    assert partial == full


def test_archived_methods_have_separate_activation_and_no_state_leak():
    saved = clause_policy.GUARD, clause_policy.RECOVER
    with patch.multiple(clause_policy, GUARD="traced", RECOVER=True):
        for tag in replay.MODES["candidate"]:
            with replay.arm(tag):
                assert clause_policy.traced()
            assert clause_policy.GUARD == "traced" and clause_policy.RECOVER
    assert (clause_policy.GUARD, clause_policy.RECOVER) == saved


def test_neutral_probe_preserves_both_subjects_and_never_starts_with_an_unbound_pronoun():
    turns = [
        ["发言人A", "物流团队每周都需要安排车辆巡查。"],
        ["发言人B", "展厅展示了比过去更丰富的设计方案。"],
    ]
    one, two = list(pairs.contrast(["fake", turns]))
    assert one["correct"] and not two["correct"] and two["claim"].startswith(one["claim"])
    assert one["refs"] == two["refs"] == [1, 2]
    assert all(s in one["claim"] for s, _ in turns)
    assert not pairs.complete("这和服务团队的选择和能力有关")
    assert not pairs.complete("它有决定最终验收质量的重要作用")


def test_ballot_alias_is_reversible_and_keeps_free_abbreviations_unbound():
    from scripts.public_eval import roundtables_aliases as aliases

    base = [7, "归属", "1 发言人A 已经确认。", "2 提问B 计划是什么？", "1 发言人A已经确认。"]
    changed, shift = aliases.display(base)
    assert shift and changed[:2] == base[:2] and changed[-1].startswith("1 ")
    assert [aliases.replace(s, -shift) for s in changed[2:]] == base[2:]
    for claim in ("发言人A和B", "发言方A", "A负责复核", "发言人Q未说明。"):
        assert aliases.display(base[:-1] + ["1 " + claim])[1] == 0
    collision = chr(65 + shift)
    assert aliases.display(base[:-1] + ["1 " + collision + "级计划"])[1] == 0


def test_reconstruction_never_treats_a_missing_vote_as_consensus():
    from scripts.public_eval import (
        roundtables_reconstruction as form,
    )
    from scripts.public_eval import (
        roundtables_reliability as reliability,
    )

    assert form.classify(["12", "34"], [1, 2, 3]) == "covered"
    assert form.classify(["12", "34"], [1, 4]) == "missing"
    assert not reliability.evaluate(
        dict(label="A", other="A", calibrated_stable=True), "unclear", "A"
    )["stable"]


def test_early_exit_only_reuses_the_live_evidence():
    from meeting_agent.studio import topic_alignment

    cases = [
        (["t2"], "石桥和云杉负责培训连锁商户。"),
        (["t4"], "本季度上线新工具已经确认。"),
        (["t2"], "培训连锁商户由石桥负责。"),
    ]
    for refs, claim in cases:
        rows = meeting()
        view = match.examine(rows, refs, claim)
        if policy.direct(view.channel, view.values):
            assert policy.sensitive(rows, refs, claim)
        assessment = SimpleNamespace(values={}, points=view.points)
        with patch.object(topic_alignment, "match", side_effect=AssertionError):
            quick = policy.review(
                rows,
                refs,
                claim,
                None,
                mode="traced",
                strict=False,
                kind="role",
                assessment=assessment,
                rank=lambda *_: -0.5,
                gap=0.35,
            )
        with patch.multiple(
            policy,
            only_direct=lambda *_: False,
            needed=lambda *_: True,
            should_confirm=lambda *_: True,
        ):
            full = policy.review(
                rows,
                refs,
                claim,
                None,
                mode="traced",
                strict=False,
                kind="role",
                assessment=assessment,
                rank=lambda *_: -0.5,
                gap=0.35,
            )
        assert quick == full


def test_broad_llm_style_opinion_does_not_create_a_veto_on_score_alone():
    signals = ["role", 0.7, 1.75, "item", 0.1, {}, "plain", {}, 8.0, 8.0, 0.0]
    assert policy.decision(*signals) is None
    signals[6] = "actor"
    signals[7] = {"strength": 0.7}
    assert policy.decision(*signals) == "slot"
