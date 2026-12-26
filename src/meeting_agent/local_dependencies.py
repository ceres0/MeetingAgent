"""Conservative source-only direct dependencies; no questions, gold or model calls.

Rules distinguish required interpretation links from unresolved surface cues.
Confidence describes a rule match, not human-verified semantic correctness.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass

from meeting_agent.chunk_context import _content, dependency_reason
from meeting_agent.chunking import _sentence_spans, _structure

VERSION = "local-direct-dependencies-v1"
_POLAR = re.compile(
    r"^(?:(?:so|well|and|but)\s*[,，]?\s*)?(?:is|are|was|were|do|does|did|can|could|should|would|will|have|has)\b|(?:是否|是不是|能否|可否)|(?:可以吗|对吗|好吗)[？?]$",
    re.I,
)
_ACK = re.compile(
    r"^(?:(?:yes|yeah|yep|no|nope|correct|exactly|agreed)[\s,.!?]*)+$|^(?:是的|不是|没错|同意|对)[，。！!\s]*$",
    re.I,
)
_PROPOSE = re.compile(r"\b(?:propose|suggest|recommend|let's)\b|(?:建议|提议|提案)", re.I)
_CONFIRM = re.compile(r"^(?:agreed|I agree|同意|我同意)[.!。！\s]*$", re.I)
_CONDITION = re.compile(r"^(?:if\b|unless\b|only if\b|如果|只有|除非)", re.I)
_CONSEQUENT = re.compile(r"^(?:then\b|otherwise\b|那么|才(?:能|会)|否则)", re.I)
_NOMINAL = re.compile(
    r"^(?:this|that) (proposal|option|condition|requirement|plan)\b|^(这(?:个|项)|该)(方案|条件|要求|计划)",
    re.I,
)
_CORRECTION = re.compile(
    r"^(?:no[, ]+|correction[: ,]+|更正[：，]?|不对[，：]?).*?(\d+(?:\.\d+)?).*?(?:not|不是)\s*(\d+(?:\.\d+)?)",
    re.I,
)
_NUMERIC_Q = re.compile(r"^(?:how (?:many|much)|when\b)|(?:多少|几点|几天|几周)", re.I)
_NUMERIC_A = re.compile(
    r"^(?:about |around )?\d+(?:\.\d+)?(?:\s*(?:euros?|dollars?|days?|weeks?|元|天|周|个|台))?[.!。\s]*$",
    re.I,
)


@dataclass(frozen=True)
class SourceUnit:
    unit_id: str
    meeting_id: str
    start: int
    end: int
    text: str
    speaker: str | None
    turn_id: str
    region: int
    topic: str | None


@dataclass(frozen=True)
class Dependency:
    relation_id: str
    meeting_id: str
    source_sha256: str
    dependent_id: str
    antecedent_id: str
    relation_type: str
    necessity: str = "required_interpretation"
    confidence: str = "high_rule_match_not_human_verified"
    relation_source: str = VERSION


def source_units(meeting_id, transcript, segments=()):
    turns, _ = _structure(transcript, list(segments))
    version = hashlib.sha256(transcript.encode()).hexdigest()
    result = []
    for turn in turns:
        cursor = turn.start
        for line in transcript[turn.start : turn.end].splitlines(keepends=True):
            for start, end in _sentence_spans(transcript, cursor, cursor + len(line)):
                text = _content(transcript[start:end])
                if not text:
                    continue
                key = hashlib.sha256(f"{meeting_id}:{version}:{start}:{end}".encode()).hexdigest()[
                    :24
                ]
                result.append(
                    SourceUnit(
                        "su_" + key,
                        meeting_id,
                        start,
                        end,
                        text,
                        turn.speaker,
                        f"{meeting_id}:{version[:12]}:turn:{turn.start}:{turn.end}",
                        turn.region,
                        turn.topic,
                    )
                )
            cursor += len(line)
    return result


def extract_dependencies(meeting_id, transcript, segments=()):
    units = source_units(meeting_id, transcript, segments)
    digest = hashlib.sha256(transcript.encode()).hexdigest()
    relations, unresolved = [], []
    for left, right in zip(units, units[1:], strict=False):
        if left.region != right.region:
            continue
        a, b = left.text.strip(), right.text.strip()
        kind = None
        different = (
            left.speaker is not None and right.speaker is not None and left.speaker != right.speaker
        )
        if different and a.endswith(("?", "？")) and _POLAR.search(a) and _ACK.fullmatch(b):
            kind = "direct_polar_answer"
        elif (
            different
            and a.endswith(("?", "？"))
            and _NUMERIC_Q.search(a)
            and _NUMERIC_A.fullmatch(b)
        ):
            kind = "direct_numeric_answer"
        elif different and _PROPOSE.search(a) and _CONFIRM.fullmatch(b):
            kind = "proposal_confirmation"
        elif (
            left.speaker == right.speaker
            and left.speaker is not None
            and _CONDITION.search(a)
            and _CONSEQUENT.search(b)
        ):
            kind = "condition_consequence"
        elif (
            left.speaker == right.speaker
            and left.speaker is not None
            and a.endswith(",")
            and re.match(r"^(?:which|whose|whereby)\b", b, re.I)
        ):
            kind = "relative_clause_antecedent"
        else:
            nominal = _NOMINAL.search(b)
            correction = _CORRECTION.search(b)
            if nominal:
                noun = nominal.group(1) or nominal.group(3)
                if len(re.findall(re.escape(noun), a, re.I)) == 1 and not re.search(
                    r"\bor\b|或者|还是", a, re.I
                ):
                    kind = "explicit_nominal_reference"
            if correction and re.search(r"(?<!\d)" + re.escape(correction.group(2)) + r"(?!\d)", a):
                kind = "explicit_numeric_correction"
        if kind:
            key = hashlib.sha256(
                f"{VERSION}:{left.unit_id}:{right.unit_id}:{kind}".encode()
            ).hexdigest()[:24]
            relations.append(
                Dependency("dep_" + key, meeting_id, digest, right.unit_id, left.unit_id, kind)
            )
        elif dependency_reason(b) or a.endswith(("?", "？")):
            unresolved.append(
                {
                    "dependent_id": right.unit_id,
                    "previous_unit_id": left.unit_id,
                    "status": "unresolved",
                    "reason": "surface cue without a uniquely supported local rule",
                }
            )
    return (
        units,
        relations,
        {
            "version": VERSION,
            "source_sha256": digest,
            "relations": [asdict(r) for r in relations],
            "unresolved": unresolved,
            "semantic_error_rate": None,
            "human_review_status": "pending",
            "supplementary_related_chunks": [],
            "topic_id_policy": "only source-supplied labels; no inferred cross-visit coreference",
        },
    )
