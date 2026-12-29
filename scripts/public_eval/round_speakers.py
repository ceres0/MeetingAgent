"""Extract consecutive, explicitly labelled discussion turns from five publisher formats."""

import html
import re
from collections import Counter
from datetime import date
from itertools import pairwise, permutations
from urllib.parse import urlsplit

from scripts.public_eval import anchor_provenance as audit
from scripts.public_eval import anchor_speakers as base
from scripts.public_eval import exchange_inputs as prior

SELECTORS = {
    "news.pedaily.cn": ("div", "id", "news-content"),
    "auto.gasgoo.com": ("div", "id", "ArticleContent"),
    "www.tmtpost.com": ("article", None, None),
    "www.cyzone.cn": ("div", "class", "g-art-content"),
    "m.21jingji.com": ("div", "class", "main_content"),
}

DAY = r"(202[0-6])[-.]([01]\d)[-.]([0-3]\d)"
DATES = {
    "news.pedaily.cn": re.compile(r'<time\b[^>]{0,180}datetime=["\']' + DAY),
    "auto.gasgoo.com": re.compile(r'class="userInfo">.{0,290}?<span>\s*' + DAY, re.S),
    "www.tmtpost.com": re.compile(r'<p class="time"[^>]{0,85}>\s*' + DAY),
    "www.cyzone.cn": re.compile(r"<span[^>]{1,100}><i[^>]{1,48}>·</i>\s*" + DAY),
    "m.21jingji.com": re.compile(
        r'(?:<div class="newsDate">|<span>[^<>]{0,70}?)' + DAY + r"\s+\d\d:\d\d\s*</(?:span|div)>"
    ),
}
INTRO = re.compile(
    r"(?:CEO|CFO|CTO|总经理|首席|总监|合伙人|董事|创始|总裁|总工程师|技术负责人|投资人|副总|负责人|总编辑|研究员|主持)",
    re.I,
)
EVENT = re.compile(r"圆桌|大会|峰会|论坛|讨论会|对话会|沙龙|对谈|年会|交流会|群访|发布会")
REPORTER = re.compile(
    r"^(?:主持人|记者|媒体|21世纪(?:经济报道)?|《21世纪(?:经济报道)?》|21财经|创业邦|钛媒体(?:App)?|盖世汽车|投资界)$",
    re.I,
)
SHORT = re.compile(r"[一-龥](?:总|董|博士|老师|先生|女士)")
HEAD = re.compile(r"^([^：:，。；！？!?、]{1,78})[：:](.*)$")
# If a longer label was missed, it must never attach to another person's sentence.
BOUNDARY = re.compile(r"(?:^|[。！？!?；;])(?:[\w·]{1,8}|[^，,。！？!?；;：:]{1,80}[）)])(?:[：:])")
MIXED = re.compile(r"(?:分析师|主持|[一-龥]总|记者|嘉宾|观众)[^。！？!?，,；;：:]{0,72}[：:]")
PERSON = re.compile(r"[一-龥·]{2,5}")
INVALID = re.compile(
    r"^第[一二三四五]|(?:小结|结语|背景|现状|议题|工作|产品|观点|公司|投资者|亮点|内容|前言|主办|会议|真相|整理|媒体|问题|交流|总结|激励|对话|采访|提问|环节|实录|导语|嘉宾|正文|来源|编辑|注释|声明|出品|时间|答案|回复|情况|点击|图片|主持|主讲|作者|答复|案例|议程|视频|声明|一是|二是|分析师)"
)
END = re.compile(r"[!！?？。…」”’]$")
MEDIA = re.compile(
    r"(?<![a-zA-Z])(?:https?://|www\.)|\[INST\]|(?:^|[。！？])(?:注|附|图|图源|本文|以上内容|转载请|图为)[：:]"
)
TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.S | re.I)


def published(host, src):
    # The visible byline precedes the article. Never take a sidebar or footer date.
    match = DATES[host].search(src)
    if not match:
        return None
    try:
        value = date(*(int(x) for x in match.groups()))
    except ValueError:
        return None
    return value.isoformat() if value <= date(2026, 12, 28) else None


class Reader(base.Paragraphs):
    """Keep the same conservative break behavior across equivalent article containers."""

    def __init__(self, host):
        super().__init__()
        self.tag, self.attr, self.value = SELECTORS[host]
        self.inside = False
        self.edge = None

    def handle_starttag(self, tag, attrs):
        if not self.inside:
            if tag != self.tag or (
                self.attr and self.value not in (dict(attrs).get(self.attr) or "").split()
            ):
                return
            self.edge = self.getpos()
            self.inside = True
            super().handle_starttag("div", [("id", "artibody")])
            return
        if tag in ("img", "figure", "audio", "video", "aside", "hr"):
            self.gap()
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if not self.inside:
            return
        super().handle_endtag("div" if tag == self.tag else tag)
        if self.depth == 0:
            self.inside = False


def checked(p, source):
    if p.depth or p.inside or p.malformed or p.current is not None or p.blocks != 1:
        return []
    alternative = iter(
        base.scrub(html.unescape(base.TAG.sub("", part))) for part in base.PARA.findall(source)
    )
    result = []
    for chunk in p.paragraphs:
        if chunk != base.BREAK and not any(chunk.replace(base.BREAK, "") == v for v in alternative):
            return []
        result.append(base.BREAK if base.BREAK in chunk else chunk)
    return result


def paragraphs(host, source):
    return extract(host, source)[0]


def extract(host, source):
    p = Reader(host)
    p.feed(source)
    p.close()
    if not p.edge:
        return [], ""
    line, column = p.edge
    end = sum(len(t) + 1 for t in source.split("\n")[: line - 1]) + column
    return checked(p, source), source[:end]


def parse(url, raw):
    host = urlsplit(url).hostname
    source = base.decode(raw)
    chunks, header = extract(host, source)
    title = TITLE.search(source)
    topic = bool(EVENT.search((title[1] if title else "") + "".join(chunks[:12])[:900]))
    day = published(host, header)
    if day:
        plain = day.replace("-", "")
        if host in ("news.pedaily.cn", "auto.gasgoo.com") and "/" + plain[:6] + "/" not in url:
            day = None
        if host == "m.21jingji.com" and "/" + plain + "/" not in url:
            day = None
    return day, chunks, topic


def identify(parts):
    labels = {i: m.groups() for i, line in enumerate(parts) if (m := HEAD.match(line))}
    freq = Counter(n for n, _ in labels.values())
    names = set()
    representatives = set()
    for n in freq:
        if REPORTER.fullmatch(n):
            names.add(n)
            continue
        if not PERSON.fullmatch(n) or INVALID.search(n) or base.LABELS.search(n):
            continue
        introduced = False
        for line in parts:
            pos = line.find(n)
            if pos == -1 or line.startswith((n + "：", n + ":")):
                continue
            if INTRO.search(line[max(0, pos - 36) : pos + len(n) + 30]):
                introduced = True
                break
        if introduced:
            representatives.add(n)
        if introduced or freq[n] >= 2:
            names.add(n)
    return labels, names, representatives


def permitted(words):
    return (
        1 <= len(words) <= 850
        and len(base.PARTS.findall(words)) >= min(len(words), 3)
        and END.search(words)
        and not any(
            r.search(words)
            for r in (base.NOISE, base.HINT, prior.SKIP, prior.VIOLATIONS, MEDIA, BOUNDARY, MIXED)
        )
        and base.BREAK not in words
        and not audit.flag(words)
    )


def turns(parts, labels, names):
    result = []
    for i, end in pairwise(labels):
        name, lead = labels[i]
        tail = parts[i + 1 : end]
        valid = (
            name in names
            and labels[end][0] in names
            and all(x != base.BREAK and END.search(x) and not HEAD.search(x) for x in tail)
            and (not tail or not lead or END.search(lead))
        )
        value = lead + "".join(tail) if valid else ""
        result.append((i, end, name, value) if permitted(value) else None)
    return result


def ambiguous(people):
    return any(
        SHORT.fullmatch(left) and left[0] == right[0] or left in right
        for left, right in permutations(sorted(set(people)), 2)
    )


def identities(parts):
    return {
        base.sha(n.encode())
        for n in identify(parts)[1]
        if not REPORTER.fullmatch(n) and not SHORT.fullmatch(n)
    }


def windows(parts):
    labels, names, people = identify(parts)
    if not people or ambiguous(names) or not base.CORPORATE.search("".join(parts)):
        return
    records = turns(parts, labels, names)
    for i in range(len(records)):
        for w in range(8, 3, -1):
            row = records[i : i + w]
            if len(row) != w or None in row:
                continue
            speakers = [t[2] for t in row]
            if (
                not 2 <= len(set(speakers)) < w
                or people.isdisjoint(speakers)
                or any(a == b for a, b in pairwise(speakers))
            ):
                continue
            texts = [t[3] for t in row]
            if not (
                130 <= sum(map(len, texts)) <= 1850
                and sum(bool(base.BUSINESS.search(u)) for u in texts) >= 2
                and sum(len(x) >= 12 for x in texts) >= 3
            ):
                continue
            clean = base.render(row)
            remaining = names - set(speakers)
            if any(
                any(n in text for n in remaining) or audit.flag(text) or text.count(s) > 1
                for s, text in clean
            ):
                continue
            yield [row[0][0] + 1, row[-1][1]], clean
