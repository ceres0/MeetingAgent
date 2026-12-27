"""Word conversions, source offsets, connector previews and non-text boundaries."""

import io
import json
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from meeting_agent.studio import word_import
from meeting_agent.studio.operations import intake_files, submit
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document
from meeting_agent.studio.word_import import MIME, WordError, convert_word
from meeting_agent.studio.word_worker import CONTENT_TYPE, MAX_BYTES

URL = "/v1/studio/imports"
HEADERS = {"Content-Type": MIME}
NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def paragraph(text):
    return f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def table(*rows):
    return (
        "<w:tbl>"
        + "".join(
            "<w:tr>" + "".join(f"<w:tc>{paragraph(value)}</w:tc>" for value in r) + "</w:tr>"
            for r in rows
        )
        + "</w:tbl>"
    )


def make_word(body, *, parts=None, prolog="", mime=CONTENT_TYPE):
    stream = io.BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            f'<Override PartName="/word/document.xml" ContentType="{mime}"/></Types>',
        )
        z.writestr(
            "word/document.xml",
            f'{prolog}<w:document xmlns:w="{NS}"><w:body>{body}</w:body></w:document>',
        )
        for name, content in (parts or {}).items():
            z.writestr(name, content)
    return stream.getvalue()


def part(blocks, **options):
    return {
        "name": "notes.docx",
        "format": "word_text",
        "content": json.dumps({"blocks": blocks, **options}, ensure_ascii=False),
    }


def example():
    return make_word(
        paragraph("📘 夏季发布会")
        + paragraph("")
        + paragraph("会议时间：2026-06-21")
        + table(
            ("提问", "答复"), ("什么时候开放报名？", "周四启动，仅限测试组。"), ("", "待确认。")
        )
        + paragraph("最终决定先向测试组开放，不提前对外发布。"),
        parts={
            "docProps/core.xml": "private-editor",
            "word/comments.xml": "private-comment",
            "word/header1.xml": "private-header",
            "word/media/image.jpg": "private-picture",
        },
    )


def test_word_conversion_is_isolated_then_imported_with_ordered_positions(client):
    payload = example()
    for headers, status in (
        ({}, 415),
        ({**HEADERS, "X-API-Key": "bad"}, 401),
        ({**HEADERS, "Origin": "https://example.test"}, 403),
    ):
        assert client.post(URL + "/word", headers=headers, content=payload).status_code == status
    response = client.post(URL + "/word", content=payload, headers=HEADERS)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert "private-" not in response.text
    item = part(**response.json())
    request = {"parts": [{"content": "前言。"}, item, {"content": "尾声。"}]}
    view = client.post(URL + "/preview", json=request).raise_for_status().json()
    assert not client.get("/v1/studio/library").json()["meetings"]
    assert not view["speakers"] and not view["timed"]
    word = view["parts"][1]["word"]
    assert [word[k] for k in ("paragraphs", "rows", "cells", "tables")] == [3, 3, 5, 1]
    assert word["locations"][0]["start"] == 4
    assert "报名" not in str(word)
    request.update(preview_hash=view["preview_hash"], idempotency_key="word-check")
    altered = {**item, "content": item["content"].replace("周四", "周五")}
    assert client.post(URL, json={**request, "parts": [altered]}).status_code == 409
    result = client.post(URL, json=request).raise_for_status().json()
    assert result["created"] and not client.post(URL, json=request).json()["created"]
    path = "/v1/studio/meetings/" + result["meeting_id"]
    doc = client.get(path).raise_for_status().json()
    rows = doc["turns"]
    assert [r["text"] for r in rows] == [
        "前言。",
        "📘 夏季发布会",
        "会议时间：2026-06-21",
        "提问",
        "答复",
        "什么时候开放报名？",
        "周四启动，仅限测试组。",
        "待确认。",
        "最终决定先向测试组开放，不提前对外发布。",
        "尾声。",
    ]
    assert rows[2]["word"] == {"paragraph": 3}
    assert rows[7]["word"] == {"table": 1, "row": 3, "cell": 2} and rows[7]["part"] == 1
    assert "word" not in rows[-1]
    source = normalize(Intake(parts=request["parts"]))[0].transcript
    for t in rows:
        assert source[t["char_start"] : t["char_end"]] == t["quote"]
    base = {"source_revision": doc["source_revision"], "base_revision": 0}
    for fmt, anchor in (("text", "表 1 · 第 2 行 · 第 2 格"), ("markdown", "Word 第 4 段")):
        content = (
            client.post(path + "/export", json={**base, "format": fmt, "include_evidence": True})
            .raise_for_status()
            .json()["content"]
        )
        assert anchor in content and "private-" not in content
    assert client.get(path, headers={"X-API-Key": "test-workspace-beta-key"}).status_code == 404


def test_renamed_word_and_reordered_structure(client):
    para = part([{"paragraph": 1, "text": "同一份短文"}])
    row = part([{"table": 1, "row": 1, "cells": ["同一份短文"]}])

    def save(i, item):
        request = {"parts": [item], "title": "同标题"}
        view = client.post(URL + "/preview", json=request).json()
        return (
            client.post(
                URL,
                json={**request, "preview_hash": view["preview_hash"], "idempotency_key": str(i)},
            )
            .raise_for_status()
            .json()
        )

    first = save(1, para)
    assert first["meeting_id"] == save(2, {**para, "name": "renamed.docx"})["meeting_id"]
    assert first["meeting_id"] != save(3, row)["meeting_id"]
    assert first["meeting_id"] != save(4, {"content": "同一份短文"})["meeting_id"]


def test_ignores_instructions_revisions_and_hidden_styles_including_inheritance():
    styles = f"""<w:styles xmlns:w="{NS}">
        <w:style w:styleId="Private"><w:rPr><w:vanish/></w:rPr></w:style>
        <w:style w:styleId="Related"><w:basedOn w:val="Private"/></w:style>
    </w:styles>"""
    part = make_word(
        """
    <w:p><w:r><w:t>议题</w:t></w:r>
    <w:r><w:rPr><w:vanish/></w:rPr><w:t>hidden</w:t></w:r>
    <w:r><w:rPr><w:rStyle w:val="Related"/></w:rPr><w:t>inherited</w:t></w:r>
    <w:del><w:r><w:t>deleted</w:t></w:r></w:del>
    <w:ins><w:r><w:tab/><w:t>现状</w:t></w:r></w:ins>
    <w:r><w:instrText>field-code</w:instrText><w:br/></w:r>
    <w:hyperlink><w:r><w:t>录制入口</w:t></w:r></w:hyperlink>
    <w:r><w:drawing><w:t>ignored</w:t></w:drawing></w:r></w:p>""",
        parts={"word/styles.xml": styles, "word/_rels/document.xml.rels": "not-followed"},
    )
    result = convert_word(part)
    assert result["blocks"] == [{"text": "议题\t现状\n录制入口", "paragraph": 1}]
    assert result["warnings"] == ["fields", "hidden", "links", "revisions", "short_link", "visuals"]


def test_long_cells_stay_on_same_row_and_never_infer_a_name():
    blocks = [{"table": 1, "row": 1, "cells": ["林悦 00:01", "a" * 609 + "\n林悦：项目还未上线。"]}]
    source, parts = normalize(Intake(parts=[part(blocks)]))
    rows = document(source.model_dump(), parts, [])["turns"]
    assert len(rows) == 4 and not any(r["speaker"] for r in rows)
    assert [r["word"]["cell"] for r in rows] == [1, 2, 2, 2]
    assert rows[-1]["text"].startswith("林悦：")


@pytest.mark.parametrize(
    "blocks",
    [
        [],
        [{"paragraph": "1", "text": "value"}],
        [{"paragraph": True, "text": "value"}],
        [{"paragraph": 1, "text": "value", "link": "unsafe"}],
        [{"paragraph": 1, "text": "a"}, {"paragraph": 1, "text": "b"}],
        [{"table": 1, "row": 2, "cells": ["x"]}, {"table": 1, "row": 1, "cells": ["y"]}],
        [
            {"table": 1, "row": 1, "cells": ["x"]},
            {"paragraph": 2, "text": "a"},
            {"table": 1, "row": 2, "cells": ["y"]},
        ],
        [{"table": 1, "row": 1, "cells": ["x"] * 65}],
        [{"table": 1, "row": 1, "cells": [" "]}],
        [{"paragraph": 1, "text": "\x00hidden"}],
    ],
)
def test_direct_intake_never_trusts_structure(blocks):
    with pytest.raises(SourceError, match="invalid_word_text"):
        normalize(Intake(parts=[part(blocks)]))


def test_heading_behavior_is_explicit_bounded_and_resets_at_tables():
    raw = ["讨论纪要", "林悦 0:03", "第一句。", "第二句。", "Alex Wu [00:03:42] Yes.", "日期 10:20"]
    blocks = [{"paragraph": i, "text": s} for i, s in enumerate(raw, 1)]
    blocks += [
        {"table": 1, "row": 1, "cells": ["周航 0:35"]},
        {"paragraph": 7, "text": "补充说明。"},
    ]

    def rows(timed):
        obj, parts = normalize(Intake(parts=[part(blocks, timed_headings=timed)]))
        return document(obj.model_dump(), parts, [])["turns"]

    assert not any(r["speaker"] for r in rows(False))
    turns = rows(True)
    assert [(r["speaker"], r["start"], r["text"]) for r in turns[1:4]] == [
        ("林悦", 3, "第一句。"),
        ("林悦", 3, "第二句。"),
        ("Alex Wu", 222, "Yes."),
    ]
    assert turns[1]["word"] == {"paragraph": 3, "heading": 2}
    assert turns[4]["speaker"] != "日期" and not turns[5]["speaker"] and not turns[6]["speaker"]


@pytest.mark.parametrize(
    "lines",
    [["A 00:03 x"], ["A 00:03", "B 00:04 y"], ["A 00:05 x", "B 00:04 y"], ["A 00:05 x", "B 00:06"]],
)
def test_unreliable_headings_require_review(lines):
    with pytest.raises(SourceError, match="word_headings"):
        normalize(
            Intake(
                parts=[
                    part(
                        [{"paragraph": i, "text": s} for i, s in enumerate(lines, 1)],
                        timed_headings=True,
                    )
                ]
            )
        )


@pytest.mark.parametrize(
    ("blob", "code"),
    [
        (b"not a zip", "word_invalid"),
        (b"PK\x03\x04not-complete", "word_invalid"),
        (make_word(paragraph(""), parts={"bad/../name": "bad"}), "word_invalid"),
        (make_word(paragraph("ok"), parts={"WORD/DOCUMENT.XML": "shadow"}), "word_invalid"),
        (make_word(paragraph("ok"), prolog="<!DOCTYPE html>"), "word_invalid"),
        (make_word(paragraph("ok"), parts={"word/styles.xml": "<!DOCTYPE test>"}), "word_invalid"),
        (make_word(paragraph("ok"), parts={"word/vbaProject.bin": "macro"}), "word_macro"),
        (
            make_word(
                paragraph("ok"), mime="application/vnd.ms-word.document.macroEnabled.main+xml"
            ),
            "word_macro",
        ),
        (make_word(paragraph("too big" * 73000)), "source_too_long"),
        (make_word("<w:p>" * 90 + "<w:t>test</w:t>" + "</w:p>" * 90), "word_budget"),
        (make_word("<w:p><w:r><w:drawing/></w:r></w:p>"), "word_no_text"),
        (
            make_word("<w:tbl><w:tr><w:tc>" + table(("nested",)) + "</w:tc></w:tr></w:tbl>"),
            "word_layout",
        ),
    ],
    ids=lambda x: "fixture" if isinstance(x, bytes) else x,
)
def test_bad_packages_are_rejected(blob, code):
    with pytest.raises(WordError, match=code):
        convert_word(blob)


def test_api_budget_and_nonrevealing_errors(client, monkeypatch):
    assert (
        client.post(URL + "/word", headers=HEADERS, content=b"z" * (MAX_BYTES + 1)).status_code
        == 413
    )
    assert client.post(URL + "/preview", headers=HEADERS, content=b"z" * 1000001).status_code == 413
    bad = client.post(URL + "/word", headers=HEADERS, content=b"PK\x03\x04private-filename")
    assert bad.status_code == 422 and "private-" not in bad.text
    with word_import._SLOTS, word_import._SLOTS:
        assert client.post(URL + "/word", headers=HEADERS, content=example()).status_code == 503
    monkeypatch.setattr(word_import, "run_worker", lambda *a, **kw: {"error": []})
    with pytest.raises(WordError, match="word_invalid"):
        convert_word(example())


def test_cli_limits_output_and_blocks_recording_links_by_default(client, tmp_path):
    f = tmp_path / "sample.DOCX"
    f.write_bytes(example())
    packet = intake_files([f])
    report = submit(client, packet, False)
    assert report["word"][0]["cells"] == 5
    assert "报名" not in str(report) and f.name not in str(report)
    assert submit(client, packet, True)["created"]
    f.write_bytes(make_word("<w:p><w:hyperlink><w:r><w:t>仅有入口</w:t></w:r></w:hyperlink></w:p>"))
    with pytest.raises(WordError, match="word_short_link"):
        intake_files([f])
    assert (
        "short_link"
        in submit(client, intake_files([f], word_allow_short=True), False)["word"][0]["warnings"]
    )
