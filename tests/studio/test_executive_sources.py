"""No meeting text, credentials or model files are needed for these source checks."""

from urllib.parse import urlsplit

import pytest

from scripts.public_eval import (
    executive_articles as html,
)
from scripts.public_eval import (
    executive_boundaries as boundaries,
)
from scripts.public_eval import (
    executive_panels as pages,
)
from scripts.public_eval import (
    executive_questions as topics,
)
from scripts.public_eval import (
    executive_reconstruction as task,
)
from scripts.public_eval import (
    executive_slices as slices,
)
from scripts.public_eval import (
    executive_speakers as speakers,
)


def call():
    return [
        "青枝科技首席执行官周兰、财务总监蒋磊参加本次电话会议。",
        "甲机构分析师赵青：请问工厂的产能出现了哪些变化？",
        "周兰：我们的技术团队最近调整了计划。",
        "华北区域将增加维修网点，同时逐步开展现场培训。",
        "蒋磊：预算只包括网点租赁，还没有考虑办公室升级相关的事项。",
        "乙机构分析师ChrisSmith：请问公司如何处理国内和海外的客户需求？",
        "周兰：国内客户会由原来的本地支持小组跟进，海外客户由代理商提供支持，不需要交给同一个团队。",
        "甲机构分析师赵青：接下来请再介绍一下上市进度。",
    ]


def test_unique_issuer_site_and_url_scope():
    links = pages.urls()
    assert len(links) == 143
    assert {urlsplit(v).hostname for v in links} == set(html.CONTAINERS)
    assert len(pages.archive()) == 143
    assert speakers.issuer("全文|B站Q2业绩发布") == speakers.issuer("哔哩哔哩高管解读二季报")
    assert speakers.issuer("腾讯音乐解读") != speakers.issuer("腾讯解读")
    assert speakers.issuer("其他企业：腾讯音乐") is None


def test_complete_series_starts_and_stops_at_signatures():
    [(span, turns, kinds, people)] = list(speakers.batches(call()))
    assert span == [2, 7]  # Six source paragraphs, including a continuation, form five turns.
    assert kinds == "qaaqa" and len(people) == 2
    assert [v[0] for v in turns] == ["发言人A", "发言人B", "发言人C", "发言人D", "发言人B"]
    assert call()[3] in turns[1][1] and not any("赵青" in str(q) for q in turns)
    assert not list(speakers.batches(call()[:-1]))


@pytest.mark.parametrize(
    "bad",
    [
        "高管：业绩不错。",
        "某企业分析师提问：怎么办？",
        "摘要：节选如下。",
        speakers.BREAK,
        "没有结尾",
        "新设备" * 410 + "。",
    ],
)
def test_incomplete_or_unattributed_text_does_not_become_an_executive_reply(bad):
    seq = call()
    seq.insert(3, bad)
    assert not list(speakers.batches(seq))


def test_an_unknown_executive_and_an_unnamed_analyst_cannot_pass():
    for new, old in [("汇报方", "周兰"), ("高管", "周兰"), ("赵青", "周兰"), ("提问", "赵青")]:
        lines = [v.replace(old, new) if j > 0 else v for j, v in enumerate(call())]
        assert not list(speakers.batches(lines))
    assert speakers.analyst("新机构分析师王青（AlexQin）") == "AlexQin"
    assert not speakers.analyst("以下为分析师问答环节")


def test_publisher_abstract_is_never_the_article():
    prefix = '<p class="date-time">2024-01-21 13:00</p><div class="ai-article-content"><p>模型编写的摘要。</p></div>'
    body = '<div class="post-text"><p>嘉宾：这次技术会议的现场发言。</p></div>'
    head = "<title>产品研讨</title>"
    url = "https://www.ebrun.com/20240121/623875.shtml"
    assert html.parse(url, (head + prefix + body).encode())[2] == ["嘉宾：这次技术会议的现场发言。"]
    assert not html.parse(url, (head + prefix).encode())
    assert not html.parse(url, (head + prefix + body + body).encode())
    assert not html.parse(url.replace("21/", "22/"), (head + prefix + body).encode())


def test_public_composition_and_subsets():
    groups = slices.partitions()
    assert len(boundaries.verify()) == 20
    assert len(groups["fresh_managers"]) == 18
    assert len(groups["multiple_managers"]) == 31 and len(groups["followup_author"]) == 5
    assert not groups["unfamiliar"] & groups["repeat_executive"]
    assert len(topics.check()) == 37


def test_first_reading_has_no_assigned_refs_or_version_data():
    sample = {"checks": [["qaqa"]]}
    statements = [
        dict(
            turns=[["A", "甲"], ["B", "乙"], ["C", "丙"], ["B", "丁"]],
            claim="发言人B在t4说明了变化。",
            refs=[4],
            fake="禁止",
        )
    ]
    indices = [["ok", [[1, [4]]]], ["format", []]]
    hidden = task.screen(statements, indices, sample)
    assert "t4" not in str(hidden) and "禁止" not in str(hidden)
    assert hidden == task.screen(statements, [["ok", [[1, [3]]]], ["format", []]], sample)
    assert task.classify(["34", "2"], [2, 3]) == "covered"
    assert task.classify(["34"], [3]) == "missing"
    assert task.classify("U", [1]) == "unclear"
    assert task.classify("N", [2]) == "unsupported"


@pytest.mark.parametrize(
    "value", [["6"], ["3", "13"], ["33"], ["31"], [""], [], None, "4", ["0"], ["1", "2", "3", "4"]]
)
def test_hidden_form_rejects_incomplete_or_dominated_evidence(value):
    with pytest.raises(ValueError):
        task.validate(5, value)
