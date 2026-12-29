"""Source boundaries, title evidence and reproducible overlap handling."""

import pytest

from scripts.public_eval import anchor_inputs, anchor_panels
from scripts.public_eval import anchor_speakers as speakers


def body():
    return [
        "这次讨论的参与者为某公司总经理甲乙、采购总监丙丁与渠道负责人戊己。",
        "甲乙：我们要推进本轮供应链调整，已经完成了财务和技术评估，想请两位介绍各自的采购意见。",
        "丙丁：现在用户认为本地服务太慢。",
        "我希望先落实售后响应时限，再和客户谈交付。",
        "戊己：如果要在这个月按计划签约，前提是定好各方的分工和验收标准。",
        "甲乙：我需要把这些变动带回经营团队讨论，目前不能确认下个月的安排。",
        "丙丁：好。",
        "新闻编辑：这是页脚。",
    ]


def package(lines):
    return (
        '<!DOCTYPE html><html><p>外面的标题</p><div id="artibody">'
        + "".join("<p>" + v + "</p>" for v in lines)
        + "</div></html>"
    )


def test_whole_speech_only_with_repeated_explicit_author_and_no_extraneous_text():
    material = body()
    rows = speakers.paragraphs(package(material))
    assert rows == material
    cases = list(speakers.windows(rows))
    assert len(cases) == 1
    pos, turns = cases[0]
    assert pos == [2, 6] and [s for s, _ in turns] == ["发言人A", "发言人B", "发言人C", "发言人A"]
    assert turns[1][1].endswith(material[3])
    assert all("外面的标题" not in v and "新闻编辑" not in v for s, v in turns)


def test_no_panel_without_an_affiliated_participant_or_if_a_boundary_is_ambiguous():
    content = body()
    assert not list(speakers.windows(content[1:]))
    for value in ("来源：未署名。", "<script>unknown()</script>", "超长" * 220 + "。"):
        copy = content[:]
        copy[3] = value
        assert not list(speakers.windows(speakers.paragraphs(package(copy))))
    assert speakers.paragraphs(package(content) + package(content)) == []


def test_outside_unrelated_material_is_not_accepted_as_a_speaker():
    assert not speakers.permitted("邮件请发到 team@example.test。")
    assert not speakers.permitted("原文\x00无法核对。")
    assert speakers.paragraphs("<div id='other'><p>甲方：合作继续。</p></div>") == []


def test_related_dialogues_are_resampled_as_one_group():
    examples = [(None, None, s) for s in ({"甲"}, {"乙"}, {"甲", "乙"}, set(), {"甲"}, {"丙"})]
    assert anchor_inputs.groups(examples) == [1, 1, 1, 2, 1, 3]
    assert anchor_inputs.publication("https://example.test/news/202401/11I1.shtml") == "2024-01-11"
    assert anchor_inputs.publication("https://example.test/news/202413/10I1.shtml") is None


def test_unlisted_urls_and_redirect_paths_do_not_get_registered():
    assert len(anchor_panels.urls()) == 160
    assert not anchor_panels.ALLOW.fullmatch("https://auto.gasgoo.com.invalid/news/a.html")
    assert not anchor_panels.ALLOW.fullmatch("https://auto.gasgoo.com/news/../a.html")


@pytest.mark.parametrize(
    ("status", "body", "allowed"),
    [
        (200, "", True),
        (200, "User-agent: *\nDisallow: /", False),
        (404, "", True),
        (403, "", False),
        (503, "", False),
    ],
)
def test_unreachable_or_forbidden_never_requests_transcript(status, body, allowed):
    import httpx

    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(status, text=body))
    ) as client:
        rule = anchor_panels.robots(client, "example.test")
        permitted = rule is None or (
            rule is not False
            and rule.can_fetch("MeetingStudioEvaluation", "https://example.test/p")
        )
        assert permitted is allowed
