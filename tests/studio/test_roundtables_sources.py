"""Verify every public window without access to interview text or any generator."""

from collections import Counter
from unittest.mock import patch

import pytest

from scripts.public_eval import roundtables_articles as articles
from scripts.public_eval import (
    roundtables_boundaries as ledger,
)
from scripts.public_eval import (
    roundtables_inputs as inputs,
)
from scripts.public_eval import (
    roundtables_panels as sources,
)
from scripts.public_eval import roundtables_speakers as people
from scripts.public_eval.enterprise_archive import load


def test_the_first_article_paragraph_is_numbered_zero():
    receipt = load(ledger.OUT)
    row = next(x for x in receipt["receipts"] if x[1][0] == 0)
    assert 0 not in row[2]
    assert len(ledger.verify()) == 11
    row[1][0] = -1
    normal = ledger.load
    with (
        patch.object(ledger, "load", lambda f: receipt if f == ledger.OUT else normal(f)),
        pytest.raises(ValueError),
    ):
        ledger.verify()


def test_a_question_position_does_not_count_as_a_second_business():
    with people.names():
        for name in ("澎湃科技", "主持人", "车评人", "健闻咨询"):
            assert people.core.generic(name)
            assert not people.core_dialogue(
                [(0, 1, v, "示例") for v in ("陈青", name, "陈青", name)]
            )
        assert people.core_dialogue([(0, 1, v, "示例") for v in ("陈青", "主持人", "陈青", "周帆")])
        assert not people.core_dialogue(
            [(0, 1, v, "示例") for v in ("陈青", "周帆", "周帆", "陈青")]
        )


def test_article_body_is_disjoint_from_headline_and_following_suggestions():
    text = """<!doctype html><html><head><meta charset="utf-8"><title>企业圆桌会议</title></head><body>
    <span class="time">2025-09-25 12:15</span>
    <p>导语不算发言。</p><div class="g-articl-text"><p>陈青：接下来请谈谈项目管理。</p>
    <p>周帆：下月先完成第一轮验证。</p></div><p>相关报道。</p></body></html>"""
    link = "https://www.nbd.com.cn/articles/2025-09-25/100000.html"
    found = articles.parse(link, text.encode())
    assert found and found[0] == "2025-09-25"
    body = "".join(found[2])
    assert "项目管理" in body and "导语" not in body and "相关报道" not in body
    assert not articles.parse(link.replace("09-25", "09-26"), text.encode())
    assert not articles.parse(link, text.replace("项目管理", "付费后阅读").encode())
    assert not articles.parse(
        link, text.replace('class="g-articl-text"', 'hidden class="g-articl-text"').encode()
    )


def test_overlapping_events_and_unnamed_speakers():
    cohort = load(inputs.SAMPLE)
    urls = sources.urls()
    review = load(inputs.REVIEW)["reviews"]
    assert len(urls) == len(sources.archive()) == 489
    assert sum(len(z) == 64 for z in sources.archive()) == 387
    assert cohort["n"] == 22 and cohort["clusters"] == 20
    assert sum(v[1] for v in cohort["schedule"]) == 137
    assert len(Counter(urls[k[0]].split("/")[2] for k in cohort["metadata"])) == 11
    seats = []
    businesses = []
    for data, info in zip(cohort["metadata"], cohort["checks"], strict=True):
        seats.append(info[1] + int("q" in info[0]))
        businesses.append(review[str(data[0])][3])
    assert sum(n >= 3 for n in seats) == 20
    assert sum(n >= 2 for n in businesses) == 19
    assert all(p >= 3 or b >= 2 for p, b in zip(seats, businesses, strict=True))


def test_prefer_a_third_participant_when_both_windows_are_valid():
    key = inputs.multi_party(lambda *args: (0,))
    assert key("group", (None, [], "ddqd", {"a", "b"}, set()), set()) < key(
        "group", (None, [], "dddd", {"a", "b"}, set()), set()
    )
