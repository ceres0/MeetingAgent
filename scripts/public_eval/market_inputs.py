"""One independent market, at most two distinct replies per previously unseen issuer."""

import re
from collections import Counter

from scripts.public_eval import market_pdf as pdf
from scripts.public_eval import selective_inputs as prior
from scripts.public_eval import semantic_inputs as initial
from scripts.public_eval.route_inputs import PUBLIC, canonical, grams, key, load, norm, sha
from scripts.public_eval.semantic_runner import save

HOME = pdf.HOME
SAMPLE = PUBLIC / "market-sample.json"
TOPIC = re.compile(
    r"负责|方面|企业|供应商|客户|行业|股东|合作|员工|公司与|子公司|控股|联合|主要|预计|目标|计划|未来|原因|受.{1,8}影响|随着|因为|有利于|带来|归因|促使|导致|如果|一旦|投产"
)
LIMIT = 180


def previous():
    codes, names, history, seen, old = prior.previous()
    source = prior.pdf.archive()
    index = {h: u for u, h in source.items() if len(h) == 64}
    seen.update(index)
    test = prior.HOME / "test.json"
    if sha(test.read_bytes()) != load(prior.SAMPLE)["input"]:
        raise ValueError("changed earlier test")
    for _, _, stamp, place, _, code, day, text in load(test):
        info, choices = prior.pdf.pdf_options(index[stamp], stamp)
        if (
            not isinstance(info, tuple)
            or info[0] != code
            or info[2] != day
            or [place, text] not in choices
        ):
            raise ValueError("invalid earlier citation")
        codes.add(code)
        names.add(info[1])
        old.append(norm(text))
    return codes, names, history, seen, old


def order(option, first, h):
    _, t = option
    related = bool(TOPIC.search(t))
    plain = initial.stratum(t) == "narrative"
    return (
        not (related and plain) if first else not related,
        not plain if first else False,
        key("within/" + h + "/" + t),
    )


def choose(options, h, corpus, neighbors):
    items = []
    for first in (True, False):
        for page, text in sorted(options, key=lambda row, first=first: order(row, first, h)):
            v = norm(text)
            features = grams(v)
            if len(v) < 30 or v[:26] in corpus or not features:
                continue
            if any(len(p & features) >= 0.45 * min(len(p), len(features)) for p in neighbors if p):
                continue
            neighbors.append(features)
            items.append((page, text))
            break
        else:
            break
    return items


def sample():
    codes, names, history, seen, old = previous()
    corpus = norm(history) + "\n" + "\n".join(old)
    neighbors = [grams(v) for v in sorted(set(old)) if v]
    reader = pdf.reader()
    archive = reader.archive()
    counts = Counter()
    firms = set()
    available = {}
    for url, h in sorted(archive.items(), key=lambda item: key("sh/" + item[0])):
        counts["total"] += 1
        if len(h) != 64:
            counts["unavailable_" + h] += 1
            continue
        if h in seen:
            counts["duplicate"] += 1
            continue
        seen.add(h)
        info, options = reader.pdf_options(url, h)
        if isinstance(info, str):
            counts[info] += 1
            continue
        code, name, day = info
        if not code.startswith("6"):
            counts["other_market"] += 1
            continue
        if code in codes or code in history or name in names or len(name) >= 4 and name in history:
            counts["previous"] += 1
            continue
        if code in available or name in firms:
            counts["repeat"] += 1
            continue
        selected = choose(options, h, corpus, neighbors)
        if not selected:
            counts["no_new_reply"] += 1
            continue
        firms.add(name)
        counts["available"] += 1
        available[code] = [
            [key(f"sh/{h}/{page}/{text}"), "pdf", h, page, initial.stratum(text), code, day, text]
            for page, text in selected
        ]
    blocks = {"one": [], "two": []}
    used = 0
    for code in sorted(available, key=lambda x: key("sh-issuer/" + x)):
        group = available[code]
        if used + len(group) > LIMIT:
            continue
        dest = min(blocks, key=lambda k: (sum(map(len, blocks[k])), len(blocks[k])))
        blocks[dest].append(group)
        used += len(group)
    result = []
    groups = {}
    for k, clusters in blocks.items():
        entries = [r for part in clusters for r in part]
        groups[k] = {
            "n": len(entries),
            "issuers": len(clusters),
            "clusters": list(map(len, clusters)),
            "links": sum(bool(initial.RELATION.search(r[-1])) for r in entries),
            "strata": dict(Counter(r[4] for r in entries)),
            "years": dict(Counter(r[6][:4] for r in entries)),
        }
        result.extend(entries)
    n = len({r[5] for r in result})
    if (
        codes & available.keys()
        or names & firms
        or len(available) != len(firms)
        or sum(counts.values()) != 2 * len(archive)
        or n != sum(map(len, blocks.values()))
        or len({r[0] for r in result}) != len(result)
    ):
        raise ValueError("cohort overlap")
    raw = canonical(result)
    path = HOME / "test.json"
    if path.exists() and path.read_bytes() != raw:
        raise ValueError("unmatched sample")
    if not path.exists():
        path.write_bytes(raw)
    save(
        SAMPLE,
        {
            "input": sha(raw),
            "archive": sha(canonical(archive)),
            "issuers": n,
            "n": len(result),
            "reserve": len(available) - n,
            "counts": dict(counts),
            "previous": len(codes),
            "groups": groups,
        },
    )
    print(
        "issuers",
        n,
        "answers",
        len(result),
        "strata",
        Counter(r[4] for r in result),
        "earlier",
        len(codes),
        "available",
        len(available),
    )


if __name__ == "__main__":
    sample()
