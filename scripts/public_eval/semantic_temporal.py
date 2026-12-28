"""Select one earlier PDF answer per issuer, excluding both frozen contemporary groups.

Reads only cited source material and aggregate collection receipts. No model
responses, human judgments or candidate decisions are used for sampling.
"""

import json
from collections import Counter
from pathlib import Path

from scripts.public_eval import semantic_early, semantic_pdf, semantic_web
from scripts.public_eval import semantic_inputs as main
from scripts.public_eval.route_inputs import (
    PUBLIC,
    canonical,
    grams,
    key,
    load,
    norm,
    sha,
    web_options,
    web_trace,
)

HOME = main.HOME
SAMPLE = PUBLIC / "semantic-time-sample.json"
OUTPUT = HOME / "past.json"


def previous():
    codes, names, history, seen, old = main.earlier()
    sample = load(main.SAMPLE)
    catalog = {"pdf": semantic_pdf.archive(), "web": load(semantic_web.PINS)}
    if set(catalog["web"]) != set(semantic_web.source_ids()) or sample["archive"] != {
        kind: sha(canonical(records)) for kind, records in catalog.items()
    }:
        raise ValueError("changed contemporary sources")
    # Exclude all files from the two archives, even those that did not
    # contribute an eligible answer. Only selected issuers are prior subjects.
    indexed = {}
    for kind, records in catalog.items():
        indexed[kind] = {stamp: url for url, stamp in records.items() if len(stamp) == 64}
        seen.update(indexed[kind])
    if sample["previous_issuers"] != len(codes):
        raise ValueError("changed historical coverage")
    for batch in main.BATCHES:
        locked = sample["batches"][batch]
        path = HOME / (batch + ".json")
        if sha(path.read_bytes()) != locked["input"]:
            raise ValueError("different contemporary input")
        rows = load(path)
        if len(rows) != locked["n"]:
            raise ValueError("changed group size")
        for row_id, kind, stamp, place, layer, code, day, text in rows:
            url = indexed[kind][stamp]
            fetch = semantic_pdf.pdf_options if kind == "pdf" else web_options
            info, choices = fetch(url, stamp)
            if (
                isinstance(info, str)
                or (info[0], info[2]) != (code, day)
                or [place, text] not in choices
                or key(f"sem-1/{stamp}/{place}/{text}") != row_id
                or main.stratum(text) != layer
                or code in codes
                or info[1] in names
            ):
                raise ValueError("contemporary citation mismatch")
            if kind == "web":
                web_trace(url, text)
            codes.add(code)
            names.add(info[1])
            old.append(norm(text))
    return codes, names, history, seen, old


def sample():
    codes, names, history, seen, old = previous()
    catalog = semantic_early.archive()
    ids = {Path(url).stem for url in catalog}
    if len(ids) != len(catalog) or ids & semantic_early.prior_ids():
        raise ValueError("file identifier overlap")
    corpus = norm(history) + "\n" + "\n".join(old)
    neighbors = [grams(t) for t in sorted(set(old)) if t]
    used, firms = set(), set()
    rows = []
    counts = Counter()
    # Same stable traversal, four-way preference and 45% overlap test as
    # the main study. Keep this independent pool intact, without re-sharding.
    for _, url, h in sorted((key("sem-1/" + h + "/" + u), u, h) for u, h in catalog.items()):
        counts["total"] += 1
        if len(h) != 64:
            counts["unavailable_" + h] += 1
            continue
        if h in seen:
            counts["duplicate"] += 1
            continue
        seen.add(h)
        info, options = semantic_early.pdf_options(url, h)
        if isinstance(info, str):
            counts[info] += 1
            continue
        code, name, day = info
        if code in codes or code in history or name in names or len(name) >= 4 and name in history:
            counts["previous"] += 1
            continue
        if code in used or name in firms:
            counts["repeat"] += 1
            continue
        for place, text in sorted(
            options, key=lambda r, n=counts["selected"] % 4, s=h: main.preference(r, n, s)
        ):
            v = norm(text)
            current = grams(v)
            if len(v) < 30 or v[:26] in corpus or not current:
                continue
            if any(len(p & current) >= 0.45 * min(len(current), len(p)) for p in neighbors if p):
                continue
            neighbors.append(current)
            used.add(code)
            firms.add(name)
            counts["selected"] += 1
            rows.append(
                [
                    key(f"sem-1/{h}/{place}/{text}"),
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
            counts["no_new_intact_answer"] += 1
    if (
        codes & used
        or names & firms
        or len(used) != len(rows)
        or len(firms) != len(rows)
        or sum(counts.values()) != 2 * counts["total"]
        or len(rows) > main.MAXIMUM
    ):
        raise ValueError("unexplained populations")
    rows.sort(key=lambda r: key("order/" + r[0]))
    body = canonical(rows)
    report = {
        "counts": {"pdf": counts},
        "previous_issuers": len(codes),
        "reserve": 0,
        "archive": {"pdf": sha(canonical(catalog))},
        "batches": {
            "past": {
                "n": len(rows),
                "input": sha(body),
                "years": Counter(r[6][:4] for r in rows),
                "sources": Counter(r[1] for r in rows),
                "strata": Counter(r[4] for r in rows),
                "links": sum(bool(main.RELATION.search(r[-1])) for r in rows),
            }
        },
    }
    for path, data in (
        (SAMPLE, (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()),
        (OUTPUT, body),
    ):
        if path.exists() and path.read_bytes() != data:
            raise ValueError("preserve the frozen temporal sample")
    if not OUTPUT.exists():
        with OUTPUT.open("xb") as out:
            out.write(body)
    if not SAMPLE.exists():
        with SAMPLE.open("x") as out:
            out.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, sort_keys=True))
    return report


if __name__ == "__main__":
    sample()
