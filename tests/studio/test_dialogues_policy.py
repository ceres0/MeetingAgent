"""Independent microcases for the constrained comparison and the sealed replay."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    answer_isolation,
    chain_review,
    clause_policy,
    isolated_proof,
    probe_policy,
    speaker_context,
    topic_weights,
)
from meeting_agent.studio import (
    topic_alignment as align,
)
from meeting_agent.studio import (
    topic_router as model,
)
from scripts.public_eval import dialogues_quota as quota
from scripts.public_eval import dialogues_service as controls


def sample():
    return [
        dict(id=f"t{i}", speaker=name, text=text, part=1)
        for i, (name, text) in enumerate(
            (
                ("提问A", "产品方面有何安排？"),
                ("发言人B", "我们将拓展水质检测服务，降低设备成本。"),
                ("提问C", "产品如何交付？"),
                ("发言人D", "团队优化交付计划，缩短客户等待时间。"),
            ),
            1,
        )
    ]


def test_local_restrictions_preserve_exact_unicode_offsets():
    turns = sample()
    turns[1]["text"] = "🧪现场反馈。" + turns[1]["text"]
    old = deepcopy(turns)
    refs = ["t2", "t4"]
    pair = align.match(turns, refs, "公司拓展水质检测服务，缩短客户等待时间。")
    assert pair.focus == "edge" and pair.values["max_topic_debt"] > 0.3
    assert [p["ref"] for p in pair.evidence] == refs
    for p, phrase in zip(pair.evidence, ["水质检测服务", "缩短客户等待时间"], strict=True):
        s = turns[int(p["ref"][1:]) - 1]["text"]
        assert p["cited"] and phrase in s[p["start"] : p["end"]]
    direct = align.match(turns, refs, "我们将拓展水质检测服务，降低设备成本。")
    assert direct.values["max_topic_debt"] == direct.values["max_arrow_cost"] == 0
    assert turns == old


def test_alias_requires_the_same_named_person_without_roster_collision():
    turns = sample()
    refs = ["t2", "t4"]

    def lost(label):
        return align.match(turns, refs, label + "表示会优化交付计划，缩短客户等待时间。").values[
            "max_speaker"
        ]

    assert lost("发言人B") > 0.7
    assert lost("发言方D") == lost("发言人D") == 0
    turns[0]["speaker"] = "发言方D"
    assert lost("发言方D") > 0.7
    assert lost("提问D") > 0.7
    assert align.resolve("参会者b", {"发言人b"}) == "参会者b"


def test_outside_support_never_becomes_a_second_citation():
    turns = sample()
    report = align.match(turns, ["t2"], "发言人D表示团队优化交付计划。")
    assert report.focus == "outside"
    assert [(p["ref"], p["cited"]) for p in report.evidence] == [("t2", True), ("t4", False)]
    assert model.explain(report.focus, report, False)[0] == "exchange_credit"


def test_short_and_overlong_windows_fail_without_a_new_inference():
    turns = sample()
    assert not align.match(turns[:3], ["t2"], "简要说明")
    assert not align.match(turns, ["t2", "t2"], "事项清单")
    assert not align.match(turns, ["t4"], "追加测试，" * 27)
    turns[3]["text"] = "甲方确认，" * 120
    assert not align.match(turns, ["t2"], "增加水质检测服务")
    turns[3]["part"] = 2
    assert not align.match(turns, ["t2"], "增加水质检测服务")


def test_question_is_separate_from_prior_declaration_and_tentative_content():
    row = dict(
        speaker="发言人甲", text="冷库升级既可改善批次追踪，也是服务供应商的基础。具体如何做？"
    )
    phrase = "也是服务供应商的基础"
    text = "冷库升级也是服务供应商的基础。"
    assert speaker_context.declaration(row, phrase, text)
    for prefix in (
        "没有",
        "据说",
        "可能",
        "是否",
        "已确认",
        "同意",
        "据称",
        "待定",
        "此前",
        "如果",
    ):
        assert not speaker_context.declaration(row | dict(text=prefix + row["text"]), phrase, text)
    assert not speaker_context.declaration(row, phrase, text.replace("冷库", "水质"))
    assert not speaker_context.declaration(row | dict(speaker="提问人"), phrase, text)


def test_a_matching_label_cannot_supply_the_name_of_an_enterprise():
    row = dict(text="发言人A，你们供应链进展怎样？")
    point = dict(start=0, end=4)
    answer = dict(speaker="发言人A", text="我们已经在西北地区拓展水质检测服务，降低设备成本。")
    assert not speaker_context.misidentified(
        row, point, [answer], "发言人a介绍东海公司在西北地区拓展水质检测服务,降低设备成本。"
    )


@pytest.mark.parametrize("strict,permit", [(True, True), (False, False)])
def test_explicit_stop_has_priority(strict, permit):
    current = ("exchange_position", {"route": {"mode": "auto", "action": "withhold"}})
    with patch.object(speaker_context, "reconsider", side_effect=AssertionError):
        assert (
            chain_review.review(
                sample(),
                ["t2"],
                "企业会安排新工位。",
                current,
                mode="grounded",
                strict=strict,
                permit_release=permit,
            )
            is current
        )


@pytest.mark.parametrize("label", ["至多", "不超过", "近", "至少", "低于", "约", "不足", "超过"])
def test_restoration_cannot_erase_or_borrow_a_limit(label):
    text = "新建的节水设施预计每年节约用水150吨。"
    source = text.replace("150", label + "150")
    assert not isolated_proof.self_contained(text, source)
    assert not isolated_proof.self_contained(text, source + "本地储备水源另有150吨。")


def test_one_clause_cannot_assign_the_other_product_a_new_purpose():
    a = "建筑用隔热薄膜主要用于地下防潮工程"
    b = "防水涂料主要用于水箱表面保护"
    assert isolated_proof.supported(a, [a, b])
    assert not isolated_proof.supported(a + "和水箱表面保护", [a, b])
    assert not isolated_proof.supported(a, [a.replace("主要", "尚未")])
    assert not isolated_proof.self_contained(a + "和水箱表面保护。", a + "，" + b + "。")


def test_self_contained_proof_must_not_change_the_numeric_error():
    turns = sample()
    index = {t["id"]: t for t in turns}
    rows = [
        dict(text="发言人B给出了72%的合格率。", refs=["t2"]),
        dict(text="团队本次将优化交付的计划，缩短客户等待时间。", refs=["t4"]),
    ]
    old = deepcopy(rows)
    with (
        patch.multiple(clause_policy, GUARD="grounded", RECOVER=True),
        patch.object(isolated_proof, "proves", return_value=True) as extra,
    ):
        live = answer_isolation.isolate(rows, index)
        assert live[0] == [rows[1]] and live[1][0]["issue"] == "unverified_number"
        assert rows == old
        extra.reset_mock()
        assert not answer_isolation.isolate(rows, index, verifier=True)
        extra.assert_not_called()
        with patch.object(clause_policy, "GUARD", "targeted"):
            assert not answer_isolation.isolate(rows, index)
        extra.assert_not_called()


def test_required_views_and_the_less_aggressive_modes():
    f = dict(power=0.65, max_speaker=0.50)
    assert model.decide("voice", 0.25, "voice", f, 1.0, 0.0) == "voice"
    assert not model.decide("voice", 0.24, "voice", f, 20.0, 0.0)
    assert not model.decide("voice", 0.25, "voice", f, 1.0, 0.25)
    assert not model.decide("role", 0.25, "voice", f | dict(plural=1.0), 2.0, 0.0)
    assert model.decide("edge", 1.25, "item", {}, -10.0, 0.0) == "original"
    assert model.decide("summary", 1.25, "item", {}, 2.0, 0.0) is None
    assert isinstance(model.margin(f, topic_weights.PARAMETERS), float)


@pytest.mark.parametrize(
    "score", [None, -5.0, 0.1499, 0.15, 0.2499, 0.25, 0.55, 1.0, 1.25, 1.75, 2.5, 7.0]
)
def test_full_and_early_exit_do_not_change_the_result(score):
    rows = sample()
    refs = ["t2", "t4"]
    text = "公司拓展水质检测服务，缩短客户等待时间。"
    match = align.match(rows, refs, text)
    params = dict(
        kind="edge",
        assessment=SimpleNamespace(values={}, points=match.evidence),
        mode="grounded",
        strict=False,
        gap=0.35,
        rank=lambda *_: score,
    )
    with (
        patch.object(model, "inspect", return_value=(match, 2.0)) as examine,
        patch.object(probe_policy, "read", return_value=None),
    ):
        light = model.review(rows, refs, text, None, **params)
        assert examine.call_count == int(score is not None and 0.25 <= score < 1.75)
        with patch.object(model, "needs_comparison", return_value=True):
            full = model.review(rows, refs, text, None, **params)
        assert light == full


def test_one_decision_rederived_with_and_without_conditional_thresholds():
    f = dict(power=0.8, max_speaker=0.6)
    row = {k: "pass" for k in ("previous", *quota.CANDIDATES)}
    row.update(grounded="stop", no_probe="stop")
    record = ["voice", 1.15, 0.42, 1.75, 0.0, "voice", 1.15, [f.get(k, 0.0) for k in quota.FIELDS]]
    quota.check(row, record)
    assert controls.joint_rank(0.42, "voice", 1.15) == 1.15
    with pytest.raises(ValueError):
        quota.check(row | {"grounded": "pass"}, record)
    with pytest.raises(ValueError):
        quota.check(row, record[:1] + [0.42] + record[2:])


def test_the_new_gate_cannot_leak_into_prior_or_strict_profiles():
    for m in ("off", "targeted", "deliberate", "corroborated"):
        with patch.object(clause_policy, "GUARD", m):
            assert not clause_policy.guided()
    for m in model.PROFILE:
        with patch.object(clause_policy, "GUARD", m):
            assert clause_policy.guided() and clause_policy.contextual()


@pytest.mark.parametrize(
    "source",
    ["超过29个园区", "不超过29个园区", "超２９个园区", "29个以上", "29个左右", "29多个园区"],
)
def test_an_exact_quantity_cannot_replace_a_limit(source):
    from meeting_agent.studio import quantity_limit

    data = sample()
    data[1]["text"] = "🛠 调度中心现在覆盖" + source + "。"
    proof = quantity_limit.changed([data[1]], "调度中心现在覆盖29个园区。")
    assert proof and proof.ref == "t2" and proof.start == len("🛠 调度中心现在覆盖")
    assert data[1]["text"][proof.start : proof.end] in source
    assert not quantity_limit.changed([data[1]], "调度中心现在覆盖" + source + "。")
    assert not quantity_limit.changed([data[1]], "新设备有29套。")
    assert not quantity_limit.changed([data[1]], "调度中心现在覆盖129个园区。")
    data[3]["text"] = "核实后确认有29个园区。"
    assert quantity_limit.changed([data[1], data[3]], "调度中心现在覆盖29个园区。") is None
    # An uncited exact quantity cannot repair the cited bound.
    outcome = chain_review.review(
        data, ["t2"], "调度中心现在覆盖29个园区。", None, mode="grounded", strict=False
    )
    assert outcome[1]["route"]["action"] == "withhold"
    assert [p["ref"] for p in outcome[1]["review_evidence"]] == ["t2"]


def test_original_sibling_recovery_cannot_skip_the_limit():
    from meeting_agent.studio import ownership_review

    data = sample()
    data[3]["text"] = "服务覆盖超29个园区，有两套方案。"
    rows = [
        dict(text="设备试点成本下降65%。", refs=["t2"]),
        dict(text="服务覆盖29个园区，有两套方案。", refs=["t4"]),
    ]
    with (
        patch.multiple(clause_policy, GUARD="grounded", RECOVER=True),
        patch.object(ownership_review, "independent", return_value=True) as resume,
    ):
        assert not answer_isolation.isolate(rows, {t["id"]: t for t in data})
        resume.assert_not_called()


def test_thousands_and_calendar_windows():
    from meeting_agent.studio import quantity_limit

    rows = sample()
    rows[1]["text"] = "本次覆盖超过5,120家经销商，最近30天统计一次。"
    assert quantity_limit.changed(rows, "本次覆盖5120家经销商。")
    assert not quantity_limit.changed(rows, "本次覆盖120家经销商。")
    assert not quantity_limit.changed(rows, "最近30天统计一次。")


def test_source_judgments_cover_all_unique_claims_before_citations():
    from scripts.public_eval import (
        dialogues_reconstruction as blind,
    )
    from scripts.public_eval import (
        dialogues_reliability as reliability,
    )

    requests = [["multiple", [[1, [1]], [2, [4]]]], ["ok", [[1, [1]]]]]
    assert sorted(blind.selected(requests)) == [(0, 1), (0, 2)]
    assert blind.classify(["14", "23"], [2, 3, 4]) == "covered"
    assert blind.classify(["14"], [1, 2]) == "missing"
    row = dict(label="R", other="R", calibrated_stable=True)
    assert reliability.evaluate(row, "missing", "R")["stable"]
    assert not reliability.evaluate(row, "covered", "R")["stable"]
    assert reliability.evaluate(row, "covered", "R")["mismatch"]
    assert not reliability.evaluate(row, "unclear", "R")["mismatch"]
    assert not reliability.evaluate(row, "unsupported", None)["stable"]
