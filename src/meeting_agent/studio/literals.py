"""Locating terms in visible quotations, preserving positions in the corrected text."""

import re
import unicodedata

from meeting_agent.studio.typed_terms import fields, typed_pattern

_QUOTED = re.compile(r'“([^”\n]{2,50})”|「([^」\n]{2,50})」|《([^》\n]{2,50})》|"([^"\n]{2,50})"')
_EXACT = re.compile(
    r"(?<![A-Za-z0-9])(?:#[0-9]{3,12}|[A-Za-z]{1,12}[-_][0-9]{2,12}|"
    r"(?:[vV]|[+−-])?\d+(?:\.\d+){1,3}(?:[ \t]*[%‰])?|[+−-]?\d+[ \t]*[%‰]|"
    r"[A-Z]{2,12})(?![A-Za-z0-9])"
)
_SKIP = set(
    "OK NO YES WHEN THIS WHAT HOW WHY WHERE WHO CAN DID PLEASE THE AND THAT ANY WAS FROM WITH MEETING SUMMARY".split()
)
LIMIT = 12


def requirements(question, *, quantities=True):
    q = unicodedata.normalize("NFKC", question)
    quoted = [next(g for g in m.groups() if g is not None).strip() for m in _QUOTED.finditer(q)]
    extras = fields(q) if quantities else []
    tokens = [
        re.sub(r"[ \t]+(?=[%‰])", "", m[0])
        for m in _EXACT.finditer(q)
        if m[0] not in _SKIP and not any(a <= m.start() and m.end() <= b for a, b, _ in extras)
    ]
    tokens.extend(v for _, _, v in extras)
    return list(dict.fromkeys(value for value in [*quoted, *tokens] if value))


def literal_requirements(question):
    return requirements(question)[:LIMIT]


def _fold(s):
    return unicodedata.normalize("NFKC", s).casefold().replace("−", "-")


def _pattern(value):
    term = _fold(value)
    if pattern := typed_pattern(term):
        return pattern
    left = r"(?<![a-z0-9])" if term[0].isascii() and term[0].isalnum() else ""
    right = r"(?![a-z0-9])" if term[-1].isascii() and term[-1].isalnum() else ""
    if term[0].isdecimal() or re.match(r"^[+-]\d", term):
        left = r"(?<![a-z0-9.+-])(?<!\d,)"
    if term[-1].isdecimal():
        right += r"(?!\.\d)"
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", term):
            right += r"(?![ \t]*[%‰])"
    if term.endswith(("%", "‰")) and len(term) > 1 and term[-2].isdecimal():
        body = re.escape(term[:-1]) + r"[ \t]*" + term[-1]
    else:
        body = re.escape(term)
    return re.compile(left + body + right)


def absent(literals, texts):
    values = [_fold(t) for t in texts]
    return [v for v in literals if not v or not any(_pattern(v).search(t) for t in values)]


def _locate(found, ref, original, folded):
    # Positions count Unicode code points, including emoji. Some NFKC
    # transformations expand or compose characters. Never highlight a
    # different word just because its normalized offset looked plausible.
    loc = {"ref": ref}
    start, end = found.span()
    if _fold(original[start:end]) != found[0]:
        positions = [i for i, c in enumerate(original) for _ in _fold(c)]
        if end > len(positions):
            return loc
        start, end = positions[start], positions[end - 1] + 1
        if (
            _fold(original[start:end]) != found[0]
            or _fold(original[:start]) != folded[: found.start()]
        ):
            return loc
    return {**loc, "start": start, "end": end}


def locations(literals, turns):
    prepared = [(t["id"], t["text"], _fold(t["text"])) for t in turns]
    checks = []
    for term in literals:
        pattern = _pattern(term)
        hits = [
            _locate(m, ref, original, folded)
            for ref, original, folded in prepared
            if (m := pattern.search(folded))
        ]
        checks.append({"term": term, "locations": hits})
    return checks
