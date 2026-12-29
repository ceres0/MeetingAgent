"""Synthetic boundaries and aligned prompts for multicompany discussions."""

import pytest

from scripts.public_eval import round_inputs as inputs
from scripts.public_eval import round_panels as pages
from scripts.public_eval import round_speakers as speakers
from scripts.public_eval import round_wire


def article():
    return [
        "本次圆桌邀请青枝公司总经理任文、蓝帆公司董事朱美讨论出海计划。",
        "主持人：在供应链和物流成本上升的情况下，企业如何同时保证交付时间与服务质量？",
        "任文：我们的团队会先做部分市场的试点，收集客户意见，还会评估和当地企业合作的效果。",
        "朱美：公司主要负责物流和交付，采购和验收一直由客户进行，售后服务则由代理商负责。",
        "主持人：如果客户对交期还有疑虑，供应链上的其他企业可以怎么做？",
        "任文：这个还没有明确方案，需要同合作伙伴沟通。",
    ]


def test_registry_and_all_previous_documents_are_disjoint():
    urls = pages.urls()
    assert len(urls) == 900
    assert len({speakers.urlsplit(url).hostname for url in urls}) == 5
    for bad in [
        "https://www.tmtpost.com.invalid/122.html",
        "http://news.pedaily.cn/202411/872312.shtml",
        "https://auto.gasgoo.com/news/202312/../z.shtml",
        "https://www.cyzone.cn/article/112.html?token=x",
    ]:
        assert not pages.ALLOW.fullmatch(bad)


@pytest.mark.parametrize(
    "host,opening,tag",
    [
        ("news.pedaily.cn", '<div id="news-content">', "div"),
        ("m.21jingji.com", '<div class="main_content">', "div"),
        ("www.tmtpost.com", "<article>", "article"),
        ("www.cyzone.cn", '<div class="other g-art-content">', "div"),
        ("auto.gasgoo.com", '<div id="ArticleContent">', "div"),
    ],
)
def test_only_paired_visible_paragraphs(host, opening, tag):
    block = opening + "<p>甲<strong>说</strong>：需求&amp;计划。</p></" + tag + ">"
    assert speakers.paragraphs(host, "<p>边栏文案</p>" + block) == ["甲说：需求&计划。"]
    assert speakers.paragraphs(host, block * 2) == []
    assert speakers.paragraphs(host, block.split("</p>")[0]) == []


def test_source_date_must_precede_body_and_match_url_when_possible():
    url = "https://m.21jingji.com/article/20230521/herald/abc213.html"
    meta = '<div class="newsDate">2023-05-21 14:19</div>'
    body = '<div class="main_content"><p>讨论市场。</p></div>'
    assert speakers.parse(url, (meta + body).encode())[0] == "2023-05-21"
    assert speakers.parse(url.replace("20230521", "20230511"), (meta + body).encode())[0] is None
    assert speakers.parse(url, (body + meta).encode())[0] is None
    assert speakers.published("www.tmtpost.com", '<p class="time">2026.12.31 00:01</p>') is None


def test_explicit_ends_and_multiple_named_parties():
    only = list(speakers.windows(article()))
    assert len(only) == 1
    where, row = only[0]
    assert where == [2, 5]
    assert [t[0] for t in row] == ["发言人A", "发言人B", "发言人C", "发言人A"]
    assert list(speakers.windows(article()[:-1])) == []
    assert inputs.overlap({"a", "b", "c"}, [{"b", "c", "d"}])
    assert not inputs.overlap({"a", "b"}, [{"b", "c"}])


@pytest.mark.parametrize(
    "other",
    [
        "Alpha.Research分析师李星(LiXing)：有没有新的订单？",
        "技术路线与目标",
        speakers.base.BREAK,
        "记者：新的客户是谁？",
    ],
)
def test_ambiguous_interposition_is_never_absorbed_into_the_preceding_response(other):
    cases = article()
    cases.insert(3, other)
    for _, row in speakers.windows(cases):
        assert all(other not in text for _, text in row)
        assert len(row) <= 4 or other.startswith("记者")


def test_ambiguous_name_and_embedded_analyst_raise_boundaries():
    assert not speakers.ambiguous(["主持人", "柳青", "主持人", "柳青"])
    assert speakers.ambiguous({"主持人", "柳总", "柳天明"})
    assert not speakers.permitted("我们已完成筛选。投资机构分析师李星(LiXing)：还有多少？")
    assert speakers.permitted("我们的项目目前有两个主要方向：保留现有方案和拓展新渠道。")
    assert not speakers.permitted("内容中断")


def test_wrong_reference_can_be_a_different_turn_from_the_same_person():
    sample = next(speakers.windows(article()))[1]
    sample[0][1] = "海外市场的合作方案正在征求意见，尚未定稿。"
    sample[3][1] = "首批样件将送往工厂检查，暂时不安排量产。"
    good, bad = round_wire.citation(["test", sample])
    assert good[:2] == ("citation", 0) and bad[:2] == ("citation", 1)
    g, b = good[2], bad[2]
    assert g["claim"] == b["claim"] and g["refs"] != b["refs"] and g["key"] != b["key"]
    assert {g["refs"][0], b["refs"][0]} == {1, 4}
    assert sample[g["refs"][0] - 1][1] in g["claim"]
    assert sample[b["refs"][0] - 1][1] not in b["claim"]
