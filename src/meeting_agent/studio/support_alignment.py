"""Measure how much support survives binding a clause to *its* cited speaker and action.

The comparisons are deliberately asymmetric. Context may reveal an uncited
source, never supply the missing warrant. No term or name becomes a feature.
Offsets in explanations always refer to an original unmodified turn.
"""

import re
from collections import Counter
from dataclasses import dataclass

from meeting_agent.studio import assertion_paths as paths
from meeting_agent.studio import clause_trace as cues
from meeting_agent.studio import participant_evidence as roles
from meeting_agent.studio import proposition

PREFIX = re.compile(
    r"(?:曾|还|也|则|方面|明确|主要|负责)?(?:表示|说|阐述|强调|确认|提出|指出|讲到|认为|提到|说明|介绍|提及|希望|询问|问|回复|答复|补充|负责|回答|建议|要求|称)"
)
PARTS = re.compile(r"[^,。!?;\n]+")
HARD = re.compile(r"[。!?;\n]")
RELATION = re.compile(
    r"源自|源于|意味着|表明|由此|所以|结果是|有助|为的是|因此|因为|导致|体现为|从而|以致|引起|意图|旨在"
)
CHANGED = re.compile(r"已经|已[经获在向完实]|正在|采取了|决定|承诺|肯定|确定|将会|始终|已于")
HEDGE = re.compile(
    r"如果|尚未|还没|考虑|有望|如有|计划|可能|希望|预期|拟|力争|后续|预计|前提|能否|不排除"
)
ACTION = re.compile(r"负责|建议|承诺|提议|合作|决定|推动|主导|开展|主张|制定|实施|要求|落实|参与")


@dataclass(frozen=True)
class Line:
    turn: int
    speaker: str
    cited: bool
    question: bool
    text: str
    words: str
    pairs: frozenset[str]
    masks: dict[str, int]


def index(text):
    bits = {}
    for n, ch in enumerate(text):
        bits[ch] = bits.get(ch, 0) | (1 << n)
    return bits


def subsequence(claim, stored):
    """Bit-parallel LCS, linear in claim length for a bounded source window."""
    status = 0
    for token in claim:
        union = status | stored.get(token, 0)
        status = union & ~(union - ((status << 1) | 1))
    return status.bit_count() / max(1, len(claim))


def source(k, turn, cited):
    raw = roles.norm(turn["text"])
    body = paths.words(raw)
    return Line(
        k,
        roles.norm(turn.get("speaker") or "").strip(),
        cited,
        proposition.is_question(turn),
        raw,
        body,
        frozenset(paths.grams(raw)),
        index(body),
    )


def clauses(line, names):
    """Carry a stated author over commas only. A mention inside an object is not an author."""
    active = ""
    end = 0
    for match in PARTS.finditer(line):
        if HARD.search(line[end : match.start()]):
            active = ""
        end = match.end()
        phrase = match[0].strip()
        named = next(
            (n for n in names if phrase.startswith(n) and PREFIX.match(phrase, len(n))), None
        )
        if named:
            active = named
            speech = PREFIX.match(phrase, len(named))
            phrase = phrase[speech.end() :] if speech else phrase
        yield active, phrase, bool(named)


def affinity(record, core, pairs):
    common = len(pairs & record.pairs) / len(pairs)
    return 0.5 * common + 0.5 * subsequence(core, record.masks)


def best(group, scores):
    return max(
        group, key=lambda r: (scores[r.turn], r.cited, not r.question, -r.turn), default=None
    )


def strongest(group, scores):
    return max((scores[r.turn] for r in group), default=0)


def measure(local, refs, text):
    values = {}

    def add(k, value=1.0):
        if value > 0:
            values[k] = max(values.get(k, 0), round(min(float(value), 1), 6))

    line = roles.norm(text)
    records = [source(i, t, t["id"] in refs) for i, t in enumerate(local)]
    names = sorted(
        {r.speaker for r in records if 2 <= len(r.speaker) <= 32}, key=lambda x: (-len(x), x)
    )
    cited = [r for r in records if r.cited]
    eligible = [r for r in cited if not r.question]
    if not cited:
        return {}, []
    main = paths.words(line)
    joined = "".join(r.words for r in eligible)
    add("subsequence", subsequence(main, index(joined)))
    add("one_line", max((subsequence(main, r.masks) for r in eligible), default=0))
    add("one_quote", max(subsequence(main, r.masks) for r in cited))
    add("character_coverage", sum((Counter(main) & Counter(joined)).values()) / max(len(main), 1))
    add("asking", text.rstrip().endswith(("？", "?")))
    unknown = set(paths.ABSTRACT.findall(line)) - set(names)
    add("unknown_label", bool(unknown))
    for name in names:
        if line.startswith(name):
            add("reported", bool(PREFIX.match(line[len(name) :])))
    quoted = " ".join(r.text for r in eligible)
    add("exclusive_terms", bool(set(ACTION.findall(line)) - set(ACTION.findall(quoted))))
    add("cross_target", bool(set(RELATION.findall(line)) - set(RELATION.findall(quoted))))
    # Entity-specific propagation is independent of the supplied speaker label format.
    selected = []
    author = ""
    owners = set()
    last = None
    strengths = []
    outside = []
    seen = 0
    for n, (speaker, part, named) in enumerate(clauses(line, names)):
        if n >= 40:
            return {}, []
        part = part.strip()
        core = paths.words(part)
        if named:
            owners.add(speaker)
        if len(core) < 3:
            continue
        pairs = set(paths.grams(part))
        if not pairs:
            continue
        seen += 1

        scores = [affinity(record, core, pairs) for record in records]
        target = best(cited, scores)
        best_all = best(records, scores)
        specific = strongest([r for r in cited if r.speaker == speaker], scores)
        fit = scores[target.turn]
        fact = strongest(eligible, scores)
        strengths.append(fit)
        missing = scores[best_all.turn] - fit
        outside.append(missing)
        add("outside", missing)
        add("asks", fit - fact)
        add("uncovered", 1 - fit)
        add("weak_answer", 1 - fact)
        add("whole_clause", core in target.words)
        if speaker:
            add("lost_speaker", fit - specific)
            add("identity_cost", scores[best_all.turn] - specific)
            add("unquoted_identity", not any(r.speaker == speaker for r in cited))
            if named:
                add("initial_identity", fit - specific)
            if target.question and not paths.REPORTED.search(part):
                add("addressed", fit)
            if speaker != target.speaker:
                add("speaker_displacement", fit)
        if HEDGE.search(target.text) and not HEDGE.search(part):
            add("upgraded", fit if CHANGED.search(part) else 0)
        if last is not None:
            if target.turn != last.turn:
                add("source_switch", min(fit, strengths[-2]))
                if speaker and author == speaker:
                    add("same_author", min(fit, strengths[-2]))
                if RELATION.search(part) or cues.CONCEPT.search(part) or cues.CHANGE.search(part):
                    add("edge_switch", min(fit, strengths[-2]))
                if last.turn > target.turn:
                    add("backward", min(fit, strengths[-2]))
        added = set(RELATION.findall(part)) - set(RELATION.findall(target.text))
        if added:
            add("relation_gap", fit)
        if cues.CONCEPT.search(part) and not cues.CONCEPT.search(target.text):
            add("inferred", fit)
        if target.question and ACTION.search(part) and not paths.REPORTED.search(line):
            add("assumed_action", fit)
        if missing >= 0.3 and len(pairs) >= 2:
            selected.extend([best_all, target])
        if speaker and fit - specific >= 0.35:
            selected.append(target)
            alternative = best([r for r in cited if r.speaker == speaker], scores)
            if alternative:
                selected.append(alternative)
        last = target
        author = speaker
    add("does_report", bool(owners))
    add("many_authors", len(owners) / 4)
    add("unit_count", seen / 10)
    if seen:
        add("local_average", sum(strengths) / seen)
        add("support_floor", min(strengths))
        add("mean_outside", sum(outside) / seen)
        add("spread", max(strengths) - min(strengths))
    points = []
    for r in selected:
        row = local[r.turn]
        if any(x["ref"] == row["id"] for x in points):
            continue
        points.append(
            dict(
                ref=row["id"],
                start=0,
                end=len(row["text"]),
                cited=r.cited,
                kind="anchor" if r.cited else "contrast",
            )
        )
        if len(points) >= 2 and any(p["cited"] for p in points):
            break
    return values, points
