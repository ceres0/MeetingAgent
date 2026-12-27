"""Read short, standalone, colon-terminated Markdown heading labels as data."""

import re

_MARKED = re.compile(r"^[ \t]{0,3}#{2,6}[ \t]+([^\r\n]{1,105}?)[ \t]*(?:[ \t]#+)?[ \t]*$")


def printed_heading(text):
    if not text or len(text) > 160 or "#" not in text:
        return None
    m = _MARKED.fullmatch(text)
    if not m:
        return None
    label = m[1].strip().strip("*_").rstrip()
    if not label.endswith((":", "：")):
        return None
    name = label[:-1].strip().strip("*_").strip()
    if not 1 <= len(name) <= 100 or not any(c.isalnum() for c in name):
        return None
    return name


# A single title need not be a speaker. Protect the heading itself, but do
# not erase every ordinary "问", "我" or "A" across the entire document.
_LAYOUT = {
    "会议",
    "会议纪要",
    "会议记录",
    "日期",
    "时间",
    "地点",
    "任务",
    "结论",
    "决定",
    "行动",
    "提案",
    "议程",
    "议题",
    "摘要",
    "风险",
    "负责人",
    "讨论",
    "记录",
    "备注",
    "问题",
    "答复",
    "待办",
    "附件",
    "會議",
    "會議紀錄",
    "時間",
    "地點",
    "任務",
    "結論",
    "決定",
    "行動",
    "議程",
    "議題",
    "風險",
    "負責人",
    "討論",
    "問題",
    "答覆",
    "備註",
    "會議紀要",
    "date",
    "time",
    "agenda",
    "decision",
    "decisions",
    "action",
    "actions",
    "action items",
    "summary",
    "questions",
    "question",
    "answers",
    "answer",
    "outcome",
    "owner",
    "tasks",
    "meeting",
    "risks",
    "notes",
    "discussion",
    "topic",
    "status",
    "next steps",
}


def repeat_label(name):
    return len(name) >= 2 and not name.isdecimal() and name.casefold() not in _LAYOUT


def label_ranges(text):
    if "#" not in text:
        return
    offset = 0
    for line in text.splitlines(keepends=True):
        if name := printed_heading(line.rstrip("\r\n")):
            start = offset + line.index(name)
            yield start, start + len(name)
        offset += len(line)


def extra_titles(turns):
    """Also protect isolated, unpunctuated titles among repeated speaker headings in the same source."""
    from collections import defaultdict

    known = defaultdict(set)
    counts = defaultdict(int)
    other = []
    for t in turns:
        key = t.get("part")
        name = None
        for value in dict.fromkeys((t.get("quote"), t.get("text"))):
            if not value or len(value) > 140 or not value.lstrip().startswith("### "):
                continue
            if marked := printed_heading(value):
                name = marked
            elif match := _MARKED.fullmatch(value):
                candidate = match[1].strip()
                if not re.search(r"[:：。?？！!]", candidate):
                    other.append((key, candidate))
        if name:
            known[key].add(name)
            counts[key] += 1
    for key, candidate in other:
        if len(known[key]) >= 2 and counts[key] >= 4 and repeat_label(candidate):
            yield candidate
