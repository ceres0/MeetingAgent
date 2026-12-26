"""Keep the context of a compound question while exposing each part's evidence."""

import re

from meeting_agent.studio.dialogue import scope_mismatch
from meeting_agent.studio.evidence import excerpt_for_question, terms
from meeting_agent.studio.literals import LIMIT, absent, requirements

_QUOTE = {"“": "”", "「": "」", "《": "》", "（": "）", "(": ")", '"': '"'}
_REGIONS = re.compile(r"[一-鿿]{3,}")
_FAREWELL = re.compile(
    r"^\s*(?:多[謝谢]|[謝谢][謝谢](?:您|大家)?|謝謝你|thanks|thank you)?\s*[。!.！]*$", re.I
)


def questions(text):
    """Keep punctuation inside quotations, parentheses and query strings."""
    if text.count("？") + text.count("?") < 2:
        return []
    rows = []
    stack = []
    start = 0
    for i, c in enumerate(text):
        if stack and c == stack[-1]:
            stack.pop()
        elif c in _QUOTE:
            stack.append(_QUOTE[c])
        elif c in "？?" and not stack:
            if c == "?" and re.match(r"[\w.-]+=", text[i + 1 :]):
                continue
            piece = text[start : i + 1].strip()
            if len(piece) >= 3 and re.search(r"[一-鿿a-zA-Z0-9]", piece):
                rows.append(piece)
            start = i + 1
    last = text[start:].strip()
    if last and not _FAREWELL.fullmatch(last) and rows:
        rows[-1] += " " + last
    return rows if len(rows) >= 2 else []


def triples(text):
    return {word[i : i + 3] for word in _REGIONS.findall(text) for i in range(len(word) - 2)}


def _links(question, shown):
    words = set(terms(question))
    grams = triples(question)
    found = []
    for t, keys, phrases in shown:
        matched = len(words & keys)
        strings = len(grams & phrases)
        if matched >= 4 and strings >= 2:
            found.append((strings, matched, t["id"]))
    # One clickable lead per part. This is topic overlap, not entailment.
    return [max(found, key=lambda x: x[:2])[2]] if found else []


def _partial(turns, question, parts, turn, strict):
    """A long introduction can make percentage-only evidence checks fail.

    Never search a different document. Promote at most the first existing
    lead, only if several of its matching terms occur nowhere else.
    """
    keys = set(terms(question))
    if (
        len(keys) < 60
        or len(parts) > 8
        or re.search(r"[?？](?:谢谢|謝謝|多謝)?[。.!！\s]*$", turn["text"])
    ):
        return False
    matched = set(terms(turn["text"]))
    rare = keys & matched
    grams = triples(turn["text"])
    if len(rare) < 6 or len(grams & triples(question)) < 4:
        return False
    for t in turns:
        if t["id"] != turn["id"]:
            rare.difference_update(terms(t["text"]))
            if len(rare) < 6:
                return False
    literals = requirements(question)
    if len(literals) > LIMIT or len(absent(literals, [turn["text"]])) > (0 if strict else 1):
        return False
    supported = [p for p in parts if _links(p, [(turn, matched, grams)])]
    if not supported:
        return False
    if not strict:
        return True
    return len(supported) >= 2 or any(
        len(set(terms(p)) & matched) >= 0.2 * len(set(terms(p))) for p in supported
    )


def with_parts(doc, question, result, *, strict):
    if result["intent"] in {"different_meeting", "prompt_source", "clarify"} or not _REGIONS.search(
        question
    ):
        return result
    if (
        result["items"]
        and result["intent"] == "excerpts"
        and re.search(r"(?:…|\.{3,})\s*$", question)
    ):
        # An unfinished literal search does not establish who replied.
        first = result["items"][0]["refs"][0]
        if any(t["id"] == first and t["text"].strip() == question.strip() for t in doc["turns"]):
            result = {**result, "unfinished_quote": True}
    parts = questions(question)
    if not parts:
        return result
    if any(scope_mismatch(doc, q) for q in parts):
        return {
            **result,
            "items": [],
            "related": [],
            "insufficient": True,
            "total": 0,
            "mixed_scope": True,
            "question_parts": [{"question": q, "refs": []} for q in parts[:8]],
            "omitted_parts": max(0, len(parts) - 8),
        }
    rows = doc["turns"]
    by_id = {t["id"]: t for t in rows}
    if (
        result["intent"] == "excerpts"
        and result["insufficient"]
        and result.get("related")
        and result.get("retrieval") == "lexical"
    ):
        first = by_id[result["related"][0]["refs"][0]]
        if _partial(rows, question, parts, first, strict):
            result = {
                **result,
                "partial_excerpt": True,
                "insufficient": False,
                "total": 1,
                "related": [],
                "items": [{"text": excerpt_for_question(first, question), "refs": [first["id"]]}],
            }
    refs = list(dict.fromkeys(ref for item in result["items"][:5] for ref in item["refs"]))[:5]
    shown = [(by_id[r], set(terms(by_id[r]["text"])), triples(by_id[r]["text"])) for r in refs]
    return {
        **result,
        "question_parts": [{"question": part, "refs": _links(part, shown)} for part in parts[:8]],
        "omitted_parts": max(0, len(parts) - 8),
    }
