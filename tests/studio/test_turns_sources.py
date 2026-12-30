"""Only use complete, independently delimited business statements as evidence."""

from urllib.parse import urlsplit

import pytest

from scripts.public_eval import turns_articles as pages
from scripts.public_eval import turns_panels
from scripts.public_eval import turns_speakers as roles
from tests.studio.test_round_sources import article


def test_new_articles_are_screened_before_study():
    links = turns_panels.urls()
    assert len(links) == 785
    assert len({urlsplit(u).hostname for u in links}) == 8
    for url in (
        "http://www.geekpark.net/news/600123",
        "https://www.infoq.cn/article/abc/../no",
        "https://www.infoq.cn/article/meeting?id=1",
        "https://www.leiphone.com.invalid/category/ai/abc67891.html",
    ):
        assert not turns_panels.ALLOW.fullmatch(url)


@pytest.mark.parametrize(
    "host,stamp,opening",
    [
        (
            "www.geekpark.net",
            '<span class="release-date">2025/10/26</span>',
            '<div id="article-body">',
        ),
        (
            "www.jiemian.com",
            '<p class="info-s"><span>2025/10/26 14:09</span></p>',
            '<div class="article-content">',
        ),
        (
            "www.infoq.cn",
            '<ul class="read-time" data-v-aaa><li>2025-10-26<!----></li></ul>',
            '<div class="ProseMirror">',
        ),
        (
            "www.leiphone.com",
            '<td class="time">\n2025-10-26 11:30</td>',
            '<div class="lph-article-comView">',
        ),
    ],
)
def test_publication_date_body_and_duplicate_mobile_copy(host, stamp, opening):
    body = opening + "<p>甲方：产品开发与会议复盘。</p></div>"
    item = stamp + body
    assert pages.extract(host, item) == ("2025-10-26", ["甲方：产品开发与会议复盘。"])
    assert pages.extract(host, body + stamp)[0] is None
    assert pages.extract(host, item.replace("2025", "2027"))[0] is None
    assert pages.extract(host, item + item.replace("开发", "维护"))[1] == []
    assert pages.extract(host, item.replace("</div>", ""))[1] == []
    if host == "www.jiemian.com":
        assert pages.extract(host, item * 2) == pages.extract(host, item)
        assert pages.extract(host, item + item.replace("2025", "2024"))[0] is None
    else:
        assert not pages.extract(host, item * 2)[1]


def conversation():
    return [x.replace("主持人", "主持人（刘星）") for x in article()]


def test_repeated_named_host_is_distinct_from_a_generic_publisher():
    loc, turns = next(roles.windows(conversation()))
    assert loc == [2, 5]
    assert [x[0] for x in turns] == ["发言人A", "发言人B", "发言人C", "发言人A"]
    assert not list(roles.windows(article()))
    assert not list(roles.windows(conversation()[:-1]))
    assert roles.identity("主持人（方简）") == "方简"
    assert not roles.identity("Q")


@pytest.mark.parametrize(
    "gap",
    [
        "<p>新公司打算怎么做？</p>",
        "<p><strong>下一段讨论的是境外客户。</strong></p>",
        '<p style="text-align:center">市场与品牌。</p>',
        "<p hidden>隐藏的文字。</p>",
        "<p>一个段落。<br>签名未确认。</p>",
        "<img>",
        "<aside>编者的话</aside>",
        "<h2>门店客流</h2>",
        "<div>报道整理。</div>",
    ],
)
def test_no_caption_or_new_question_is_attributed_to_the_last_speaker(gap):
    body = ["<p>" + x + "</p>" for x in conversation()]
    opening = '<div id="article-body">'

    def parse(s):
        return pages.extract("www.geekpark.net", opening + s + "</div>")[1]

    assert list(roles.windows(parse("".join(body))))
    body.insert(3, gap)
    assert not list(roles.windows(parse("".join(body))))


def test_rich_text_blocks_and_english_reporter_are_stable():
    source = (
        '<div id="article-body"><div class="ace-line ace-line"><b>甲方：</b>支持SQL。</div></div>'
    )
    assert pages.extract("www.geekpark.net", source)[1] == ["甲方：支持SQL。"]
    assert (
        roles.render([(2, 3, "Q", "SQL为什么慢？"), (3, 4, "常文", "这里可以用SQL。")])[0][1]
        == "SQL为什么慢？"
    )
    assert not roles.permitted("我们还没有上市。市场部门新负责人（方简）：下个问题。")
