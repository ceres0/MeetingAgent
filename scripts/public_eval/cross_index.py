"""Hold out another contiguous block of distinct issuers before acquiring any texts."""

from collections import Counter, defaultdict
from pathlib import Path

from scripts.public_eval import exchange_index as previous
from scripts.public_eval import exchange_pdf
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

HOME = previous.HOME.parent / "cross-v1"
URLS = PUBLIC / "cross-pdf.json"
INDEX = PUBLIC / "cross-index.json"


def select():
    ledger = load(previous.INDEX)
    receipts = {f.name: load(f) for f in sorted(previous.CACHE.glob("*.json"))}
    require(
        {f: v["source"] for f, v in receipts.items()} == ledger["receipts"],
        "different listing pool",
    )
    history, _, old, _, _ = previous.historical()
    known = exchange_pdf.prior_ids()
    groups = defaultdict(set)
    for record in receipts.values():
        for code, name, path in record["rows"]:
            if (
                code not in history
                and code not in old
                and name not in old
                and Path(path).stem not in known
            ):
                groups[code].add(previous.HOST + path)

    def rank(s):
        return sha(("exchange-1/" + s).encode())

    ordered = [min(groups[code], key=rank) for code in sorted(groups, key=rank)]
    prefix = ledger["selected"]
    require(
        len(ordered) == ledger["available"] and sorted(ordered[:prefix]) == exchange_pdf.urls(),
        "issuer order changed",
    )
    urls = sorted(ordered[prefix : prefix + 300])
    require(
        len(set(urls)) == len(urls) == 300 and not set(urls) & set(exchange_pdf.urls()),
        "invalid block",
    )
    info = {
        "listing": sha(previous.INDEX.read_bytes()),
        "previous": prefix,
        "available": len(ordered),
        "reserved": len(ordered) - prefix - len(urls),
        "urls": sha(canonical(urls)),
        "years": dict(Counter(u.split("/")[-2][:4] for u in urls)),
    }
    for file, value in [(URLS, urls), (INDEX, info)]:
        if file.exists():
            require(load(file) == value, "do not change the first roster")
        else:
            save(file, value)
    print(info)


if __name__ == "__main__":
    select()
