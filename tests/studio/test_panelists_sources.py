"""Source-only checks for a future cohort. No response generation or network."""

from collections import Counter
from urllib.parse import urlsplit

import pytest

from scripts.public_eval import (
    panelists_articles as articles,
)
from scripts.public_eval import (
    panelists_boundaries as bounds,
)
from scripts.public_eval import (
    panelists_inputs as src,
)
from scripts.public_eval import (
    panelists_panels as pages,
)
from scripts.public_eval.enterprise_archive import load, sha


def test_separate_activity_windows_not_shuffled_utterances():
    sample = load(src.SAMPLE)
    assert len(pages.urls()) == len(pages.archive()) == 366
    assert Counter(s if len(s) != 64 else "html" for s in pages.archive()) == dict(
        html=213, policy=151, http=1, missing=1
    )
    assert sample["n"] == 19 and sample["clusters"] == 17
    assert sum(k[1] for k in sample["schedule"]) == 131
    assert sum(k[4] for k in sample["metadata"]) == 19643
    assert sample["sources"]["panel"]["three_speakers"] == 10
    assert sample["sources"]["panel"]["without_digits"] == 5
    assert len(bounds.verify()) == 7
    hosts = Counter(urlsplit(pages.urls()[k]).hostname for k, *_ in sample["metadata"])
    assert len(hosts) == 11 and max(hosts.values()) <= 15
    assert all(
        key == "policy"
        for k, key in zip(pages.urls(), pages.archive(), strict=True)
        if urlsplit(k).hostname == "www.36kr.com"
    )


@pytest.mark.parametrize(
    "page", ["正在进行安全检测", "请完成安全验证", "当前访问受限", "Just a moment..."]
)
def test_access_screen_stops_the_entire_site(tmp_path, page):
    body = page.encode()
    digest = sha(body)
    target = tmp_path / (digest + ".html")
    target.write_bytes(body)
    retrieve = pages.limited(lambda *_: (digest, False), tmp_path)
    assert retrieve() == ("policy", True)
    assert not articles.parse("https://example.com/", body)
    target.write_bytes(b"changed")
    with pytest.raises(ValueError):
        retrieve()


def test_layout_strips_only_standalone_labels_followed_by_a_signed_turn():
    label = "<p><strong><span>回答</span></strong></p>"
    line = "<p><strong><span>江河：</span></strong>下周再看。</p>"
    assert articles.clean_layout(label + line).strip() == line
    for gap in ("<h3>下一题</h3>", "<p>还有顾虑</p>", '<img src="x">'):
        assert articles.clean_layout(label + gap + line) == label + gap + line
    assert articles.clean_layout("回答问题请举手。") == "回答问题请举手。"


def test_repeated_named_moderator_does_not_replace_a_respondent():
    with pytest.raises(ValueError):
        bounds.returning([1, 2, 1, 4], [[2, 9], [4, 3]], [2, 4])
    bounds.returning([1, 2, 1, 4, 2], [[2, 9], [4, 3]], [2, 4, 5])
