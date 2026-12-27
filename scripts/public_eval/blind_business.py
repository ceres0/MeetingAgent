"""Additional external corporate meeting holdout. No model or guard output used."""

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from meeting_agent.studio.pdf_import import PdfError, convert_pdf
from scripts.public_eval.blind_sample import HAN, SKIP, key, norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.field_archive import HOME, client, fetch, path_for

ARCHIVE = PUBLIC / "blind-business-files.json"
URLS = PUBLIC / "blind-business-urls.json"
CODE = re.compile(r"(?:证券|股票|公司)代码[:：]?([03689]\d{5})(?!\d)")
FIRM = re.compile(r"[一-鿿A-Za-z（）()]{2,30}?(?:股份有限公司|集团有限公司|有限公司)")
DAY = re.compile(r"(?<!\d)(20\d\d)年(\d\d?)月(\d\d?)[日号]")
RESPONSE = re.compile(
    r"(?:^|[。；！？?\n])(?:[（(]?\d{1,2}[）)]?[、.:：]?)?(?:答复|答|回复|回答|公司回复|A)\d{0,2}[：:、]([^。！？?\n]{18,350}。)",
    re.I | re.M,
)


def inventory():
    old = load(PUBLIC / "ir.json")["files"]
    if max(v["url"].split("/")[-2] for v in old) != "2026-12-09":
        raise ValueError("historical cut changed")
    texts = [
        re.sub(
            r"\s+", "", "".join(load(HOME / "pdfium-ir" / (Path(v["url"]).stem + ".json"))["pages"])
        )
        for v in old
    ]
    historical = "\n".join(texts)
    return historical, {v["sha256"] for v in old}


def pages_for(link, digest):
    file = path_for("ir", link)
    if sha(file.read_bytes()) != digest:
        raise ValueError("different source PDF")
    dest = WORK / "issuer-text" / (digest + ".json")
    if not dest.exists():
        result = convert_pdf(file.read_bytes())
        dest.write_text(json.dumps(result, ensure_ascii=False))
    return load(dest)["pages"]


def selections(pages):
    for page, raw in enumerate(pages, 1):
        s = re.sub(r"\s+", "", raw)
        for m in RESPONSE.finditer(s):
            text = m[1]
            if not 25 <= len(HAN.findall(text)) or len(text) > 144 or SKIP.search(text):
                continue
            if re.search(
                r"签字|记录表|参会人员|签名|名单|见附件|问题\d|时间地点|证券代码|[{}]|�", text
            ):
                continue
            if any(
                text.count(first) != text.count(last)
                for first, last in [("（", "）"), ("“", "”"), ("(", ")")]
            ):
                continue
            yield page, text


def chosen_date(head):
    # Only use an actual activity date, not the PDF upload date.
    strong = re.search(r"(?:活动时间|调研时间|时间|会议日期)[：:]*[^年]{0,15}?20\d\d年", head)
    if not strong:
        return None
    if day := DAY.search(head, strong.start(), strong.end() + 12):
        try:
            return date(*(int(v) for v in day.groups())).isoformat()
        except ValueError:
            return None
    return None


def selection(files):
    historical, old_files = inventory()
    counts = Counter()
    selected = []
    used = set()
    excluded = []
    old_fragments = {
        norm(row[-1]) for k in ("pilot", "transfer", "sealed") for row in load(WORK / (k + ".json"))
    }
    (WORK / "issuer-text").mkdir(mode=0o700, exist_ok=True)
    for url, stamp in sorted(files.items(), key=lambda item: key("business-v1:" + item[0])):
        counts["candidates"] += 1
        if not re.fullmatch("[a-f0-9]{64}", stamp):
            counts["unavailable"] += 1
            continue
        if stamp in old_files:
            counts["old_file"] += 1
            continue
        try:
            pages = pages_for(url, stamp)
        except PdfError:
            counts["unreadable"] += 1
            continue
        head = re.sub(r"\s+", "", pages[0])[:1450]
        if not re.search("投资者关系活动记录表|投资者关系活动记录|投资者调研记录", head):
            counts["other"] += 1
            continue
        code = CODE.search(head)
        company = FIRM.search(head)
        if not code or not company:
            counts["issuer_unknown"] += 1
            continue
        # A greedy heading may contain an exchange label. Compare a long,
        # distinctive suffix as well as the entire six-digit security code.
        if code[1] in historical or company[0][-12:] in historical:
            counts["old_issuer"] += 1
            continue
        day = chosen_date(head)
        if not day or not "2026-12-09" < day <= url.split("/")[-2]:
            counts["date_check"] += 1
            continue
        if code[1] in used:
            counts["repeat_issuer"] += 1
            continue
        options = sorted(selections(pages), key=lambda x, stamp=stamp: key(stamp + "|" + x[1]))
        for page, text in options:
            clean = norm(text)
            if clean[:24] in historical or any(
                clean[:24] in previous for previous in old_fragments
            ):
                continue
            sample = key(stamp + str(page) + text)
            if len(selected) >= 40:
                counts["cap"] += 1
                break
            selected.append([sample, "business", stamp, page, False, text])
            used.add(code[1])
            old_fragments.add(clean)
            counts["selected"] += 1
            break
        else:
            excluded.append(key(url))
            counts["no_intact_answer"] += 1
    if len(set(t[2] for t in selected)) != len(selected) or counts["candidates"] * 2 != sum(
        counts.values()
    ):
        raise ValueError("different denominator")
    return sorted(selected), dict(counts)


def main(download):
    urls = load(URLS)
    source = load(ARCHIVE)["files"] if ARCHIVE.exists() else load(WORK / "issuer-hashes.json")
    if set(urls) != source.keys() or any(
        not re.fullmatch(
            r"https://static\.cninfo\.com\.cn/finalpage/2026-12-(?:1[0-9]|2[0-6])/\d{10}\.[pP][dD][fF]",
            u,
        )
        for u in urls
    ):
        raise ValueError("unexpected file list")
    if download:
        with client() as c:
            for url, digest in source.items():
                if len(digest) == 64:
                    fetch(c, "ir", url, digest)
    rows, counts = selection(source)
    raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    info = {"files": source, "counts": counts, "n": len(rows), "input": key(raw)}
    if ARCHIVE.exists() and load(ARCHIVE) != info:
        raise ValueError("input changed")
    ARCHIVE.write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
    (WORK / "business.json").write_text(raw)
    print(counts, info["input"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true")
    main(p.parse_args().fetch)
