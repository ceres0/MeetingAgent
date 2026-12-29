"""Predeclared public IR column supplement. No scanning of meeting text before selection."""

import argparse
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx

from scripts.public_eval import clause_index as one
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.field_archive import client
from scripts.public_eval.semantic_runner import save

CACHE = one.HOME / "reports"
SUPPLEMENT = PUBLIC / "clause-catalogue.json"
URLS = PUBLIC / "clause-sources.json"


def pages():
    for k, start, end, term, pg in one.catalogue():
        if pg == "4":
            yield k[:-1] + "2", start, end, term


def discover():
    CACHE.mkdir(exist_ok=True, parents=True, mode=0o700)
    with client() as c:
        for key, start, end, term in pages():
            dest = CACHE / (key + ".json")
            if dest.exists():
                continue
            params = dict(
                column="szse",
                pageNum="2",
                pageSize="30",
                tabName="relation",
                plate="",
                stock="",
                searchkey=term,
                secid="",
                category="",
                trade="",
                seDate=start + "~" + end,
                sortName="",
                sortType="",
                isHLtitle="true",
            )
            for attempt in range(2):
                time.sleep(2.5 + attempt * 6)
                c.cookies.clear()
                try:
                    res = c.post(one.old.CATALOGUE, data=params, auth=None)
                    break
                except httpx.ConnectTimeout:
                    if attempt:
                        raise
            res.raise_for_status()
            require(len(res.content) <= 2000000, "oversized public list")
            entries = res.json().get("announcements") or []
            require(isinstance(entries, list) and len(entries) <= 30, "not a public page")
            rows = []
            for e in entries:
                path = e["adjunctUrl"]
                title = re.sub("<[^>]*>", "", e["announcementTitle"])
                if (
                    one.old.LINK.fullmatch(path or "")
                    and start <= path.split("/")[1] <= end
                    and re.fullmatch(r"[03689]\d{5}", e["secCode"] or "")
                    and re.search("活动记录|调研记录", title)
                    and not re.search("更正|修订|取消|作废|延期|预告", title)
                    and 0 < int(e["adjunctSize"]) < 6500
                ):
                    rows.append([e["secCode"], e["secName"], path])
            save(dest, {"source": sha(res.content), "rows": rows})
            print(key, len(entries), len(rows), flush=True)


def first():
    chosen = set(load(one.LIST))
    source = load(one.RECORD)
    require(source["urls"] == sha(canonical(sorted(chosen))), "wrong prior source list")
    firms = {}
    for k, h in source["receipts"].items():
        row = load(one.CACHE / (k + ".json"))
        require(row["source"] == h, "different first round")
        for c, n, path in row["rows"]:
            if one.old.HOST + path in chosen:
                firms[one.old.HOST + path] = (c, n)
    require(
        len(firms) == len(chosen) == len(set(c for c, _ in firms.values())), "missing companies"
    )
    return firms


def select():
    codes, names, corpus, blocked = one.previous()
    kept = first()
    for link, (code, name) in kept.items():
        codes.add(code)
        names.add(name)
        blocked.add(Path(link).stem)
    records = {}
    seen = Counter()
    offers = defaultdict(set)
    for k, *_ in pages():
        page = load(CACHE / (k + ".json"))
        records[k] = page["source"]
        for code, firm, path in page["rows"]:
            seen["total"] += 1
            if (
                code in codes
                or firm in names
                or code in corpus
                or firm in corpus
                or Path(path).stem in blocked
            ):
                seen["excluded"] += 1
                continue
            require(one.old.LINK.fullmatch(path), "not a catalogued PDF")
            offers[code].add(one.old.HOST + path)
    chosen = sorted(offers, key=one.order)[: 300 - len(kept)]
    links = sorted([*kept, *(min(offers[c], key=one.order) for c in chosen)])
    require(0 < len(set(links)) == len(links) <= 300, "wrong number of firms")
    report = dict(
        receipts=records,
        earlier=len(kept),
        selected=len(links),
        eligible=len(offers),
        counts=dict(seen),
        urls=sha(canonical(links)),
        previous=sha(one.RECORD.read_bytes()),
    )
    save(SUPPLEMENT, report)
    save(URLS, links)
    print({k: v for k, v in report.items() if k != "receipts"})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--list", action="store_true")
    if p.parse_args().list:
        discover()
    select()
