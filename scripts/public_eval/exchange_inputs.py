"""Build intact multi-turn windows with no dependence on model answers or scores."""

import argparse
import re
from collections import Counter
from itertools import pairwise

from scripts.public_eval import exchange_pdf as pdf
from scripts.public_eval import exchange_visits as visits
from scripts.public_eval.blind_sample import SKIP, key, norm
from scripts.public_eval.council_sample import grams
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_inputs import scrub
from scripts.public_eval.exchange_index import HOME, historical
from scripts.public_eval.semantic_runner import save

SAMPLE = PUBLIC / "exchange-sample.json"
ORDER = ("dev", "test")
RELATION = re.compile(
    r"因[为為此而]|造成|所以|導致|导致|影[響响]|取[決决]|如果|只要|倘若|協作|合作|一起|委[託托]|[負负][責责]|對方|客户|客戶|廠商|供应商|供應商|使用者|透過|通过|推動|歸因|由於|由于|有助|有利|才能|[雙双]方|公司|你[們们]|我[們们]"
)
AGENT = re.compile(
    r"委托|委託|负责|負責|合作|夥伴|伙伴|对方|對方|[客用][戶户]|供[應应]商|子公司|集[團团]|[雙双]方|你[們们]|他[們们]|[廠厂]商|其他人"
)
CAUSE = re.compile(
    "所以|因为|因為|造成|因此|因而|由於|由于|才[能會会]|使得|导致|導致|影响|影響|原因|有助|如果|由于|倘若|假如|前提|之[後后]|否[則则]|之后|得益"
)
VIOLATIONS = re.compile(
    r"[#<>@{}|]|/\*|(?:资料|附表|登记表|记录表|參與者|受訪|講者|證券代碼|出席人員|附件|接待人員|联系方式|以上内容|财务总监|董事会秘书|董事长[：:])|[﹝﹞]|(?:\d[\s-]?){7,}"
)
PREFIX = r"(?:[（(]?[一二三四五六七八九十\d]{1,3}[）)．.、:：])?"
NUMBERED = r"(?:[（(]?[一二三四五六七八九十\d]{1,3}[）)．.、:：])"
Q = re.compile(
    r"(?:(?<=问答环节)|(?<=主要内容介绍)|(?<=[。；;！!？?：:])|^)(?P<id>"
    + PREFIX
    + r"(?:提问|问题|问|Q|投资者|问题之)[（(]?[一二三四五六七八九十\d]{0,3}[）)]?[：:、]|"
    + NUMBERED
    + r")",
    re.I,
)
A = re.compile(r"(?:(?:公司|本公司)?(?:答复|回答|回复|答|A))\d{0,2}[：:、]", re.I)
END = re.compile(
    r"(?:附件清单|时间地点|活动过程中|本次活动|附件|日期[：:]|参会人员|接待过程中|本次调研|接待人员|与会人员)"
)
BUSINESS = re.compile(
    "公司|客戶|方案|技術|聯繫|合作|平台|營運|企業|團隊|主管|廠商|產業|申請|問題|創業|組織|需求|執行|負責|產品|功能|資料|專案|計畫|夥伴|經營|專業|計劃|商業|投資|流程|設計|開發|工程|法規|系統|服務|商家|時間表|行銷|使用者|提案|討論|風險|費用|規劃|開放|供應|導入|廠牌|推廣|成本"
)
HASH = "dev-v1/"


def safe(s):
    return (
        bool(s)
        and not VIOLATIONS.search(s)
        and not SKIP.search(s)
        and len(s) <= 248
        and len(re.findall("[一-鿿]", s)) >= min(4, len(s))
    )


def parse_page(p):
    """Keep complete adjacent Q/A blocks. Never skip a gap or take a prefix of a long answer."""
    page = scrub(p)
    marks = list(Q.finditer(page))
    for n, start in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(page)
        block = page[start.end() : end]
        split = list(A.finditer(block))
        if len(split) != 1:
            continue
        pos = split[0]
        question = block[: pos.start()]
        answer = END.split(block[pos.end() :], maxsplit=1)[0]
        if (
            len(question) < 5
            or len(question) > 118
            or not safe(question)
            or not safe(answer)
            or len(answer) < 18
            or answer[-1] not in "。！!？?"
            or not re.search(r"[?？]$|如何|请问|为什么|能否|原因|情况|是否|介绍", question)
        ):
            continue
        if not re.search("[?？]$|[。！!]$", question) and not re.search("问|Q", start["id"], re.I):
            continue
        yield n, question, answer


def blocks(pages, other):
    for page, (one, two) in enumerate(zip(pages, other, strict=False), 1):
        original = scrub(two)
        rows = list(parse_page(one))
        for (i, q, a), (j, r, b) in pairwise(rows):
            if j != i + 1:
                continue
            target = [q, a, r, b]
            if any(original.count(x) != 1 for x in target) or not all(
                x < y for x, y in pairwise(original.index(k) for k in target)
            ):
                continue
            if (q, a, r, b) not in checked_pairs(two):
                continue
            yield (
                [page, i + 1],
                list(zip(("提问方", "答复方", "提问方", "答复方"), target, strict=True)),
            )


def checked_pairs(page):
    raw = list(parse_page(page))
    return {(q, a, r, b) for (i, q, a), (j, r, b) in pairwise(raw) if j == i + 1}


def talk_options(row):
    turns = list(visits.exchanges(row))
    for i in range(len(turns)):
        for length in (6, 5, 4):
            block = turns[i : i + length]
            if len(block) != length or not all(safe(t) for _, t in block):
                continue
            speakers = [who for who, t in block]
            if any(x == y for x, y in pairwise(speakers)):
                continue
            if not any(speakers.count(who) >= 2 for who in speakers):
                continue
            if sum(bool(BUSINESS.search(t)) for _, t in block) < 2 or not (
                AGENT.search("".join(t for _, t in block))
                or CAUSE.search("".join(t for _, t in block))
            ):
                continue
            if sum(len(t) >= 15 for _, t in block) < 3:
                continue
            yield [i + 1, i + length], block


def rows(rows, group):
    """All dialogues from a visit or issuer stay on the same side."""
    return sorted(rows, key=lambda r: key(HASH + group(r)))


def roster():
    paths = pdf.urls()
    visits_set = rows(visits.archive(), lambda r: r[0])
    dev = set(rows(paths, str)[:44]) | {r[0] for r in visits_set[:9]}
    return visits_set, paths, dev


def rank(option, kind, i, group):
    place, turns = option
    s = "".join(t for who, t in turns)
    label = key(str(place) + group)
    if kind == "talk":
        return (
            not (AGENT.search(s) if i == 0 else CAUSE.search(s)),
            len(turns) < 5,
            len(set(w for w, _ in turns)) < 3,
            bool(re.search(r"\d", s)),
            label,
        )
    return (not (CAUSE.search(s) if i == 0 else AGENT.search(s)), bool(re.search(r"\d", s)), label)


def select(group, kind, options, used, maximum):
    picked = []
    taken = []
    local = []
    for n in range(maximum):
        for place, turns in sorted(options, key=lambda o, i=n: rank(o, kind, i, group)):
            if kind == "talk":
                span = set(range(place[0], place[1] + 1))
            else:
                span = {(place[0], place[1]), (place[0], place[1] + 1)}
            text = "".join(t for _, t in turns)
            if (
                len(text) < 115
                or len(text) > 484
                or not RELATION.search(text)
                or any(span & prior for prior in taken)
                or len(re.findall("[一-鿿]", text)) < 0.48 * len(text)
            ):
                continue
            fingerprint = grams(norm(text))
            if any(
                len(fingerprint & x) >= 0.45 * min(len(fingerprint), len(x))
                for x in used + local
                if x
            ):
                continue
            local.append(fingerprint)
            taken.append(span)
            tally = [
                len(set(w for w, _ in turns)),
                not bool(re.search(r"\d", text)),
                bool(CAUSE.search(text)),
                bool(AGENT.search(text)),
            ]
            picked.append([key(str(place) + group + text), kind, group, place, tally, turns])
            break
    used.extend(local)
    return picked


def assemble(only_visits=False):
    visits_list, urls, dev = roster()
    offers = {k: [] for k in ORDER}
    counters = Counter()
    # Samples from the historic heading archive and the new visits
    # must never reuse a transcript, including a verbatim mirrored copy.
    headings = {oid for _, oid, _ in visits.paths()}
    if any(row[0] in headings for row in visits_list):
        raise ValueError("previously used transcript")
    used = []
    for row in visits_list:
        group = key(row[0])
        stage = "dev" if row[0] in dev else "test"
        selected = select(group, "talk", list(talk_options(row)), used, 2)
        if not selected:
            counters["talk_short"] += 1
        offers[stage] += selected
    if not only_visits:
        archive = pdf.archive()
        codes, names, history, seen, old = historical()
        known = set()
        used.extend(grams(t) for t in old if t)
        for u in rows(urls, str):
            h = archive[u]
            if len(h) != 64:
                counters["unavailable"] += 1
                continue
            if h in seen:
                counters["repeat"] += 1
                continue
            seen.add(h)
            info, _ = pdf.pdf_options(u, h)
            if isinstance(info, str):
                counters[info] += 1
                continue
            code, name, day = info
            if (
                code in codes
                or name in names
                or code in history
                or (len(name) >= 4 and name in history)
                or code in known
                or name in known
            ):
                counters["previous"] += 1
                continue
            cache = pdf.REFERENCE
            x = load(cache / (h + ".json"))
            y = load(cache / (h + "-pypdf.json"))
            if not y or pdf.header(y[0], pdf.identity(u)[0]) != info:
                counters["header"] += 1
                continue
            options = list(blocks(x, y))
            stage = "dev" if u in dev else "test"
            selected = select(key(h), "record", options, used, 1)
            if not selected:
                counters["no_pair"] += 1
                continue
            known.update((code, name))
            offers[stage] += selected
    report = {"counts": dict(counters), "groups": {}}
    for stage, group in offers.items():
        group.sort(key=lambda r: key("order/" + r[2] + r[0]))
        stamp = canonical(group)
        report["groups"][stage] = describe(group) | {"input": sha(stamp)}
        if not only_visits:
            store = HOME / (stage + ".json")
            if store.exists() and store.read_bytes() != stamp:
                raise ValueError("preserve first sample")
            if not store.exists():
                with store.open("xb") as out:
                    out.write(stamp)
    if not only_visits:
        if {r[2] for r in offers["dev"]} & {r[2] for r in offers["test"]}:
            raise ValueError("overlapping meetings")
        report["archive"] = sha(canonical(archive))
        report["visits"] = sha(visits.RECORD.read_bytes())
        save(SAMPLE, report)
    print(report)
    return offers


def describe(group):
    by_source = {}
    for kind in ("record", "talk"):
        selected = [r for r in group if r[1] == kind]
        by_source[kind] = {
            "groups": len({r[2] for r in selected}),
            "excerpts": len(selected),
            "turns": dict(Counter(str(len(r[-1])) for r in selected)),
            "without_digits": sum(r[4][1] for r in selected),
            "causal_cue": sum(r[4][2] for r in selected),
            "participant_cue": sum(r[4][3] for r in selected),
            "three_speakers": sum(r[4][0] >= 3 for r in selected),
        }
    return {"n": len(group), "sources": by_source}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--visits", action="store_true")
    assemble(p.parse_args().visits)
