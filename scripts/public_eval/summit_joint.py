"""Read adjacent public questions addressed to *different* member companies.

The service publishes Q+A units, with the closing notice above the opening.
Reverse pairs, not individual turns. Do not reconstruct anonymous viewers or
use their account fields, even as group keys. An audience label denotes a
position, never proof that a different individual typed the question.
"""

import html
import re
from datetime import date
from itertools import chain, combinations

from scripts.public_eval import trio_speakers as filters

DAY = re.compile(r"日期[：:]\s*(20[12]\d)年(\d{1,2})月(\d{1,2})日")
ROW = re.compile(
    r'<div\s+(?:class="(?P<kind>question|answer)"\s*)?(?:style="border-bottom:[^"]{0,52}")?>\s*'
    r"<h4>(?P<label>[^<]{0,80}(?:<span>[^<]{0,120}</span>[^<]{0,10})?)</h4>\s*"
    r'<div class="answer-question-box">\s*<p>▲</p>\s*<div>\s*'
    r'<pre(?: style="word-break:normal;overflow:hidden;")?>(?P<body>(?:[^<]|<br\s*/?>|</?div>)*)</pre>\s*'
    r"</div>\s*</div>\s*</div>",
    re.I,
)
HEAD = re.compile(
    r"(?P<firm>[\u4e00-\u9fffA-Za-z\d·]{2,24}?)\s*(?P<title>(?:副?董事|独立董事|执行董事|副?总经|总会计|副?总裁|财务|党委|高级副总|联席总裁|首席|总经理|董秘|总监|总工程)[^\n<>]{0,66})\s+(?P<name>[\u4e00-\u9fff·]{2,5})"
)
ASK = re.compile(r"[^<>]{1,60}?\s*问\s*<span>([^<]+)</span>")
ANSWER = re.compile(r"<span>([^<]+)</span>\s*答")
NAME_LIMIT = re.compile("公司|经理|助理|董事|总监|财务|先生|女士|秘书|代表|证券")
MARK = re.compile(r"^(?:提问|问题)[：:]\s*")
BR = re.compile(r"<br\s*/?>", re.I)
CONTACT = re.compile(
    r"@|\*{2,}|https?://|(?:^|[^\d])1[3-9]\d{9}(?!\d)|\b\d{15,}\b|电话|微信号|手机号|发言人[A-Z]|<[^>]+>"
)
JOB = re.compile("上证路演中心")
PROMOTION = re.compile("请关注公告|请查阅|请自行|请详见|详见公司|敬请关注|关注公司的公告")


def clean(value):
    return filters.base.scrub(html.unescape(BR.sub("\n", value.removesuffix("<div><br></div>"))))


def parse(raw):
    try:
        text = raw.decode("utf-8-sig")
        days = {date(*map(int, v)) for v in DAY.findall(text)}
    except (ValueError, UnicodeError):
        return None
    if len(days) != 1 or not date(2018, 1, 1) <= next(iter(days)) <= date(2026, 12, 30):
        return None
    title = re.search(r"<title>([^<]{1,260})</title>", text, re.I)
    if not title or "业绩说明会" not in title[1] or not re.search(r"联合|集体", title[1]):
        return None
    rows = list(ROW.finditer(text))
    if len(rows) < 6 or text.count("<h4>") != len(rows) or text.count("<pre") != len(rows):
        return None
    first, last = rows[0], rows[-1]
    if (
        not all(JOB.search(x["label"]) for x in (first, last))
        or "结束" not in clean(first["body"])
        or not re.search("欢迎|将于", clean(last["body"]))
    ):
        return None
    # Each entry, including a non-pair, is a boundary. Do not concatenate
    # across an announcement, an unresolved addressee or an unknown gap.
    units = []
    pos = 1
    while pos < len(rows) - 1:
        left, right = rows[pos], rows[pos + 1]
        separation = text[left.end() : right.start()].strip()
        if left["kind"] != "question" or right["kind"] != "answer" or separation:
            units.append(None)
            pos += 1
            continue
        id1 = ASK.fullmatch(left["label"].strip())
        id2 = ANSWER.fullmatch(right["label"].strip())
        if not id1 or not id2 or clean(id1[1]) != clean(id2[1]):
            units.append(None)
            pos += 2
            continue
        label = html.unescape(id1[1]).strip()
        mark = HEAD.fullmatch(label)
        if not mark or NAME_LIMIT.search(mark["name"]):
            units.append(None)
        else:
            a = MARK.sub("", clean(left["body"]))
            b = clean(right["body"])
            units.append((pos, mark["firm"], mark["name"], a, b))
        pos += 2
        if pos < len(rows) and text[right.end() : rows[pos].start()].strip():
            units.append(None)
    units.reverse()
    return next(iter(days)).isoformat(), title[1], units


def allowed(row):
    if not row:
        return False
    _, firm, name, q, a = row
    if name in q + a or CONTACT.search(q + a) or len(firm) < 2 or len(q) < 8 or len(a) < 38:
        return False
    if PROMOTION.search(a) and len(a) < 68:
        return False
    return bool(filters.permitted(q) and filters.permitted(a) and not a.endswith(("？", "?")))


def render(rows):
    names = {}
    turns = []
    for n, (_, firm, name, q, a) in enumerate(rows):
        question = "提问" + chr(65 + 2 * n)
        speaker = names.setdefault(name, "发言人" + chr(66 + 2 * n) + "（" + firm + "）")
        turns.extend([[question, q], [speaker, a]])
    return turns


def repeated(left, right):
    def grams(value):
        words = re.sub(
            r"[\s，。！？,、：？!?]|您好|谢谢|请问|尊敬的投资者|感谢您的关注|感谢您对公司的关注",
            "",
            value,
        )
        return {words[i : i + 3] for i in range(len(words) - 2)}

    a, b = grams(left), grams(right)
    return left == right or bool(a and b and 4 * len(a & b) >= 3 * len(a | b))


def windows(parts, loss):
    valid = [allowed(row) for row in parts]
    loss["answer_pairs"] += sum(valid)
    for i in range(len(parts)):
        for k in (4, 3, 2):
            chunk = parts[i : i + k]
            if len(chunk) != k or not all(valid[i : i + k]):
                continue
            start = chunk[0][0]
            if any(row[0] != start - 2 * j for j, row in enumerate(chunk)):
                continue
            identities = {(v[1], v[2]) for v in chunk}
            firms = {v[1] for v in chunk}
            participants = {v[2] for v in chunk}
            if len(firms) < 2 or len(identities) != len(participants):
                continue
            size = sum(map(len, chain.from_iterable((v[3], v[4]) for v in chunk)))
            if not 180 <= size <= 1600:
                continue
            if any(v in (row[3] + row[4]) for row in chunk for v in participants):
                continue
            if any(re.match(r"^\d{2,}[\-—:：]", v[3]) for v in chunk) or any(
                repeated(x[3], y[3]) or repeated(x[4], y[4]) for x, y in combinations(chunk, 2)
            ):
                loss["templated"] += 1
                continue
            turns = render(chunk)
            if sum(bool(filters.base.BUSINESS.search(row[1])) for row in turns) < 2:
                continue
            loss["paired_window"] += 1
            yield [i + 1, i + k], turns, "qa" * k, participants, firms
