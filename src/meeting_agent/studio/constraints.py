"""Literal checks for people verifying figures, ticket IDs, and quoted terms.

A literal being present does not prove that the surrounding statement is true.
The check is explicitly selected. Failed queries still have reviewable clues.
"""

import re
import unicodedata

from meeting_agent.studio.evidence import terms

_QUOTED = re.compile(r'“([^”\n]{2,50})”|「([^」\n]{2,50})」|《([^》\n]{2,50})》|"([^"\n]{2,50})"')
_EXACT = re.compile(
    r"(?<![A-Za-z0-9])(?:#[0-9]{3,12}|[A-Za-z]{1,12}[-_][0-9]{2,12}|[vV]?\d+(?:\.\d+){1,3}%?|\d+[%‰]|"
    r"[A-Z]{2,12})(?![A-Za-z0-9])"
)
_SKIP = {
    "OK",
    "NO",
    "YES",
    "WHEN",
    "THIS",
    "WHAT",
    "HOW",
    "WHY",
    "WHERE",
    "WHO",
    "CAN",
    "DID",
    "PLEASE",
    "THE",
    "AND",
    "THAT",
    "ANY",
    "WAS",
    "FROM",
    "WITH",
    "MEETING",
    "SUMMARY",
}


def _text(s):
    return unicodedata.normalize("NFKC", s).casefold()


def literal_requirements(question):
    q = unicodedata.normalize("NFKC", question)
    quoted = [next(g for g in m.groups() if g is not None).strip() for m in _QUOTED.finditer(q)]
    tokens = [m[0] for m in _EXACT.finditer(q) if m[0] not in _SKIP]
    return list(dict.fromkeys(value for value in [*quoted, *tokens] if value))[:12]


def absent(literals, texts):
    values = [_text(t) for t in texts]
    missing = []
    for literal in literals:
        normalized = _text(literal)
        left = r"(?<![a-z0-9])" if normalized[0].isascii() and normalized[0].isalnum() else ""
        right = r"(?![a-z0-9])" if normalized[-1].isascii() and normalized[-1].isalnum() else ""
        pattern = re.compile(left + re.escape(normalized) + right)
        if not any(pattern.search(v) for v in values):
            missing.append(literal)
    return missing


def cautious(doc, question, result):
    """Inspect only evidence that the user can see, not unreturned material."""
    if result["intent"] in {"clarify", "different_meeting", "prompt_source"}:
        return result
    shown = (result["items"] or result.get("related") or [])[:5]
    if not shown:
        return {**result, "cautious": True}
    refs = list(dict.fromkeys(ref for item in shown for ref in item["refs"]))[:5]
    catalog = {t["id"]: t for t in doc["turns"]}
    texts = [catalog[ref]["text"] for ref in refs]
    missing = absent(literal_requirements(question), texts)
    keys = set(terms(question))
    thin = bool(
        result["intent"] == "excerpts"
        and keys
        and re.search("[一-鿿]", question)
        and max((len(set(terms(t)) & keys) for t in texts), default=0) < 0.2 * len(keys)
    )
    response = {
        **result,
        "cautious": True,
        "unmatched": missing,
        "low_coverage": thin,
        "checked_refs": refs,
    }
    if not result["insufficient"] and (len(missing) > 1 or thin):
        return {
            **response,
            "intent": "evidence_gap",
            "items": [],
            "total": 0,
            "insufficient": True,
            "related": shown,
        }
    return response
