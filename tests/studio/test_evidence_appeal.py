"""Counterfactual labels, topic shifts, sealed evidence and the actual meter."""

import copy
from collections import Counter
from unittest.mock import patch

import pytest

from meeting_agent.studio import (
    chain_review,
    claim_chain,
    claim_guard,
    clause_policy,
    path_review,
)
from meeting_agent.studio import (
    evidence_appeal as appeal,
)
from scripts.public_eval import trio_service as service


def panel():
    return [
        dict(
            id="t1",
            speaker="发言人A",
            text="我们准备讨论外地客户的售后体验，想请两位先分别介绍各自目前的工作。",
        ),
        dict(
            id="t2",
            speaker="发言人B",
            text="售后响应是产品上线时最受关注的服务指标，团队需要核实每个投诉的来源。我们对偏远地区客户做了上门回访，了解到网点维修周期比较长。为了缩短客户等待时间，我们建议提供备用设备，并把网点的维修进度同步给客户，让客户随时知道哪天能取件。",
        ),
        dict(id="t3", speaker="发言人A", text="现场需要建立什么样的保障体系？"),
        dict(
            id="t4",
            speaker="发言人C",
            text="目前仓储部门在各地的备件采购比较分散，仓库发货不及时，也很难掌握每个网点的实际库存。我们建议建立统一的备件登记系统，并按月核对仓库实物库存，培训现场维修人员熟悉新设备。",
        ),
    ]


S = "发言人B建议提供备用设备并同步维修进度，以缩短客户等待时间；发言人C建议统一登记备件，按月核对仓库实物库存。"
OFFICIAL = ["t2", "t4"]


def swap(x):
    return x.translate(str.maketrans({"B": "C", "C": "B"}))


def result(text, refs=OFFICIAL, turns=None, mode="confirming", **kwargs):
    rows = turns or panel()
    before = copy.deepcopy(rows)
    record = {"items": [{"text": text, "refs": refs}]}
    with patch.object(clause_policy, "GUARD", mode):
        claim_guard.check_result("ask", record, rows, **kwargs)
    assert rows == before
    assert record["claim_checks"]["attempts"] == 0
    return record


def test_each_report_must_beat_its_competing_speaker():
    rows = panel()
    for claim, ok in ((S, True), (swap(S), False), (S.replace("发言人C", "发言人A"), False)):
        path = claim_chain.measure(rows, OFFICIAL, claim)
        assert appeal.identified(rows, OFFICIAL, claim, path[1]) is ok
    assert result(S)["items"]
    assert result(swap(S))["withheld"][0]["issue"] == "exchange_speaker"
    assert result(S.replace("；发言人C建议", "，因此"))["withheld"][0]["issue"] == "exchange_join"


def test_exact_participants_survive_renaming_and_missing_speakers_cannot_prove_themselves():
    from meeting_agent.studio.support_policy import normalized

    people = {"发言人A": "林淼", "发言人B": "林彤", "发言人C": "郑秋"}
    rows = [t | {"speaker": people[t["speaker"]]} for t in panel()]
    claim = S.replace("发言人B", "林彤").replace("发言人C", "郑秋")
    lines, text = normalized(rows, claim)
    assert appeal.identified(lines, OFFICIAL, text, claim_chain.measure(rows, OFFICIAL, claim)[1])
    assert not appeal.identified(lines, ["t2"], text, [])
    rows[1]["speaker"] = None
    assert not appeal.identified(rows, OFFICIAL, text, [])


def test_unnamed_relations_are_not_a_joint_recommendation():
    assert not appeal.identified(panel(), OFFICIAL, "因为维修周期较长，仓库的库存准确率不足。", [])
    assert not appeal.identified(panel(), OFFICIAL, "建议登记全部备件。", [])
    assert not appeal.identified(panel(), OFFICIAL, "", [])


@pytest.mark.parametrize(
    "fragment",
    [
        "待审批",
        "正式签字",
        "已经实现",
        "双方",
        "本月销量三十台",
        "累计123件",
        "应当落实",
        "只有",
        "决定",
        "拟交付",
    ],
)
def test_sensitive_or_quantified_content_stays_out(fragment):
    assert not appeal.eligible("项目团队" + fragment)


def question():
    rows = panel()
    rows[1]["text"] = (
        "散热是需要持续关注的安全指标。设备换代后，是不是会对原本的散热方案带来安全风险？"
    )
    return rows, "发言人B提出设备换代可能给散热方案带来安全风险。"


def test_old_position_warning_is_still_visible_with_the_same_spans():
    rows, x = question()
    raw = result(x, ["t2"], rows, "off")["withheld"][0]
    current = result(x, ["t2"], rows)
    assert current["items"] == [dict(text=x, refs=["t2"])]
    warning = current["claim_advice"][0]
    assert warning["issue"] == raw["issue"] == "exchange_position"
    assert warning["route"] == raw["route"] | {"action": "remind"}
    assert warning["review_evidence"] == raw["review_evidence"]
    assert all(
        v["ref"] == "t2" and 0 <= v["start"] < v["end"] <= len(rows[1]["text"])
        for v in warning["review_evidence"]
    )


def test_questions_require_a_shared_declarative_topic_and_preserved_uncertainty():
    rows, x = question()
    assert result(x.replace("可能", ""), ["t2"], rows)["withheld"]
    rows[1]["text"] = "我们明确否认这件事。" + rows[1]["text"].split("。")[1]
    assert result(x, ["t2"], rows)["withheld"]
    rows[1]["text"] = rows[1]["text"].split("。")[1]
    assert result(x, ["t2"], rows)["withheld"]


@pytest.mark.parametrize("strict,release", [(True, True), (False, False)])
def test_neither_strict_nor_external_verifier_can_downgrade_an_existing_stop(strict, release):
    t, x = question()
    refs = ["t2"]
    old = path_review.assess(t, {v["id"]: j for j, v in enumerate(t)}, refs, x)
    with patch.object(appeal, "reconsider", side_effect=AssertionError):
        assert (
            chain_review.review(
                t, refs, x, old, mode="confirming", strict=strict, permit_release=release
            )
            == old
        )


def test_meter_cannot_reactivate_a_disabled_appeal_or_remove_the_forced_rank():
    t, x = question()
    counts = {m: Counter() for m in ("confirming", "screen_only", "exhaustive")}

    def fake(row, n, mode):
        a = {"items": [{"text": x, "refs": ["t2"]}]}
        claim_guard.check_result("ask", a, t)
        # Also exercise a rank independently of whether this item took that route.
        chain_review.rank(t, ["t2"], x, type("Assessment", (), {"values": {}})(), 1.25)
        return bool(a.get("withheld"))

    with (
        patch.object(clause_policy, "GUARD", "confirming"),
        patch.object(service.engine, "one", fake),
        service.meter("candidate", counts),
    ):
        for mode in counts:
            with service.arm(mode):
                assert service.engine.one(None, 1, mode) == (mode == "screen_only")
    assert counts["screen_only"]["appeals"] == counts["screen_only"]["shown"] == 0
    assert counts["confirming"]["shown"] == counts["exhaustive"]["shown"] == 1
    assert counts["exhaustive"]["forced"] == counts["exhaustive"]["ranks"] > 0
    assert counts["confirming"]["forced"] == 0
