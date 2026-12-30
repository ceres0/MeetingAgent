"""Check anonymous attendance and the dated publication boundary without network access."""

from collections import Counter
from unittest.mock import patch

import pytest

from scripts.public_eval import operators_articles as articles
from scripts.public_eval import operators_boundaries as ledger
from scripts.public_eval import operators_inputs as inputs
from scripts.public_eval import operators_panels as sources
from scripts.public_eval import operators_speakers as people
from scripts.public_eval.enterprise_archive import load


def test_anonymous_reporters_do_not_inflate_participation():
    s = load(inputs.SAMPLE)
    review = load(inputs.REVIEW)
    urls = sources.urls()
    assert len(urls) == len(sources.archive()) == 405
    assert sum(len(h) == 64 for h in sources.archive()) == 389
    assert s["n"] == 39 and s["clusters"] == 36
    assert sum(v[1] for v in s["schedule"]) == 272
    assert len(ledger.verify()) == 11
    assert len(Counter(urls[k[0]].split("/")[2] for k in s["metadata"])) == 13
    table = s["sources"]["panel"]
    assert table["three_labels"] == 35 and table["three_speakers"] == 13
    assert table["without_digits"] == 20
    offices = [review["reviews"][str(q[0])] for q in s["metadata"]]
    assert sum(v[3] > 1 for v in offices) == 12
    assert sum(v[3] > 1 and len(v[0]) == 1 for v in offices) == 1
    assert sum(c[3] for c in s["checks"]) == 1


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
        patch.object(ledger.prior, "load", lambda k: altered if k == ledger.OUT else original(k)),
        pytest.raises(ValueError),
    ):
        ledger.verify()


def test_numbered_questions_get_distinct_positions_and_one_seat():
    lines = ["Q1：流程由谁起草？", "周青：由北区起草。", "问题二：谁来交付？", "周青：南区交付。"]
    labels, _, _ = people.identify(lines)
    assert labels[0] == ("提问", "流程由谁起草？")
    assert labels[2] == ("提问", "谁来交付？")
    assert labels[1] == ("周青", "由北区起草。")
    assert people.normalize("Q1000") == "Q1000"
    assert people.normalize("问题解决人") == "问题解决人"


def test_repeated_label_is_insufficient_without_returning_answer():
    ids = [1, 2, 1, 4, 1, 2, 2, 4]
    roster = [[2, 1], [4, 2]]
    ledger.returning(ids, roster, [2, 4, 6])
    for bad in ([], [2, 4], [1, 3], [2, 2], [2, 6, 5], [4, 9], [6, 2], [True, 2, 6]):
        with pytest.raises(ValueError):
            ledger.returning(ids, roster, bad)


def test_headline_defines_role_but_cannot_become_a_quotation():
    body = [
        "主持人：这个月如何排产？",
        "郑扬：工厂将安排第一批发货。",
        "主持人：仓储如何安排？",
        "郑扬：我们在审核供应商。",
    ]
    named = articles.Body(body, "专访蓝泉食品副总裁郑扬：两条产线继续试用")
    labels, _, participants = people.identify(named)
    assert named == body and "郑扬" in participants and "郑扬" not in people.identify(body)[2]
    assert labels[1] == ("郑扬", "工厂将安排第一批发货。")
    assert all("产线" not in t for _, t in labels.values())


def test_only_blank_paragraphs_can_be_normalized():
    controls = (
        "<p>前言</p>",
        "<p><br>主持人</p>",
        "<p><img alt='甲'></p>",
        "<p>主持人<br/>发言</p>",
    )
    for line in controls:
        assert articles.layout(line.encode()) == line.encode()
    assert not articles.layout(b"<p> <strong><br/></strong></p>").strip()
