"""Read the public disclosure catalogue. This command never asks for model outputs."""

import argparse
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

from scripts.public_eval import market_inputs, market_pdf, selective_pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.field_archive import client
from scripts.public_eval.semantic_runner import save

HOME = market_inputs.HOME.parent / "exchange-v1"
CACHE = HOME / "index"
SOURCES = PUBLIC / "exchange-pdf.json"
INDEX = PUBLIC / "exchange-index.json"
LINK = re.compile(r"finalpage/(202[0-6]-\d\d-\d\d)/(\d{10})\.[pP][Dd][Ff]")
CATALOGUE = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
HOST = "https://static.cninfo.com.cn/"
YEARS = tuple(range(2020, 2027))


def discover():
    CACHE.mkdir(exist_ok=True, parents=True, mode=0o700)
    with client() as c:
        for year in YEARS:
            for half in (1, 2):
                start = f"{year}-01-01" if half == 1 else f"{year}-07-01"
                end = (
                    f"{year}-06-30"
                    if half == 1
                    else (f"{year}-12-31" if year != 2026 else "2026-12-28")
                )
                for page in range(1, 9):
                    f = CACHE / f"{year}-{half}-{page}.json"
                    if not f.exists():
                        time.sleep(2.1)
                        c.cookies.clear()
                        r = c.post(
                            CATALOGUE,
                            data={
                                "column": "szse",
                                "pageNum": str(page),
                                "pageSize": "30",
                                "tabName": "fulltext",
                                "plate": "",
                                "stock": "",
                                "searchkey": "投资者关系活动记录表",
                                "secid": "",
                                "category": "",
                                "trade": "",
                                "seDate": start + "~" + end,
                                "sortName": "",
                                "sortType": "",
                                "isHLtitle": "true",
                            },
                            auth=None,
                        )
                        r.raise_for_status()
                        if len(r.content) > 2000000:
                            raise ValueError("oversized catalogue")
                        data = r.json()
                        top = data.get("announcements") or []
                        if not isinstance(top, list) or len(top) > 30:
                            raise ValueError("unexpected listing format")
                        rows = []
                        for item in top:
                            path = item["adjunctUrl"]
                            if (
                                LINK.fullmatch(path or "")
                                and start <= path.split("/")[1] <= end
                                and re.fullmatch("[03689][0-9]{5}", item["secCode"] or "")
                                and "活动记录" in re.sub("<[^>]*>", "", item["announcementTitle"])
                                and 0 < int(item["adjunctSize"]) < 6500
                            ):
                                rows.append([item["secCode"], item["secName"], path])
                        save(
                            f,
                            {
                                "source": sha(r.content),
                                "more": bool(data.get("hasMore")),
                                "rows": rows,
                            },
                        )
                    if not load(f)["more"]:
                        break
                print(year, half, page, flush=True)


def historical():
    codes, names, history, seen, old = market_inputs.previous()
    archive = market_pdf.reader().archive()
    seen.update(archive.values())
    keyed = {v: k for k, v in archive.items() if len(v) == 64}
    f = market_inputs.HOME / "test.json"
    if sha(f.read_bytes()) != load(market_inputs.SAMPLE)["input"]:
        raise ValueError("previous material changed")
    for _, _, h, p, _, code, day, text in load(f):
        info, options = market_pdf.reader().pdf_options(keyed[h], h)
        if (
            not isinstance(info, tuple)
            or info[0] != code
            or info[2] != day
            or [p, text] not in options
        ):
            raise ValueError("inconsistent old answer")
        codes.add(code)
        names.add(info[1])
        old.append(market_inputs.norm(text))
    return codes, names, history, seen, old


def freeze():
    history_codes, _, earlier, _, _ = historical()
    old = selective_pdf.prior_ids() | {selective_pdf.identity(u)[1] for u in selective_pdf.urls()}
    counts = Counter()
    receipts = {}
    by_firm = defaultdict(set)
    for f in sorted(CACHE.glob("*.json")):
        data = load(f)
        receipts[f.name] = data["source"]
        for code, name, path in data["rows"]:
            counts["valid_listings"] += 1
            if (
                code in history_codes
                or code in earlier
                or name in earlier
                or Path(path).stem in old
            ):
                counts["excluded"] += 1
                continue
            by_firm[code].add(HOST + path)

    # Select one report per issuer. Sorting happens before acquiring the PDFs.
    def rank(s):
        return sha(("exchange-1/" + s).encode())

    chosen = {k: min(v, key=rank) for k, v in by_firm.items()}
    selected = sorted(chosen, key=rank)[:224]
    urls = sorted(chosen[k] for k in selected)
    if len(urls) != len(set(urls)) or len(urls) < 120:
        raise ValueError("too few distinct activity records")
    report = {
        "receipts": receipts,
        "listings": dict(counts),
        "previous": len(history_codes),
        "available": len(chosen),
        "selected": len(urls),
        "years": dict(Counter(u.split("/")[-2][:4] for u in urls)),
        "urls": sha(canonical(urls)),
    }
    save(INDEX, report)
    save(SOURCES, urls)
    print({k: v for k, v in report.items() if k != "receipts"})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--discover", action="store_true")
    if p.parse_args().discover:
        discover()
    else:
        freeze()
