"""Exercise consent boundaries, deterministic packet timing and editable ASR evidence."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from meeting_agent.studio import speech_import as speech
from meeting_agent.studio.sources import Intake, SourceError, normalize
from meeting_agent.studio.speech_decode import LIMIT, RATE, cues
from meeting_agent.studio.speech_file import assemble, transcribe_file
from meeting_agent.studio.speech_models import File, Pack, allowed_url, download, install
from meeting_agent.studio.transcript import document

HEADERS = {"Content-Type": speech.MIME}
IMPORT = "/v1/studio/imports"


def row(text="林言：我来复核三万元预算。", start=0.25, end=3.25):
    return {"start": start, "end": end, "text": text}


def envelope(*rows, duration=7.0, **opts):
    return {"studio_audio": "v1", "mode": "auto", "duration": duration, "cues": list(rows), **opts}


def part(raw):
    return {"format": "json", "name": "试听.wav", "content": json.dumps(raw, ensure_ascii=False)}


def stub(tmp_path):
    engine = object.__new__(speech.LocalSpeech)
    engine.root = tmp_path
    engine.modes = ["auto"]
    engine.packs = []
    return engine


def test_explicit_setup_workspace_origin_content_length_and_no_persistence(
    client, monkeypatch, tmp_path
):
    assert client.get("/v1/studio/library").json()["speech"] is None

    def post(data, headers=HEADERS, query=""):
        return client.post(speech.PATH + query, headers=headers, content=data)

    assert post(b"00").json()["code"] == "speech_disabled"
    client.app.state.speech = stub(tmp_path)
    before = client.get("/v1/studio/library").json()
    assert before["speech"]["seconds"] == 96
    calls = []

    def worker(args, pcm, **opts):
        calls.append(args)
        return envelope(row(), duration=len(pcm) / 32000)

    monkeypatch.setattr(speech, "run_worker", worker)
    assert post(b"00", headers={**HEADERS, "X-API-Key": "other"}).status_code == 401
    assert post(b"00", headers={**HEADERS, "Origin": "https://example.test"}).status_code == 403
    assert post(b"00", headers={**HEADERS, "Content-Encoding": "gzip"}).status_code == 415
    assert post(b"00", headers={"Content-Type": "audio/wav"}).status_code == 415
    assert post(b"").json()["code"] == "speech_pcm"
    assert post(b"1").json()["code"] == "speech_pcm"
    assert post(b"00", query="?more=true").json()["code"] == "speech_pcm"
    assert post(b"00", query="?mode=en_plus").json()["code"] == "speech_mode"
    assert post(b"00", query="?mode=other").status_code == 422
    assert post(iter((bytes(LIMIT), b"01"))).status_code == 413
    assert client.post(IMPORT + "/preview", content=bytes(1000001)).status_code == 413
    assert not calls
    result = post(bytes(LIMIT))
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert len(calls) == 1 and calls[0][-1] == "end"
    assert result.json()["cues"] == [row()]
    assert client.get("/v1/studio/library").json() == before


def test_busy_slot_bad_timing_and_retry(monkeypatch, tmp_path):
    local = stub(tmp_path)
    with speech._SLOT, pytest.raises(speech.SpeechError, match="busy"):
        local.convert(b"01", "auto")
    for value in [
        [],
        {},
        envelope(row(), duration=83.001),
        envelope(row(), duration=95.0),
        envelope(row(), mode="zh", duration=80.0),
    ]:
        monkeypatch.setattr(speech, "run_worker", lambda *a, v=value, **kw: v)
        with pytest.raises(speech.SpeechError, match="speech_invalid"):
            local.convert(bytes(LIMIT), "auto", True)
    monkeypatch.setattr(speech, "run_worker", lambda *a, **kw: envelope(row(), duration=80.31))
    assert local.convert(bytes(LIMIT), "auto", True)["duration"] == 80.31


@pytest.mark.parametrize(
    "data",
    [
        envelope(row(), source_url="https://example.test"),
        envelope(row(), mode="other"),
        envelope(row(), duration=2),
        envelope(row(), duration=True),
        envelope(row(), duration=10801),
        envelope(row(end=0.25)),
        envelope(row(start="0.1")),
        envelope(row(start=-1)),
        envelope(row(end=float("inf"))),
        envelope(row(), row(start=3.1, end=5)),
        envelope(row(text="甲\n乙")),
        envelope(row(text="？")),
        envelope({**row(), "speaker": "推断姓名"}),
        envelope(row(), turns=[{"text": "不能覆盖"}]),
    ],
)
def test_audio_drafts_cannot_smuggle_invalid_sources_or_speaker_labels(data):
    with pytest.raises(SourceError, match="invalid_speech_draft"):
        normalize(Intake(parts=[part(data)]))


def test_recognized_labels_are_not_speakers_and_preserve_original_clock():
    intake = Intake(parts=[part(envelope(row(), row("[02:50] 上限三万元。", 4, 6)))])
    m, parts = normalize(intake)
    doc = document(m.model_dump(mode="json"), parts, [])
    assert not doc["speakers"]
    assert doc["turns"][0]["text"] == row()["text"]
    assert doc["turns"][1]["text"].startswith("[02:50]") and doc["turns"][1]["clock"] is None
    assert doc["turns"][1]["start"] == 4
    assert doc["parts"][0]["recording"] == {"mode": "auto", "duration": 7}
    with pytest.raises(SourceError, match="no_speech"):
        normalize(Intake(parts=[part(envelope())]))


def test_same_words_with_a_different_recording_timeline_must_be_previewed_again(client):
    packet = {"parts": [part(envelope(row()))]}
    preview = client.post(IMPORT + "/preview", json=packet).json()
    commit = {**packet, "preview_hash": preview["preview_hash"], "idempotency_key": "same"}
    longer = {"parts": [part(envelope(row(), duration=120.0))]}
    assert client.post(IMPORT, json={**commit, **longer}).status_code == 409
    assert client.post(IMPORT, json=commit).json()["created"]
    assert not client.post(IMPORT, json=commit).json()["created"]
    assert client.post(IMPORT + "/preview", json=longer).json()["duplicate_id"] is None
    assert not client.get("/v1/product/tasks").json()


def test_align_tokens_without_trusting_them_or_splitting_numbers():
    tokens = ["今天", "预算", "上限", "12", ".", "5", "万元", "。", "下周", "再定", "。"]
    original = "".join(tokens)
    times = [0, 0.2, 0.5, 0.9, 1.0, 2.0, 2.1, 2.2, 3.4, 4.1, 4.7]
    result = cues(original, tokens, times, 10 * RATE, 16 * RATE)
    assert len(result) == 2 and "12.5" in result[0]["text"]
    assert "".join(v["text"] for v in result) == original
    assert (
        10 <= result[0]["start"] < result[0]["end"] <= result[1]["start"] < result[1]["end"] <= 16
    )
    for bad in [[], times[:-1], times[::-1], [float("nan")] * len(tokens)]:
        assert cues(original, tokens, bad, 10 * RATE, 16 * RATE) == [row(original, 10, 16)]
    assert not cues("，。", ["，", "。"], [1.0, 2.0], 0, 3 * RATE)
    assert (
        cues("Alice is here", [" Alice", " is", " here"], [0, 0.2, 1], 0, 2 * RATE)[0]["text"]
        == "Alice is here"
    )


def test_incremental_input_preserves_absolute_timestamps_and_silence():
    calls = []

    def decode(pcm, mode, more):
        calls.append((len(pcm) // 2, more))
        if len(calls) == 1:
            return envelope(row(), duration=80.01)
        return envelope(row(start=1.0, end=2.0), duration=len(pcm) / (2 * RATE))

    draft = assemble(
        SimpleNamespace(convert=decode), "auto", [(bytes(LIMIT), 100.0), (bytes(8 * RATE), 100.0)]
    )
    assert calls == [(96 * RATE, True), (round(19.99 * RATE), False)]
    assert draft.duration == 100.0 and draft.cues[1].start == 81.01
    with pytest.raises(speech.SpeechError, match="no_speech"):
        assemble(
            SimpleNamespace(convert=lambda *args: envelope(duration=1.0)),
            "auto",
            [(bytes(2 * RATE), 1.0)],
        )


def test_local_draft_never_overwrites_a_file(tmp_path):
    out = tmp_path / "prior.json"
    out.write_text("earlier")
    with pytest.raises(speech.SpeechError, match="speech_destination"):
        transcribe_file(None, "auto", Path("missing"), out)
    assert out.read_text() == "earlier"
    with pytest.raises(speech.SpeechError, match="speech_destination"):
        transcribe_file(None, "auto", out, tmp_path / "draft.wav")


def test_pinned_weights_no_silent_network_overwrite_or_redirects(tmp_path):
    body = b"tiny fixture"
    item = File("test.bin", len(body), hashlib.sha256(body).hexdigest())
    pack = Pack("local", "fixture", "sample/model", "abc", (item,))
    dest = tmp_path / "local" / item.name
    with pytest.raises(ValueError, match="speech_files"):
        install(tmp_path, pack)
    assert not dest.parent.exists()
    dest.parent.mkdir()
    for u in (
        "https://example.test/test",
        "http://huggingface.co",
        "https://user@huggingface.co",
        "https://huggingface.co:80",
        "https://hf.co.example.org",
    ):
        assert not allowed_url(u)
    for res in (
        httpx.Response(302, headers={"Location": "https://example.test/"}),
        httpx.Response(200, content=body + b"x"),
        httpx.Response(200, content=body[::-1]),
    ):
        with (
            httpx.Client(transport=httpx.MockTransport(lambda req, r=res: r)) as client,
            pytest.raises(ValueError),
        ):
            download(client, pack, item, dest)
        assert not dest.exists()
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body))
    ) as client:
        download(client, pack, item, dest)
    assert install(tmp_path, pack)["bytes"] == len(body)
    dest.write_bytes(b"other")
    with pytest.raises(ValueError):
        install(tmp_path, pack, fetch=True)
    assert dest.read_bytes() == b"other"


def test_selection_is_part_of_approval_and_preserves_source_clock(client):
    base = envelope(row("预算上限为 30 万。", 11, 18), duration=90)
    trimmed = {**base, "selection": {"start": 11, "end": 18}}
    packet = {"parts": [part(trimmed)]}
    preview = client.post(IMPORT + "/preview", json=packet).json()
    assert preview["parts"][0]["recording"]["selection"] == trimmed["selection"]
    commit = {**packet, "preview_hash": preview["preview_hash"], "idempotency_key": "scoped"}
    assert client.post(IMPORT, json={**commit, "parts": [part(base)]}).status_code == 409
    mid = client.post(IMPORT, json=commit).json()["meeting_id"]
    route = "/v1/studio/meetings/" + mid
    doc = client.get(route).json()
    assert [(t["start"], t["end"]) for t in doc["turns"]] == [(11, 18)]
    assert doc["parts"][0]["recording"]["duration"] == 90
    output = client.post(
        route + "/export",
        json={
            "format": "vtt",
            "base_revision": doc["revision"],
            "source_revision": doc["source_revision"],
        },
    ).json()
    assert "00:00:11.000 --> 00:00:18.000" in output["content"]
    question = client.post(
        route + "/ask",
        json={
            "base_revision": doc["revision"],
            "source_revision": doc["source_revision"],
            "question": "如果会后改为五十万元怎么办？",
            "strict": True,
        },
    ).json()
    assert question["insufficient"]


@pytest.mark.parametrize(
    "selection",
    [
        {"start": 12, "end": 18},
        {"start": 11, "end": 15},
        {"start": 0, "end": 90},
        {"start": -2, "end": 90},
        {"start": 0, "end": 91},
        {"start": 0, "end": 18, "text": "隐藏"},
    ],
)
def test_selection_cannot_cut_through_a_turn_or_exceed_the_original(selection):
    data = envelope(row("会议开始", 11, 18), duration=90, selection=selection)
    with pytest.raises(SourceError, match="invalid_speech_draft"):
        normalize(Intake(parts=[part(data)]))
