"""Mechanical checks on the cited turns. Matching values do not prove a claim."""

import re
import unicodedata

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.quantities import audit_quantities

_DIGIT = re.compile(r"(?<![0-9])(?:−|(?<!\d)-)?\d+(?:\.\d+)?(?:%|‰|万亿|亿|万)?")
_COMPOUND = re.compile(
    r"(?<!\d)(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}:\d{2}(?::\d{2})?|"
    r"(?:\d{2,4}年)?\d{1,2}月\d{1,2}[日号]|\d{1,2}[点时]\d{1,2}分|"
    r"(?:本|这|下下?|上上?)?(?:周|星期|礼拜)[一二三四五六日天]|今天|明天|后天|昨天|明早|明晚)(?!\d)"
)
_INLINE_ID = re.compile(r"(?<![a-z0-9_])t[1-9]\d*(?![a-z0-9_])")


def normalized(text):
    raw = unicodedata.normalize("NFKC", text).replace("−", "-")
    raw = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", raw)
    raw = re.sub(r"(?<=\d)[ \t]*(?=[%‰年月日号號点时分万亿])", "", raw)
    raw = re.sub(r"(?<=[年月])[ \t]+(?=\d{1,2}[月日号號])", "", raw)
    # Date only. Never normalize a standalone identifier, infer a year, or
    # convert a relative date using the machine clock.
    return re.sub(r"(\d{1,2}月\d{1,2})[號号]", r"\1日", raw)


def numbers(text):
    return set(_DIGIT.findall(normalized(text)))


def check_values(items, turns):
    """Fail the whole answer on an unsupported numeric token or unstable date.

    Keep this lexical: no unit conversion, inference or computation is allowed.
    Validate each claim against its own sources, never the question or siblings.
    """
    for item in items:
        sources = [turns[r]["text"] for r in item["refs"]]
        line = item["text"]
        # Ref identifiers belong in refs. If repeated in the sentence, they
        # must agree with that same item's refs and cannot supply a number.
        tags = set(_INLINE_ID.findall(line))
        if tags - set(item["refs"]):
            raise AgentError("invalid_citation")
        line = _INLINE_ID.sub("", line)
        values = {key for source in sources for key in numbers(source)}
        if numbers(line) - values:
            raise AgentError("unverified_number")
        for when in _COMPOUND.findall(normalized(line)):
            if not any(when in normalized(t) for t in sources):
                raise AgentError("unverified_date")

        issues, _ = audit_quantities(
            line, [{"id": r, "text": turns[r]["text"]} for r in item["refs"]]
        )
        if issues:
            if any(i["kind"] in {"binding", "direction", "ambiguous"} for i in issues):
                raise AgentError("unverified_relation")
            raise AgentError("unverified_quantity")
