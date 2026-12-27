"""Every timeline citation is a current, specifically selected project occurrence."""

import pytest

from meeting_agent.studio.inquiry import recent_count
from tests.studio.test_followups import OTHER, PROD, assign, import_meeting
from tests.studio.test_inquiry import URL, ask, history


@pytest.fixture
def focus(client):
    return client.post(PROD + "/projects", json={"name": "跨会范围"}).json()["project_id"]


def timeline(client, project, **opts):
    return ask(client, project, focus="timeline", max_steps=1, **opts)


@pytest.mark.parametrize(
    ("goal", "window"),
    [
        ("查最近两次出现的依据", None),
        ("最近3次提到产品", None),
        ("只读最近两场会议", 2),
        ("只查上一次周会", 1),
        ("最近十二次例会", 12),
        ("查最早和最后一次", None),
    ],
)
def test_count_mentions_not_meetings(goal, window):
    assert recent_count(goal) == window


def test_bounded_search_skips_the_middle_and_dates_are_current(client, focus):
    for i in range(1, 16):
        import_meeting(client, focus, "组员：产品验证期间需要复盘。", f"2026-02-{i:02}", f"第{i}期")
    result = timeline(client, focus, subject="产品验证", goal="看最初和最近两次出现的依据")
    assert history(result) == ["timeline"]
    assert [r["edge"] for r in result["evidence"]] == ["latest", "earliest"]
    assert [r["meeting_date"] for r in result["evidence"]] == ["2026-02-15", "2026-02-01"]
    assert result["coverage"]["documents_read"] == 2
    assert result["coverage"]["timeline_complete"]
    assert not result["questions"] and not result["findings"]
    result = timeline(client, focus, subject="产品验证", goal="只查最近两场会议")
    assert result["evidence"][-1]["meeting_date"] == "2026-02-14"
    assert result["coverage"]["meetings"] == 2


def test_alias_matches_are_not_misrepresented_as_speech(client, focus):
    url = import_meeting(client, focus, "新人介绍：本条不能当作发言证明。", "2026-02-01", "第一次")
    result = timeline(client, focus, subject="新人介绍")
    (label,) = result["evidence"]
    assert label["kind"] == "label" and "不能当作" not in label["text"]
    assert label["speaker"] == "新人介绍"
    doc = client.get(url).json()
    assert (
        client.post(
            url + "/corrections",
            json={
                "source_revision": doc["source_revision"],
                "base_revision": 0,
                "kind": "speaker",
                "target": "t1",
                "value": "新成员分享",
                "idempotency_key": "edit",
            },
        ).status_code
        == 200
    )
    assert not timeline(client, focus, subject="新人介绍")["evidence"]
    (latest,) = timeline(client, focus, subject="新成员分享")["evidence"]
    assert latest["edited"] and latest["kind"] == "label"


def test_same_day_does_not_claim_an_order(client, focus):
    import_meeting(client, focus, "叶秋：检查字体字号。", "2026-02-02", "当日甲")
    import_meeting(client, focus, "甘雨：检查字体配色。", "2026-02-02", "当日乙")
    (row,) = timeline(client, focus, subject="检查字体")["evidence"]
    assert "edge" not in row


def test_project_meeting_and_task_scope_enforced(client, focus):
    tid = assign(client, focus)
    first = import_meeting(client, focus, "李秋：联系制作团队。", "2026-04-01", "产品评审")
    import_meeting(client, focus, "李秋：联系制作团队确认交付。", "2026-04-08", "下周")
    scoped = timeline(client, focus, subject="联系制作团队", meeting_ids=[first.split("/")[-1]])
    assert len(scoped["evidence"]) == 1 and not scoped["findings"]
    assert timeline(client, focus, subject="联系制作团队", task_id=tid)["state"] == "clarify"
    assert (
        client.post(
            URL, json={"project_id": focus, "focus": "timeline", "subject": "团队"}, headers=OTHER
        ).status_code
        == 404
    )
    assert timeline(client, focus, subject="无关项目代号")["state"] == "clarify"


def test_partial_probe_never_claims_complete_coverage(client, focus, monkeypatch):
    from meeting_agent.studio import inquiry_sources

    import_meeting(client, focus, "主持：预算修正。", "2026-03-01", "早期")
    import_meeting(client, focus, "主持：再次讨论预算修正。", "2026-03-05", "后期")
    monkeypatch.setattr(inquiry_sources, "MAX_READS", 1)
    data = timeline(client, focus, subject="预算修正")
    assert data["state"] == "partial" and not data["coverage"]["timeline_complete"]
    assert data["coverage"]["limits"] == ["documents"]


def test_two_steps_allow_a_cited_link_across_the_recent_boundary(client, focus):
    original = "https://github.com/example/project/issues/9"
    neighbor = "https://github.com/example/service/pull/20"
    import_meeting(client, focus, "议题 " + original + " 与 " + neighbor, "2026-01-01", "早期")
    for i in range(2, 15):
        import_meeting(client, focus, f"成员：第{i}轮测试反馈。", f"2026-01-{i:02}", str(i))
    import_meeting(client, focus, "回顾 " + neighbor, "2026-01-15", "新会议")
    partial = ask(client, focus, goal="追查关联工单", subject="example/project#9", max_steps=1)
    assert partial["state"] == "partial" and not partial["related"]
    done = ask(client, focus, goal="追查关联工单", subject="example/project#9", max_steps=2)
    assert history(done) == ["project_issue", "follow_link"]
    assert done["state"] == "ready"
    (linked,) = done["related"]
    assert neighbor in linked["via"]["text"] and original in linked["via"]["text"]
    assert linked["evidence"][0]["meeting_date"] == "2026-01-15"
    assert done["coverage"]["documents_read"] == 2


def test_separate_speaker_field_survives_a_topic_prefilter_without_exposing_text(client, focus):
    import json

    packet = {
        "project_id": focus,
        "title": "导入的录音",
        "meeting_date": "2026-01-10",
        "parts": [
            {
                "format": "json",
                "content": json.dumps(
                    {
                        "turns": [
                            {"speaker": "编辑甲", "text": "这次只做排班演练。"},
                            {"speaker": "现场协调组", "text": "这一段不会作为仅命中标签的证据。"},
                        ]
                    },
                    ensure_ascii=False,
                ),
            }
        ],
    }
    h = client.post("/v1/studio/imports/preview", json=packet).json()["preview_hash"]
    saved = client.post(
        "/v1/studio/imports", json={**packet, "preview_hash": h, "idempotency_key": "speaker-json"}
    ).json()
    data = timeline(client, focus, subject="现场协调组")
    assert len(data["evidence"]) == 1
    row = data["evidence"][0]
    assert row["kind"] == "label" and row["ref"] == "t2" and row["speaker"] == "现场协调组"
    assert row["meeting_id"] == saved["meeting_id"]
    assert "不会作为" not in json.dumps(data, ensure_ascii=False)
    assert data["coverage"]["documents_read"] == 1
    assert not timeline(client, focus, subject="char_start")["evidence"]
    second = import_meeting(client, focus, "组长：联系现场协调组。", "2026-01-16", "新录音")
    subject = "现场协调组"
    combined = timeline(client, focus, subject=subject)
    assert [r["kind"] for r in combined["evidence"]] == ["mention", "label"]
    only = timeline(client, focus, subject=subject, meeting_ids=[second.split("/")[-1]])
    assert len(only["evidence"]) == 1 and only["evidence"][0]["kind"] == "mention"


def test_cannot_certify_first_date_when_older_meetings_were_outside_budget(
    client, focus, monkeypatch
):
    from meeting_agent.studio import inquiry_sources

    for day in ("01", "02", "03"):
        import_meeting(client, focus, "主讲：仓库改造签收。", "2026-02-" + day, day)
    monkeypatch.setattr(inquiry_sources, "MAX_MEETINGS", 2)
    for method in ("locate", "timeline", "investigate"):
        result = ask(client, focus, focus=method, subject="仓库改造", goal="看最早一次记录")
        assert result["state"] == "partial" and "scope" in result["coverage"]["limits"]
        assert result["evidence"] and all("edge" not in r for r in result["evidence"])


def test_metadata_respects_probe_budget_and_cannot_assert_a_complete_absence(
    client, focus, monkeypatch
):
    from meeting_agent.studio import inquiry_sources

    data = {
        "title": "转写",
        "meeting_date": "2026-03-02",
        "project_id": focus,
        "parts": [
            {"format": "json", "content": '{"turns":[{"speaker":"甲组负责人","text":"收到。"}]}'}
        ],
    }
    h = client.post("/v1/studio/imports/preview", json=data).json()["preview_hash"]
    client.post("/v1/studio/imports", json={**data, "preview_hash": h, "idempotency_key": "budget"})
    monkeypatch.setattr(inquiry_sources, "MAX_PROBE", 8)
    result = timeline(client, focus, subject="甲组负责人")
    assert result["state"] == "partial" and result["coverage"]["limits"] == ["index"]
    assert not result["coverage"]["timeline_complete"]
    assert result["coverage"]["prefilter_characters"] <= 8 and not result["evidence"]
