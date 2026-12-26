"""Align AMI's source topic annotations with verbatim transcript coordinates.

Only words, dialogue acts, topics and speaker metadata are read. In particular,
the adapter never reads summaries, extractive links or evaluation answers.
The renderer follows the corpus importer: acts ordered by (start, source id),
one timestamp/speaker line per act, punctuation attached to the preceding word.
An exact complete rendering proves alignment even for repeated words. If the
transcript differs, only unique exact lines are accepted; ambiguous regions are
left unannotated. Timestamps alone never establish character coordinates.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from meeting_agent.schemas import TranscriptSegment

_NITE = "{http://nite.sourceforge.net/}"
_HREF = re.compile(r"([^#]+)#id\(([^)]+)\)(?:\.\.id\(([^)]+)\))?\Z")
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]+\Z")
_ROLES = {"PM": "Project Manager", "ID": "Industrial Designer",
          "UI": "UI Designer", "ME": "Marketing Expert"}


@dataclass(frozen=True)
class _Word:
    id: str
    text: str
    start: float | None
    end: float | None
    punctuation: bool


@dataclass
class _Act:
    id: str
    speaker: str
    start: float
    line: str
    # Coordinates within line, excluding generated prefixes and whitespace.
    words: list[tuple[_Word, int, int]]


class _Source:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        self.files: dict[str, str] = {}
        self.errors: list[dict] = []

    def read(self, relative: str) -> ET.Element:
        path = (self.root / relative).resolve(strict=True)
        if not path.is_relative_to(self.root):
            raise ValueError(f"AMI source path leaves raw root: {relative}")
        data = path.read_bytes()
        # ElementTree does not fetch external entities; reject declarations too.
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise ValueError(f"XML entity declarations are unsupported: {relative}")
        self.files[relative] = hashlib.sha256(data).hexdigest()
        return ET.fromstring(data)


def _time(value: str | None) -> float | None:
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError("AMI word timestamp must be finite and nonnegative")
    return number


def _references(href: str, word_files: dict[str, list[_Word]]) -> list[_Word]:
    match = _HREF.fullmatch(href)
    if match is None:
        raise ValueError(f"invalid AMI word reference: {href}")
    filename, start, end = match.groups()
    # References are resolved against an explicit inventory, never as paths.
    if filename not in word_files:
        raise ValueError(f"word reference outside selected meeting: {filename}")
    words = word_files[filename]
    positions = {word.id: i for i, word in enumerate(words)}
    if start not in positions or (end is not None and end not in positions):
        raise ValueError(f"unknown source word id: {href}")
    left, right = positions[start], positions[end or start]
    if right < left:
        raise ValueError(f"reversed source word range: {href}")
    return words[left:right + 1]


def _load_words(source: _Source, meeting: str) -> dict[str, list[_Word]]:
    files = {}
    for path in sorted((source.root / "words").glob(f"{meeting}.*.words.xml")):
        agent = path.name.removeprefix(f"{meeting}.").removesuffix(".words.xml")
        if not _IDENTIFIER.fullmatch(agent):
            raise ValueError("invalid AMI speaker identifier")
        words = []
        seen: set[str] = set()
        for item in source.read(f"words/{path.name}"):
            word_id = item.get(f"{_NITE}id")
            if not word_id:
                continue
            if word_id in seen:
                raise ValueError(f"duplicate source word id: {word_id}")
            seen.add(word_id)
            words.append(_Word(
                word_id, (item.text or "").strip() if item.tag == "w" else "",
                _time(item.get("starttime")), _time(item.get("endtime")),
                item.get("punc") == "true",
            ))
        files[path.name] = words
    if not files:
        raise ValueError(f"no AMI source word files for {meeting}")
    word_ids = [word.id for words in files.values() for word in words]
    if len(word_ids) != len(set(word_ids)):
        raise ValueError("duplicate source word ids across speaker files")
    return files


def _load_acts(source: _Source, meeting: str, files: dict[str, list[_Word]]) -> list[_Act]:
    speakers = {}
    for item in source.read("corpusResources/meetings.xml"):
        if item.get("observation") == meeting:
            for speaker in item:
                agent = speaker.get("nxt_agent")
                if agent:
                    role = speaker.get("role") or ""
                    speakers[agent] = _ROLES.get(role, role or f"Speaker {agent}")
    if not speakers:
        raise ValueError(f"no AMI speaker metadata for {meeting}")
    acts = []
    for agent, speaker in sorted(speakers.items()):
        if not _IDENTIFIER.fullmatch(agent):
            raise ValueError("invalid AMI speaker identifier")
        path = f"dialogueActs/{meeting}.{agent}.dialog-act.xml"
        if not (source.root / path).exists():
            continue
        for item in source.read(path):
            act_id = item.get(f"{_NITE}id")
            if not act_id:
                continue
            words = []
            try:
                for child in item.findall(f"{_NITE}child"):
                    match = _HREF.fullmatch(child.get("href", ""))
                    if match is None or match[1] != f"{meeting}.{agent}.words.xml":
                        raise ValueError("dialogue act word reference does not match its speaker")
                    words.extend(_references(child.get("href", ""), files))
            except ValueError as exc:
                source.errors.append({"kind": "invalid_act_reference", "id": act_id,
                                      "detail": str(exc)})
                continue
            times = [word.start for word in words if word.start is not None]
            if not times or not any(word.text for word in words):
                continue
            start = min(times)
            seconds = int(start * 1000) // 1000
            prefix = f"[{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}] {speaker}: "
            text = prefix
            located = []
            for word in words:
                if not word.text:
                    continue
                if located and not word.punctuation and not word.text.startswith("'"):
                    text += " "
                left = len(text)
                text += word.text
                located.append((word, left, len(text)))
            acts.append(_Act(act_id, speaker, start, text, located))
    acts.sort(key=lambda act: (act.start, act.id))
    if len({act.id for act in acts}) != len(acts):
        raise ValueError("duplicate AMI dialogue act ids")
    return acts


def _load_topics(source: _Source, meeting: str, files: dict[str, list[_Word]]):
    topics: dict[str, dict] = {}
    assignments: dict[str, set[tuple[str, ...]]] = defaultdict(set)

    def visit(element: ET.Element, ancestors: tuple[str, ...]):
        topic_id = element.get(f"{_NITE}id")
        if not topic_id or topic_id in topics:
            raise ValueError("missing or duplicate AMI topic id")
        path = (*ancestors, topic_id)
        types = []
        for pointer in element.findall(f"{_NITE}pointer"):
            if pointer.get("role") != "scenario_topic_type":
                continue
            match = _HREF.fullmatch(pointer.get("href", ""))
            if match is None or match[1] != "default-topics.xml" or match[3]:
                raise ValueError("invalid AMI topic type reference")
            types.append(match[2])
        topics[topic_id] = {"id": topic_id, "type_ids": types, "level": len(ancestors),
                            "parent_id": ancestors[-1] if ancestors else None}
        for child in element.findall(f"{_NITE}child"):
            try:
                words = _references(child.get("href", ""), files)
            except ValueError as exc:
                source.errors.append({"kind": "invalid_topic_reference", "id": topic_id,
                                      "detail": str(exc)})
                continue
            for word in words:
                assignments[word.id].add(path)
        for nested in element.findall("topic"):
            visit(nested, path)

    for element in source.read(f"topics/{meeting}.topic.xml").findall("topic"):
        visit(element, ())
    return topics, assignments


def _align_lines(acts: list[_Act], lines: list[str]) -> tuple[dict[int, _Act], int, bool]:
    if [act.line for act in acts] == lines:
        return dict(enumerate(acts)), 0, True
    candidates: dict[str, list[_Act]] = defaultdict(list)
    for act in acts:
        candidates[act.line].append(act)
    counts = Counter(lines)
    matched = {}
    ambiguous = 0
    for index, line in enumerate(lines):
        source_candidates = candidates.get(line, [])
        if len(source_candidates) == 1 and counts[line] == 1:
            matched[index] = source_candidates[0]
        elif source_candidates:
            ambiguous += 1
    return matched, ambiguous, False


def align_ami_topics(
    raw_root: Path, meeting_id: str, transcript: str, *, topic_level: int = 0,
) -> tuple[list[TranscriptSegment], dict]:
    """Return ordered annotations and a JSON-serializable provenance audit.

    ``topic_level=0`` uses top-level source topics. At deeper levels words that
    have no annotation at that exact level remain unlabeled; they are not
    assigned to a guessed subtopic. ``segment.topic`` is the stable source id;
    its type and hierarchy are available in ``audit['topics']``.

    ``reference_boundaries`` contains only transitions between adjacent verified
    topic regions. ``word_alignments`` allows every raw token and character span
    to be independently rechecked. Prefixes/newlines are covered by segments but
    explicitly excluded from matched-word-character counts.
    """
    if not _IDENTIFIER.fullmatch(meeting_id):
        raise ValueError("meeting_id must be a simple AMI identifier")
    if not isinstance(topic_level, int) or isinstance(topic_level, bool) or topic_level < 0:
        raise ValueError("topic_level must be a nonnegative integer")
    source = _Source(raw_root)
    files = _load_words(source, meeting_id)
    acts = _load_acts(source, meeting_id, files)
    topics, assignments = _load_topics(source, meeting_id, files)
    lines_with_ends = transcript.splitlines(keepends=True)
    lines = [line.rstrip("\r\n") for line in lines_with_ends]
    aligned, ambiguous_lines, exact_render = _align_lines(acts, lines)
    segments: list[TranscriptSegment] = []
    word_audit = []
    ambiguous_topics: set[str] = set()
    cursor = 0
    for index, original_line in enumerate(lines_with_ends):
        act = aligned.get(index)
        if act is None:
            cursor += len(original_line)
            continue
        located = []
        for word, left, right in act.words:
            paths = assignments.get(word.id, set())
            options = {path[topic_level] for path in paths if len(path) > topic_level}
            topic = next(iter(options)) if len(options) == 1 else None
            if len(options) > 1:
                ambiguous_topics.add(word.id)
            # This assertion checks content, not a timestamp approximation.
            if transcript[cursor + left:cursor + right] != word.text:
                raise ValueError("source word does not match transcript coordinates")
            located.append((word, cursor + left, cursor + right, topic))
            word_audit.append({
                "word_id": word.id, "dialogue_act_id": act.id,
                "char_start": cursor + left, "char_end": cursor + right,
                "speaker": act.speaker, "timestamp_start": word.start,
                "timestamp_end": word.end, "topic": topic,
                "topic_paths": [list(path) for path in sorted(paths)],
            })
        # Split an act inside its own words when a source topic changes.
        group_start = 0
        for position in range(1, len(located) + 1):
            if position < len(located) and located[position][3] == located[group_start][3]:
                continue
            group = located[group_start:position]
            starts = [word.start for word, *_ in group if word.start is not None]
            ends = [word.end for word, *_ in group if word.end is not None]
            segment_start = cursor if group_start == 0 else group[0][1]
            segment_end = (cursor + len(original_line) if position == len(located)
                           else located[position][1])
            timestamp_start = min(starts) if starts else None
            timestamp_end = max(ends) if ends else None
            if (timestamp_start is not None and timestamp_end is not None
                    and timestamp_end < timestamp_start):
                source.errors.append({"kind": "invalid_word_time_range", "id": act.id})
                timestamp_start = timestamp_end = None
            segments.append(TranscriptSegment(
                char_start=segment_start, char_end=segment_end, speaker=act.speaker,
                timestamp_start=timestamp_start, timestamp_end=timestamp_end, topic=group[0][3],
            ))
            group_start = position
        cursor += len(original_line)

    regions: list[dict] = []
    for segment in segments:
        if (regions and regions[-1]["topic"] == segment.topic
                and regions[-1]["char_end"] == segment.char_start):
            regions[-1]["char_end"] = segment.char_end
        else:
            regions.append({"char_start": segment.char_start, "char_end": segment.char_end,
                            "topic": segment.topic, "topic_id": segment.topic,
                            "level": topic_level})
    boundaries = [
        {"char_offset": right["char_start"], "left_topic": left["topic"],
         "right_topic": right["topic"], "level": topic_level}
        for left, right in zip(regions, regions[1:], strict=False)
        if left["char_end"] == right["char_start"] and left["topic"] and right["topic"]
    ]
    all_words = {word.id: word for words in files.values() for word in words if word.text}
    matched_ids = {word["word_id"] for word in word_audit}
    rendered_ids = {word.id for act in acts for word, *_ in act.words}
    matched_chars = sum(len(all_words[word_id].text) for word_id in matched_ids)
    source_chars = sum(len(word.text) for word in all_words.values())
    annotated_chars = sum(word["char_end"] - word["char_start"] for word in word_audit
                          if word["topic"] is not None)
    file_hash_input = "\n".join(f"{name}:{digest}" for name, digest in sorted(source.files.items()))
    audit = {
        "version": "ami-source-topics-v1", "meeting_id": meeting_id,
        "topic_level": topic_level, "topics": list(topics.values()),
        "source_files_sha256": source.files,
        "raw_source_sha256": hashlib.sha256(file_hash_input.encode()).hexdigest(),
        "transcript_sha256": hashlib.sha256(transcript.encode()).hexdigest(),
        "alignment_method": "exact-source-render" if exact_render else "unique-exact-lines",
        "exact_source_coordinate_verification": True,
        "confidence": ("none" if not word_audit else "exact"
                       if exact_render and not source.errors and not ambiguous_topics
                       else "partial-exact"),
        "total_source_words": len(all_words), "matched_source_words": len(matched_ids),
        "unaligned_source_words": len(all_words) - len(matched_ids),
        "source_words_without_rendered_act": len(set(all_words) - rendered_ids),
        "unaligned_rendered_source_words": len(rendered_ids - matched_ids),
        "total_source_word_chars": source_chars, "matched_source_word_chars": matched_chars,
        "matched_source_char_fraction": matched_chars / source_chars if source_chars else 0.0,
        "matched_word_occurrences": len(word_audit), "annotated_word_chars": annotated_chars,
        "transcript_chars": len(transcript),
        "aligned_transcript_chars": sum(s.char_end - s.char_start for s in segments),
        "unaligned_transcript_chars": len(transcript) - sum(s.char_end - s.char_start for s in segments),
        "source_act_count": len(acts), "aligned_act_count": len(aligned),
        "unaligned_transcript_lines": len(lines) - len(aligned),
        "ambiguous_transcript_lines": ambiguous_lines,
        "ambiguous_topic_words": len(ambiguous_topics),
        "unlabeled_aligned_word_occurrences": sum(word["topic"] is None for word in word_audit),
        "errors": source.errors, "word_alignments": word_audit,
        "reference_regions": regions, "reference_boundaries": boundaries,
    }
    return segments, audit
