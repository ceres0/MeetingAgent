"""Preselect one continuous, page-verified Chinese response per issuer before inference."""

import json
import re
from collections import Counter, defaultdict
from datetime import date
from html import unescape
from pathlib import Path

from meeting_agent.studio.pdf_import import PdfError
from scripts.public_eval.blind_business import CODE, FIRM, chosen_date, pages_for
from scripts.public_eval.blind_sample import HAN, SKIP, key, norm
from scripts.public_eval.blind_sources import PUBLIC, load, sha
from scripts.public_eval.council_sample import grams
from scripts.public_eval.enterprise_archive import MANIFEST, WORK, canonical, web_content
from scripts.public_eval.field_archive import path_for
from scripts.public_eval.support_sample import prior

SAMPLE = PUBLIC / "enterprise-sample.json"
STRATA = ("web", "pdf")
CUE = re.compile(
    r"计划|预计|有望|有可能|如果|目标|规划|拟[于在将]?|可能|或将|未来|暂未|尚未|争取|有待|视.{1,10}而定|仍在|(?:具备|拥有).{1,32}能力|可以|可[达实提降供增]、?|力争|潜力|处于|预计|最高|最低|至多|至少|上限|主要|部分|大约|约\d|达到.{1,10}以上|左右"
)
REPLY = re.compile(
    r"(?:^|[。？！!?；;])(?:[（(]?\d{1,2}[）)]?[、.:：]?)?(?:答复|回答|公司回复|回复|答|A)\d{0,2}[：:、]([^。！？?]{30,360}。)",
    re.I,
)
BAD = re.compile(
    r"提问|股东您好|是否|\d{5,}|\.{3}|[{}\[\]（）]?[?？…]|公告编号|证券代码|活动记录表|签名|名单|附件|\*|[（(]问题|[�]|\birm\d",
    re.I,
)
FIRST = re.compile(
    r"^(?:(?:尊敬的)?(?:各位)?投资者(?:朋友)?[，,！! ]*您?好[，,！! ]*|(?:您|你)好[，,！! ]+|(?:感谢|谢谢)(?:您|投资者)(?:对公司|的|对本公司|对我们公司)*关注[，,！! ]*)+"
)


def scrub(raw):
    return re.sub(r"\s+", "", raw)


def eligible(text):
    if not 35 <= len(text) <= 146 or len(HAN.findall(text)) < 24 or not text.endswith("。"):
        return False
    if not re.search(r"[，,、；]", text) or SKIP.search(text) or BAD.search(text):
        return False
    if any(
        text.count(x) != text.count(y)
        for x, y in [("（", "）"), ("(", ")"), ("“", "”"), ("《", "》")]
    ):
        return False
    return not re.search(
        r"^(上述|具体情况请|详情请|详见|请参阅|欢迎|感谢您|谢谢您|尊敬的|公司信息披露以)", text
    )


def web_options(ident, stamp):
    html = (WORK / "pages" / (ident + ".html")).read_bytes()
    info = web_content(html)
    if sha(canonical(info)) != stamp:
        raise ValueError("web source changed")
    rows = []
    for idx, body in enumerate(info["replies"], 1):
        # Every output must be a contiguous literal substring of one verified reply.
        for m in re.finditer(r"(?:^|(?<=[。！？!?]))([^。！？!?]{32,225}。)", body):
            text = FIRST.sub("", m[1].strip()).strip()
            if eligible(text) and text in body:
                rows.append([idx, text])
    return (info["issuer"], info["name"], info["date"]), rows


def pdf_options(ident, stamp):
    reference = load(WORK / "reference" / (stamp + ".json"))
    if not reference:
        return "unreadable", []
    head = scrub(reference[0])[:1450]
    name = FIRM.search(head)
    code = CODE.search(head)
    if not name or not code or not re.search("投资者关系活动记录|投资者调研记录", head):
        return "identity", []
    day = chosen_date(head)
    if not day or not "2023-12-01" <= day <= ident.split("/")[-2]:
        return "date", []
    try:
        pages = pages_for(ident, stamp)
    except PdfError:
        return "unreadable", []
    pairs = []
    for n, raw in enumerate(reference, 1):
        if n > len(pages):
            continue
        original = scrub(pages[n - 1])
        for m in REPLY.finditer(scrub(raw)):
            text = FIRST.sub("", m[1])
            if eligible(text) and text in original:
                pairs.append([n, text])
    return (code[1], name[0][-12:], day), pairs


def known():
    corpus, stamps, links, old = prior(True)
    previous = load(PUBLIC / "retest-archive.json")["issuer"]
    files = [corpus]
    for u, h in previous.items():
        links.add(Path(u).stem)
        if len(h) == 64:
            stamps.add(h)
            try:
                files.append(scrub("".join(pages_for(u, h))))
            except PdfError:
                continue
    old.extend(norm(r["source"]) for r in load(WORK / "archive-rows.json"))
    return "\n".join(files), stamps, links, old


def collect():
    raw = load(MANIFEST)
    history, seen, links, earlier = known()
    corpus = norm(history) + "\n" + "\n".join(earlier)
    used = set()
    names = set()
    neighbors = [grams(x) for x in set(earlier)]
    pool = []
    counts = {}
    for kind in ["pdf", "web"]:
        stats = Counter()
        counts[kind] = stats
        for ident, stamp in sorted(raw[kind].items(), key=lambda kv: key("e-v1" + kv[0])):
            stats["total"] += 1
            if len(stamp) != 64:
                stats["unavailable_" + stamp] += 1
                continue
            if kind == "pdf" and Path(ident).stem == "1219172901":
                stats["layout_example"] += 1
                continue
            if stamp in seen or (kind == "pdf" and Path(ident).stem in links):
                stats["duplicate_file"] += 1
                continue
            seen.add(stamp)
            header, options = (web_options if kind == "web" else pdf_options)(ident, stamp)
            if isinstance(header, str):
                stats[header] += 1
                continue
            code, name, day = header
            if code in history or (len(name) >= 4 and name in history):
                stats["previous_issuer"] += 1
                continue
            if code in used or name in names:
                stats["repeat_issuer"] += 1
                continue
            cue = stats["selected"] % 2 == 0
            for where, text in sorted(
                options,
                key=lambda r, secret=stamp, want=cue: (
                    bool(CUE.search(r[1])) != want,
                    key(secret + r[1]),
                ),
            ):
                normalized = norm(text)
                if len(normalized) < 30 or normalized[:26] in corpus:
                    continue
                v = grams(normalized)
                if any(len(v & u) >= 0.45 * min(len(v), len(u)) for u in neighbors if u):
                    continue
                neighbors.append(v)
                stats["selected"] += 1
                names.add(name)
                used.add(code)
                sample = key(f"firm-01/{stamp}/{where}/{text}")
                pool.append([sample, kind, stamp, where, bool(CUE.search(text)), code, day, text])
                break
            else:
                stats["no_new_intact_answer"] += 1
        if sum(stats.values()) != 2 * stats["total"]:
            raise ValueError("unexplained source losses")
        print(kind, dict(stats), flush=True)
    return pool, counts


def divide(pool):
    buckets = defaultdict(list)
    for row in pool:
        buckets[(row[1], row[4])].append(row)
    split = {"bridge": [], "sealed": []}
    for _, group in sorted(buckets.items()):
        for i, row in enumerate(sorted(group, key=lambda r: key("firm-split-20261228" + r[5]))):
            split["bridge" if i % 4 == 0 else "sealed"].append(row)
    for k in split:
        split[k].sort(key=lambda v: key("order-5" + v[0]))
    overflow = len(split["sealed"][180:])
    split["sealed"] = split["sealed"][:180]
    return split, overflow


def trace(split):
    seen = set()
    for rows in split.values():
        for _, kind, h, where, _, code, day, text in rows:
            date.fromisoformat(day)
            if code in seen:
                raise ValueError("repeated issuer")
            seen.add(code)
            ident = next(k for k, v in load(MANIFEST)[kind].items() if h == v)
            if kind == "pdf":
                raw = path_for("ir", ident).read_bytes()
                if sha(raw) != h:
                    raise ValueError("source changed")
            else:
                raw = unescape((WORK / "pages" / (ident + ".html")).read_text(encoding="utf-8-sig"))
                if not any(
                    scrub(text) in scrub(m[0])
                    for m in re.finditer(r"ans_icon[.]png[^>]*>.*?</div>", raw, re.S)
                ):
                    raise ValueError("not contiguous in an original answer element")
            info, choices = (pdf_options if kind == "pdf" else web_options)(ident, h)
            if info[0] != code or info[-1] != day or [where, text] not in choices:
                raise ValueError("untraceable quote")


def freeze():
    pool, counts = collect()
    split, overflow = divide(pool)
    trace(split)
    result = {"counts": counts, "reserve": overflow, "batches": {}}
    for stage, rows in split.items():
        blob = canonical(rows)
        stats = {
            "input": sha(blob),
            "n": len(rows),
            "domains": {k: sum(r[1] == k for r in rows) for k in STRATA},
            "years": dict(Counter(r[6][:4] for r in rows)),
            "cues": sum(r[4] for r in rows),
        }
        result["batches"][stage] = stats
        f = WORK / f"{stage}.json"
        if f.exists() and blob != f.read_bytes():
            raise ValueError("changed source")
        f.write_bytes(blob)
    if SAMPLE.exists() and load(SAMPLE) != result:
        raise ValueError("preserve frozen inputs")
    SAMPLE.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(result["batches"])


if __name__ == "__main__":
    freeze()
