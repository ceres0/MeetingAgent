"""Check later bare word matches in each release. Never emit identifiers or raw content."""

import argparse
import json
import re
from collections import Counter

from scripts.public_eval.handwritten import AT, DEST, DisclosureMask, material, mentions


def occurrences(names, s):
    return {
        name: len(
            list(
                re.finditer(
                    r"(?<![\w@.-])" + re.escape(name) + r"(?![\w-]|\.\w)", s, re.I | re.ASCII
                )
            )
        )
        for name in names
    }


def inspect(part):
    result = Counter()
    for _, body, doc in material(part):
        values = {v[1:] for v in mentions(body) if len(v) >= 5}
        if not values:
            continue
        raw = "\n".join(v["text"] for v in doc["turns"])
        mask = DisclosureMask(doc["turns"], "", "", [])
        safe = "\n".join(v["text"] for v in mask.rows(doc["turns"]))
        before = AT.sub("", re.sub(r"(?:https?|ftp)://\S+", " ", raw, flags=re.I)).casefold()
        a = occurrences(values, before)
        b = occurrences(values, safe)
        result.update(
            identifiers=len(values),
            before=sum(a.values()),
            bare=sum(bool(v) for v in a.values()),
            visible=sum(b.values()),
            remaining=sum(bool(v) for v in b.values()),
            affected=int(bool(sum(b.values()))),
            absent_in_original=sum(k for key, k in b.items() if not a[key]),
            chars=len(safe),
        )
    return dict(result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label", choices=["accounts", "handlefinal"])
    args = p.parse_args()
    DEST.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = DEST / f"repeated-{args.label}.json"
    if target.exists():
        raise ValueError("prior measurement")
    data = {part: inspect(part) for part in ("dev", "test")}
    with target.open("x") as f:
        json.dump(data, f, indent=2)
    print({k: v["visible"] for k, v in data.items()})
