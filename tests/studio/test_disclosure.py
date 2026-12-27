"""No live network. Compare actual model payload objects with the reviewed material."""

import json

import pytest
from pydantic import ValidationError

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.intelligence import ToolRequest, generate, prepare
from meeting_agent.studio.masking import DisclosureMask

SENSITIVE = ("江欣", "林可", "ANCHOR-23", "example.test", "138-0012-3456", "real-internal", "www.")


class Capture:
    provider = "NoNetwork"
    endpoint = "local"
    available = True
    models = ["test"]

    def __init__(self, tool):
        self.tool = tool
        self.requests = []

    def complete(self, model, policy, data, limit):
        self.requests.append(data)
        assert not any(k in json.dumps(data, ensure_ascii=False) for k in SENSITIVE)
        ref, alias, _ = data["turns"][0]
        if self.tool == "ask":
            return {"items": [{"text": alias + "负责交付。", "refs": [ref]}]}, 55
        if self.tool == "verify":
            return {
                "lines": [
                    {
                        "id": i,
                        "kind": "conflict",
                        "reason": "核对" + alias,
                        "refs": [ref],
                        "suggestion": alias + "负责交付。",
                    }
                    for i, _ in data["claims"]
                ]
            }, 100
        return {
            "summary": [{"text": alias + "说明了进度。", "refs": [ref]}],
            "actions": [{"text": "交付报告", "owner": alias, "refs": [ref]}],
            "decisions": [],
            "risks": [],
            "questions": [],
            "proposals": [],
            "changes": [],
        }, 90


def sample(size=3):
    return {
        "source_revision": "a" * 64,
        "content_revision": 0,
        "revision": 0,
        "meeting_id": "local",
        "meeting_date": "2025-11-22",
        "meeting_timezone": "Asia/Shanghai",
        "turns": [
            {
                "id": f"t{i}",
                "text": "江欣负责交付报告，ANCHOR-23。联系林可，test@example.test，138-0012-3456。https://real-internal.example.test/a?user=42",
                "speaker": "江欣",
                "original_speaker": "林可",
                "part": 0,
            }
            for i in range(1, size + 1)
        ],
    }


def request(tool, **opts):
    return ToolRequest(
        model="test",
        tool=tool,
        base_revision=0,
        source_revision="a" * 64,
        mask_sensitive=True,
        private_terms=["ANCHOR-23"],
        **opts,
    )


@pytest.mark.parametrize("kind", ["ask", "verify", "minutes"])
def test_reviewed_material_is_used_in_each_request_and_aliases_restore_locally(kind):
    doc = sample(470 if kind == "minutes" else 3)
    gw = Capture(kind)
    extras = {}
    if kind == "ask":
        extras["question"] = "江欣是 ANCHOR-23 的负责人吗？请回复 test@example.test"
    if kind == "verify":
        extras["draft"] = "# 复核\n" + "\n".join(f"{i}. 江欣负责 ANCHOR-23。" for i in range(18))
    req = request(kind, **extras)
    plan = prepare(doc, req, gw, "a")
    shown = plan.preview["disclosure"]
    assert "〔成员A〕" in shown["turns"][0][2]
    assert "〔已遮盖〕" in shown["turns"][0][2]
    assert not any(s in json.dumps(shown, ensure_ascii=False) for s in SENSITIVE)
    assert gw.requests == []
    result = generate(gw, doc, req, plan, lambda i: None)
    assert result["mask_sensitive"] and len(gw.requests) == plan.preview["max_requests"]
    assert all(row in shown["turns"] for call in gw.requests for row in call["turns"])
    if kind == "ask":
        assert gw.requests[0]["question"] == shown["question"]
        assert result["items"][0]["text"].startswith("江欣")
    elif kind == "verify":
        assert len(gw.requests) == 2
        assert [x for r in gw.requests for x in r["claims"]] == shown["claims"]
        assert all(
            req.draft[r["start"] : r["end"]] == r["text"] and "江欣" in r["suggestion"]
            for r in result["lines"]
        )
    else:
        assert len(gw.requests) >= 3
        assert "江欣" in result["summary"][0]["text"] and result["actions"][0]["owner"] == "江欣"
    assert doc["turns"][0]["speaker"] == "江欣" and "ANCHOR-23" in doc["turns"][0]["text"]


def test_mask_is_bound_to_exact_consent_and_rejects_stale_preview(client):
    path = "/v1/studio/meetings/sample"
    doc = client.get(path).json()
    client.app.state.studio.gateway = gw = Capture("ask")
    req = {
        "tool": "ask",
        "model": "test",
        "question": "林悦知道试点吗？",
        "mask_sensitive": True,
        "private_terms": ["试点"],
        "source_revision": doc["source_revision"],
        "base_revision": doc["revision"],
    }
    plan = client.post(path + "/assist/preview", json=req).json()
    assert "林悦" not in json.dumps(plan["disclosure"], ensure_ascii=False)
    execute = {
        **req,
        "preview_hash": plan["preview_hash"],
        "request_key": "preview",
        "allow_cloud": True,
    }
    for mismatch in [
        {"condense": True},
        {"mask_sensitive": False, "private_terms": []},
        {"private_terms": []},
        {"private_terms": ["试用"]},
    ]:
        assert client.post(path + "/assist", json={**execute, **mismatch}).status_code == 409
    assert not gw.requests and not client.get(path).json()["recent_jobs"]
    for values in [
        {"mask_sensitive": "1"},
        {"private_terms": ["X"]},
        {"private_terms": ["test"] * 25},
    ]:
        assert client.post(path + "/assist/preview", json={**req, **values}).status_code == 422


def test_overlapping_labels_contact_data_and_code_collisions():
    turns = [
        {"speaker": n, "text": "〔成员A〕"}
        for n in ["Ann", "Ann Li", "陈安", "陈安安", "test@example.test"]
    ]
    guard = DisclosureMask(turns, "", "", ["Private-Name", "项目春风"])
    result = guard.text(
        "Annual report 由陈安安和陈安签字，ANN LI 联系 Ann，private-name、项目春风 [www.example.test]。"
    )
    assert result.startswith("Annual report") and "Ann " not in result
    assert "项目春风" not in result and "private-name" not in result
    assert "陈" not in result and "〔成员A〕" not in result
    assert len(set(guard.labels.values())) == 5 and "〔成员A〕" not in guard.reverse
    assert guard.labels["test@example.test"] not in guard.reverse
    assert guard.text("user@example.test 138 0012 3456") == "〔邮箱〕 〔手机〕"


def test_an_alias_cannot_be_restored_from_another_utterance_or_prompt():
    turns = [
        {"id": "t1", "speaker": "林可", "text": "会后交付。"},
        {"id": "t2", "speaker": "江欣", "text": "已记录。"},
    ]
    guard = DisclosureMask(turns, "江欣", "", [])
    shown = {t["id"]: guard.turn(t) for t in turns}
    bad = {"text": guard.labels["江欣"] + "负责", "refs": ["t1"]}
    with pytest.raises(AgentError, match="invalid_citation"):
        guard.restore_item(bad, shown)
    claim = {"owner": guard.labels["江欣"], "text": "交付", "refs": ["t1"]}
    guard.restore_item(claim, shown)
    assert claim["owner"] is None
    with pytest.raises(ValidationError):
        ToolRequest.model_validate(dict(request("minutes").model_dump(), mask_sensitive=1))


def test_protected_values_cannot_leak_across_artificial_display_boundaries():
    chunks = [
        "请联系 test@exam",
        "ple.test，资料在 https://example.",
        "test/private/file 和项目小",
        "木屋。",
    ]
    turns = []
    cursor = 0
    for i, text in enumerate(chunks, 1):
        turns.append(
            {
                "id": f"t{i}",
                "speaker": "Alex",
                "quote": text,
                "text": text,
                "char_start": cursor,
                "char_end": cursor + len(text),
                "part": 0,
            }
        )
        cursor += len(text)
    guard = DisclosureMask(turns, "", "", ["项目小木屋"])
    masked = list(guard.rows(turns))
    assert [t["id"] for t in masked] == ["t1", "t2", "t3", "t4"]
    assert [t["text"] for t in masked] == [
        "请联系 〔邮箱〕",
        "〔邮箱〕，资料在 〔链接〕",
        "〔链接〕 和〔已遮盖〕",
        "〔已遮盖〕。",
    ]
    assert (
        DisclosureMask([], "", "", ["蓝鲸计划", "计划备案"]).text("发布蓝鲸计划备案。")
        == "发布〔已遮盖〕。"
    )


def test_placeholder_respects_file_breaks_and_a_trailing_link_prefix():
    guard = DisclosureMask([], "", "", ["ABCD"])
    turns = [
        {"id": "t1", "text": "AB", "char_start": 0, "char_end": 2, "part": 0},
        {"id": "t2", "text": "CD", "char_start": 2, "char_end": 4, "part": 1},
    ]
    assert [r["text"] for r in guard.rows(turns)] == ["AB", "CD"]
    assert guard.text("地址 www. ") == "地址 〔链接〕 "


@pytest.mark.parametrize("fmt", ["text", "json", "vtt", "markdown", "calendar"])
def test_masked_export_keeps_source_ids_without_original_names_or_project_terms(fmt):
    from meeting_agent.studio.actions import Selection
    from meeting_agent.studio.exports import Export, export_document
    from meeting_agent.studio.sources import Intake, normalize
    from meeting_agent.studio.transcript import document

    rows = [
        {
            "speaker": "林可",
            "text": "江欣负责修订项目甲的进度表。另请 @Lake-Pine 核对。",
            "topic": "项目甲计划 @ArchiveTeam",
            "timestamp_start": 1,
            "timestamp_end": 15,
        },
        {
            "speaker": "江欣",
            "text": "联系人 test@example.test，文件在 https://example.test/p。Lake-Pine 已阅。",
            "topic": "项目甲进展",
            "timestamp_start": 16,
            "timestamp_end": 22,
        },
    ]
    packet = {
        "title": "项目甲 内部记录",
        "parts": [{"format": "json", "content": json.dumps({"turns": rows}, ensure_ascii=False)}],
    }
    meeting, parts = normalize(Intake.model_validate(packet))
    doc = document({**meeting.model_dump(mode="json"), "source_revision": "b" * 64}, parts, [])
    doc["memo"] = "项目甲 评审人林可，电话 13800123456。另找 @localreview。"
    tasks = [
        {
            "task_id": "t-1",
            "title": "项目甲回顾 @CalendarDesk",
            "owner": "陆亭",
            "meeting_title": "项目甲 内部记录",
            "status": "open",
            "due_date": "2026-12-28",
            "version": 2,
        }
    ]
    opts = Export(
        format=fmt,
        mask_sensitive=True,
        private_terms=["项目甲"],
        redact_contacts=True,
        include_memo=True,
        include_evidence=True,
        include_chapters=True,
        source_revision="b" * 64,
        base_revision=0,
    )
    safe = export_document(doc, None, tasks, opts)
    raw = safe["content"]
    assert not any(
        token in raw
        for token in (
            "项目甲",
            "内部记录",
            "林可",
            "江欣",
            "陆亭",
            "13800123456",
            "example.test",
            "https://",
        )
    )
    assert not any(
        v in raw.casefold() for v in ("lake-pine", "archiveteam", "calendardesk", "localreview")
    )
    assert "〔成员" in raw
    if fmt == "json":
        data = json.loads(raw)
        assert data["title"] == "会议遮盖副本" and data["turns"][1]["timestamp_start"] == 16
        assert data["turns"][1]["speaker"] in data["turns"][0]["text"]
        with pytest.raises(ValidationError):
            Selection(title="复核", refs=["t2"], owner=data["turns"][1]["speaker"])
    if fmt == "markdown":
        assert "t1" in raw and "t2" in raw and "个人笔记" in raw
    assert doc["turns"][1]["speaker"] == "江欣" and tasks[0]["owner"] == "陆亭"
    assert "林可" in doc["memo"]


def test_terms_with_masking_off_fail_closed_without_echoing_user_content(client):
    url = "/v1/studio/meetings/sample"
    doc = client.get(url).json()
    fields = {
        "base_revision": 0,
        "source_revision": doc["source_revision"],
        "private_terms": ["not-for-export"],
    }
    for endpoint, more in [
        ("/export", {"format": "markdown"}),
        ("/assist/preview", {"tool": "minutes", "model": "dryrun"}),
    ]:
        res = client.post(url + endpoint, json={**fields, **more})
        assert res.status_code == 422 and "not-for-export" not in res.text


@pytest.mark.parametrize("kind", ["ask", "minutes", "verify"])
def test_nonparticipant_accounts_never_enter_preview_or_reviewed_model_body(kind):
    doc = sample()
    doc["turns"][0]["text"] += " Ask @north-team. <@U7788|Example Alias> will confirm."
    doc["turns"][1]["text"] += " NORTH-TEAM reviewed the plan."
    gw = Capture(kind)
    extra = {}
    if kind == "ask":
        extra["question"] = "请 @query.person 核对 north-team 的交付。"
    if kind == "verify":
        extra["draft"] = "请 @draft_owner 核对 north-team 的交付。"
    req = request(kind, **extra)
    plan = prepare(doc, req, gw, "a")
    generate(gw, doc, req, plan, lambda _: None)
    for data in [plan.preview["disclosure"], *gw.requests]:
        body = json.dumps(data, ensure_ascii=False).casefold()
        assert "〔账号〕" in body
        for word in ("north-team", "u7788", "example alias", "query.person", "draft_owner"):
            assert word not in body


def test_handles_cover_only_current_material_and_do_not_overwrite_ordinary_compounds():
    mask = DisclosureMask([{"text": "@Clio @li @2028 @@build. @item_22 @team/ops"}], "", "", [])
    assert mask.text("请联系 @Clio，CLIO。") == "请联系 〔账号〕，〔账号〕。"
    assert mask.text("heliumClio Clio9 li 2028") == "heliumClio Clio9 li 2028"
    assert mask.text("不再提及 item_22。") == "不再提及 〔账号〕。"
    assert (
        mask.text("user@example.test 主页 https://example.test/a/@Clio") == "〔邮箱〕 主页 〔链接〕"
    )
    assert DisclosureMask([], "", "", []).text("Clio and item_22") == "Clio and item_22"
    assert not mask.reverse


@pytest.mark.parametrize(
    "value",
    [
        "@prefix.name",
        "@team/assignee",
        "＠viewer-01",
        "@张三",
        "<@U0058|Some Person>",
        "@speaker:chat.example.test",
        "@speaker@social.example.test",
    ],
)
def test_account_surfaces_are_fully_hidden(value):
    assert DisclosureMask([], "", "", []).text(value) == "〔账号〕"


def test_account_broken_internally_is_redacted_on_both_sides_and_in_another_turn():
    value = "@confidential_user"
    for cut in range(1, len(value)):
        turns = [
            {"id": "t1", "text": value[:cut], "char_start": 0, "char_end": cut},
            {"id": "t2", "text": value[cut:], "char_start": cut, "char_end": len(value)},
            {"id": "t3", "text": "Confidential_User", "char_start": 100, "char_end": 117},
        ]
        guard = DisclosureMask(turns, "", "", [])
        assert [t["text"] for t in guard.rows(turns)] == ["〔账号〕"] * 3
        assert guard.crossing_refs == {"t1", "t2"}
    user = DisclosureMask([{"speaker": "@example1", "text": "Hi"}], "", "", [])
    assert not user.reverse
