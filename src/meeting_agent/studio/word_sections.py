"""Propose bounded Word Q&A groups. Only explicit, reviewed choices become source relationships."""

import re

TITLE = re.compile(
    r"(?i)(?:\b(?:questions?\s*(?:and|&|/)\s*(?:answers?|responses?)|q\s*&\s*a)\b|"
    r"问答|問答|答疑|提问与回复|提問與回覆|问题及答复|問題及答覆|常见问题|常見問題)"
)
QUESTION = re.compile(r"[?？][”」’'\"]?\s*$")
END = re.compile(
    r"(?i)^(?:\[?end of (?:the )?(?:meeting|transcript|session)\]?|appendix|references|"
    r"background|附件|附录|附錄|会议结束|會議結束|以上为全部|相关链接|參考資料|参考资料)(?:\s*[:：.。]|\s*$)"
)
MAX_PAIRS = 400
MAX_ANSWER = 12000
MAX_PARAGRAPHS = 40


def _line(block):
    return getattr(block, "text", "")


def _question(block):
    text = _line(block)
    return 3 <= len(text) <= 1500 and bool(QUESTION.search(text))


def suggestions(blocks):
    """Require a document-level signal and a repeated, consistent question style."""
    explicit = any(TITLE.search(_line(b)[:180]) and len(_line(b)) <= 220 for b in blocks[:5])
    list_title = any(
        getattr(b, "role", None) == "heading"
        and re.search(
            r"(?i)(?:\bquestions?|来信问题|來信問題|问题汇总|問題彙總)\s*$", _line(b)[:180]
        )
        for b in blocks[:3]
    )
    lists = [i for i, b in enumerate(blocks) if getattr(b, "role", None) == "list"]
    numbered = [i for i in lists if _question(blocks[i])]
    headings = [
        i for i, b in enumerate(blocks) if getattr(b, "role", None) == "heading" and _question(b)
    ]
    if (
        (explicit or list_title)
        and len(numbered) >= 3
        and 4 * len(numbered) >= 3 * len(lists)
        and len(numbered) > len(headings)
    ):
        # A heading may itself quote a question and be immediately followed by
        # the separately numbered prompt. Keep that heading as context only.
        questions = numbered
    elif explicit:
        questions = headings
    else:
        return []
    if not 2 <= len(questions) <= MAX_PAIRS:
        return []
    result = []
    for i in questions:
        last = i
        length = 0
        for j in range(i + 1, min(i + MAX_PARAGRAPHS + 2, len(blocks))):
            block = blocks[j]
            text = _line(block)
            if (
                not text
                or getattr(block, "role", None) == "heading"
                or _question(block)
                or ("?" in text or "？" in text)
                and getattr(block, "role", None) == "list"
                or END.match(text)
            ):
                break
            last = j
            length += len(text)
        if last > i and length <= MAX_ANSWER and last - i <= MAX_PARAGRAPHS:
            result.append(
                {
                    "prompt": blocks[i].paragraph,
                    "first": blocks[i + 1].paragraph,
                    "last": blocks[last].paragraph,
                }
            )
    return result


def bind_sections(parts, turns):
    """Project normalized paragraph spans onto current turn IDs. No text in the sidecar."""
    plans = {}
    for part, p in enumerate(parts):
        for entry in p.get("word", {}).get("sections", ()):
            plans[part, entry["prompt"]] = entry
    if not plans:
        return []
    pairs = []
    active = None
    for t in turns:
        part = t["part"]
        loc = t.get("word", {})
        number = loc.get("paragraph")
        if not number:
            active = None
            continue
        key = part, number
        if key in plans and key != active:
            active = key
            pairs.append({"prompt_refs": [], "refs": [], "section": True})
        if active is None or active[0] != part:
            continue
        if number > plans[active]["last"]:
            active = None
            continue
        t["word"]["group"] = active[1]
        field = "prompt_refs" if key == active else "refs"
        pairs[-1][field].append(t["id"])
    return pairs
