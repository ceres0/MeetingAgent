"""Data-only link controls covering old stored labels, rendered snippets and source cuts."""

import pytest

from meeting_agent.studio.exports import Export, export_document
from meeting_agent.studio.masking import DisclosureMask
from meeting_agent.studio.sources import Intake, label, normalize
from meeting_agent.studio.transcript import document


def view(text, old=None):
    m, p = normalize(Intake(parts=[{"content": text}]))
    raw = m.model_dump(mode="json")
    if old is not None:
        raw["segments"][0]["speaker"] = old
    return document({**raw, "source_revision": "b" * 64}, p, [])


def export(doc, fmt):
    return export_document(
        doc,
        None,
        [],
        Export(
            base_revision=0,
            source_revision=doc["source_revision"],
            include_chapters=True,
            include_agenda=True,
            include_evidence=True,
            mask_sensitive=True,
            format=fmt,
        ),
    )["content"]


@pytest.mark.parametrize(
    "prefix", ["请复查这里 https", "http", "会议资料 HTTPS", "产品说明Https", "file", "ftp"]
)
def test_schemes_are_not_roles_even_in_old_stored_meetings(prefix):
    text = prefix + "://internal.example.test/restricted/sample"
    assert label(text) == (None, None, text)
    for previous in (None, prefix):
        doc = view(text, previous)
        assert not doc["speakers"] and doc["turns"][0]["text"] == text
        safe = DisclosureMask(doc["turns"], "", "", [])
        assert "restricted" not in str(list(safe.rows(doc["turns"])))
        assert "internal.example" not in export(doc, "text")
        assert doc["turns"][0]["quote"] == text


def test_repeated_host_masks_only_when_known_and_does_not_consume_technical_versions():
    t = "林宁：https://intranet.example.test/a\n转到 intranet.example.test/b?private=demo\n另见 //public.example.test/page\n需保留 core.cpp 和 v2.3.1。"
    doc = view(t)
    assert doc["speakers"] == {"林宁": 1}
    for fmt in ["json", "text", "markdown"]:
        content = export(doc, fmt)
        assert "example.test" not in content and "private=" not in content
    assert "core.cpp" in export(doc, "text") and "v2.3.1" in export(doc, "text")


def test_marked_editorial_roles_are_not_restored_as_owners():
    doc = view("## 议题\n议题1、计划\n会议结论：\n汇报人：杨宁、陈岩\n请杨宁回复陈岩。")
    guard = DisclosureMask(doc["turns"], "", "", [])
    assert "杨宁" not in str(list(guard.rows(doc["turns"])))
    assert "陈岩" not in str(guard.reverse)


def test_split_tokens_are_not_exposed_by_derived_heading_chapter_or_agenda():
    for n in range(499, 610):
        url = "https://example.test/team/share/dummy-work-code-abc?param=this-should-hide"
        text = "# 例会\n**议题1、引入橙色项目**\n会议结论：\n" + "p" * n + url + "\n遗留问题：无"
        doc = view(text)
        assert url in "".join(t["quote"] for t in doc["turns"])
        for fmt in ("markdown", "text", "json"):
            content = export(doc, fmt)
            for marker in ("dummy-work", "example.test", "param=", "should-hide", "/team/"):
                assert marker not in content, (n, fmt)


def test_an_empty_label_or_deferred_consensus_is_not_a_decision():
    from meeting_agent.studio.minutes import local_minutes

    for text in ("结论：", "会议结论：", "会议尚未达成一致。", "大家没有达成一致。"):
        assert not local_minutes(view(text))["decisions"]


@pytest.mark.parametrize("fmt", ["text", "srt", "vtt", "json"])
def test_old_import_receipt_reused_with_new_view_but_not_for_changed_text(client, monkeypatch, fmt):
    import json

    from meeting_agent.studio import library, sources

    url = "/v1/studio/imports"
    row = "核对文档 https://internal.example.test/project/hidden"
    content = {
        "text": row,
        "json": json.dumps({"transcript": row}),
        "srt": "1\n00:00:00,000 --> 00:00:02,000\n" + row,
        "vtt": "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n" + row,
    }[fmt]
    packet = {
        "parts": [{"name": "source." + fmt, "content": content, "format": fmt}],
        "origin": {"provider": "archive", "external_id": "opaque"},
    }

    def preview():
        return client.post(url + "/preview", json=packet).json()

    def save(r):
        return client.post(
            url, json={**packet, "preview_hash": r["preview_hash"], "idempotency_key": "same"}
        )

    with monkeypatch.context() as patch:
        patch.setattr(
            library, "normalize", lambda payload, **kw: sources.normalize(payload, _old_scheme=True)
        )
        old = preview()
        assert old["speakers"] == {"核对文档 https": 1}
        receipt = save(old).json()
        assert receipt["created"]
    new = preview()
    assert not new["speakers"] and new["duplicate_id"] == receipt["meeting_id"]
    prior = client.get("/v1/studio/meetings/" + receipt["meeting_id"]).json()
    assert not prior["speakers"] and prior["turns"][0]["text"] == row
    assert save(old).status_code == 409
    assert save(new).json() == {"created": False, "meeting_id": receipt["meeting_id"]}
    packet["parts"][0]["content"] = content.replace("hidden", "updated")
    assert client.post(url + "/preview", json=packet).status_code == 409
    assert len(client.get("/v1/studio/library").json()["meetings"]) == 1
