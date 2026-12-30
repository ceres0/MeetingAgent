"""One issuer, several named executives. Preserve adjacent question/answer units.

Use the closing and welcome utterances as orientation checks. Ignore all user
account labels. The event page must supply a roster and a matching employer.
"""

import re
from datetime import date
from itertools import combinations

from scripts.public_eval import summit_joint as source

ISSUER = re.compile(r"([\u4e00-\u9fffA-Za-z·\-]{2,15}?)20[12]\d")
GUEST = re.compile(r"([\u4e00-\u9fff·]{2,5})(?:先生|女士)")
HEADING = re.compile(r"<h2(?: [^>]{1,160})?>([^<]{1,110})</h2>", re.I)
ROLE = re.compile(
    "董事|总裁|总经理|总监|首席|财务|秘书|党委|总会计|总工程|总经济|副总|负责人|执行官|总裁助理"
)


def roster(before, firm):
    headings = list(map(source.clean, HEADING.findall(before)))
    people = {}
    for j, value in enumerate(headings[:-1]):
        m = GUEST.fullmatch(value)
        if not m:
            continue
        if (
            not ROLE.search(headings[j + 1])
            or source.NAME_LIMIT.search(m[1])
            or m[1] in {"匿名", "未具名", "未知", "工作人员", "发言人", "管理层", "嘉宾"}
        ):
            continue
        name = m[1]
        if firm + name in people:
            return {}
        people[firm + name] = name
        office = headings[j + 1]
        if office.startswith(firm):
            people[office + name] = name
    return people


def unit(left, right, team, firm, pos):
    a = source.ASK.fullmatch(left["label"].strip())
    b = source.ANSWER.fullmatch(right["label"].strip())
    if not a or not b or source.clean(a[1]) != source.clean(b[1]):
        return None
    name = team.get(source.clean(a[1]))
    if name:
        q = source.MARK.sub("", source.clean(left["body"]))
        return pos, firm, name, q, source.clean(right["body"])
    return None


def parse(raw):
    try:
        text = raw.decode("utf-8-sig")
        days = {date(*map(int, d)) for d in source.DAY.findall(text)}
    except (ValueError, UnicodeError):
        return None
    if len(days) != 1 or not date(2018, 1, 1) <= next(iter(days)) <= date(2026, 12, 30):
        return None
    title = re.search(r"<title>([^<]{1,260})</title>", text, re.I)
    if not title or "业绩说明会" not in title[1] or re.search(r"联合|集体", title[1]):
        return None
    if not (m := ISSUER.match(title[1])):
        return None
    firm = m[1]
    rows = list(source.ROW.finditer(text))
    if len(rows) < 8 or text.count("<pre") != len(rows):
        return None
    first, last = rows[0], rows[-1]
    # Sidebar headers outside the transcript do not affect adjacency.
    if text[first.start() : last.end()].count("<h4>") != len(rows):
        return None
    team = roster(text[: first.start()], firm)
    if (
        len(set(team.values())) < 2
        or not (
            all(source.clean(x["label"]) in team for x in (first, last))
            or all(source.JOB.search(x["label"]) for x in (first, last))
        )
        or not re.search("结束|到此为止|接近尾声", source.clean(first["body"]))
        or not re.search(
            "欢迎|大家好|非常高兴|下午好|上午好|各位好|现在开始", source.clean(last["body"])
        )
    ):
        return None
    result = []
    pos = 1
    while pos < len(rows) - 1:
        left, right = rows[pos], rows[pos + 1]
        if (
            left["kind"] != "question"
            or right["kind"] != "answer"
            or text[left.end() : right.start()].strip()
        ):
            result.append(None)
            pos += 1
            continue
        entry = unit(left, right, team, firm, pos)
        if entry and any(n in entry[3] + entry[4] for n in team.values()):
            entry = None
        result.append(entry)
        pos += 2
        if pos < len(rows) and text[right.end() : rows[pos].start()].strip():
            result.append(None)
    return next(iter(days)).isoformat(), title[1], list(reversed(result))


def windows(parts, loss):
    valid = [source.allowed(row) and max(len(row[3]), len(row[4])) <= 1000 for row in parts]
    loss["answer_pairs"] += sum(valid)
    for i in range(len(parts)):
        for k in (4, 3):
            unit_list = parts[i : i + k]
            if len(unit_list) != k or not all(valid[i : i + k]):
                continue
            if any(row[0] != unit_list[0][0] - 2 * j for j, row in enumerate(unit_list)):
                continue
            firms = {entry[1] for entry in unit_list}
            names = {entry[2] for entry in unit_list}
            if len(firms) != 1 or not 2 <= len(names) < k:
                continue
            if any(
                source.repeated(a[3], b[3]) or source.repeated(a[4], b[4])
                for a, b in combinations(unit_list, 2)
            ):
                loss["templated"] += 1
                continue
            labels = {}
            turns = []
            for j, (_, _, name, q, a) in enumerate(unit_list):
                turns.append(["提问" + chr(65 + j * 2), q])
                turns.append([labels.setdefault(name, "发言人" + chr(66 + j * 2)), a])
            if not 180 <= sum(len(t) for _, t in turns) <= 1600:
                continue
            if sum(bool(source.filters.base.BUSINESS.search(t)) for _, t in turns) < 2:
                continue
            loss["paired_window"] += 1
            yield [i + 1, i + k], turns, "qa" * k, names, firms
