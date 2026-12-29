"""Monthly catalogue supplement. No historical issuer can re-enter via a different URL."""

import argparse
import re
import time
from calendar import monthrange
from collections import Counter, defaultdict
from pathlib import Path

import httpx

from scripts.public_eval import cross_pdf, exchange_pdf
from scripts.public_eval import exchange_index as old
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.field_archive import client
from scripts.public_eval.semantic_runner import save

HOME = old.HOME.parent / "owner-v1"
CACHE = HOME / "index"
URLS = PUBLIC / "owner-pdf.json"
INDEX = PUBLIC / "owner-index.json"


def catalogue():
    for year in range(2022, 2027):
        for month in range(1, 13):
            stem = f"{year}-{month:02d}"
            end = min(stem + "-" + str(monthrange(year, month)[1]), "2026-12-28")
            for page in range(1, 4 if year == 2026 else 2):
                name = stem if page == 1 else f"{stem}-p{page}"
                yield name, stem + "-01", end, "投资者关系活动记录表", str(page)
    for year in range(2023, 2027):
        for k, term in enumerate(
            ["投资者关系管理活动记录", "投资者调研记录", "投资者关系活动记录"]
        ):
            yield (
                f"related-{k}-{year}",
                f"{year}-01-01",
                min(f"{year}-12-31", "2026-12-28"),
                term,
                "1",
            )


def discover():
    CACHE.mkdir(mode=0o700, exist_ok=True, parents=True)
    with client() as c:
        for stem, start, end, term, page in catalogue():
            out = CACHE / (stem + ".json")
            if out.exists():
                continue
            params = dict(
                column="szse",
                pageNum=page,
                pageSize="30",
                tabName="fulltext",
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
            for retry in range(2):
                time.sleep(2.2 + retry * 4)
                c.cookies.clear()
                try:
                    response = c.post(old.CATALOGUE, data=params, auth=None)
                except httpx.ConnectTimeout:
                    if retry:
                        raise
                else:
                    break
            response.raise_for_status()
            require(len(response.content) <= 2000000, "oversized page")
            announcements = response.json().get("announcements") or []
            require(isinstance(announcements, list) and len(announcements) <= 30, "bad catalogue")
            rows = []
            for info in announcements:
                path = info["adjunctUrl"]
                if (
                    old.LINK.fullmatch(path or "")
                    and start <= path.split("/")[1] <= end
                    and re.fullmatch(r"[03689]\d{5}", info["secCode"] or "")
                    and re.search(
                        "活动记录|调研记录", re.sub("<[^>]*>", "", info["announcementTitle"])
                    )
                    and 0 < int(info["adjunctSize"]) < 6500
                ):
                    rows.append([info["secCode"], info["secName"], path])
            save(out, {"source": sha(response.content), "rows": rows})
            print(stem, len(rows), flush=True)


def select():
    past = load(old.INDEX)
    previous = set(exchange_pdf.urls()) | set(cross_pdf.urls())
    files = [load(p) for p in sorted(old.CACHE.glob("*.json"))]
    require(
        sorted(v["source"] for v in files) == sorted(past["receipts"].values()), "earlier catalogue"
    )
    previous_rows = [
        (c, n) for x in files for c, n, path in x["rows"] if old.HOST + path in previous
    ]
    codes = {c for c, n in previous_rows}
    names = {n for c, n in previous_rows}
    require(len(codes) == len(previous), "missing historical firms")
    old_codes, _, history, _, _ = old.historical()
    codes.update(old_codes)
    blocked = cross_pdf.excluded() | {exchange_pdf.identity(v)[1] for v in previous}
    extra = {p.name: load(p) for p in CACHE.glob("*.json")}
    require(set(extra) == {k + ".json" for k, *_ in catalogue()}, "missing pages")
    pools = defaultdict(set)
    prior = set()
    counts = Counter()
    for wave, sets in enumerate((files, extra.values())):
        for record in sets:
            for code, name, path in record["rows"]:
                counts["raw"] += 1
                if (
                    code in codes
                    or name in names
                    or code in history
                    or name in history
                    or Path(path).stem in blocked
                ):
                    counts["blocked"] += 1
                    continue
                pools[code].add(old.HOST + path)
                if not wave:
                    prior.add(code)

    def digest(v):
        return sha(("owners-1/" + v).encode())

    rank = sorted(pools, key=lambda k: (k not in prior, digest(k)))
    urls = sorted(min(pools[k], key=digest) for k in rank[:300])
    require(
        len(set(urls)) == len(urls) == min(len(pools), 300)
        and len(pools) > 0
        and not set(urls) & previous,
        "insufficient new issuers",
    )
    data = {
        "previous": len(previous),
        "prior_remainder": len(prior),
        "eligible": len(pools),
        "excluded_codes": len(codes),
        "selected": len(urls),
        "source": sha(old.INDEX.read_bytes()),
        "receipts": {k: r["source"] for k, r in extra.items()},
        "counts": dict(counts),
        "urls": sha(canonical(urls)),
    }
    save(URLS, urls)
    save(INDEX, data)
    print({k: v for k, v in data.items() if k != "receipts"})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--discover", action="store_true")
    if p.parse_args().discover:
        discover()
    else:
        select()
