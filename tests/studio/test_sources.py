import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from meeting_agent.storage import Store
from meeting_agent.studio.library import SCHEMA, ingest
from meeting_agent.studio.sources import ImportRequest, Intake, SourceError, normalize

ROOT = "/v1/studio"
BODY = {
    "title": "灰度上线",
    "parts": [
        {"format": "text", "content": " [09:00] 李明： 👋开始\r\n今天开会。\n"},
        {
            "format": "srt",
            "content": "1\r\n00:00:03,240 --> 00:00:05,020\r\n王欣：演示\r\n完毕\r\n",
        },
        {
            "format": "vtt",
            "content": "\ufeffWEBVTT\n\nid\n00:00.440 --> 00:01.250 line:90%\n<v 张三>好 &amp; <i>再见</i></v>",
        },
        {
            "format": "json",
            "content": json.dumps(
                {
                    "turns": [
                        {"text": "字幕第四段", "speaker": "林凡", "timestamp_start": 1},
                    ]
                }
            ),
        },
    ],
}


def test_preview_import_roundtrip_preserves_speaker_part_and_character_offsets(client):
    preview = client.post(ROOT + "/imports/preview", json=BODY).json()
    assert preview["speakers"] == {"李明": 1, "王欣": 1, "张三": 1, "林凡": 1}
    assert preview["timed"] == 3 and preview["segment_count"] == 5
    assert client.get(ROOT + "/library").json()["meetings"] == []
    payload = {**BODY, "preview_hash": preview["preview_hash"], "idempotency_key": "a"}
    assert client.post(ROOT + "/imports", json={**payload, "title": "另一场"}).status_code == 409
    result = client.post(ROOT + "/imports", json=payload).json()
    mid = result["meeting_id"]
    assert result["created"]
    assert client.post(ROOT + "/imports", json={**payload, "idempotency_key": "b"}).json() == {
        "created": False,
        "meeting_id": mid,
    }
    assert client.get("/v1/product/tasks").json() == []
    meeting = client.get("/v1/meetings/" + mid).json()
    assert meeting["meeting_date"] is None
    assert [
        meeting["transcript"][s["char_start"] : s["char_end"]] for s in meeting["segments"]
    ] == [
        " [09:00] 李明： 👋开始",
        "今天开会。",
        "王欣：演示 完毕",
        "张三：好 & 再见",
        "字幕第四段",
    ]
    assert [s["timestamp_start"] for s in meeting["segments"]] == [None, None, 3.24, 0.44, 1]
    catalog = client.get(ROOT + "/library").json()
    assert len(catalog["meetings"]) == 1 and "字幕第四段" not in str(catalog)
    assert catalog["version"] == client.get("/health").json()["version"] == client.app.version
    assert (
        client.get(ROOT + "/library", headers={"X-API-Key": "test-workspace-beta-key"}).json()[
            "meetings"
        ]
        == []
    )


@pytest.mark.parametrize(
    ("format_", "content"),
    [
        ("text", "\n"),
        ("text", "a\x00b"),
        ("srt", "1\n00:00:02,200 --> 00:00:00,180\nX"),
        ("srt", "1\n00:00:00,000 --> 00:00:01,100\nA\n2\n00:00:02,000 --> 00:00:04,000\nB"),
        ("vtt", "WEBVTT"),
        ("vtt", "NOTE note\n\ninvalid"),
        ("json", "[]"),
        ("json", '{"transcript":"missing", "token":"private"}'),
        ("json", '{"turns":[{"text":"x", "char_start":1}]}'),
        ("json", '{"turns":[]}'),
        ("json", '{"transcript":"good", "segments":[{"char_start":0,"char_end":8}]}'),
        ("json", '{"turns":[{"text":"a", "timestamp_end":NaN}]}'),
    ],
)
def test_no_partial_or_untrusted_inputs(format_, content):
    with pytest.raises(SourceError):
        normalize(Intake(parts=[BODY["parts"][0], {"format": format_, "content": content}]))


def test_errors_do_not_echo_transcript_and_keys_cannot_retarget(client):
    secret = "PRIVATE-MEETING"
    error = client.post(
        ROOT + "/imports/preview",
        json={
            "parts": [
                {"content": secret},
                {"format": "srt", "content": secret},
            ]
        },
    )
    assert error.status_code == 422 and error.json()["part"] == 2 and secret not in error.text
    body = {**BODY, "origin": {"provider": "my_provider", "external_id": "event:74"}}
    preview = client.post(ROOT + "/imports/preview", json=body).json()
    assert (
        client.post(
            ROOT + "/imports",
            json={**body, "preview_hash": preview["preview_hash"], "idempotency_key": "1"},
        ).status_code
        == 200
    )
    error = client.post(ROOT + "/imports/preview", json={**body, "title": secret})
    assert error.status_code == 409 and secret not in error.text
    assert (
        client.post(ROOT + "/imports/preview", json={**body, "project_id": "not-here"}).status_code
        == 404
    )
    assert len(client.get(ROOT + "/library").json()["meetings"]) == 1


def test_concurrent_intake_is_atomic_and_survives_restart(tmp_path):
    store = Store(tmp_path / "data.db")
    with store._connection() as db:
        db.executescript(SCHEMA)
    project = store.create_project("a", "sprint")
    data = Intake(**BODY, project_id=project["project_id"])
    digest = ingest(store, "a", data)["preview_hash"]

    def commit(i):
        request = ImportRequest(**data.model_dump(), preview_hash=digest, idempotency_key=str(i))
        return ingest(store, "a", request)

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(commit, range(10)))
    assert sum(v["created"] for v in results) == 1
    assert len({v["meeting_id"] for v in results}) == 1
    other = Store(store.path)
    assert len(other.get_project("a", project["project_id"])["meetings"]) == 1
    assert ingest(other, "a", data)["duplicate_id"] == results[0]["meeting_id"]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "陈铭 00:00:04\n我来整理文档。\n\n林悦 00:01:07\n明天再讨论。",
            [("陈铭", "我来整理文档。", 4), ("林悦", "明天再讨论。", 67)],
        ),
        ("王小明（00:02:10）：开始交流。", [("王小明", "开始交流。", 130)]),
        (
            "**Speaker 1** 00:01:10\n今天讨论计划。\n**Speaker 2** 00:02:15\n我来准备。",
            [("Speaker 1", "今天讨论计划。", 70), ("Speaker 2", "我来准备。", 135)],
        ),
        ("**林清：** 我来发公告。", [("林清", "我来发公告。", None)]),
        ("[09:30] 王安：本周三下午开会。", [("王安", "本周三下午开会。", None)]),
    ],
)
def test_platform_text_formats_preserve_offsets(content, expected):
    from meeting_agent.studio.transcript import document

    m, parts = normalize(Intake(parts=[{"content": content}]))
    doc = document(m.model_dump(mode="json"), parts, [])
    assert [(t["speaker"], t["text"], t["start"]) for t in doc["turns"]] == expected
    assert all(content[t["char_start"] : t["char_end"]] == t["quote"] for t in doc["turns"])
    assert m.transcript == content


def test_title_from_markdown_heading_and_no_invented_turn_for_empty_heading():
    assert (
        normalize(Intake(parts=[{"content": "# 测试回顾\n林悦：整理需求。"}]))[0].title
        == "测试回顾"
    )
    with pytest.raises(SourceError, match="no_speech"):
        normalize(Intake(parts=[{"content": "张青 00:00:03"}]))
