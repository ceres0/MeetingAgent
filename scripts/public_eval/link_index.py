"""Collect post-event corporate briefing notices, with issuer-level exclusions."""

import argparse
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx

from scripts.public_eval import cross_pdf, exchange_pdf, owner_index, owner_pdf
from scripts.public_eval import exchange_index as old
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.field_archive import client
from scripts.public_eval.semantic_runner import save

HOME = owner_pdf.HOME.parent / "link-v1"
CACHE = HOME / "index"
LIST = PUBLIC / "link-pdf.json"
RECORD = PUBLIC / "link-index.json"
TERM = "业绩说明会召开情况"


def pages():
    for year in range(2022, 2027):
        for half in (1, 2):
            start = f"{year}-01-01" if half == 1 else f"{year}-07-01"
            end = f"{year}-06-30" if half == 1 else min("2026-12-28", f"{year}-12-31")
            for page in range(1, 7):
                yield f"{year}-{half}-{page}", start, end, page


def parse(data, start, end):
    rows = []
    items = data.get("announcements") or []
    require(isinstance(items, list) and len(items) <= 30, "different listing")
    for item in items:
        path = item["adjunctUrl"]
        name = re.sub("<[^>]*>", "", item["announcementTitle"])
        if not (
            old.LINK.fullmatch(path or "")
            and start <= path.split("/")[1] <= end
            and re.fullmatch(r"[03689]\d{5}", item["secCode"] or "")
            and TERM in name
            and not re.search("预告|延期|更正|取消|变更|预披露", name)
            and 0 < int(item["adjunctSize"]) < 6500
        ):
            continue
        rows.append([item["secCode"], item["secName"], path])
    return rows


def discover():
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with client() as client_:
        for name, start, end, page in pages():
            location = CACHE / (name + ".json")
            if location.exists():
                continue
            params = dict(
                column="szse",
                pageNum=str(page),
                pageSize="30",
                tabName="fulltext",
                plate="",
                stock="",
                searchkey=TERM,
                secid="",
                category="",
                trade="",
                seDate=start + "~" + end,
                sortName="",
                sortType="",
                isHLtitle="true",
            )
            for attempt in range(2):
                time.sleep(2.4 + attempt * 6)
                client_.cookies.clear()
                try:
                    response = client_.post(old.CATALOGUE, data=params, auth=None)
                    break
                except httpx.ConnectTimeout:
                    if attempt:
                        raise
            response.raise_for_status()
            require(len(response.content) <= 2000000, "oversized response")
            rows = parse(response.json(), start, end)
            save(location, {"source": sha(response.content), "rows": rows})
            print(name, len(rows), flush=True)


def sources():
    previous = set(exchange_pdf.urls()) | set(cross_pdf.urls()) | set(owner_pdf.urls())
    codes, names, history, _, _ = old.historical()
    used = {}
    for folder, record in [(old.CACHE, old.INDEX), (owner_index.CACHE, owner_index.INDEX)]:
        pins = load(record)["receipts"]
        for name, digest in pins.items():
            doc = load(folder / name)
            require(doc["source"] == digest, "missing listing")
            for c, n, rel in doc["rows"]:
                if old.HOST + rel in previous:
                    used[rel] = c
                    names.add(n)
                    codes.add(c)
    require(len(set(used.values())) == len(previous), "missing earlier company")
    return (
        codes,
        names,
        history,
        owner_pdf.excluded() | {exchange_pdf.identity(u)[1] for u in previous},
    )


def digest(v):
    return sha(("link-v1/" + v).encode())


def select():
    codes, names, history, prior = sources()
    counts = Counter()
    pool = defaultdict(set)
    refs = {}
    for name, *_ in pages():
        row = load(CACHE / (name + ".json"))
        refs[name] = row["source"]
        for code, title, rel in row["rows"]:
            counts["listings"] += 1
            if (
                code in codes
                or title in names
                or code in history
                or title in history
                or Path(rel).stem in prior
            ):
                counts["excluded"] += 1
                continue
            pool[code].add(old.HOST + rel)
    ranked = sorted(pool, key=digest)[:300]
    urls = sorted(min(pool[k], key=digest) for k in ranked)
    require(urls and len(urls) == len(set(urls)), "empty or conflicting file list")
    data = {
        "term": TERM,
        "historical_codes": len(codes),
        "counts": dict(counts),
        "firms": len(pool),
        "selected": len(urls),
        "urls": sha(canonical(urls)),
        "receipts": refs,
    }
    save(LIST, urls)
    save(RECORD, data)
    print({k: v for k, v in data.items() if k != "receipts"})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--list", action="store_true")
    args = p.parse_args()
    if args.list:
        discover()
    select()
