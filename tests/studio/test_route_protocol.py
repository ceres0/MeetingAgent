"""Offline checks of the two-point limit, paired evidence and immutable receipts."""

import pytest

from scripts.public_eval.route_analysis import FIELDS, analyze, decode, gate
from scripts.public_eval.route_experiment import collapse, estimate
from scripts.public_eval.route_inputs import layer
from scripts.public_eval.route_pdf import checked, header, identity, pairs, urls
from scripts.public_eval.route_report import frozen
from scripts.public_eval.route_web import source_ids


def test_pinned_code_and_sources():
    spec = frozen()
    assert spec["cutoff"] == 0.5
    assert len(source_ids()) == 236
    assert len(urls()) == 390
    assert spec["fixed_threshold"] == 5


def test_two_percentage_points_is_inclusive_without_rounding():
    def run(a, d):
        old = {"miss": 12, "false": 3, "A": a, "usable": 96, "n": 200}
        now = dict(old, miss=7, false=3 + d)
        return gate(old, now)

    assert run(100, 2)["within_two_points"]
    assert not run(99, 2)["within_two_points"]
    assert not run(49, 1)["within_two_points"]
    assert run(50, 1)["within_two_points"]
    assert not run(150, 4)["within_two_points"]
    assert run(100, 0)["within_two_points"]
    assert not run(300, 5)["lower_equal_cost"]


def test_document_dedup_and_conservative_labels():
    rows = [
        dict(key=k, label=y, proofs=["owner", "owner"])
        for k, y in [(1, "R"), (1, "R"), (2, "R"), (2, "A"), (3, "R"), (3, "U")]
    ]
    table = collapse(rows)
    assert table == {"owner": {"R": 1, "A": 1, "U": 1}}
    assert estimate(table) == {"owner": 0.333333}


def example():
    a = [
        "web",
        "number",
        "small",
        False,
        True,
        "pass",
        True,
        "measure_basis",
        "measure_basis",
        False,
        "measure_basis",
        "withhold",
        "metric",
        ["metric"],
        ["metric"],
        "measure_basis",
        True,
        False,
        "pass",
        "measure_basis",
        1,
        0,
    ]
    b = [
        "web",
        "number",
        "large",
        False,
        True,
        "pass",
        True,
        "qualifier_bound",
        "pass",
        True,
        "qualifier_bound",
        "remind",
        "context",
        ["event"],
        [],
        "pass",
        None,
        None,
        "pass",
        "pass",
        1,
        1,
    ]
    return (
        [a, b],
        {"primary": ["RA"], "second": ["UA"], "basis_only": [1]},
        {"n": 1, "sources": {"web": 1}, "strata": {"number": 1}},
    )


def test_recount_disagreements_and_incremental_cost():
    table, reading, sample = example()
    rows = decode(table, reading, sample)
    data = analyze(rows, reading["basis_only"])
    assert data["main"]["before"]["miss"] == 1
    assert data["main"]["auto"]["miss"] == 0
    assert data["main"]["auto"]["warned"] == 1
    assert data["main"]["strict"]["false"] == 1
    assert data["ablations"]["metric"]["miss"] == 1
    assert data["inferences"] == {"calls_auto": 1, "calls_old": 2}
    assert data["readers"]["consensus"]["before"]["R"] == 0
    assert data["agreement"]["n"] == 2
    assert data["agreement"]["same"] == 1
    assert data["improvement_pp"]["clusters"] == 1
    assert all(data["gate"].values())


@pytest.mark.parametrize(
    ("field", "wrong"),
    [
        ("calls_auto", 2),
        ("domain", "pdf"),
        ("layer", "ordinary"),
        ("model", "large"),
        ("mode", "pass"),
        ("tried", ["event"]),
        ("eligible", []),
        ("auto_notice", True),
        ("auto", "pass"),
        ("new_local", None),
        ("copy", True),
        ("before", "unverified_number"),
        ("strict", "pass"),
        ("old_strict", "free form"),
    ],
)
def test_mixed_policy_reports_are_rejected(field, wrong):
    table, reading, sample = example()
    table[0][FIELDS.index(field)] = wrong
    with pytest.raises(ValueError):
        decode(table, reading, sample)


def test_readers_cannot_exclude_supported_examples():
    table, reading, sample = example()
    reading["basis_only"] = [2]
    with pytest.raises(ValueError):
        decode(table, reading, sample)


def test_unrelated_candidates_are_not_pooled():
    table, reading, sample = example()
    table[0][FIELDS.index("eligible")] = ["metric", "event"]
    result = analyze(decode(table, reading, sample), [])
    assert result["ablations"]["metric"]["miss"] == 0
    assert result["reached"]["event"] == 1


def test_input_strata_are_disjoint():
    assert layer("2024年，决定开展培训。") == "ordinary"
    assert layer("未来计划开展培训。") == "scope"
    assert layer("下次会议计划安排100人参加。") == "number"


def test_only_verified_same_page_corporate_answers():
    first = "证券代码：300001小城园林股份有限公司投资者关系活动记录表活动时间：2022年5月20日"
    assert header(first, "2022-06-01")[0] == "300001"
    assert header(first, "2022-01-01") == "date"
    assert (
        header(
            "证券代码：300001投资者关系活动记录表活动类别参会人员小城园林股份有限公司活动时间：2022年5月10日",
            "2022-06-01",
        )
        == "identity"
    )
    msg = "我们本季度已对几个分散的库房进行统一管理，完成培训，后续会逐步完成仓库升级改造。"
    answer = "。问：仓库情况？答：您好！" + msg
    assert pairs([answer], [msg]) == [[1, msg]]
    assert pairs([answer], [msg[:10], msg[10:]]) == []
    assert pairs([answer], ["", msg]) == []
    assert pairs(["问：" + msg], [msg]) == []
    assert pairs([answer], [msg.replace("统一", "各自")]) == []


@pytest.mark.parametrize(
    "path",
    [
        "https://static.cninfo.com.cn/finalpage/2022-02-31/1234567890.PDF",
        "https://static.cninfo.com.cn.example.com/finalpage/2023-02-01/1234567890.PDF",
        "https://static.cninfo.com.cn/finalpage/2025-02-01/1234567890.PDF",
        "http://static.cninfo.com.cn/finalpage/2023-02-01/1234567890.PDF",
        "https://static.cninfo.com.cn/finalpage/2023-02-01/1234567890.PDF?extra",
    ],
)
def test_unpinned_locations_and_corrupted_files(path):
    with pytest.raises(ValueError):
        identity(path)
    with pytest.raises(ValueError):
        checked(b"%PDF-1.7")
    with pytest.raises(ValueError):
        checked(b"%PDF-1.7\n%%EOF", "0" * 64)


def test_history_cannot_mix_manual_with_default_decisions():
    from scripts.public_eval.route_report import history, sources

    assert sources()["n"] == 204
    history()
