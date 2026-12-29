"""Paired synthetic controls exercise the service path without a generator."""

import copy

import pytest

from meeting_agent.studio import joint_evidence as check
from meeting_agent.studio.claim_guard import check_result
from scripts.public_eval.link_index import parse
from scripts.public_eval.link_pdf import header
from scripts.public_eval.link_wire import arrange
from tests.studio.test_exchange_check import turns

SOURCE = turns(
    ("研发组", "研发团队已经完成季度测试。"),
    ("主持", "知道了。"),
    ("物流部", "物流部订购运输设备。"),
    ("主管", "已了解。"),
)
PLAIN = "研发团队已经完成季度测试，物流部订购运输设备。"


def result(data, line, refs=("t1", "t3"), strict=False):
    obj = {"items": [{"text": line, "refs": list(refs)}]}
    check_result("ask", obj, data, strict_evidence=strict)
    assert obj["claim_checks"]["attempts"] == 0
    return obj


@pytest.mark.parametrize("op", ["旨在让", "用以", "以此带动", "意在", "借此促进"])
def test_inserting_a_purpose_between_disjoint_declarations(op):
    text = PLAIN.replace("，", "，" + op)
    basic = result(SOURCE, PLAIN)
    assert basic["items"] and "withheld" not in basic
    flags, found = check.inspect(SOURCE, ["t1", "t3"], text)
    assert check.direct(flags, found.kind)
    assert len(found.proof) == 2
    assert {v["ref"] for v in found.proof} == {"t1", "t3"}
    for v in found.proof:
        record = next(t for t in SOURCE if t["id"] == v["ref"])
        assert v["cited"] and 0 <= v["start"] < v["end"] <= len(record["text"])


def test_repeated_reason_and_unsupported_tie_have_different_local_provenance():
    example = turns(
        ("主持", "为什么延期？"),
        ("项目组", "因为库存不足，公司决定延期发货。"),
        ("负责人", "好。"),
        ("项目组", "谢谢。"),
    )
    assert result(example, "库存不足，因此公司决定延期发货。", ("t1", "t2"))["items"]
    held = PLAIN.replace("，", "，旨在让")
    outcome = check.check(SOURCE, ["t1", "t3"], held, [], "auto")
    assert outcome and outcome[0] == "exchange_join"
    assert outcome[1]["route"]["action"] == "withhold"
    assert held not in str(outcome)


def test_removing_an_assumed_relation_never_overrides_the_quoted_relationship():
    t = copy.deepcopy(SOURCE)
    t[2]["text"] = "为完成季度测试，物流部订购运输设备。"
    f, h = check.inspect(t, ["t1", "t3"], "物流部订购运输设备，旨在完成季度测试。")
    assert not h or not check.direct(f, h.kind)
    assert not check.inspect(t, ["t1"], t[0]["text"])[1]
    t[3]["part"] = 1
    assert check.inspect(t, ["t1", "t4"], PLAIN) == ({}, None)


def test_earlier_short_window_fallback_and_citation_limits():
    assert not check.check(SOURCE[:2], ["t1"], PLAIN, [], "auto")
    for refs in ([], ["t3", "t3"], ["t2", "t7"]):
        assert check.inspect(SOURCE, refs, PLAIN) == ({}, None)
    assert not check.inspect(SOURCE, ["t1"], "稿" * 801)[1]
    assert not check.inspect([dict(t, text="段" * 1001) for t in SOURCE], ["t1"], PLAIN)[1]


def test_new_role_evidence_is_scoped_to_read_only_questions():
    doc = turns(
        ("客户", "投资人是否承诺注资？"),
        ("运营", "还需要看合同。"),
        ("记录", "有其他事项吗？"),
        ("主持", "没有。"),
    )
    text = "投资人已经同意注资。"
    found = check.inspect(doc, ["t1", "t2"], text)
    assert found[1].kind == "role"
    assert result(doc, text, ("t1", "t2"), strict=True)["withheld"]
    doc[1]["text"] = "是的，他们同意注资。"
    assert result(doc, "投资人同意注资。", ("t1", "t2"))["items"]


def test_readers_only_see_extra_votes_well_after_the_original():
    first = [{"key": f"{i + 100:064x}"} for i in range(125)]
    controls = [("voice", 0, {"key": "a" * 64})]
    schedule = arrange(first, controls)
    assert len(schedule) == 166
    seen = {}
    for i, r in enumerate(schedule):
        name = r["key"]
        if name in seen:
            assert i - seen[name] >= 62
        seen[name] = i
    assert len(seen) == 126 and schedule == arrange(first[::-1], controls)
    with pytest.raises(ValueError):
        arrange(first, [("voice", 0, first[4])])


def test_announced_event_and_change_notices_are_not_published_answers():
    prefix = "证券代码：600002 北河智能股份有限公司关于季度业绩说明会召开情况的公告。"
    assert header(prefix + "公司将于2025年1月3日召开季度业绩说明会。", "2025-01-04") == "date"
    assert (
        header(prefix + "公司于2025年1月3日召开季度业绩说明会。", "2025-01-04")[2] == "2025-01-03"
    )
    assert header(prefix + "公司于2025年2月3日召开季度业绩说明会。", "2025-01-04") == "date"
    point = {
        "adjunctUrl": "finalpage/2025-01-04/1000003456.PDF",
        "adjunctSize": 4,
        "secCode": "600002",
        "secName": "示例",
        "announcementTitle": "业绩说明会召开情况",
    }
    items = [point, point | {"announcementTitle": "更正业绩说明会召开情况"}]
    assert len(parse({"announcements": items}, "2025-01-01", "2025-06-30")) == 1
