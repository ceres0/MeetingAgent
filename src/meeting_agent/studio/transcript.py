"""The transcript is immutable. Each edit is an append-only, scoped overlay."""

import json
import re
from collections import Counter
from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator

from meeting_agent.schemas import StrictModel
from meeting_agent.storage import Conflict, NotFound, _hash, _now
from meeting_agent.studio.library import source_parts
from meeting_agent.studio.markers import layout_marker
from meeting_agent.studio.pdf_text import body_text
from meeting_agent.studio.sources import label, protocol_prefix
from meeting_agent.studio.speaker_edits import overlays, speaker_payload
from meeting_agent.studio.term_edits import history_item, term_payload, text_overlays
from meeting_agent.studio.word_pairs import bind
from meeting_agent.studio.written import layout_field, written_parts

SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_edits(
 workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, revision INTEGER NOT NULL,
 source_revision TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
 value TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL,
 request_key TEXT NOT NULL, input_hash TEXT NOT NULL,
 PRIMARY KEY(workspace_id,meeting_id,revision),
 UNIQUE(workspace_id,meeting_id,request_key),
 FOREIGN KEY(workspace_id,meeting_id) REFERENCES meetings(workspace_id,meeting_id)
);
CREATE INDEX IF NOT EXISTS studio_edit_kinds ON studio_edits(workspace_id,meeting_id,kind,revision DESC);
CREATE VIEW IF NOT EXISTS studio_meetings AS
 SELECT m.meeting_id,m.workspace_id,m.transcript,m.created_at,
        coalesce(json_extract(e.value,'$.title'),m.title) AS title,
        CASE WHEN e.value IS NULL THEN nullif(m.meeting_date,'')
             ELSE json_extract(e.value,'$.meeting_date') END AS meeting_date
 FROM meetings m LEFT JOIN studio_edits e
 ON e.workspace_id=m.workspace_id AND e.meeting_id=m.meeting_id AND e.revision=(
     SELECT max(s.revision) FROM studio_edits s WHERE s.workspace_id=m.workspace_id
     AND s.meeting_id=m.meeting_id AND s.kind='context'
 );
"""


class Versioned(StrictModel):
    source_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    base_revision: int = Field(ge=0)


class ContextFields(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    meeting_date: date | None
    meeting_timezone: str | None = Field(max_length=100)

    @field_validator("meeting_timezone")
    @classmethod
    def valid_zone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("unknown timezone") from None
        return value


class Correction(Versioned):
    kind: Literal[
        "alias",
        "text",
        "speaker",
        "speakers",
        "undo_speakers",
        "terms",
        "undo_terms",
        "word_section",
        "cue_review",
        "memo",
        "bookmark",
        "context",
    ]
    target: str = Field(min_length=1, max_length=160)
    value: str = Field(max_length=20000)
    idempotency_key: str = Field(min_length=1, max_length=128)


def _breaks(text, start, end):
    """Limit one citation's extent, including lines with no punctuation."""
    for match in re.finditer(r"[^\r\n]+", text[start:end]):
        pos, stop = start + match.start(), start + match.end()
        while pos < stop:
            bound = min(pos + 600, stop)
            if bound < stop:
                sep = max(text.rfind(c, pos + 260, bound) for c in "。！？.!?， ")
                if sep >= 0:
                    bound = sep + 1
            if text[pos:bound].strip():
                yield pos, bound
            pos = bound


def _ranges(meeting):
    # External JSON annotations need not cover the entire source. Preserve gaps.
    cursor = 0
    text = meeting["transcript"]
    for segment in meeting.get("segments", []):
        start, end = segment["char_start"], segment["char_end"]
        if start > cursor:
            for a, b in _breaks(text, cursor, start):
                yield a, b, {}
        for a, b in _breaks(text, start, end):
            yield a, b, segment
        cursor = end
    for a, b in _breaks(text, cursor, len(text)):
        yield a, b, {}


def _cue_stamp(turn):
    return _hash([turn["part"], turn["id"], turn["text"], turn["speaker"]])


def document(meeting: dict, parts: list[dict], edits: list[dict], project_id=None, provider=None):
    fields, undoable = overlays(edits)
    text_fields, reversible = text_overlays(edits)
    fields.update(text_fields)
    undoable.update(reversible)
    context = json.loads(fields.get(("context", "meeting"), "{}"))
    turns, part = [], 0
    source_context = []
    outline_at = {}
    for index, source in enumerate(parts):
        for pos in source.get("speaker_md", {}).get("positions", ()):
            outline_at[pos["start"]] = pos
            if pos["kind"] != "speech":
                source_context.append(
                    {**pos, "part": index, "text": meeting["transcript"][pos["start"] : pos["end"]]}
                )
    word_at = {
        entry["start"]: entry for p in parts if "word" in p for entry in p["word"]["locations"]
    }
    written = written_parts(meeting["transcript"], parts)
    for a, b, meta in _ranges(meeting):
        while part + 1 < len(parts) and a >= parts[part]["end"]:
            part += 1
        raw = meeting["transcript"][a:b]
        pages = parts[part].get("pages") if parts else None
        location = {}
        continuation = a > meta.get("char_start", a) and meeting["transcript"][a - 1] not in "\r\n"
        if marker := outline_at.get(meta.get("char_start")):
            if marker["kind"] != "speech":
                continue
            # A colon or time-looking value may be literal speech.
            location["source_line"] = marker["line"]
            location["heading_line"] = marker.get("heading")
            if marker.get("decision_line"):
                location["decision_line"] = marker["decision_line"]
            clock, name, body = None, None, raw.strip()
        elif entry := word_at.get(meta.get("char_start")):
            # Even a cell starting "Action: ..." is a document field, not a new speaker.
            location["word"] = {
                k: entry[k] for k in ("paragraph", "table", "row", "cell", "heading") if k in entry
            }
            trim = entry.get("trim", 0) if a == entry["start"] else 0
            clock, name, body = None, None, raw[trim:].strip()
            if trim and not body:
                continue
        elif continuation and not pages:
            # Internal citation windows are not new speaker labels.
            clock, name, body = None, None, raw.strip()
        elif parts and parts[part].get("recording"):
            # "Alice: ..." and apparent clock labels can be spoken content.
            clock, name, body = None, None, raw.strip()
        elif pages:
            matched = [v["page"] for v in pages if v["start"] < b and v["end"] > a]
            if matched:
                location = {"page": matched[0], "last_page": matched[-1]}
            clock, name = None, None
            body = body_text(raw, meta.get("speaker")) if a == meta.get("char_start") else raw
        else:
            clock, name, body = label(raw)
        if not body and clock and name and meta.get("speaker") == name:
            continue
        original = meta.get("speaker") or name
        # Older receipts can hold a speaker label ending at a URI scheme.
        # Keep the stored source immutable and recover the scheme for masking.
        if (
            not name
            and original
            and len(original) <= 40
            and not continuation
            and not pages
            and parts
            and parts[part].get("format") in {"text", "vtt", "srt", "json"}
            and (split := re.match(r"^" + re.escape(original) + r"\s*[:：](.*)$", body, re.S))
            and protocol_prefix(original, split[1])
            and not fields.get(("alias", original))
        ):
            original = None
        if (
            original
            and parts
            and parts[part].get("format") == "text"
            and not continuation
            and not fields.get(("alias", original))
            and layout_marker(raw)
        ):
            original, body = None, raw.strip()
        if (
            part in written
            and layout_field(
                meeting["transcript"][meta.get("char_start", a) : meta.get("char_start", a) + 80],
                original,
            )
            and not fields.get(("alias", original))
        ):
            original, body = None, raw.strip()
        if meta.get("speaker") and name and name != meta["speaker"]:
            # E.g. subtitle body "主题：…" with separate speaker metadata.
            body = raw.strip()
        turn_id = f"t{len(turns) + 1}"
        speaker = fields.get(("speaker", turn_id)) or fields.get(("alias", original)) or original
        text = fields.get(("text", turn_id)) or body or raw.strip()
        turns.append(
            {
                "id": turn_id,
                "part": part,
                **location,
                **(
                    {"topic": meta["topic"]}
                    if meta.get("topic") and a == meta.get("char_start")
                    else {}
                ),
                "speaker": speaker,
                "original_speaker": original,
                "text": text,
                "quote": raw,
                "original_text": body,
                "start": meta.get("timestamp_start"),
                "end": meta.get("timestamp_end"),
                "clock": clock,
                "char_start": a,
                "char_end": b,
                "edited": speaker != original or text != body,
                "bookmark": fields.get(("bookmark", turn_id)) == "1",
            }
        )
    pairs = bind(parts, turns)
    disabled = [
        p
        for p in pairs
        if p.get("section") and fields.get(("word_section", p["prompt_refs"][0])) == "off"
    ]
    if disabled:
        excluded = {ref for p in disabled for ref in p["prompt_refs"] + p["refs"]}
        pairs = [p for p in pairs if p["prompt_refs"][0] not in excluded]
        for t in turns:
            if t["id"] in excluded:
                t["word"].pop("group", None)
                t["word"]["disabled"] = True
    return {
        "deferred_cues": [
            t["id"]
            for t in turns
            if fields.get(("cue_review", t["id"]))
            and fields["cue_review", t["id"]] == _cue_stamp(t)
        ],
        **({"source_context": source_context} if source_context else {}),
        **({"inactive_word_pairs": disabled} if disabled else {}),
        **({"word_pairs": pairs} if pairs else {}),
        **{
            k: meeting.get(k)
            for k in (
                "title",
                "meeting_id",
                "meeting_date",
                "meeting_timezone",
                "created_at",
                "source_revision",
            )
        },
        **context,
        "imported": {k: meeting.get(k) for k in ("title", "meeting_date", "meeting_timezone")},
        "turns": turns,
        "parts": parts,
        "project_id": project_id,
        "provider": provider,
        "speakers": dict(Counter(t["speaker"] for t in turns if t["speaker"])),
        "revision": edits[-1]["revision"] if edits else 0,
        "content_revision": next(
            (
                e["revision"]
                for e in reversed(edits)
                if e["kind"]
                in {
                    "alias",
                    "text",
                    "speaker",
                    "speakers",
                    "undo_speakers",
                    "terms",
                    "undo_terms",
                    "word_section",
                    "context",
                }
            ),
            0,
        ),
        "memo": fields.get(("memo", "meeting"), ""),
        "changes": [history_item(item, undoable) for item in edits],
    }


def read_document(store, db, workspace, meeting_id):
    meeting = store._meeting_result(db, store._require(db, "meetings", workspace, meeting_id))
    parts, provider = source_parts(db, workspace, meeting)
    edits = [
        dict(row)
        for row in db.execute(
            """SELECT revision,kind,target,value,actor,created_at,source_revision FROM studio_edits
           WHERE workspace_id=? AND meeting_id=? ORDER BY revision""",
            (workspace, meeting_id),
        )
    ]
    if edits and edits[0]["source_revision"] != meeting["source_revision"]:
        raise Conflict("source changed", "source_revision_conflict")
    project = db.execute(
        "SELECT project_id FROM meeting_projects WHERE workspace_id=? AND meeting_id=?",
        (workspace, meeting_id),
    ).fetchone()
    return document(meeting, parts, edits, project[0] if project else None, provider)


def load_document(store, workspace, meeting_id):
    with store._connection() as db:
        db.execute("BEGIN")
        return read_document(store, db, workspace, meeting_id)


def check_version(doc, payload):
    if (
        payload.source_revision != doc["source_revision"]
        or payload.base_revision != doc["revision"]
    ):
        raise Conflict("reload changed document", "stale_document")


def correct(store, workspace, meeting_id, edit: Correction, actor):
    digest = _hash([actor, edit.model_dump()])
    with store._connection(write=True) as db:
        args = (workspace, meeting_id)
        prior = db.execute(
            "SELECT revision,input_hash FROM studio_edits WHERE workspace_id=? AND meeting_id=? AND request_key=?",
            (*args, edit.idempotency_key),
        ).fetchone()
        if prior:
            if prior["input_hash"] != digest:
                raise Conflict("edit replay mismatch", "idempotency_conflict")
            return {"revision": prior["revision"]}
        doc = read_document(store, db, *args)
        check_version(doc, edit)
        value = edit.value
        if edit.kind in {"speakers", "undo_speakers"}:
            value = speaker_payload(doc, edit)
        elif edit.kind in {"terms", "undo_terms"}:
            value = term_payload(doc, edit)
        elif edit.kind == "cue_review":
            from meeting_agent.studio.minutes import local_minutes

            if value not in {"later", "restore"} or (edit.target in doc["deferred_cues"]) != (
                value == "restore"
            ):
                raise ValueError("review state changed")
            if value == "later":
                minutes = local_minutes(doc)
                eligible = {
                    item["ref"]
                    for key in ("followup_cues", "followup_extra")
                    for item in minutes.get(key, ())
                }
                if edit.target not in eligible:
                    raise ValueError("not a follow-up clue")
                current = next(t for t in doc["turns"] if t["id"] == edit.target)
                value = _cue_stamp(current)
            else:
                value = ""
        elif edit.kind == "word_section":
            key = "inactive_word_pairs" if value == "on" else "word_pairs"
            if value not in {"on", "off"} or not any(
                p.get("section") and p["prompt_refs"][0] == edit.target for p in doc.get(key, ())
            ):
                raise ValueError("unknown or unchanged Word selection")
        elif edit.kind == "alias":
            if edit.target not in {t["original_speaker"] for t in doc["turns"]}:
                raise NotFound()
        elif edit.kind in {"memo", "context"}:
            if edit.target != "meeting":
                raise NotFound()
        elif edit.target not in {t["id"] for t in doc["turns"]}:
            raise NotFound()
        if edit.kind in {"speaker", "alias"} and (len(edit.value) > 100 or "\n" in edit.value):
            raise ValueError("invalid name")
        if edit.kind == "text" and len(edit.value) > 2000:
            raise ValueError("correction too long")
        if edit.kind == "bookmark" and edit.value not in {"1", ""}:
            raise ValueError("invalid bookmark")
        if edit.kind == "context":
            value = ContextFields.model_validate_json(value).model_dump_json()
        revision = doc["revision"] + 1
        db.execute(
            "INSERT INTO studio_edits VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                *args,
                revision,
                doc["source_revision"],
                edit.kind,
                edit.target,
                value,
                actor,
                _now(),
                edit.idempotency_key,
                digest,
            ),
        )
        return {"revision": revision}


def sample_input():
    """A preview only. Loading an empty workspace never writes a demo to the library."""
    lines = [
        (0, "林悦", "今天评审拾光 App 2.4 的发布范围，重点是灰度策略、首页改版和上线准备。"),
        (74, "周航", "我建议周五直接全量发布，运营同学能少排一次活动。"),
        (148, "许宁", "本轮可用性测试里，8 位体验者有 6 位先点了底部的搜索入口。"),
        (251, "许宁", "最终决定把搜索入口留在底部导航，首页只保留最近浏览和收藏。"),
        (389, "陈骁", "目前的风险是旧版安卓设备启动偏慢，冷启动还有 3.2 秒，超过了验收目标。"),
        (
            503,
            "林悦",
            "发布范围有调整，取消周五全量发布。最终决定先向 10% 的用户灰度开放，观察 48 小时再评估扩量。",
        ),
        (628, "周航", "我来整理灰度用户清单，明天交付。"),
        (762, "许宁", "我负责更新首页交互稿，截止到本周五。"),
        (905, "陈骁", "我会在下周一前提交安卓冷启动优化报告。"),
        (1021, "林悦", "全量开放的日期还没确定，等灰度数据出来后再讨论。"),
        (1164, "周航", "那我先同步运营同学，避免提前发全量公告。"),
        (1248, "林悦", "下一次碰头我们看启动时长和灰度反馈。"),
    ]
    turns = [
        {
            "text": text,
            "speaker": speaker,
            "timestamp_start": start,
            "timestamp_end": lines[i + 1][0] if i + 1 < len(lines) else 1320,
        }
        for i, (start, speaker, text) in enumerate(lines)
    ]
    return {
        "title": "拾光 App 2.4 发布评审",
        "meeting_date": "2026-12-23",
        "meeting_timezone": "Asia/Shanghai",
        "parts": [
            {
                "name": "产品评审 · 合成示例",
                "format": "json",
                "content": json.dumps({"turns": turns}, ensure_ascii=False),
            }
        ],
    }
