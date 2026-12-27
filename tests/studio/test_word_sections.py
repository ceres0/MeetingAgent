"""Document-style Q&A is a reversible association, never a source rewrite or task instruction."""


import pytest

from meeting_agent.studio.minutes import answer, local_minutes
from meeting_agent.studio.operations import intake_files, submit
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document
from meeting_agent.studio.word_import import WordError, convert_word
from tests.studio.test_word import URL, make_word, paragraph, part, table


def heading(text, kind="Heading2"):
    return paragraph(text).replace("<w:p>", f'<w:p><w:pPr><w:pStyle w:val="{kind}"/></w:pPr>')


def themed(title="上线说明会 · 问答", room="泊岸内部稿"):
    return make_word(
        heading(title, "Title")
        + heading("试用什么时候开始？")
        + paragraph("周四开放第一轮。")
        + paragraph("先安排设计和研发参与。")
        + heading("开放范围有多大？")
        + paragraph("只有 20 位测试人员。")
        + heading("去哪里确认名单？")
        + paragraph("请联系 @sample-actor 核对" + room + "。")
        + heading("上线后还收集哪些数据？")
        + paragraph("只保留按周统计的数量。")
        + heading("谁来说明新规则？")
        + paragraph("待回复")
        + heading("怎么反馈？")
        + paragraph("请在对话页提交。")
        + paragraph("附件：下次活动预告。")
    )


def saved(client, packet, request="initial"):
    data = {"parts": [part(**packet)]}
    p = client.post(URL + "/preview", json=data).raise_for_status().json()
    payload = {**data, "preview_hash": p["preview_hash"], "idempotency_key": request}
    result = client.post(URL, json=payload).raise_for_status().json()
    return "/v1/studio/meetings/" + result["meeting_id"], p, result


def test_layout_does_not_change_plain_identity_and_origin(client):
    v = convert_word(themed())
    assert [p["prompt"] for p in v["candidates"]] == [2, 5, 7, 9, 11, 13]
    assert v["candidates"][0] == {"prompt": 2, "first": 3, "last": 4}
    assert v["candidates"][-1]["last"] == 14 and not v.get("selected")
    old = {"blocks": [{k: t for k, t in b.items() if k != "role"} for b in v["blocks"]]}
    path, old_preview, first = saved(client, old)
    current, new_preview, next_try = saved(client, v)
    assert path == current and new_preview["preview_hash"] == old_preview["preview_hash"]
    assert first["created"] and not next_try["created"]
    assert not client.get(path).json().get("word_pairs")
    selected, _, _ = saved(client, {**v, "selected": [2, 7]}, "second")
    a = client.get(selected).json()
    assert a["source_revision"] == client.get(path).json()["source_revision"]
    assert [r["prompt_refs"] for r in a["word_pairs"]] == [["t2"], ["t7"]]
    assert a["word_pairs"][0]["refs"] == ["t3", "t4"]


def version(record):
    return {"source_revision": record["source_revision"], "base_revision": record["revision"]}


def test_disable_last_group_restore_and_version_guards(client):
    original = convert_word(themed())
    path, _, _ = saved(client, {**original, "selected": [2]})
    current = client.get(path).json()
    text = [(t["id"], t["quote"]) for t in current["turns"]]
    ask = {"question": "试用什么时候开始？", **version(current)}
    found = client.post(path + "/ask", json=ask).raise_for_status().json()
    assert found["retrieval"] == "word_section" and found["items"][0]["refs"] == ["t3", "t4"]
    request = {
        **version(current),
        "kind": "word_section",
        "target": "t2",
        "value": "off",
        "idempotency_key": "release",
    }
    correct = path + "/corrections"
    for update in ({"target": "t3"}, {"target": "t5"}, {"value": "on"}, {"value": "untrusted"}):
        assert client.post(correct, json={**request, **update}).status_code == 422
    assert client.post(correct, json=request).json() == {"revision": 1}
    assert client.post(correct, json=request).json() == {"revision": 1}
    assert client.post(correct, json={**request, "idempotency_key": "else"}).status_code == 409
    assert client.post(path + "/ask", json=ask).status_code == 409
    after = client.get(path).json()
    assert (
        after["content_revision"] == 1
        and not after.get("word_pairs")
        and len(after["inactive_word_pairs"]) == 1
    )
    assert [(t["id"], t["quote"]) for t in after["turns"]] == text
    assert not client.post(path + "/ask", json={**ask, **version(after)}).json()["items"]
    assert client.post(
        correct, json={**request, **version(after), "value": "on", "idempotency_key": "restore"}
    ).json() == {"revision": 2}
    restored = client.get(path).json()
    assert (
        not restored.get("inactive_word_pairs") and restored["word_pairs"] == current["word_pairs"]
    )
    assert restored["turns"] == current["turns"] and restored["content_revision"] == 2
    assert not client.get("/v1/product/tasks").json()


def test_word_appendix_is_opt_in_private_and_uses_current_text(client):
    path, _, _ = saved(client, {**convert_word(themed()), "selected": [2, 7]})
    first = client.get(path).json()
    client.post(
        path + "/corrections",
        json={
            **version(first),
            "kind": "text",
            "target": "t4",
            "value": "改为测试团队核对。",
            "idempotency_key": "fix",
        },
    ).raise_for_status()
    now = client.get(path).json()

    def export(**extras):
        return (
            client.post(path + "/export", json={"format": "markdown", **version(now), **extras})
            .raise_for_status()
            .json()["content"]
        )

    assert "## 文档问答" not in export()
    raw = export(include_word_pairs=True)
    assert "## 文档问答" in raw and "Word 第 4 段" in raw and "改为测试团队核对。" in raw
    assert "泊岸内部稿" in raw and "先安排设计和研发参与" not in raw
    masked = export(
        include_word_pairs=True,
        include_evidence=True,
        include_chapters=True,
        mask_sensitive=True,
        private_terms=["泊岸内部稿"],
    )
    assert "泊岸内部稿" not in masked and "sample-actor" not in masked and "Word 第 8 段" in masked
    assert "泊岸内部稿" in client.get(path).text


@pytest.mark.parametrize(
    "bad",
    [
        {"selected": [3]},
        {"selected": [1]},
        {"selected": [2, 2]},
        {"selected": [5, 2]},
        {"selected": [True]},
        {"selected": [2], "timed_headings": True},
        {"candidates": [{"prompt": 2, "first": 4, "last": 8}]},
    ],
)
def test_no_crafted_or_ambiguous_selections(bad):
    v = convert_word(themed())
    with pytest.raises(SourceError, match="invalid_word_text"):
        normalize(Intake(parts=[part(**{**v, **bad})]))


def test_answer_boundaries_and_following_action_are_not_inferred_from_adjacency():
    body = (
        heading("Questions and Answers", "Title")
        + heading("When does it start?")
        + heading("How long?")
    )
    body += (
        paragraph("Three weeks.")
        + table(("Budget", "No change"))
        + paragraph("Keep this separate.")
    )
    body += (
        heading("Who else?") + paragraph("Could you confirm?") + paragraph("Do not infer a reply.")
    )
    v = convert_word(make_word(body))
    assert v["candidates"] == [{"prompt": 3, "first": 4, "last": 4}]
    assert not convert_word(themed(title="待讨论事项")).get("candidates")


def test_numbered_questions_and_repeated_aliases():
    body = heading("Provider Questions", "Heading1")
    for i in range(3):
        body += heading(f"Which plan covers group {i}?", "ListParagraph") + paragraph(
            "Use the current scheme."
        )
    packet = convert_word(make_word(body))
    assert len(packet["candidates"]) == 3
    data = part(**packet, selected=[2, 4, 6])
    meeting, parts = normalize(Intake(parts=[data, data]))
    doc = document(meeting.model_dump(), parts, [])
    assert len(doc["word_pairs"]) == 6
    reply = answer(doc, "Which plan covers group 2?", local_minutes(doc))
    assert reply["word_gap"] == "repeated" and not reply["items"]


def test_connector_requires_explicit_mode(client, tmp_path):
    f = tmp_path / "questions.docx"
    f.write_bytes(themed())
    preview = submit(client, intake_files([f]), False)["word"][0]
    assert preview["candidates"] == 6 and preview["grouped"] == 0
    assert submit(client, intake_files([f], word_questions=True), False)["word"][0]["grouped"] == 6
    with pytest.raises(WordError, match="word_modes"):
        intake_files([f], word_questions=True, word_timed=True)
