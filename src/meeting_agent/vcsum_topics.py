"""Project VCSum's source ``eos_index`` annotations onto exact source characters.

The raw corpus has topic boundaries: ``overall_context.txt`` carries them and
``long_train/dev/test.txt`` repeats them. The older processed transcript adapter
dropped this field. This adapter uses only context/speaker and identifier/eos
fields; summary, discussion, agenda and highlight content never enters the
transcript, labels, alignment or inference metadata.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from meeting_agent.schemas import TranscriptSegment

_IDENTIFIER = re.compile(r"[0-9]+\Z")
_CONTEXT_FILE = "vcsum_data/overall_context.txt"
_SPLIT_FILES = tuple(f"vcsum_data/long_{split}.txt" for split in ("train", "dev", "test"))


def _id(value: Any) -> str:
    if type(value) not in (int, str) or not _IDENTIFIER.fullmatch(str(value)):
        raise ValueError("VCSum identifiers must be nonnegative integer identifiers")
    return str(value)


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate VCSum source JSON key: {key}")
        result[key] = value
    return result


def _read_selected(root: Path, filename: str, source_id: str, *, fields: tuple[str, ...]):
    path = (root / filename).resolve(strict=True)
    if not path.is_relative_to(root):
        raise ValueError("VCSum source file leaves raw root")
    data = path.read_bytes()
    selected = []
    identities: dict[str, list[str]] = {}
    for line_number, line in enumerate(data.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line, object_pairs_hook=_json_object)
        if not isinstance(record, dict):
            raise ValueError("VCSum source row must be an object")
        row_id, av_num = _id(record.get("id")), _id(record.get("av_num"))
        identities.setdefault(row_id, []).append(av_num)
        if av_num == source_id:
            # Explicit projection: text labels from annotation files are unused.
            selected.append((line_number, {key: record.get(key) for key in fields}))
    return selected, identities, hashlib.sha256(data).hexdigest()


def _ends(value: Any, utterance_count: int) -> list[int]:
    if (not isinstance(value, list) or not value
            or any(type(index) is not int for index in value)):
        raise ValueError("VCSum eos_index must be a nonempty integer list")
    if (value[0] < 0 or any(left >= right for left, right in zip(value, value[1:], strict=False))
            or value[-1] != utterance_count - 1):
        raise ValueError("VCSum eos_index must increase and end at the last zero-based utterance")
    return value


def align_vcsum_topics(
    raw_root: Path, source_id: str, transcript: str,
) -> tuple[list[TranscriptSegment], dict]:
    """Return exact speaker/topic annotations and a JSON provenance audit.

    ``source_id`` is the raw numeric ``av_num``, without a ``vcsum-`` prefix.
    The README identifies eos positions as utterance topic boundaries. Their
    zero-based inclusive interpretation is independently checked against the
    last context index and an identical copy in one, and only one, long split.
    All source utterances, including empty ones skipped by the old renderer,
    retain their original indices. Empty-only topic regions are rejected.

    Only a complete byte-equivalent Unicode speaker rendering is annotated.
    A changed/missing/extra line returns no segments and a ``confidence=none``
    audit; matching text at repeated positions or timestamps is never guessed.
    Invalid source schemas or conflicting annotation copies raise ValueError.
    """
    if not isinstance(source_id, str) or not _IDENTIFIER.fullmatch(source_id):
        raise ValueError("source_id must be a raw numeric VCSum av_num string")
    root = raw_root.resolve(strict=True)
    context_rows, context_ids, context_hash = _read_selected(
        root, _CONTEXT_FILE, source_id, fields=("id", "av_num", "context", "speaker", "eos_index"))
    if len(context_rows) != 1:
        raise ValueError("VCSum source must have exactly one context row for av_num")
    context_line, record = context_rows[0]
    row_id = _id(record["id"])
    if context_ids[row_id] != [source_id]:
        raise ValueError("VCSum context row id is ambiguous or belongs to another source")
    context, speakers = record["context"], record["speaker"]
    if (not isinstance(context, list) or not context or not isinstance(speakers, list)
            or len(context) != len(speakers)):
        raise ValueError("VCSum context and speaker arrays must have equal nonzero length")
    ends = _ends(record["eos_index"], len(context))
    hashes = {_CONTEXT_FILE: context_hash}
    split_rows = []
    split_id_sources = []
    for filename in _SPLIT_FILES:
        selected, identities, digest = _read_selected(
            root, filename, source_id, fields=("id", "av_num", "eos_index"))
        hashes[filename] = digest
        split_id_sources.extend(identities.get(row_id, []))
        split_rows.extend((filename, line_number, selected_record)
                          for line_number, selected_record in selected)
    if len(split_rows) != 1 or split_id_sources != [source_id]:
        raise ValueError("VCSum annotation must have one unambiguous matching row across long splits")
    split_file, split_line, split_record = split_rows[0]
    if (_id(split_record["id"]) != row_id
            or _ends(split_record["eos_index"], len(context)) != ends):
        raise ValueError("VCSum context and long split identifier/eos_index copies disagree")

    regions = []
    segments = []
    utterances = []
    rendered = []
    cursor, topic_ordinal, source_chars = 0, 0, 0
    region_start, region_start_utterance = 0, 0
    for index, (speaker, sentences) in enumerate(zip(speakers, context, strict=True)):
        speaker_name = f"发言人{_id(speaker)}"
        if isinstance(sentences, list):
            if any(not isinstance(sentence, str) for sentence in sentences):
                raise ValueError("VCSum context sentence lists must contain only strings")
            text = "".join(sentences).strip()
        elif isinstance(sentences, str):
            # Match the existing importer's different handling of scalar text.
            text = sentences
        else:
            raise ValueError("VCSum context utterances must be strings or string lists")
        topic = f"vcsum.{source_id}.topic.{topic_ordinal + 1}"
        trace = {"utterance_index": index, "speaker": speaker_name, "topic": topic,
                 "char_start": None, "char_end": None, "content_char_start": None,
                 "content_char_end": None}
        if text:
            prefix = f"{speaker_name}: "
            line = prefix + text + "\n"
            end = cursor + len(line)
            source_chars += len(text)
            trace.update({"char_start": cursor, "char_end": end,
                          "content_char_start": cursor + len(prefix), "content_char_end": end - 1})
            segments.append(TranscriptSegment(char_start=cursor, char_end=end,
                                              speaker=speaker_name, topic=topic))
            rendered.append(line)
            cursor = end
        utterances.append(trace)
        if index == ends[topic_ordinal]:
            if cursor == region_start:
                raise ValueError("VCSum source topic contains no renderable utterances")
            regions.append({"topic": topic, "topic_id": topic, "level": 0,
                            "char_start": region_start, "char_end": cursor,
                            "utterance_start": region_start_utterance, "utterance_end": index})
            region_start, region_start_utterance = cursor, index + 1
            topic_ordinal += 1
    expected = "".join(rendered)
    exact = transcript == expected
    boundaries = [{"char_offset": right["char_start"], "left_topic": left["topic"],
                   "right_topic": right["topic"], "level": 0,
                   "after_utterance_index": left["utterance_end"],
                   "before_utterance_index": right["utterance_start"]}
                  for left, right in zip(regions, regions[1:], strict=False)]
    hash_input = "\n".join(f"{path}:{digest}" for path, digest in sorted(hashes.items()))
    audit = {
        "version": "vcsum-source-topics-v1", "source_id": source_id, "source_row_id": row_id,
        "topic_level": 0, "annotation_split": Path(split_file).stem.removeprefix("long_"),
        "source_files_sha256": hashes,
        "raw_source_sha256": hashlib.sha256(hash_input.encode()).hexdigest(),
        "transcript_sha256": hashlib.sha256(transcript.encode()).hexdigest(),
        "expected_transcript_sha256": hashlib.sha256(expected.encode()).hexdigest(),
        "source_rows": {"context_file": _CONTEXT_FILE, "context_line": context_line,
                        "annotation_file": split_file, "annotation_line": split_line},
        "source_fields_used": {"overall_context": ["id", "av_num", "context", "speaker", "eos_index"],
                               "long_split": ["id", "av_num", "eos_index"]},
        "eos_index": ends, "eos_index_convention": "zero-based inclusive utterance ends",
        "indexing_evidence": {"last_eos_equals_last_context_index": ends[-1] == len(context) - 1,
                              "context_and_long_split_eos_identical": True,
                              "covers_all_source_utterance_indices": True},
        "alignment_method": "exact-source-render" if exact else "source-render-mismatch",
        "confidence": "exact" if exact else "none",
        "exact_source_coordinate_verification": exact,
        "total_source_utterances": len(context), "rendered_source_utterances": len(segments),
        "empty_source_utterances": len(context) - len(segments),
        "aligned_source_utterances": len(segments) if exact else 0,
        "unaligned_source_utterances": 0 if exact else len(segments),
        "ambiguous_source_rows": 0, "total_source_content_chars": source_chars,
        "matched_source_content_chars": source_chars if exact else 0,
        "matched_source_char_fraction": 1.0 if exact else 0.0,
        "transcript_chars": len(transcript), "expected_transcript_chars": len(expected),
        "aligned_transcript_chars": len(transcript) if exact else 0,
        "unaligned_transcript_chars": 0 if exact else len(transcript),
        "speakers": dict(Counter(segment.speaker for segment in segments)),
        "topics": [{"id": region["topic"], "level": 0, "parent_id": None,
                    "type_ids": ["source-eos-ordinal"], "source_topic_ordinal": ordinal}
                   for ordinal, region in enumerate(regions, 1)],
        "utterance_alignments": utterances if exact else [],
        "reference_regions": regions if exact else [],
        "reference_boundaries": boundaries if exact else [],
        "errors": [] if exact else [{"kind": "source_render_mismatch",
                                     "detail": "No source coordinates assigned to a changed transcript."}],
        "limitations": "Utterance-level source boundaries have no descriptive topic labels or timestamps; "
                       "they cannot locate a topic change inside an annotated utterance.",
    }
    if exact:
        for trace in utterances:
            if trace["char_start"] is not None:
                index = trace["utterance_index"]
                raw = context[index]
                body = "".join(raw).strip() if isinstance(raw, list) else raw
                if transcript[trace["content_char_start"]:trace["content_char_end"]] != body:
                    raise ValueError("VCSum source content does not match audited character coordinates")
    return (segments if exact else []), audit
