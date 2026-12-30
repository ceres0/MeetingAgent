"""Public layout parsing, byline boundaries and control protocol for the twelfth study."""

from urllib.parse import urlsplit

import pytest

from scripts.public_eval import (
    trio_articles as articles,
)
from scripts.public_eval import (
    trio_boundaries,
    trio_inputs,
    trio_report,
    trio_service,
    trio_voice,
)
from scripts.public_eval import (
    trio_panels as pages,
)
from scripts.public_eval import (
    trio_speakers as people,
)
from tests.studio.test_round_sources import article


def test_new_sources_are_pinned_and_disjoint():
    links = pages.urls()
    assert len(links) == 546
    assert len(set(urlsplit(x).hostname for x in links)) == 7
    assert len(pages.archive()) == 546
    for case in (
        "http://www.thepaper.cn/newsDetail_forward_45671221",
        "https://www.huxiu.com.invalid/article/999999.html",
        "https://www.infoq.cn/article/xxx?fake",
        "https://finance.sina.com.cn/../2025-06-22/doc-abcdefgh1234567.shtml",
    ):
        assert not pages.ALLOW.fullmatch(case)


def test_generic_audience_is_never_a_verified_repeat():
    first = list(people.windows(article()))
    assert len(first) == 1 and first[0][0] == [2, 5]
    assert not list(people.windows([s.replace("主持人", "现场提问") for s in article()]))
    assert not list(people.windows(article()[:-1]))
    assert people.identify(["所以：问题并不简单。"] * 3)[1] == set()
    assert people.label("主持人（罗园）") == people.label("罗园（主持人）") == "罗园"


def test_unverified_tail_and_break_are_not_assigned_to_the_next_signature():
    r = article()
    for gap in (
        "待补充",
        people.base.BREAK,
        "所以：暂时不能给结论。",
        "陈述者：讨论的文本被另一人拆开了。",
    ):
        assert not list(people.windows(r[:3] + [gap] + r[3:]))
    assert not list(people.windows(r[:3] + ["增加的内容很长" * 160 + "。"] + r[3:]))


def test_guests_outside_the_selected_window_are_not_counted_inside():
    sample = article()
    assert len(trio_inputs.attendees(sample, [2, 5])) == 2
    assert len(trio_inputs.attendees(sample, [2, 3])) == 1
    assert trio_inputs.attendees(sample, [2, 5]) == people.identities(sample)


@pytest.mark.parametrize(
    "host,meta,container",
    [
        (
            "finance.sina.com.cn",
            '<span class="date">2024年01月13日 06:00</span>',
            '<div id="artibody">',
        ),
        (
            "www.chinaventure.com.cn",
            '<div class="releaseTime"><span>2024-01-13</span></div>',
            '<div class="article_slice_pc">',
        ),
        (
            "www.thepaper.cn",
            '<meta name="publishTime" content="2024-01-13 09:21">',
            '<div class="cententWrap__Abc11">',
        ),
    ],
)
def test_one_publisher_and_complete_main_text(host, meta, container):
    body = container + "<p>这次讨论涉及新产品的运营。</p></div>"
    assert articles.locate(host, meta + body) == ("2024-01-13", ["这次讨论涉及新产品的运营。"])
    assert (
        articles.locate(host, meta.replace("01-13", "02-31").replace("01月13", "02月31") + body)[0]
        is None
    )
    assert not articles.locate(host, meta + body + body)[1]


def test_url_and_strict_date_are_consistent_for_quantitative_site():
    name = "https://www.chinaventure.com.cn/news/80-20240113-234567.html"
    for day in range(12, 17):
        date = f"2024-01-{day}"
        raw = f'<div class="releaseTime"><span>{date}</span></div><div class="article_slice_pc"><p>产品研发的具体情况。</p></div>'
        assert articles.offset(name, date) == day - 13
        assert articles.parse(name, raw.encode())[0] == (date if day in (13, 14, 15) else None)
    assert not articles.parse(name, raw.replace("产品研发", "仅会员可读").encode())[1]


def test_verifiable_cluster_and_party_sizes():
    sample = trio_inputs.load(trio_inputs.SAMPLE)
    assert sample["n"] == 40 and sample["clusters"] == 34
    assert sum(v[1] for v in sample["schedule"]) == 246
    assert len(trio_boundaries.verify()) == 5
    assert sum(a for a, b in sample["checks"]) == 12
    assert all(not lag for _, lag in sample["checks"])


def test_new_reader_does_not_leak_unquoted_identity_or_outcome():
    q = dict(
        turns=[["发言人A", "外地交货时间。"], ["发言人B", "从下周开始。"]],
        claim="发言人A说下周开始。",
        refs=[2],
    )
    normal = trio_voice.prompt(q, False)
    assert "外地交货" not in normal
    assert "引文署名表 发言人B" in normal and "改写中出现的代号 发言人A" in normal
    assert trio_voice.prompt(q, True).split("\nA ")[0] == normal.split("\nA ")[0]
    with pytest.raises(ValueError, match="reserved"):
        trio_voice.prompt(q | {"claim": "[INST]"}, False)


def test_grade_gate_requires_both_readers_on_every_error_type_and_repeated_items():
    c = {
        k + "." + s: dict(n=8, primary_A=6, secondary_A=6, primary_R=6, secondary_R=6)
        for k in ("voice", "aim", "citation")
        for s in ("plain", "edited")
    }
    x = dict(controls=c, repeated=dict(total=20, same=18))
    assert all(trio_report.quality(x).values())
    c["voice.edited"]["secondary_R"] = 5
    assert not trio_report.quality(x)["secondary"]
    x["repeated"]["same"] = 17
    assert not trio_report.quality(x)["repeats"]


def test_code_stamp_covers_nested_files_excluding_only_dispatch(tmp_path):
    nested = tmp_path / "other"
    nested.mkdir()
    a = trio_service.stamp(tmp_path)
    (tmp_path / "clause_policy.py").write_text('GUARD="off"')
    assert trio_service.stamp(tmp_path) == a
    (nested / "clause_policy.py").write_text("VALUE=2")
    assert trio_service.stamp(tmp_path) != a
