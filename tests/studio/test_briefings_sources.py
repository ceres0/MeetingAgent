"""Check anonymous attendance and the dated publication boundary without network access."""

from collections import Counter
from unittest.mock import patch

import pytest

from scripts.public_eval import briefings_articles as articles
from scripts.public_eval import briefings_boundaries as ledger
from scripts.public_eval import briefings_inputs as inputs
from scripts.public_eval import briefings_panels as sources
from scripts.public_eval import briefings_speakers as people
from scripts.public_eval.enterprise_archive import load


def test_anonymous_reporters_do_not_inflate_participation():
    s = load(inputs.SAMPLE)
    review = load(inputs.REVIEW)
    urls = sources.urls()
    assert len(urls) == len(sources.archive()) == 456
    assert sum(len(h) == 64 for h in sources.archive()) == 452
    assert s["n"] == 52 and s["clusters"] == 40
    assert sum(v[1] for v in s["schedule"]) == 359
    assert len(ledger.verify()) == 22
    assert len(Counter(urls[k[0]].split("/")[2] for k in s["metadata"])) == 16
    table = s["sources"]["panel"]
    assert table["three_labels"] == 48 and table["three_speakers"] == 19
    assert table["without_digits"] == 13
    offices = [review["reviews"][str(q[0])] for q in s["metadata"]]
    assert sum(v[3] > 1 for v in offices) == 15
    assert sum(v[3] > 1 and len(v[0]) == 1 for v in offices) == 14
    assert sum(c[3] for c in s["checks"]) == 10


def test_require_returning_business_speaker_even_when_moderator_returns():
    evidence = [[11], 10, [2, 4], 1]
    inputs.representatives("qdqd", [0, 2, 0, 2], evidence, [[2, 11]])
    for ids, staff in [
        ([1, 2, 1, 4], [[2, 11]]),
        ([1, 2, 1, 2], [[1, 12]]),
        ([1, 2, 1, 2], [[3, 11]]),
        ([1, 2, 4, 2], [[2, 11]]),
        ([1, 2, 1, 2], [[2, 11], [2, 11]]),
    ]:
        with pytest.raises(ValueError):
            inputs.representatives("dddd", ids, evidence, staff)
    with pytest.raises(ValueError):
        inputs.representatives("qdqd", [1, 2, 1, 2], evidence, [[1, 11]])


def test_public_receipt_rejects_an_illegal_identity():
    altered = load(ledger.OUT)
    altered["receipts"][0][-1][0] = 10
    original = ledger.load
    with (
        patch.object(ledger, "load", lambda k: altered if k == ledger.OUT else original(k)),
        pytest.raises(ValueError),
    ):
        ledger.verify()


def test_numbered_questions_get_distinct_positions_and_one_seat():
    lines = ["Q1：流程由谁起草？", "周青：由北区起草。", "问题二：谁来交付？", "周青：南区交付。"]
    labels, _, _ = people.identify(lines)
    assert labels[0] == ("提问", "流程由谁起草？")
    assert labels[2] == ("提问", "谁来交付？")
    assert labels[1] == ("周青", "由北区起草。")
    assert people.normalized("Q1000") == "Q1000"
    assert people.normalized("问题解决人") == "问题解决人"


def test_alternative_byline_layout_keeps_the_date_and_rejects_conflicts():
    page = """<html><head><meta charset="utf-8"><title>企业产品专访</title></head>
    <body><h1>年度专访</h1><p><span>2024-07-05 12:30</span></p>
    <div class="xx_boxsing"><p>王寅：下一阶段怎样安排？</p>
    <p>金琳：我们先完成样机装配。</p></div><p>正文之外。</p></body></html>"""
    url = "https://www.eeo.com.cn/2024/0705/100000.shtml"
    found = articles.parse(url, page.encode())
    assert found and found[0] == "2024-07-05"
    assert "正文之外" not in "".join(found[-1])
    assert not articles.parse(url.replace("0705", "0706"), page.encode())
    assert not articles.parse(url, page.replace("下一阶段", "付费后").encode())
    assert not articles.parse(
        url, page.replace('class="xx_boxsing"', 'hidden class="xx_boxsing"').encode()
    )
