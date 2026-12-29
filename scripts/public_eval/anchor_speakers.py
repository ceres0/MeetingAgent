"""Conservative extraction of complete speaker turns from preselected public panels."""

import html
import re
from collections import Counter
from html.parser import HTMLParser
from itertools import pairwise

from scripts.public_eval import exchange_inputs as old
from scripts.public_eval.enterprise_archive import sha

IDS = {"artibody", "articlecontent", "zoom"}
BREAK = "\x00"
LINE = re.compile(r"^([\u3400-\u9fff·]{2,5})[：:](.*)$")
PARA = re.compile(r"<p(?:\s[^>]*)?>(.*?)</p\s*>", re.I | re.S)
TAG = re.compile(r"<[^>]{1,4096}>")
TITLE = re.compile(
    r"总裁|董事长|创始人|联合创始|执行长|总经理|总监|首席|负责人|合伙人|副总|总工程师|CEO|CTO|CFO|COO",
    re.I,
)
CORPORATE = re.compile(
    "公司|集团|企业家|创始人|总裁|董事长|总经理|商业银行|合伙人|创投|控股|车企|CEO|CFO|CTO", re.I
)
NOISE = re.compile(
    "主持人总结|摄影|摄像|实录整理|相关新闻|图片来源|新浪财经|点击|版权|编辑|责任编辑|嘉宾名单|大会实录|以下为|来源[:：]|版权所有|相关新闻|采访整理|免责声明|扫码|更多资讯|[↗↓↑]|[\\[\\]{}<>]|<\\||\\uFFFD"
)
LABELS = re.compile(
    "记者|题目|精彩|讨论|议题|资料|致辞|会场|公司|大会|主题|观点|问题|背景|回答|时间|机构|小结|提醒|编辑|案例|摘要|圆桌|我们|我想|我说|你说|首先|以下|例如|总结|其次|主办|来源|嘉宾|第一|第二|第三|对话|演讲|地址|实录|提问|现场|话题|图文|先生|女士|见下|说明|整理|专家|网友"
)
BUSINESS = re.compile(
    "公司|企业|市场|制造|竞争|生产|营销|产业|业务|投资|产品|供应|设计|建设|销售|增长|规划|发展|技术|组织|运营|客户|商家|银行|保险|渠道|商用|品牌|平台|创新|经营|团队|战略|服务|成本|项目|用户|价格|合作|采购|融资"
)
BOUNDARY = re.compile(r"^[\u3400-\u9fffA-Za-z·（）()]{1,24}[：:]")
VOICE = re.compile(r"^[。！？.！：（\s]|[：:][^。！？]{0,32}[：:]")
HINT = re.compile(
    r"(?:女士|先生|老师|总经理|[一-鿿]总)[：:]|[（(]?(?:主持人|记者|众人|掌声|同传|速记|观众|听众)[）)]?[：:]"
)
PARTS = re.compile(r"[\u3400-\u9fff]")


def scrub(s):
    return re.sub(r"\s+", "", s).strip("\ufeff")


def decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030", "replace")


class Paragraphs(HTMLParser):
    """Keep paragraph boundaries. Gaps outside a paragraph cannot silently join two speakers."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = 0
        self.depth = 0
        self.current = None
        self.paragraphs = []
        self.muted = 0
        self.malformed = False

    def handle_starttag(self, tag, attrs):
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif str(dict(attrs).get("id", "")).lower() in IDS:
                self.depth = 1
                self.blocks += 1
        if not self.depth:
            return
        if tag in {"script", "style", "iframe", "noscript"}:
            self.muted += 1
            self.gap()
        if tag == "p" and not self.muted:
            if self.current is not None:
                self.malformed = True
            self.current = []
        if tag in {"br", "table", "h2", "h3", "h4", "blockquote"}:
            self.gap()

    def gap(self):
        if self.current is not None:
            self.current.append(BREAK)
        elif self.paragraphs and self.paragraphs[-1] != BREAK:
            self.paragraphs.append(BREAK)

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == "div":
            self.depth -= 1
        if tag in {"script", "style", "iframe", "noscript"}:
            self.muted = max(0, self.muted - 1)
        if tag == "p" and self.current is not None:
            value = scrub("".join(self.current)).strip(BREAK)
            self.current = None
            if value:
                self.paragraphs.append(value)

    def handle_data(self, data):
        if not self.depth or self.muted:
            return
        if self.current is not None:
            self.current.append(data)
        elif scrub(data):
            self.gap()


def paragraphs(source):
    p = Paragraphs()
    p.feed(source)
    p.close()
    if p.blocks != 1 or p.depth or p.malformed or p.current is not None:
        return []
    # Verify each whole paragraph with an independent tag stripping pass.
    alternative = [scrub(html.unescape(TAG.sub("", z))) for z in PARA.findall(source)]
    positions = iter(alternative)
    checked = []
    for piece in p.paragraphs:
        if piece == BREAK:
            checked.append(BREAK)
            continue
        if not any(piece.replace(BREAK, "") == v for v in positions):
            return []
        checked.append(piece if BREAK not in piece else BREAK)
    return checked


def permitted(text):
    return bool(
        1 <= len(text) <= 410
        and len(PARTS.findall(text)) >= min(len(text), 3)
        and not (
            old.SKIP.search(text)
            or old.VIOLATIONS.search(text)
            or NOISE.search(text)
            or HINT.search(text)
            or VOICE.search(text)
            or BREAK in text
        )
    )


def turns(parts):
    # Require an explicit repeated speaker label or a matching introduction.
    # A new paragraph without attribution still belongs to the active speaker.
    heads = {i: m.groups() for i, s in enumerate(parts) if (m := LINE.fullmatch(s))}
    names = Counter(s for s, _ in heads.values())
    body = "\n".join(parts)
    present = {
        s
        for s in names
        if not LABELS.search(s)
        and (
            names[s] >= 2
            or s == "主持人"
            or any(
                s in line
                and not line.startswith(s + "：")
                and not line.startswith(s + ":")
                and TITLE.search(line)
                for line in parts
            )
        )
    }
    if not (len(present) >= 2 and CORPORATE.search(body) and TITLE.search(body)):
        return []
    known = {}
    result = []
    indices = list(heads)
    for i, j in pairwise(indices):
        name, tail = heads[i]
        if name not in present:
            result.append(None)
            continue
        known.setdefault(name, len(known))
        rest = parts[i + 1 : j]
        value = tail + "".join(rest)
        if (
            not permitted(value)
            or any(BOUNDARY.search(x) for x in rest)
            or value[-1] not in "。！？!?…”’）】」"
        ):
            result.append(None)
        else:
            result.append((i, j, name, value))
    return result


def render(records):
    mapping = {
        name: "发言人" + chr(65 + i) for i, name in enumerate(dict.fromkeys(x[2] for x in records))
    }
    mapped = []
    for _, _, name, words in records:
        for raw, tag in sorted(mapping.items(), key=lambda z: -len(z[0])):
            if raw != "主持人":
                words = words.replace(raw, tag)
        mapped.append([mapping[name], words])
    return mapped


def affiliations(parts, rows):
    # An explicit business title near a name is a sampling cue, never proof
    # of authority to speak for any specific organization.
    tags = {r[2] for r in rows if r and r[2] != "主持人"}
    seen = set()
    for name in tags:
        for line in parts:
            position = line.find(name)
            if position < 0:
                continue
            if TITLE.search(line[max(0, position - 24) : position + len(name) + 20]):
                seen.add(name)
                break
    return seen


def windows(parts):
    rows = turns(parts)
    representatives = affiliations(parts, rows)
    for i in range(len(rows)):
        for width in range(8, 3, -1):
            t = rows[i : i + width]
            if len(t) != width or None in t:
                continue
            names = [x[2] for x in t]
            if representatives.isdisjoint(names):
                continue
            if (
                len(set(names)) < 2
                or len(set(names)) == width
                or any(x == y for x, y in pairwise(names))
            ):
                continue
            values = [x[3] for x in t]
            if not (
                sum(bool(BUSINESS.search(v)) for v in values) >= 2
                and sum(len(v) >= 12 for v in values) >= 3
                and 130 <= sum(map(len, values)) <= 790
            ):
                continue
            evidence = render(t)
            remaining = {r[2] for r in rows if r and r[2] != "主持人" and r[2] not in names}
            if any(s in value for s in remaining for _, value in evidence):
                continue
            # The next explicit speaker is an end boundary, not a source for a claim.
            yield [t[0][0] + 1, t[-1][1]], evidence


def identities(parts):
    return {sha(row[2].encode()) for row in turns(parts) if row and row[2] != "主持人"}
