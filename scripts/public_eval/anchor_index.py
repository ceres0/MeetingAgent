"""Select an issuer-disjoint roster from public notices, without reading any new document."""

import argparse
import re
import time
from calendar import monthrange
from collections import Counter, defaultdict
from pathlib import Path

import httpx

from scripts.public_eval import clause_catalogue as prior
from scripts.public_eval import clause_pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_index import CATALOGUE, HOST, LINK
from scripts.public_eval.field_archive import client
from scripts.public_eval.semantic_runner import save

HOME = clause_pdf.HOME.parent / "anchor-v1"
CACHE = HOME / "catalogue"
RECORD = PUBLIC / "anchor-index.json"
URLS = PUBLIC / "anchor-sources.json"
# Exclude even the notice numbers surfaced in feasibility searches.
EXCLUDE = frozenset(
    [
        "1222005472",
        "1216842797",
        "1217897248",
        "1223625159",
        "1224647409",
        "1225567403",
        "1220043322",
        "1220051327",
        "1225311582",
        "59336994",
        "1216573209",
        "1219973378",
        "1223106296",
        "1225310065",
        "62432561",
    ]
)


def order(key):
    return sha(("anchor/issuers/1/" + key).encode())


def pages():
    for y in range(2021, 2027):
        for m in range(1, 13):
            month = f"{y:04d}-{m:02d}"
            end = min("2026-12-28", month + "-" + str(monthrange(y, m)[1]))
            for p in (3, 4, 5):
                yield f"{month}-p{p}", month + "-01", end, p


def fetch(session, start, end, page):
    params = dict(
        column="szse",
        pageNum=str(page),
        pageSize="30",
        tabName="relation",
        plate="",
        stock="",
        searchkey="投资者关系活动记录表",
        secid="",
        category="",
        trade="",
        seDate=start + "~" + end,
        sortName="",
        sortType="",
        isHLtitle="true",
    )
    for i in range(2):
        time.sleep(2.7 + 7 * i)
        session.cookies.clear()
        try:
            answer = session.post(CATALOGUE, data=params, auth=None)
            break
        except (httpx.ConnectTimeout, httpx.ReadTimeout):
            if i:
                raise
    answer.raise_for_status()
    require(len(answer.content) < 2000000, "catalogue too large")
    items = answer.json().get("announcements") or []
    require(isinstance(items, list) and len(items) <= 30, "unexpected response type")
    rows = []
    for v in items:
        title = re.sub("<[^>]*>", "", v["announcementTitle"])
        name = v["adjunctUrl"]
        if (
            LINK.fullmatch(name or "")
            and start <= name.split("/")[1] <= end
            and re.fullmatch("[03689][0-9]{5}", v["secCode"] or "")
            and re.search("活动记录|调研记录", title)
            and not re.search("更正|修订|取消|作废|延期|预告", title)
            and 0 < int(v["adjunctSize"]) < 6500
        ):
            rows.append([v["secCode"], v["secName"], name])
    return {"source": sha(answer.content), "rows": rows}


def discover():
    CACHE.mkdir(mode=0o700, exist_ok=True, parents=True)
    with client() as session:
        for key, start, end, page in pages():
            dest = CACHE / (key + ".json")
            if not dest.exists():
                item = fetch(session, start, end, page)
                save(dest, item)
                print(key, len(item["rows"]), flush=True)


def earlier():
    blocked = set(clause_pdf.urls())
    known = prior.first()
    remaining = []
    for k, digest in load(prior.SUPPLEMENT)["receipts"].items():
        page = load(prior.CACHE / (k + ".json"))
        require(page["source"] == digest, "prior roster changed")
        for code, name, path in page["rows"]:
            if HOST + path in blocked:
                known[HOST + path] = code, name
            else:
                remaining.append((code, name, path))
    require(set(known) == blocked, "unidentified company")
    codes, names, text, ids = prior.one.previous()
    for url, (code, name) in known.items():
        codes.add(code)
        names.add(name)
        ids.add(Path(url).stem)
    return codes, names, text, ids | EXCLUDE, remaining


def inventory():
    codes, names, text, ids, prior_rows = earlier()
    choices = defaultdict(set)
    index = {}
    counts = Counter()

    def add(rows):
        for code, name, path in rows:
            counts["total"] += 1
            require(
                LINK.fullmatch(path) and re.fullmatch(r"[03689][0-9]{5}", code),
                "unexpected listing",
            )
            if (
                code in codes
                or name in names
                or code in text
                or name in text
                or Path(path).stem in ids
            ):
                counts["excluded_rows"] += 1
            else:
                choices[code].add(HOST + path)

    add(prior_rows)
    counts["earlier_eligible"] = len(choices)
    for k, *_ in pages():
        page = load(CACHE / (k + ".json"))
        index[k] = page["source"]
        add(page["rows"])
    codes_in_order = sorted(choices, key=order)[:480]
    sources = sorted(min(choices[c], key=order) for c in codes_in_order)
    require(
        len(codes_in_order) == len(sources) == len({Path(v).stem for v in sources}) and sources,
        "reused source",
    )
    record = dict(
        previous=sha(prior.SUPPLEMENT.read_bytes()),
        receipts=index,
        counts=dict(counts),
        blocked=len(codes),
        eligible=len(choices),
        selected=len(sources),
        urls=sha(canonical(sources)),
    )
    return record, sources


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--list", action="store_true")
    arg.add_argument("--register", action="store_true")
    a = arg.parse_args()
    if a.list:
        discover()
    data, sources = inventory()
    if a.register:
        require(not URLS.exists() and not RECORD.exists(), "already registered")
        save(URLS, sources)
        save(RECORD, data)
    require(data == load(RECORD) and sources == load(URLS), "changed index")
    print({k: v for k, v in data.items() if k != "receipts"})
