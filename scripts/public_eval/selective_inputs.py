"""Choose an issuer-clustered set for a second, independent replication."""

from collections import Counter

from scripts.public_eval import selective_pdf as pdf
from scripts.public_eval import semantic_early, semantic_temporal
from scripts.public_eval import semantic_inputs as main
from scripts.public_eval.route_inputs import PUBLIC, canonical, grams, key, load, norm, sha
from scripts.public_eval.semantic_runner import save

HOME = pdf.HOME
SAMPLE = PUBLIC / "selective-sample.json"


def previous():
    codes, names, history, seen, old = semantic_temporal.previous()
    pins = semantic_early.archive()
    seen.update(pins.values())
    urls = {h: u for u, h in pins.items() if len(h) == 64}
    if (
        sha(semantic_temporal.OUTPUT.read_bytes())
        != load(semantic_temporal.SAMPLE)["batches"]["past"]["input"]
    ):
        raise ValueError("changed earlier input")
    for _, _, stamp, place, _, code, day, text in load(semantic_temporal.OUTPUT):
        info, possible = semantic_early.pdf_options(urls[stamp], stamp)
        if (
            not isinstance(info, tuple)
            or info[0] != code
            or info[2] != day
            or [place, text] not in possible
        ):
            raise ValueError("unexpected earlier issuer")
        codes.add(code)
        names.add(info[1])
        old.append(norm(text))
    return codes, names, history, seen, old


def sample():
    codes, names, history, seen, old = previous()
    corpus = norm(history) + "\n" + "\n".join(old)
    neighbors = [grams(t) for t in sorted(set(old)) if t]
    counts = Counter()
    firms = set()
    selected = {}
    source = pdf.archive()
    for url, h in sorted(source.items(), key=lambda e: key("trial-2/" + e[1] + e[0])):
        counts["total"] += 1
        if len(h) != 64:
            counts["unavailable_" + h] += 1
            continue
        if h in seen:
            counts["duplicate"] += 1
            continue
        seen.add(h)
        info, options = pdf.pdf_options(url, h)
        if isinstance(info, str):
            counts[info] += 1
            continue
        code, name, day = info
        if code in codes or code in history or name in names or len(name) >= 4 and name in history:
            counts["previous"] += 1
            continue
        if code in selected or name in firms:
            counts["repeat"] += 1
            continue
        items = []
        for category in (1, 0, 3):
            for place, text in sorted(
                options, key=lambda r, n=category, s=h: main.preference(r, n, s)
            ):
                v = norm(text)
                current = grams(v)
                if not current or len(v) < 30 or v[:26] in corpus:
                    continue
                if any(
                    len(p & current) >= 0.45 * min(len(p), len(current)) for p in neighbors if p
                ):
                    continue
                neighbors.append(current)
                items.append(
                    [
                        key(f"trial-2/{h}/{place}/{text}"),
                        "pdf",
                        h,
                        place,
                        main.stratum(text),
                        code,
                        day,
                        text,
                    ]
                )
                break
            else:
                break
        if items:
            selected[code] = items
            firms.add(name)
            counts["selected"] += 1
        else:
            counts["no_new_intact_answer"] += 1
    halves = {"one": [], "two": []}
    for _code, items in sorted(selected.items(), key=lambda e: (-len(e[1]), key("fold/" + e[0]))):
        fold = min(halves, key=lambda k: sum(map(len, halves[k])))
        halves[fold].append(items)
    rows = []
    groups = {}
    for title, clusters in halves.items():
        group = []
        for items in sorted(clusters, key=lambda block: key("sample/" + block[0][5])):
            group.extend(sorted(items, key=lambda row: key("order/" + row[0])))
        rows += group
        groups[title] = {
            "n": len(group),
            "issuers": len(clusters),
            "clusters": [
                len(block)
                for block in sorted(clusters, key=lambda block: key("sample/" + block[0][5]))
            ],
            "strata": dict(Counter(r[4] for r in group)),
            "links": sum(bool(main.RELATION.search(r[-1])) for r in group),
            "years": dict(Counter(r[6][:4] for r in group)),
        }
    if (
        sum(counts.values()) != 2 * len(source)
        or len(selected) != len(firms)
        or codes & selected.keys()
        or names & firms
        or len({r[0] for r in rows}) != len(rows)
        or len({r[5] for r in rows}) != len(selected)
    ):
        raise ValueError("invalid issuer exclusion or sample totals")
    out = HOME / "test.json"
    data = canonical(rows)
    if out.exists() and out.read_bytes() != data:
        raise ValueError("changed test roster")
    if not out.exists():
        with out.open("xb") as f:
            f.write(data)
    save(
        SAMPLE,
        {
            "input": sha(data),
            "archive": sha(canonical(source)),
            "n": len(rows),
            "issuers": len(selected),
            "previous": len(codes),
            "counts": dict(counts),
            "groups": groups,
        },
    )
    print(
        "issuers",
        len(selected),
        "replies",
        len(rows),
        "prior",
        len(codes),
        dict(Counter(r[4] for r in rows)),
    )


if __name__ == "__main__":
    sample()
