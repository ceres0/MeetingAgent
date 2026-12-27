"""Pre-publication checks for a user-supplied draft.

The editor retains the complete original text and contiguous character ranges.
A low-overlap result is a request for evidence, never a proof of absence.
"""

import re
from itertools import islice

from meeting_agent.retrieval import tokenize
from meeting_agent.studio.claim_guard import ClaimGuard
from meeting_agent.studio.evidence import EvidenceIndex
from meeting_agent.studio.meaning import REASONS as SEMANTIC_REASONS
from meeting_agent.studio.minutes import (
    CHANGE,
    DATE,
    DECISION,
    NEGATIVE,
    OPEN,
    TENTATIVE,
    action_for,
    excerpt,
    has_condition,
)
from meeting_agent.studio.quantities import REASONS as QUANTITY_REASONS
from meeting_agent.studio.quantities import amounts, audit_quantities

LABELS = {
    "aligned": "找到相符原句",
    "tentative": "提议或未决",
    "condition": "遗漏条件",
    "changed": "后文有调整",
    "conflict": "字段不一致",
    "unsupported": "依据不足",
    "review": "需核对语义",
}

REASONS = {
    "aligned": "找到了相同表述，仍建议结合上下文确认。",
    "tentative": "原话保留了提议或未决语气，请勿直接写成承诺。",
    "condition": "原话含有执行前提，当前表述没有保留。",
    "changed": "检索到相关的更正或取消，请核对最新口径。",
    "conflict": "相关原话中的负责人或日期与草稿不一致。",
    "unsupported": "未找到足够相关的原话，保留为待确认。",
    "review": "找到了相近表述，未能自动核实全部细节。",
}


def draft_lines(text: str):
    lines = []
    for match in re.finditer(r"[^\r\n]+", text):
        line = match.group().strip()
        if not line or re.match(r"^#{1,6}\s", line):
            continue
        prefix = re.match(r"^(?:-\s*\[[ xX]\]\s+|[-*•] |[0-9]+(?:、|\.(?!\d))\s*)", line)
        body = line[prefix.end() :].strip() if prefix else line
        if not body:
            continue
        start = match.start() + match.group().find(body)
        lines.append(
            {"id": f"c{len(lines) + 1}", "start": start, "end": start + len(body), "text": body}
        )
    if not lines or len(lines) > 60 or any(len(line["text"]) > 800 for line in lines):
        raise ValueError("one claim per line, up to 60 lines of 800 characters")
    return lines


_SENTENCES = re.compile(r"(?<=[。！？!?])|(?<=[.])(?=\s|$)")
_DIRECT_CHANGE = re.compile(
    r"更正|撤回|改成|改为|取消|调整为|撤销|作废|修正|纠正|上调至|下调至|应为|instead|correction|revised|changed to",
    re.I,
)


def _quantity_context(source, expected):
    # An exact whole sentence may be surrounded by unrelated issues in
    # the same paragraph. A qualifier or revision can still span sentences.
    parts = [s.strip() for s in _SENTENCES.split(source) if s.strip()]
    for i, s in enumerate(parts):
        if s.rstrip("。.!！") != expected.rstrip("。.!！"):
            continue
        if i and (
            has_condition(parts[i - 1])
            or TENTATIVE.search(parts[i - 1])
            or OPEN.search(parts[i - 1])
        ):
            return source
        if any(_DIRECT_CHANGE.search(x) for x in parts[i + 1 :]):
            return source
        return s
    return source


def _revised(t, closest, topic, quantitative):
    if t["char_start"] <= closest["char_start"]:
        return False
    if not quantitative:
        return bool(
            CHANGE.search(t["text"])
            and len(topic & set(tokenize(t["text"]))) >= min(2, max(1, len(topic)))
        )
    # A reference to replacing a product elsewhere in a large meeting is
    # not itself a correction. Look for a topical or immediate amendment.
    if not _DIRECT_CHANGE.search(t["text"]):
        return False
    nearby = t.get("part") == closest.get("part") and t["char_start"] - closest["char_end"] < 12
    for sentence in _SENTENCES.split(t["text"]):
        if not _DIRECT_CHANGE.search(sentence):
            continue
        matches = topic & set(tokenize(sentence))
        if nearby and (
            matches or re.search(r"^(?:更正|修正|刚才|纠正|correction)", sentence.strip(), re.I)
        ):
            return True
        if len(matches) >= min(max(2, len(topic) * 0.15), 5) or (
            matches and next(amounts(sentence), None)
        ):
            return True
    return False


def _numeric_evidence(text, turns, ranked):
    """Reserve slots for different quoted measures, not more hits for one."""
    parts = [
        s.strip()
        for s in re.split(r"[，。；！？、;!?\n]|,(?!\d)", text)
        if len(s.strip()) >= 5 and next(amounts(s), None)
    ]
    if len(parts) < 2:
        return ranked, []
    proofs = []
    for clause in parts[:5]:
        # Prefer a complete clause over a suffix inside another metric
        # (e.g. "monthly change" inside "exports: monthly change").
        boundary = re.compile(
            r"(?:^|[，,。；;:：！？?!、])\s*"
            + re.escape(clause)
            + r"\s*(?:$|[，,。；;:：！？?!、])"
        )
        match = next((t for t in ranked if boundary.search(t["text"])), None)
        if not match:
            match = next(
                (t for t in turns if clause in t["text"] and boundary.search(t["text"])), None
            )
        if not match:
            # The number in the draft might be exactly the error. A literal
            # match on that number elsewhere must not crowd out a matching
            # subject, time period and sentence with a different quantity.
            values = list(amounts(clause))
            prefix = clause[: values[0].start].strip()
            if len(values) == 1 and len(prefix) >= 4:
                alternatives = (t for t in turns if prefix in t["text"])
                for t in islice(alternatives, 12):
                    if audit_quantities(clause, [t])[1]:
                        match = t
                        break
        if not match:
            match = next((t for t in ranked if clause in t["text"]), None)
        if not match:
            match = next((t for t in turns if clause in t["text"]), None)
        if match and match not in proofs:
            proofs.append(match)
    # Do not let a full original sentence be displaced by a partial match.
    selected = ranked[:1] + [t for t in proofs if t != ranked[0]]
    selected.extend(t for t in ranked if t not in selected)
    return selected, [t for t in proofs if t in selected[:5]]


def _check(line, doc, index):
    text = line["text"]
    comparable = re.sub(r"^(?:决定|结论|待办|行动|事项|决策|议题|风险|任务)[:：]\s*", "", text)
    candidates = index.search(comparable, 6)
    kind, suggestion = "unsupported", ""
    issues = []
    note = ""
    if candidates:
        closest = candidates[0]
        topic = set(tokenize(DATE.sub("", comparable))) - {"负责", "决定", "提交", "完成", "确认"}
        quantitative = next(amounts(comparable), None) is not None
        candidates, proofs = (
            _numeric_evidence(comparable, doc["turns"], candidates)
            if quantitative
            else (candidates, [])
        )
        issues, proposal = (
            audit_quantities(comparable, candidates[:5]) if quantitative else ([], "")
        )
        # A longer restatement may outrank the original, self-contained
        # sentence. Preserve the complete sentence as another inspectable source.
        if quantitative:
            expected = (proposal or comparable).strip()
            complete = next(
                (
                    t
                    for t in candidates[:5]
                    if any(s.strip() == expected for s in _SENTENCES.split(t["text"]))
                ),
                None,
            )
            if complete and complete not in proofs:
                proofs.append(complete)
        later = [t for t in doc["turns"] if _revised(t, closest, topic, quantitative)]
        source = closest["text"]
        if quantitative:
            source = _quantity_context(source, proposal or comparable)
        evidence = [closest]
        claimed = action_for(comparable, {"id": "draft", "speaker": None}, doc)
        actual = action_for(source, closest, doc)
        if later:
            kind = "changed"
            evidence.append(later[-1])
        elif (OPEN.search(source) or TENTATIVE.search(source)) and not (
            OPEN.search(text)
            or TENTATIVE.search(text)
            or (DECISION.search(source) and not NEGATIVE.search(source))
        ):
            kind = "tentative"
        elif has_condition(source) and not has_condition(comparable):
            kind = "condition"
        elif comparable.strip("。.!！") == source.strip("。.!！"):
            kind = "aligned"
        elif (NEGATIVE.search(source) or CHANGE.search(source)) and not CHANGE.search(text):
            kind = "changed"
        elif (
            claimed
            and actual
            and claimed["owner"]
            and actual["owner"]
            and claimed["owner"] != actual["owner"]
        ) or (
            DATE.search(comparable)
            and DATE.search(source)
            and not set(DATE.findall(comparable)).intersection(DATE.findall(source))
            and not (
                claimed
                and actual
                and actual["due_date"]
                and claimed["due_date"] == actual["due_date"]
            )
        ):
            kind = "conflict"
        else:
            kind = "review"
        if not quantitative and kind not in {"aligned", "review"}:
            suggestion = excerpt(evidence[-1]["text"], 500)
        if issues:
            prefix = text[: len(text) - len(comparable)]
            for issue in issues:
                issue["start"] += len(prefix)
                issue["end"] += len(prefix)
                if loc := issue["location"]:
                    chosen = next(t for t in candidates if t["id"] == loc["ref"])
                    if chosen not in evidence:
                        evidence.append(chosen)
            certain = [x for x in issues if x["kind"] not in {"missing", "ambiguous"}]
            # Conflicting revisions or a missing condition take precedence
            # over editing just a number in a possibly obsolete statement.
            suggestion = ""
            if kind in {"aligned", "review"}:
                kind = "conflict" if certain else "review"
                note = QUANTITY_REASONS[(certain or issues)[0]["kind"]]
                if proposal and not later and len(proposal) + len(prefix) <= 800:
                    suggestion = prefix + proposal
        candidates = evidence + [t for t in proofs if t not in evidence]
    return {
        **line,
        "kind": kind,
        "reason": note or REASONS[kind],
        **({"quantity_issues": issues} if issues else {}),
        "suggestion": suggestion,
        "refs": [t["id"] for t in candidates],
    }


def check_draft(text, doc, verifier=None):
    lines = draft_lines(text)
    index = EvidenceIndex(doc["turns"])
    guard = ClaimGuard(verifier)
    findings = [_check(line, doc, index) for line in lines]
    catalog = {t["id"]: t["text"] for t in doc["turns"]}
    advisories = []
    for position, row in enumerate(findings, 1):
        if (
            row["kind"] not in {"review", "aligned", "changed"}
            or row.get("quantity_issues")
            or not row["refs"]
        ):
            continue
        # Published draft differences are prompts, never automatic replacements.
        if risk := guard.review(row["text"], [catalog[r] for r in row["refs"]]):
            row["semantic_issue"] = risk
            row["reason"] = SEMANTIC_REASONS[risk]
            if row["kind"] != "changed":
                row["kind"] = {
                    "condition": "condition",
                    "modality": "tentative",
                    "commitment": "tentative",
                    "publication": "review",
                    "causal": "review",
                    "scope": "review",
                    "speech_act": "review",
                    "attribution": "review",
                    "question": "tentative",
                    "contradiction": "review",
                    "weak_support": "review",
                    "revision": "review",
                }.get(risk, "conflict")
                row["suggestion"] = ""
        elif guard.advice:
            advisories.append(
                {
                    "section": "lines",
                    "position": position,
                    "issue": guard.advice,
                    "reason": SEMANTIC_REASONS[guard.advice],
                    "refs": row["refs"],
                }
            )
    return {
        "engine": "local",
        **({"claim_advice": advisories} if advisories else {}),
        "claim_checks": guard.summary(),
        "lines": findings,
        "scanned_turns": len(doc["turns"]),
        "total_turns": len(doc["turns"]),
    }
