"""Prove narrow restatements of an explicitly attributed opinion.

Check the author's name and a complete original predicate together. Never
permit quotation of a substring of a hypothetical, retraction or exception.
"""

import re

from meeting_agent.studio import proposition

OPINION = re.compile(r"^(?:认为|表示|提出|指出|主张)(?:,|:)?")
MARKER = re.compile(r"^(?:我|本人|我们)(?:认为|觉得|主张)")
INTRO = re.compile(r"^(?:我|本人)(?:还)?有(?:一个|一点|个)(?:观点|看法|意见)$")
NO = re.compile(r"(?:无需|不需要)")
EXTEND = re.compile(r"^也(?:不应该|不应当|无需|不需要)(.{2,})$")
UNCERTAIN = re.compile(
    r"[?？;；]|应该是|有人|有的|未必|不一定|是否|好像|也许|还没|尚未|暂时|听说|不是|"
    r"建议|假设|可以|计划|预计|可能|如果|一旦|前提|条件|就要|若(?!干)|有望|除非|原来|以前|"
    r"过去|起初|之一|并非|不认为|不同意|说过|我想|撤回|取消|更正|改为|最终|但是|应该不"
)


def equivalent(text):
    return NO.sub("无需", text)


def view(statement, source):
    """Return an original source location and the verified single assertion only."""
    speaker = (source.get("speaker") or "").strip()
    original = source["text"]
    if (
        not 2 <= len(speaker) <= 32
        or len(original) > 160
        or len(statement) > 160
        or speaker in ("提问方", "答复方", "主持人", "公司", "嘉宾", "未知")
        or not statement.startswith(speaker)
        or not original.endswith(("。", "！", "!"))
        or proposition.is_question(source)
    ):
        return None
    raw = proposition.plain(original)
    claim = proposition.plain(statement[len(speaker) :])
    speech = OPINION.match(claim)
    if not speech or UNCERTAIN.search(raw + " " + claim) or "。" in raw + claim:
        return None
    parts = raw.split(",")
    if INTRO.fullmatch(parts[0]):
        parts = parts[1:]
    if not 1 <= len(parts) <= 2:
        return None
    marker = MARKER.match(parts[0])
    if not marker:
        return None
    content = parts[0][marker.end() :]
    target = claim[speech.end() :]
    if (
        len(target) < 6
        or len(NO.findall(content)) != 1
        or equivalent(content) != equivalent(target)
        or NO.split(content)[0].endswith("不")
    ):
        return None
    if len(parts) == 2:
        tail = EXTEND.fullmatch(parts[1])
        if not tail or not content.endswith(tail[1]):
            return None
    # Boundaries are in original code points, including any parallel statement.
    return proposition.Support(source["id"], 0, len(original))
