"""Reflow ordered PDF text pages without discarding the source-page mapping."""

import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, StrictBool, StrictInt

from meeting_agent.schemas import ExactText, StrictModel, TranscriptSegment
from meeting_agent.studio.pdf_worker import MAX_PAGES


class PageText(StrictModel):
    pages: list[ExactText] = Field(min_length=1, max_length=MAX_PAGES)
    layout: Literal["paragraphs", "lines"] = "paragraphs"
    keep_margins: StrictBool = False
    accept_empty: StrictBool = False
    edited_pages: list[StrictInt] = Field(default_factory=list, max_length=MAX_PAGES, strict=True)


class LayoutError(ValueError):
    def __init__(self, code, page=None):
        super().__init__(code)
        self.code, self.page = code, page


@dataclass(frozen=True)
class PrintedLine:
    page: int
    text: str


_PAGE = re.compile(
    r"^(?:page\s*(\d{1,4})\s*(?:of|/)\s*\d+|第\s*(\d{1,4})\s*页(?:\s*共\s*\d+\s*页)?|[-–—]\s*(\d{1,4})\s*[-–—])$",
    re.I,
)
_RUNNING = re.compile(
    r"\b(?:minutes|conference|published|transcript|session|proceedings)\b|会议纪要|會議紀錄|活动记录表|股份有限公司|投资者关系|证券代码|证券简称",
    re.I,
)
_SENTENCE = re.compile(r"""[。！？!?.][”’」"')）\]]*$""")
_END_QUESTION = re.compile(r"""[？?][”’」"')）\]]*$""")
_CJK = re.compile(r"[一-鿿㐀-䶿，、。；：“”‘’（）！？%％]")
# Require the heading delimiter: titles and capitalised body prose are not names.
_CAPS = re.compile(r"^((?:[A-ZÀ-Þ][A-ZÀ-Þ'’.-]{0,23}\s+){1,4}[A-ZÀ-Þ][A-ZÀ-Þ'’-]{1,25})\.(?:\s|$)")
_Q = re.compile(
    r"^(?:第?\s*\d{1,3}\s*[、.．)）]\s*)?(?:提问|提問|问题|問題|问|問|投资者提问|投資者提問|Q(?:uestion)?)\s*[一二三四五六七八九十0-9]{0,4}\s*[:：、]",
    re.I,
)
_A = re.compile(
    r"^(?:回答|答复|答覆|答|回复|回覆|公司回复|公司答复|公司回答|A(?:nswer)?)\s*\d{0,3}\s*[:：]",
    re.I,
)
_NUMBER = re.compile(
    r"^(?:[（(]?\s*\d{1,3}\s*(?:[、)）]|[.．](?!\d))|问题[一二三四五六七八九十0-9]{1,3})\s*"
)
_NAME = re.compile(
    r"^([一-鿿]{2,10}|[A-Za-z][A-Za-z'’.-]*(?: [A-Za-z][A-Za-z'’.-]*){0,3}|[Ss]peaker\s*\d{1,3})\s*[:：]\s*(?=\S)"
)
_NOT_NAMES = re.compile(
    r"人员|人員|方式|主办方|地址|附件|代码|代碼|信息|公告|股票|证券|编号|简称|时间|日期|地点|内容|附件|名称|以下|如下|主题|会议|摘要|^项目|^决定|^结论|^行动|^任务|^风险|^建议|^说明|^备注|^负责人|^主要|^参与|^公司|^https?$|^date$|^title$|^time$|^action$|^todo$|^decision$",
    re.I,
)
_RESTART = re.compile(
    r"^(?:证券代码|证券简称|附件|会议结束|本次活动|关于本次|本次调研|投资者关系活动|结束语|附表|紀錄|附注)"
)
_UNMARKED = re.compile(
    r"^(?:感[谢謝]|[谢謝]{2}|尊敬的|本公司|公司|我們|我们|目前|您好|Dear\b|Thank you\b)", re.I
)


_REPEATED_COLUMN = re.compile(
    r"^(?:投资者关系活动|投資者關係活動)?(?:主要内容介绍|主要內容介紹|具体问答记录|交流内容及具体问答记录)$"
)
_DOCUMENT_HEADER = re.compile(
    r"投资者关系管理制度|年度报告(?:全文)?|管理办法(?:草案)?|规章制度|annualreport|bylaws", re.I
)


def _column_labels(lines):
    # Some two-column records break the same left-hand caption into two
    # or three short lines. Only remove whole, repeated labels at an edge.
    for i in range(min(len(lines), 3)):
        for width in range(1, min(3, len(lines) - i) + 1):
            caption = "".join("".join(lines[i : i + width]).split())
            if _REPEATED_COLUMN.fullmatch(caption):
                yield i, width, caption
                break


def _rows(packet):
    pages = [
        [" ".join(line.split()) for line in page.splitlines() if line.strip()]
        for page in packet.pages
    ]
    if sum(map(len, pages)) > 50_000:
        raise LayoutError("source_too_long")
    margins = Counter(
        x
        for lines in pages
        for x in set(lines[:2] + lines[-2:])
        if 6 <= len(x) <= 125 and _RUNNING.search(x) and not _SENTENCE.search(x)
    )
    columns = Counter(
        label for lines in pages for label in {k for _, _, k in _column_labels(lines)}
    )
    output = []
    empty = []
    removed = 0
    for number, lines in enumerate(pages, 1):
        before = len(output)
        captions = {
            k
            for left, width, label in _column_labels(lines)
            if columns[label] >= max(2, len(pages) * 0.6)
            for k in range(left, left + width)
        }
        for i, line in enumerate(lines):
            if not packet.keep_margins and i in captions:
                removed += 1
                continue
            edge = i < 2 or i >= len(lines) - 2
            if edge and not packet.keep_margins:
                marker = _PAGE.match(line)
                if (marker and int(next(v for v in marker.groups() if v)) == number) or (
                    margins[line] >= max(3, len(pages) * 0.7)
                    and not _Q.match(line)
                    and not _A.match(line)
                ):
                    removed += 1
                    continue
            output.append(PrintedLine(number, line))
        if before == len(output):
            empty.append(number)
    if not output:
        raise LayoutError("pdf_no_text")
    if empty and not packet.accept_empty:
        raise LayoutError("pdf_empty_page", empty[0])
    return output, empty, removed


def _numbered_question(lines, i):
    if not _NUMBER.match(lines[i].text):
        return False
    for j in range(i, min(i + 10, len(lines))):
        s = lines[j].text
        if _A.match(s):
            return True
        if j > i and (_NUMBER.match(s) or _Q.match(s)):
            break
        if "?" in s or "？" in s:
            return True
    return False


def _header(lines, i, structured):
    s = lines[i].text
    if _Q.match(s):
        return "提问", False
    if _A.match(s):
        return "答复", False
    if _numbered_question(lines, i):
        return "提问", True
    if m := _CAPS.match(s):
        return m[1], False
    if (m := _NAME.match(s)) and not _NOT_NAMES.search(m[1]):
        if structured and not re.search(
            r"^(?:speaker\s*\d+|主持人|主持|发言人|發言人)$|[记記]者$", m[1], re.I
        ):
            return None, False
        if (
            len(m[1]) <= 4
            or m[1].isascii()
            or m[1].endswith(("记者", "記者", "经理", "总监", "董事长"))
        ):
            return m[1], True
    return None, False


def _glue(left, right):
    if left.endswith(("-", "–", "/", "(", "（")):
        return ""
    if _CJK.search(left[-1]) or _CJK.search(right[0]) or right[0] in ",.!?:;":
        return ""
    return " "


def reflow(packet):
    if any(n < 1 or n > len(packet.pages) for n in packet.edited_pages):
        raise LayoutError("invalid_pdf_text")
    if any("\x00" in p for p in packet.pages):
        raise LayoutError("invalid_text")
    lines, empty, removed = _rows(packet)
    transcript = []
    segments = []
    offset = 0
    start = 0
    speaker = None
    spans = {}
    estimated = 0
    marked = any(_A.match(row.text) for row in lines)
    structured = (
        sum(
            bool(
                _CAPS.match(row.text)
                or _A.match(row.text)
                or _Q.match(row.text)
                or _numbered_question(lines, i)
            )
            for i, row in enumerate(lines)
        )
        >= 2
    )
    for i, row in enumerate(lines):
        s = row.text
        who, estimate = _header(lines, i, structured)
        previous = lines[i - 1].text if i else ""
        reset = bool(i and (row.page > lines[i - 1].page + 1 or _RESTART.search(s)))
        if (
            not who
            and not reset
            and packet.layout == "paragraphs"
            and speaker == "提问"
            and _END_QUESTION.search(previous)
            and not marked
            and _UNMARKED.search(s)
        ):
            who, estimate = "答复", True
        new = bool(
            not i
            or who
            or reset
            or packet.layout == "lines"
            or _NUMBER.match(s)
            or (_SENTENCE.search(previous) and not re.match(r"^.{1,70}\.$", previous))
            or (not speaker and len(previous) < 23 and _CJK.search(previous))
        )
        if new:
            if i:
                if len(segments) >= 9_999:
                    raise LayoutError("too_many_turns")
                segments.append(
                    TranscriptSegment(char_start=start, char_end=offset, speaker=speaker)
                )
                transcript.append("\n")
                offset += 1
            start = offset
            if who or reset or packet.layout == "lines":
                speaker = who
                estimated += int(estimate)
        else:
            glue = _glue(previous, s)
            transcript.append(glue)
            offset += len(glue)
        spans.setdefault(row.page, {"page": row.page, "start": offset})
        transcript.append(s)
        offset += len(s)
        spans[row.page]["end"] = offset
    segments.append(TranscriptSegment(char_start=start, char_end=offset, speaker=speaker))
    return (
        "".join(transcript),
        segments,
        {
            "page_count": len(packet.pages),
            "possible_document": bool(
                not marked and _DOCUMENT_HEADER.search("".join(packet.pages[0][:800].split()))
            ),
            "edited_pages": sorted(set(packet.edited_pages)),
            "pages": list(spans.values()),
            "empty_pages": empty,
            "removed_lines": removed,
            "estimated_roles": estimated,
            "layout": packet.layout,
            "keep_margins": packet.keep_margins,
            "uncertain_pages": [n for n, text in enumerate(packet.pages, 1) if "\ufffd" in text],
        },
    )


def body_text(raw, speaker):
    """Remove presentation labels only from the reading view, never from quotes."""
    for pattern in (_Q, _A, _CAPS, _NAME):
        m = pattern.match(raw)
        if m and (pattern in (_Q, _A) or m[1] == speaker):
            return raw[m.end() :].strip() or raw
    return raw
