"""Offline checks for genuine, ordered, returning participants."""

from collections import Counter

from scripts.public_eval import (
    dialogues_articles as articles,
)
from scripts.public_eval import (
    dialogues_boundaries as checks,
)
from scripts.public_eval import (
    dialogues_inputs as inputs,
)
from scripts.public_eval import (
    dialogues_panels as panels,
)
from scripts.public_eval import (
    dialogues_speakers as speakers,
)
from scripts.public_eval.enterprise_archive import load


def test_silent_paragraphs_are_distinct_from_lost_evidence():
    layout = b'<p data-check-id="7875"><br/></p>'
    assert articles.layout(layout) == b" " * len(layout)
    for gap in (
        b"<p>a<br/>b</p>",
        b"<p hidden><br/></p>",
        b'<p><img src="demo.png"/></p>',
        b'<p data-check-id="77">a<br/></p>',
    ):
        assert articles.layout(gap) == gap
    assert articles.layout(b"<p>x</p>" + layout + b"<p>y</p>").endswith(b"<p>y</p>")


def test_a_publisher_name_is_not_a_unique_human_or_a_returning_executive():
    assert speakers.generic("编辑")
    assert speakers.generic("汽车之家")
    assert not speakers.generic("陈青")
    original = speakers.core.PUBLICATION
    with speakers.names():
        turns = speakers.core.discussion(
            [
                (0, 1, "编辑", "项目由谁审核？"),
                (1, 2, "陈青", "我审核。"),
                (2, 3, "编辑", "预算呢？"),
                (3, 4, "陈青", "由财务审批。"),
            ]
        )
    assert turns[0][0] != turns[2][0] and turns[1][0] == turns[3][0]
    assert speakers.core.PUBLICATION is original


def test_no_earnings_pages_and_no_duplicate_conference():
    cohort = load(inputs.SAMPLE)
    urls = panels.urls()
    observed = panels.archive()
    assert len(urls) == len(observed) == 246
    assert sum(len(k) == 64 for k in observed) == 222
    assert len(checks.verify()) == 10
    assert not any("cnstock.com" in url for url in urls)
    assert cohort["clusters"] == 28 and cohort["n"] == 29
    assert sum(n[1] for n in cohort["schedule"]) == 216
    assert not any(dense for _, _, _, dense, *_ in cohort["checks"])
    assert all(r[-1] for r in cohort["checks"])
    memberships = Counter(urls[k[0]].split("/")[2] for k in cohort["metadata"])
    assert len(memberships) == 9 and max(memberships.values()) <= 16
