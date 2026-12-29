"""Company-disjoint release study. Store only metadata and immutable receipt identities."""

import argparse
from calendar import monthrange
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import exchange_index as old
from scripts.public_eval import link_index, link_pdf, owner_index, witness_index, witness_pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = old.HOME.parent / "clause-v1"
CACHE = HOME / "index"
LIST = PUBLIC / "clause-pdf.json"
RECORD = PUBLIC / "clause-index.json"


def catalogue():
    for year in range(2022, 2027):
        for month in range(1, 13):
            part = f"{year}-{month:02d}"
            end = min("2026-12-28", part + "-" + str(monthrange(year, month)[1]))
            for page in (4, 5):
                yield f"{part}-p{page}", part + "-01", end, "投资者关系活动记录表", str(page)


def order(value):
    return sha(("independent-scope/1/" + value).encode())


def previous():
    codes, names, corpus, blocked = link_index.sources()
    blocked = set(blocked)
    missing = set(link_pdf.urls()) | set(witness_pdf.urls())
    seen = set()
    for base, ledger in (
        (link_index.CACHE, link_index.RECORD),
        (witness_index.CACHE, witness_index.RECORD),
    ):
        for name, digest in load(ledger)["receipts"].items():
            source = load(base / (name + ".json"))
            require(source["source"] == digest, "changed earlier catalogue")
            for code, firm, relative in source["rows"]:
                if old.HOST + relative in missing:
                    codes.add(code)
                    names.add(firm)
                    seen.add(old.HOST + relative)
                    blocked.add(Path(relative).stem)
    require(seen == missing, "missing older sources")
    return codes, names, corpus, blocked


def earlier():
    for folder, record, ext in [
        (old.CACHE, old.INDEX, ""),
        (owner_index.CACHE, owner_index.INDEX, ""),
    ]:
        for name, digest in load(record)["receipts"].items():
            raw = load(folder / (name + ext))
            require(raw["source"] == digest, "changed inventory")
            yield from raw["rows"]


def select():
    codes, names, corpus, blocked = previous()
    refs = {}
    counts = Counter()
    pool = defaultdict(set)

    def add(values):
        for code, firm, rel in values:
            counts["total"] += 1
            if (
                code in codes
                or firm in names
                or code in corpus
                or firm in corpus
                or Path(rel).stem in blocked
            ):
                counts["excluded"] += 1
                continue
            require(old.LINK.fullmatch(rel), "unknown file")
            pool[code].add(old.HOST + rel)

    add(earlier())
    counts["earlier_remainder"] = len(pool)
    for key, *_ in catalogue():
        row = load(CACHE / (key + ".json"))
        refs[key] = row["source"]
        add(row["rows"])
    selection = sorted(pool, key=order)[:300]
    links = sorted(min(pool[c], key=order) for c in selection)
    require(0 < len(selection) == len(set(links)), "bad selection")
    card = {
        "blocked": len(codes),
        "previous": sha(witness_index.RECORD.read_bytes()),
        "eligible": len(pool),
        "selected": len(links),
        "receipts": refs,
        "urls": sha(canonical(links)),
        "counts": dict(counts),
    }
    save(LIST, links)
    save(RECORD, card)
    print({k: v for k, v in card.items() if k != "receipts"})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--list", action="store_true")
    a = p.parse_args()
    if a.list:
        with patch.multiple(owner_index, CACHE=CACHE, catalogue=catalogue):
            owner_index.discover()
    select()
