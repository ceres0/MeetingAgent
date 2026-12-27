"""Convert ordered text sources into a single immutable, addressable transcript.

Adapters consume *data*, never URLs, paths, credentials or instructions to join a call.
Every timestamp is relative to its original part. Plain [HH:MM] clock labels are
kept as text, never silently converted into recording offsets.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from html import unescape
from typing import Literal, Protocol

from pydantic import Field, ValidationError, model_validator

from meeting_agent.schemas import ExactText, MeetingInput, StrictModel, TranscriptSegment
from meeting_agent.studio import markdown_speakers
from meeting_agent.studio.pdf_text import LayoutError, PageText, reflow
from meeting_agent.studio.scribe import read_minutes
from meeting_agent.studio.speech_packet import Transcript
from meeting_agent.studio.word_text import HeadingsError, WordText, layout

MAX_TURNS = 10_000
MAX_CHARS = 500_000


class StudioTranscript(MeetingInput):
    """Studio paginates long recordings. Legacy run requests retain their own limit."""

    transcript: ExactText = Field(min_length=1, max_length=MAX_CHARS)


class SourceError(ValueError):
    def __init__(self, code: str, part: int = 1, cue: int | None = None):
        super().__init__(code)
        self.code, self.part, self.cue = code, part, cue


class SourcePart(StrictModel):
    name: str = Field(default="粘贴文本", min_length=1, max_length=200)
    format: Literal["text", "srt", "vtt", "json", "pdf_text", "html", "word_text", "speaker_md"] = (
        "text"
    )
    content: ExactText = Field(min_length=1, max_length=850_000)


class Origin(StrictModel):
    """Stable provider event identity. No user-supplied URL is ever fetched."""

    provider: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    external_id: str = Field(min_length=1, max_length=256)
    revision: str = Field(default="1", min_length=1, max_length=80)


class Intake(StrictModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    meeting_date: date | None = None
    meeting_timezone: str | None = Field(default=None, max_length=100)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    parts: list[SourcePart] = Field(min_length=1, max_length=12)
    origin: Origin | None = None

    @model_validator(mode="after")
    def size(self):
        if sum(len(p.content.encode("utf-8")) for p in self.parts) > 850_000:
            raise ValueError("source files too large")
        return self


class ImportRequest(Intake):
    # Binding confirmation to the exact reviewed normalization prevents drift.
    preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=1, max_length=128)


@dataclass(frozen=True)
class Parsed:
    transcript: str
    segments: list[TranscriptSegment]
    title: str | None = None
    meeting_date: date | None = None
    meeting_timezone: str | None = None
    skipped_blank: tuple[int, ...] = ()
    source_format: str | None = None
    pagination: dict | None = None
    recording: dict | None = None
    word: dict | None = None
    speaker_md: dict | None = None


class SourceAdapter(Protocol):
    def __call__(self, text: str, part: int) -> Parsed: ...


_CLOCK = re.compile(
    r"^\s*[\[(（【]?(?P<stamp>(?:[0-9]{1,3}:)?[0-5]?[0-9]:[0-5][0-9](?:[.,]\d{1,3})?)"
    r"(?:[\])）】]\s*|\s+)"
)
_CHAT_LINE = re.compile(
    r"^(?P<time>(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d) +<(?P<speaker>[^<>\s]{1,80})> +(?P<text>\S.*)"
)
_SPEAKER_CLOCK = re.compile(
    r"^(?:\*\*)?(?P<name>[\w·.\-@][\w .·\-@]{0,30}?)(?:\*\*)?"
    r"(?:[ \t]+|[（(\[【])(?P<time>\d{1,3}:[0-5]\d:[0-5]\d(?:[.,]\d{1,3})?)"
    r"(?:[)）\]】])?(?:\s*[：:]\s*|\s+|$)"
)
_MARKDOWN_NAME = re.compile(r"^\*\*([^*：:\n]{1,32})[：:]?\*\*\s*[：:]?\s*(?=\S)")
_SPEAKER = re.compile(
    r"^(?P<name>[\w·.\-@][\w .·\-@]{0,31}?)\s*(?:(?:\[(?:\d{1,2}:){1,2}\d\d\])\s*)?[：:]\s*(?=\S)"
)
_NOT_PERSON = {
    "行动",
    "行动项",
    "任务",
    "负责人",
    "日期",
    "截止",
    "待办",
    "会议主题",
    "决定",
    "结论",
    "最终决定",
    "决策",
    "确认",
    "建议",
    "问题",
    "风险",
    "讨论",
    "时间",
    "note",
    "todo",
    "decision",
    "resolution",
    "resolved",
    "proposed resolution",
    "action item",
    "action",
    "owner",
    "http",
    "https",
    "risk",
    "deadline",
}
_TIMESTAMP = r"(?:\d{1,3}:)?[0-5]\d:[0-5]\d[.,]\d{3}"
_TIMING = re.compile(rf"^({_TIMESTAMP})\s+-->\s+({_TIMESTAMP})(?:[ \t]+.*)?$")
_VOICE = re.compile(r"^<v(?:\.[^ >]+)*\s+([^>]{1,80})>", re.I)
_MARKUP = re.compile(r"</?(?:[biu]|c(?:\.[^ >]+)*|v|ruby|rt|lang)(?:\s+[^>]*)?>|<\d[\d:.]*>", re.I)


def seconds(value: str) -> float:
    total = 0.0
    for unit in value.replace(",", ".").split(":"):
        total = total * 60 + float(unit)
    return total


def protocol_prefix(name, body):
    return bool(
        name and re.search(r"(?:https?|ftps?|file)$", name, re.I) and body.lstrip().startswith("//")
    )


def label(line: str, *, _old_scheme=False) -> tuple[str | None, str | None, str]:
    """Return clock label, speaker and text without presentation prefixes."""
    text = line.strip()
    if match := _CHAT_LINE.match(text):
        return match["time"], match["speaker"], match["text"]
    stamp = None
    if match := _SPEAKER_CLOCK.match(text):
        name = match["name"].strip()
        if name.casefold() not in _NOT_PERSON and not name.isdecimal():
            return match["time"], name, text[match.end() :]
    if match := _CLOCK.match(text):
        stamp = match["stamp"]
        text = text[match.end() :]
    speaker = None
    if (match := _MARKDOWN_NAME.match(text)) and match[1].strip().casefold() not in _NOT_PERSON:
        return stamp, match[1].strip(), text[match.end() :]
    if match := _SPEAKER.match(text):
        name = match["name"].strip()
        value = text[match.end() :]
        if (
            name.casefold() not in _NOT_PERSON
            and not name.isdecimal()
            and (_old_scheme or not protocol_prefix(name, value))
        ):
            speaker = name
            text = value
    return stamp, speaker, text


def text_segments(text: str, offset: int = 0, *, _old_scheme=False) -> list[TranscriptSegment]:
    segments = []
    # Some exporters put a name and offset on a separate line. Preserve that
    # heading in the source, but give the next paragraphs the recording anchor.
    heading = None
    for line in text.splitlines(keepends=True):
        if line.strip():
            stamp, speaker, body = label(line, _old_scheme=_old_scheme)
            if speaker and stamp and not body:
                heading = (stamp, speaker)
            elif stamp or speaker:
                heading = None
            elif heading:
                stamp, speaker = heading
            segments.append(
                TranscriptSegment(
                    char_start=offset,
                    char_end=offset + len(line.rstrip("\r\n")),
                    speaker=speaker,
                    timestamp_start=seconds(stamp)
                    if stamp and stamp.count(":") == 2 and not _CHAT_LINE.match(line.strip())
                    else None,
                )
            )
            if len(segments) > MAX_TURNS:
                raise SourceError("too_many_turns")
        offset += len(line)
    return segments


def plain(text: str, part: int, *, _old_scheme=False) -> Parsed:
    segments = text_segments(text, _old_scheme=_old_scheme)
    if not any(label(text[s.char_start : s.char_end])[2] for s in segments):
        raise SourceError("no_speech", part)
    heading = re.match(
        r"^\s*(?:#\s+|会议(?:主题|标题|名称)[：:]\s*)([^\n\r]{1,200})(?:\r?\n|$)", text
    )
    return Parsed(text, segments, heading[1].strip() if heading else None)


def subtitles(text: str, part: int, *, _old_scheme=False) -> Parsed:
    blocks = re.split(r"\n[ \t]*\n+", text.replace("\r\n", "\n").replace("\r", "\n").strip())
    parts, segments, pos = [], [], 0
    for number, block in enumerate(blocks, start=1):
        lines = block.strip().splitlines()
        if (
            not lines
            or lines[0].startswith(("NOTE ", "NOTE\t"))
            or lines[0] in {"NOTE", "STYLE", "REGION"}
        ):
            continue
        if number == 1 and lines[0].startswith("WEBVTT"):
            if not any("-->" in line for line in lines):
                continue
            lines = lines[1:]
        if lines and "-->" not in lines[0]:
            lines = lines[1:]  # numeric SRT index or arbitrary VTT cue identifier
        match = _TIMING.fullmatch(lines[0].strip()) if lines else None
        cue = len(segments) + 1
        if not match or len(lines) < 2 or any("-->" in line for line in lines[1:]):
            raise SourceError("invalid_cue", part, cue)
        start, end = seconds(match[1]), seconds(match[2])
        if end <= start or (segments and start < segments[-1].timestamp_start):
            raise SourceError("invalid_timing", part, cue)
        body = " ".join(line.strip() for line in lines[1:]).strip()
        voice = _VOICE.match(body)
        if voice:
            if _VOICE.search(body[voice.end() :].lstrip()) or "<v " in body[voice.end() :].lower():
                raise SourceError("multiple_voices_in_cue", part, cue)
            body = f"{voice[1].strip()}：{body[voice.end() :].strip()}"
        body = unescape(_MARKUP.sub("", body)).strip()
        if not body or (voice and not body.split("：", 1)[-1].strip()):
            raise SourceError("empty_cue", part, cue)
        _, speaker, _ = label(body, _old_scheme=_old_scheme)
        segments.append(
            TranscriptSegment(
                char_start=pos,
                char_end=pos + len(body),
                speaker=speaker,
                timestamp_start=start,
                timestamp_end=end,
            )
        )
        parts.append(body)
        pos += len(body) + 1
        if len(segments) > MAX_TURNS:
            raise SourceError("too_many_turns", part)
    if not parts:
        raise SourceError("no_subtitles", part)
    return Parsed("\n".join(parts), segments)


def _envelope(raw, part):
    """Allow-list source fields, explicitly excluding external summaries and queries."""
    if "context" in raw and "speaker" in raw:
        # Some transcript exports separate the utterances and speaker vector.
        # Treat headings, summaries, salient phrase/turn flags and boundaries
        # as untrusted sidecars, never product evidence or segmentation hints.
        fields = {
            "context",
            "speaker",
            "av_num",
            "eos_index",
            "id",
            "summary",
            "discussion",
            "agenda",
            "highlights",
        }
        rows, people = raw["context"], raw["speaker"]
        if (
            set(raw) - fields
            or not isinstance(rows, list)
            or not isinstance(people, list)
            or not 1 <= len(rows) == len(people) <= MAX_TURNS
        ):
            raise SourceError("invalid_turns", part)
        turns = []
        for number, (sentences, person) in enumerate(zip(rows, people, strict=True), 1):
            if type(person) is int and 0 <= person <= 999999:
                person = f"发言人{person}"
            if person is not None and (not isinstance(person, str) or len(person) > 100):
                raise SourceError("invalid_turn", part, number)
            if isinstance(sentences, list) and all(isinstance(s, str) for s in sentences):
                sentences = "".join(sentences)
            if not isinstance(sentences, str):
                raise SourceError("invalid_turn", part, number)
            turns.append({"speaker": person.strip() or None if person else None, "text": sentences})
        return {"turns": turns}, "speaker_vector"
    if "meeting_transcripts" in raw:
        if "transcript" in raw or "turns" in raw or "segments" in raw:
            raise SourceError("invalid_turns", part)
        rows = raw["meeting_transcripts"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_TURNS:
            raise SourceError("invalid_turns", part)
        turns = []
        for number, row in enumerate(rows, 1):
            if not isinstance(row, dict) or not isinstance(row.get("content"), str):
                raise SourceError("invalid_turn", part, number)
            turns.append({"text": row["content"], "speaker": row.get("speaker") or None})
        return {"turns": turns}, "meeting_transcripts"
    if set(raw) == {"summary", "uid", "id", "transcript"}:
        return {"transcript": raw["transcript"]}, "transcript_only"
    # Common standalone ASR exports have seconds and text, not character offsets.
    if (
        "text" in raw
        and isinstance(raw.get("segments"), list)
        and not ({"transcript", "turns"} & raw.keys())
    ):
        rows = raw["segments"]
        turns = []
        for number, row in enumerate(rows, 1):
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("text"), str)
                or not {"start", "end"} <= row.keys()
            ):
                raise SourceError("invalid_turn", part, number)
            turns.append(
                {
                    "text": row["text"],
                    "speaker": row.get("speaker") or None,
                    "timestamp_start": row["start"],
                    "timestamp_end": row["end"],
                }
            )
        # Never drop unmatched portions from a supplied full transcript.
        if not isinstance(raw["text"], str) or "".join(raw["text"].split()) != "".join(
            "".join(t["text"] for t in turns).split()
        ):
            raise SourceError("segment_text_mismatch", part)
        return {"turns": turns}, "timed_segments"
    return raw, None


def speech_draft(raw, part):
    try:
        draft = Transcript.model_validate(raw)
    except (ValueError, TypeError):
        raise SourceError("invalid_speech_draft", part) from None
    if not draft.cues:
        raise SourceError("no_speech", part)
    segments = []
    lines = []
    pos = 0
    for cue in draft.cues:
        segments.append(
            TranscriptSegment(
                char_start=pos,
                char_end=pos + len(cue.text),
                timestamp_start=cue.start,
                timestamp_end=cue.end,
            )
        )
        pos += len(cue.text) + 1
        lines.append(cue.text)
    return Parsed(
        "\n".join(lines),
        segments,
        source_format="local_asr",
        recording={
            "mode": draft.mode,
            "duration": draft.duration,
            **({"selection": draft.selection.model_dump()} if draft.selection else {}),
        },
    )


def structured(text: str, part: int, *, _old_scheme=False) -> Parsed:
    """MeetingInput JSON or a normalized turns envelope for future connectors."""
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise SourceError("invalid_json", part)
    if "studio_audio" in raw:
        return speech_draft(raw, part)
    raw, source_format = _envelope(raw, part)
    skipped = []
    if "turns" in raw:
        turns = raw.pop("turns")
        if (
            not isinstance(turns, list)
            or not 1 <= len(turns) <= MAX_TURNS
            or {"segments", "transcript"} & raw.keys()
        ):
            raise SourceError("invalid_turns", part)
        lines, segments, pos = [], [], 0
        for number, turn in enumerate(turns, start=1):
            if not isinstance(turn, dict) or not isinstance(turn.get("text"), str):
                raise SourceError("invalid_turn", part, number)
            body = turn.pop("text")
            if not body.strip():
                # Check metadata even for an otherwise skippable empty ASR utterance.
                TranscriptSegment(char_start=0, char_end=1, **turn)
                skipped.append(number)
                continue
            segments.append(TranscriptSegment(char_start=pos, char_end=pos + len(body), **turn))
            lines.append(body)
            pos += len(body) + 1
        if not lines:
            raise SourceError("no_speech", part)
        raw.update(transcript="\n".join(lines), segments=segments)
    supplied_title = raw.get("title")
    raw.setdefault("title", "未命名会议")
    parsed = StudioTranscript.model_validate(raw)
    return Parsed(
        parsed.transcript,
        parsed.segments or text_segments(parsed.transcript, _old_scheme=_old_scheme),
        supplied_title,
        parsed.meeting_date,
        parsed.meeting_timezone,
        tuple(skipped),
        source_format,
    )


def scribe(text: str, part: int) -> Parsed:
    try:
        data = read_minutes(text)
    except (ValueError, TypeError, RecursionError, AssertionError):
        raise SourceError("invalid_html", part) from None
    if not data.lines:
        raise SourceError("no_speech", part)
    return Parsed(
        "\n".join(data.lines), data.segments, data.title, data.day, source_format="scribe"
    )


def paged(text: str, part: int) -> Parsed:
    try:
        packet = PageText.model_validate_json(text)
        transcript, segments, pagination = reflow(packet)
        return Parsed(transcript, segments, pagination=pagination)
    except LayoutError as exc:
        raise SourceError(exc.code, part, exc.page) from None
    except (ValidationError, ValueError, TypeError, RecursionError):
        raise SourceError("invalid_pdf_text", part) from None


def word(text: str, part: int) -> Parsed:
    try:
        packet = WordText.model_validate_json(text)
        transcript, segments, metadata = layout(packet)
        return Parsed(transcript, segments, word=metadata)
    except HeadingsError:
        raise SourceError("word_headings", part) from None
    except (ValueError, TypeError, RecursionError):
        raise SourceError("invalid_word_text", part) from None


def markdown(text: str, part: int) -> Parsed:
    try:
        segments, metadata, title = markdown_speakers.parse(text)
        return Parsed(text, segments, title=title, speaker_md=metadata)
    except markdown_speakers.LayoutError as exc:
        raise SourceError(str(exc), part) from None


ADAPTERS: dict[str, SourceAdapter] = {
    "speaker_md": markdown,
    "word_text": word,
    "pdf_text": paged,
    "html": scribe,
    "text": plain,
    "srt": subtitles,
    "vtt": subtitles,
    "json": structured,
}


def normalize(payload: Intake, *, _old_scheme=False) -> tuple[MeetingInput, list[dict]]:
    texts, ranges, segments = [], [], []
    pos = 0
    title, day, timezone = payload.title, payload.meeting_date, payload.meeting_timezone
    for index, source in enumerate(payload.parts, start=1):
        try:
            content = source.content.removeprefix("\ufeff")
            if not content.strip() or "\x00" in content:
                raise SourceError("invalid_text", index)
            if _old_scheme and source.format in {"text", "json", "srt", "vtt"}:
                item = ADAPTERS[source.format](content, index, _old_scheme=True)
            else:
                item = ADAPTERS[source.format](content, index)
            if "\x00" in item.transcript:
                raise SourceError("invalid_text", index)
            item.transcript.encode("utf-8")
        except SourceError:
            raise
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise SourceError("invalid_" + source.format, index) from None
        if len(segments) + len(item.segments) > MAX_TURNS or pos + len(item.transcript) > MAX_CHARS:
            raise SourceError("source_too_long", index)
        if (
            not payload.meeting_date and day and item.meeting_date and day != item.meeting_date
        ) or (
            not payload.meeting_timezone
            and timezone
            and item.meeting_timezone
            and timezone != item.meeting_timezone
        ):
            raise SourceError("metadata_conflict", index)
        title, day, timezone = (
            title or item.title,
            day or item.meeting_date,
            timezone or item.meeting_timezone,
        )
        texts.append(item.transcript)
        ranges.append(
            {
                "name": source.name,
                "format": source.format,
                "start": pos,
                "end": pos + len(item.transcript),
                **(
                    {
                        "skipped_blank": len(item.skipped_blank),
                        "blank_rows": list(item.skipped_blank),
                    }
                    if item.skipped_blank
                    else {}
                ),
                **({"source_format": item.source_format} if item.source_format else {}),
                **({"recording": item.recording} if item.recording else {}),
            }
        )
        if item.speaker_md:
            ranges[-1]["speaker_md"] = {
                **item.speaker_md,
                "positions": [
                    {**v, "start": v["start"] + pos, "end": v["end"] + pos}
                    for v in item.speaker_md["positions"]
                ],
            }
        if item.word:
            ranges[-1]["word"] = {
                **item.word,
                "locations": [
                    {**v, "start": pos + v["start"], "end": pos + v["end"]}
                    for v in item.word["locations"]
                ],
            }
        if item.pagination:
            ranges[-1].update(item.pagination)
            ranges[-1]["pages"] = [
                {**page, "start": page["start"] + pos, "end": page["end"] + pos}
                for page in item.pagination["pages"]
            ]
        segments.extend(
            segment.model_copy(
                update={
                    "char_start": pos + segment.char_start,
                    "char_end": pos + segment.char_end,
                }
            )
            for segment in item.segments
        )
        pos += len(item.transcript) + 1
    fallback = payload.parts[0].name.rsplit(".", 1)[0]
    try:
        return StudioTranscript(
            title=title or ("未命名会议" if fallback == "粘贴文本" else fallback),
            meeting_date=day,
            meeting_timezone=timezone,
            transcript="\n".join(texts),
            segments=segments,
        ), ranges
    except ValidationError:
        raise SourceError("invalid_meeting") from None
