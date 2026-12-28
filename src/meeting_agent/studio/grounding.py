"""Mechanical checks on the cited turns. Matching values do not prove a claim."""

import re
import unicodedata

from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.measure_links import equivalent_notation
from meeting_agent.studio.quantities import audit_quantities

_DIGIT = re.compile(r"(?<![0-9])(?:−|(?<!\d)-)?\d+(?:\.\d+)?(?:%|‰|万亿|亿|万)?")
_COMPOUND = re.compile(
    r"(?<!\d)(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}:\d{2}(?::\d{2})?|"
    r"(?:\d{2,4}年)?\d{1,2}月\d{1,2}[日号]|\d{1,2}[点时]\d{1,2}分|"
    r"(?:本|这|下下?|上上?)?(?:周|星期|礼拜)[一二三四五六日天]|今天|明天|后天|昨天|明早|明晚)(?!\d)"
)
_INLINE_ID = re.compile(r"(?<![a-z0-9_])t[1-9]\d*(?![a-z0-9_])")
_DECREASE = re.compile(
    r"(?:下降|下滑|下跌|减少|減少|降低|降|跌)(?:了)?\s*(?P<amount>\d+(?:\.\d+)?[%‰])(?!点|點)"
)
_RATE_LABEL = re.compile(
    r"(?P<scope>[^,，。；;!?\n]{2,75}?)(?:同比|环比|環比|增速|增幅|增长率|变动|变化|變動|變化)"
    r"(?:分别|分別)?(?:为|為|是)?\s*$"
)


def _same_metric(heading, label):
    """Permit an exact metric, or the first item of a parallel named list."""
    heading = heading.strip().replace("的", "")
    label = label.strip().replace("的", "")
    if heading == label:
        return True
    if "、" not in heading or "、" in label:
        return False
    first, *_, last = heading.split("、")
    first = first.rsplit("中", 1)[-1]
    if len(first) < 2 or not label.startswith(first):
        return False
    noun = label[len(first) :]
    return len(noun) >= 2 and len(last) > len(noun) and last.endswith(noun)


def _signed_view(line, sources, observed):
    """Match a negative rate to an explicitly stated drop in the same metric.

    Work on a temporary comparison string. A negative level is not a
    decrease, and a percentage-point change is not a relative change.
    """
    if not any(x.startswith("-") and x.endswith(("%", "‰")) for x in observed):
        return line

    def alias(match):
        number = match["amount"]
        if number in observed or "-" + number not in observed:
            return match[0]
        label = re.split("[,，。；;!?\n]", match.string[: match.start()])[-1]
        if re.search(r"未|并非|並非|不|没|無|无|预计|預計|可能|计划|計畫|目标|目標", label):
            return match[0]
        label = re.sub(r"(?:分别|分別|同比|环比|環比)+$", "", label)
        if len(label) < 2:
            return match[0]
        for text in sources:
            for value in re.finditer(r"(?<![\d.])-" + re.escape(number), text):
                context = _RATE_LABEL.search(text[max(0, value.start() - 80) : value.start()])
                if context and _same_metric(context["scope"], label):
                    return match[0].replace(number, "-" + number)
        return match[0]

    return _DECREASE.sub(alias, normalized(line))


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
        line = _signed_view(line, [normalized(t) for t in sources], values)
        if numbers(line) - values:
            raise AgentError("unverified_number")
        for when in _COMPOUND.findall(normalized(line)):
            if not any(when in normalized(t) for t in sources):
                raise AgentError("unverified_date")

        if len(sources) == 1:
            sources[0], line = equivalent_notation(sources[0], line)
        issues, _ = audit_quantities(
            line,
            [
                {"id": ref, "text": source}
                for ref, source in zip(item["refs"], sources, strict=True)
            ],
        )
        if issues:
            if any(i["kind"] in {"binding", "direction", "ambiguous"} for i in issues):
                raise AgentError("unverified_relation")
            raise AgentError("unverified_quantity")
