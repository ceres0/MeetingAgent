"""Exercise the binary boundary and the existing preview/approval protocol offline."""

import io
import json
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from meeting_agent.studio import pdf_import
from meeting_agent.studio.pdf_import import PdfError, convert_pdf
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.transcript import document

URL = "/v1/studio/imports"
MIME = {"Content-Type": "application/pdf"}


def pdf(*pages, locked=False):
    writer = PdfWriter()
    for body in pages:
        page = writer.add_blank_page(width=400, height=300)
        if body:
            name = NameObject
            page[name("/Resources")] = DictionaryObject(
                {
                    name("/Font"): DictionaryObject(
                        {
                            name("/F1"): DictionaryObject(
                                {
                                    name("/Type"): name("/Font"),
                                    name("/Subtype"): name("/Type1"),
                                    name("/BaseFont"): name("/Helvetica"),
                                }
                            )
                        }
                    )
                }
            )
            contents = DecodedStreamObject()
            contents.set_data(b"BT /F1 12 Tf 15 250 Td (" + body.encode("ascii") + b") Tj ET")
            page.replace_contents(contents)
    if locked:
        writer.encrypt("demo")
    buff = io.BytesIO()
    writer.write(buff)
    return buff.getvalue()


def part(*pages, **opts):
    data = {"pages": list(pages), **opts}
    return {
        "name": "book.pdf",
        "format": "pdf_text",
        "content": json.dumps(data, ensure_ascii=False),
    }


def staged(client, packet):
    preview = client.post(URL + "/preview", json=packet)
    assert preview.status_code == 200
    return {
        **packet,
        "preview_hash": preview.json()["preview_hash"],
        "idempotency_key": "verify-pdf",
    }


def test_pdf_preview_never_persists_binary_and_requires_workspace(client):
    blob = pdf("ALICE JONES. The pilot covers", "a share of 15 percent.")
    assert (
        client.post(URL + "/pdf", content=blob, headers={**MIME, "X-API-Key": "wrong"}).status_code
        == 401
    )
    assert (
        client.post(
            URL + "/pdf", content=blob, headers={**MIME, "Origin": "https://example.test"}
        ).status_code
        == 403
    )
    assert client.post(URL + "/pdf", content=blob).status_code == 415
    r = client.post(URL + "/pdf", content=blob, headers=MIME)
    assert r.headers["cache-control"] == "no-store"
    assert r.json() == {
        "pages": ["ALICE JONES. The pilot covers", "a share of 15 percent."],
        "empty_pages": [],
        "uncertain_pages": [],
    }
    data = {"title": "Mobile review", "parts": [{"content": "开场。"}, part(*r.json()["pages"])]}
    final = staged(client, data)
    assert not client.get("/v1/studio/library").json()["meetings"]
    assert client.post(URL, json={**final, "parts": [part("tampered")]}).status_code == 409
    response = client.post(URL, json=final)
    assert response.status_code == 200 and response.json()["created"]
    assert not client.post(URL, json=final).json()["created"]
    mid = "/v1/studio/meetings/" + response.json()["meeting_id"]
    doc = client.get(mid).json()
    speech = doc["turns"][1]
    assert (
        speech["speaker"] == "ALICE JONES"
        and speech["text"] == "The pilot covers a share of 15 percent."
    )
    assert (speech["page"], speech["last_page"], speech["part"]) == (1, 2, 1)
    assert not doc["recent_jobs"] and not client.get("/v1/product/tasks").json()
    info = {"source_revision": doc["source_revision"], "base_revision": 0}
    for fmt in ["text", "markdown"]:
        exported = client.post(
            mid + "/export", json={**info, "format": fmt, "include_evidence": True}
        )
        assert exported.status_code == 200 and "第 1–2 页" in exported.json()["content"]
    assert (
        client.post(
            mid + "/corrections",
            json={
                **info,
                "target": speech["id"],
                "kind": "text",
                "value": "Adjusted to 20 percent.",
                "idempotency_key": "change",
            },
        ).status_code
        == 200
    )
    after = client.get(mid).json()["turns"][1]
    assert after["quote"] == speech["quote"] and after["last_page"] == 2
    assert after["text"] != "The pilot covers a share of 15 percent."


def test_pdf_limits_do_not_expand_json_or_text(client):
    assert (
        client.post(URL + "/pdf", headers=MIME, content=b"%PDF-" + b"x" * 8_000_000).status_code
        == 413
    )
    assert client.post(URL + "/preview", content=b" " * 1_000_001).status_code == 413
    response = client.post(URL + "/pdf", headers=MIME, content=b"%PDF-secret-marker")
    assert response.status_code == 422 and response.json()["code"] == "pdf_invalid"
    assert "secret-marker" not in response.text


def test_blank_and_locked_documents_fail_actionably():
    with pytest.raises(PdfError, match="pdf_no_text"):
        convert_pdf(pdf(""))
    with pytest.raises(PdfError, match="pdf_locked"):
        convert_pdf(pdf("ALICE JONES. Secret", locked=True))
    with pytest.raises(PdfError, match="pdf_pages"):
        convert_pdf(pdf(*([""] * 121)))


def test_blank_page_breaks_continuation_and_requires_explicit_selection(client):
    raw = convert_pdf(pdf("ALICE JONES. Start", "", "the next line"))
    assert raw["empty_pages"] == [2]
    p = part(*raw["pages"])
    reply = client.post(URL + "/preview", json={"parts": [p]})
    assert (
        reply.status_code == 422
        and reply.json()["code"] == "pdf_empty_page"
        and reply.json()["cue"] == 2
    )
    m, s = normalize(Intake(parts=[part(*raw["pages"], accept_empty=True)]))
    d = document(m.model_dump(mode="json"), s, [])
    assert s[0]["empty_pages"] == [2] and [t.get("page") for t in d["turns"]] == [1, 3]
    assert not d["turns"][1]["speaker"]


def test_no_implicit_ocr_injection_or_arbitrary_external_source():
    for extra in [{"uri": "https://example.test/"}, {"edited_pages": [3]}, {"keep_margins": "yes"}]:
        with pytest.raises(SourceError, match="invalid_pdf_text"):
            normalize(Intake(parts=[part("开场", **extra)]))


def test_page_boundaries_are_not_interchangeable_with_equal_flat_text(client):
    a = {"parts": [part("ALICE JONES. Today we", "review the budget")]}
    b = {"parts": [part("ALICE JONES. Today", "we review the budget")]}
    assert normalize(Intake(**a))[0].transcript == normalize(Intake(**b))[0].transcript
    cooked = staged(client, a)
    assert client.post(URL, json={**cooked, **b}).status_code == 409
    assert client.post(URL, json=cooked).json()["created"]
    assert not client.post(URL + "/preview", json=b).json()["duplicate_id"]


def test_budget_watchdog_kills_reaps_and_releases_slot(monkeypatch):
    state = []

    class Worker:
        pid = 1
        returncode = None

        def __init__(self, args, **options):
            assert "-I" in args and "PERSONAL_SETTING" not in options["env"]
            assert not options.get("shell")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def kill(self):
            state.append("kill")
            self.returncode = -1

        def poll(self):
            return self.returncode

        def communicate(self, *args, **kwargs):
            if self.returncode is None:
                raise pdf_import.subprocess.TimeoutExpired("child", 1)
            state.append("reap")
            return b"", None

    monkeypatch.setenv("PERSONAL_SETTING", "not-shared")
    monkeypatch.setattr(pdf_import.subprocess, "Popen", Worker)
    monkeypatch.setattr(
        pdf_import.psutil,
        "Process",
        lambda pid: SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=700_000_000)),
    )
    with pytest.raises(PdfError, match="pdf_budget"):
        convert_pdf(b"%PDF-data")
    monkeypatch.setattr(pdf_import, "TIMEOUT", 0)
    for _ in range(3):
        with pytest.raises(PdfError, match="pdf_timeout"):
            convert_pdf(b"%PDF-data")
    assert state == ["kill", "reap"] * 4


def test_nonmeeting_warning_and_ambiguity_not_mistaken_for_a_speaker():
    m, ranges = normalize(Intake(parts=[part("某集团投资者关系管理制度\n第一条 总则")]))
    assert ranges[0]["possible_document"]
    m, ranges = normalize(
        Intake(
            parts=[
                part(
                    "1、首期准备如何？\n答：主要考虑",
                    "内部因素：需要确认日期。\n2、下一项？\n答：明天。",
                    edited_pages=[2],
                )
            ]
        )
    )
    assert ranges[0]["edited_pages"] == [2]
    turns = document(m.model_dump(mode="json"), ranges, [])["turns"]
    assert [(t["speaker"], t["page"], t["last_page"]) for t in turns] == [
        ("提问", 1, 1),
        ("答复", 1, 2),
        ("提问", 2, 2),
        ("答复", 2, 2),
    ]
    assert turns[1]["text"] == "主要考虑内部因素：需要确认日期。"


def test_multi_page_question_retains_all_its_references_and_is_never_a_reply():
    from meeting_agent.studio.minutes import answer, local_minutes

    first = "Can you explain the planned rollout and the staffing needs?"
    second = "Will the delivery open this month?"
    m, parts = normalize(
        Intake(
            parts=[
                part(
                    "ALICE REED. " + first,
                    second + "\nJORDAN BELL. Yes, delivery will open this month.",
                )
            ]
        )
    )
    doc = document(m.model_dump(mode="json"), parts, [])
    out = answer(doc, first + " " + second, local_minutes(doc))
    assert out["intent"] == "dialogue"
    assert out["items"][0]["prompt_refs"] == ["t1", "t2"]
    assert out["items"][0]["refs"] == ["t3"]


def test_order_match_requires_supported_pattern_in_same_document_and_not_strict():
    from meeting_agent.studio.minutes import answer, local_minutes

    def query(end, *, strict=False, related=True):
        previous = [
            name
            + ". Can we open the help desk?\nMORGAN DAY. The help desk needs the staff to be trained first."
            for name in ["LEE HALL", "ROSE KIM", "ANN BELL"]
        ]
        prompt = "How is the warranty plan for the west side implemented?"
        last = "ANITA ROSE. " + prompt + "\n" + end
        packet = Intake(
            parts=[part("\n".join(previous + [last]))]
            if related
            else [part("\n".join(previous)), part(last)]
        )
        m, parts = normalize(packet)
        doc = document(m.model_dump(mode="json"), parts, [])
        return answer(doc, prompt, local_minutes(doc), strict=strict)

    sentence = "MORGAN DAY. Local shops are handling every return through a central office."
    assert query(sentence)["items"][0]["turn_order"]
    assert query(sentence, strict=True)["insufficient"]
    assert query(sentence, related=False)["insufficient"]
    assert query("MORGAN DAY. Sorry, could you repeat that question?")["clarification_requested"]
    assert query("MORGAN DAY. Thank you. We’ll go to another participant now.")["insufficient"]
    assert query(
        "HELEN HU. I have an update on the west side warranty plan.\nWhat will happen to the other customers?"
    )["insufficient"]


@pytest.mark.parametrize(
    "lead",
    [
        "MIRA COLE. I'm curious whether the signup budget was already approved.",
        "Thanks.\nMIRA COLE. The signup budget needs review.\nWhen can we get a copy?",
    ],
)
def test_indirect_new_question_is_not_used_even_after_an_acknowledgment(lead):
    from meeting_agent.studio.minutes import answer, local_minutes

    q = "When will a signup budget be approved?"
    docdata = Intake(parts=[part("JULIA BELL. " + q + "\n" + lead)])
    a, b = normalize(docdata)
    doc = document(a.model_dump(mode="json"), b, [])
    assert answer(doc, q, local_minutes(doc))["insufficient"]


def test_only_the_binary_pdf_path_accepts_a_large_file_and_metadata_is_discarded(client):
    output = io.BytesIO()
    from pypdf import PdfReader

    original = PdfReader(io.BytesIO(pdf("ALICE JONES. A short update.")))
    writer = PdfWriter(clone_from=original)
    writer.add_metadata({"/Subject": "internal-title" * 90000})
    writer.write(output)
    assert len(output.getvalue()) > 1_000_000
    response = client.post(URL + "/pdf", content=output.getvalue(), headers=MIME)
    assert response.status_code == 200
    assert response.json()["pages"] == ["ALICE JONES. A short update."]
    assert "internal-title" not in response.text


def test_connector_previews_mixed_pdfs_without_sending_raw_metadata_or_printing_text(
    client, tmp_path
):
    from meeting_agent.studio.operations import intake_files, submit

    note = tmp_path / "notes.txt"
    note.write_text("本次交接。", encoding="utf-8")
    file = tmp_path / "report.PDF"
    file.write_bytes(pdf("ALICE JONES. Project detail", "", "JANE SMITH. Pending."))
    with pytest.raises(PdfError, match="pdf_empty_page"):
        intake_files([file])
    packet = intake_files([note, file], pdf_skip_blank=True, pdf_lines=True)
    assert packet.parts[1].format == "pdf_text"
    preview = submit(client, packet, False)
    info = preview["documents"][0]
    assert info["page_count"] == 3 and info["part"] == 2 and info["empty_pages"] == [2]
    assert "detail" not in str(preview) and "report.PDF" not in str(preview)
    assert submit(client, packet, True)["created"] and not submit(client, packet, True)["created"]
