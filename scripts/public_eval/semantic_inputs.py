"""Issuer- and batch-disjoint narrative sampling. Does not inspect generated answers."""

import json
import re
from collections import Counter, defaultdict

from scripts.public_eval import confirm_inputs, confirm_pdf, semantic_pdf, semantic_web
from scripts.public_eval.route_inputs import (
    MEASURED,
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

HOME = semantic_pdf.HOME
SAMPLE = PUBLIC / "semantic-sample.json"
# Stratification only. No feature, score, or route uses these assignments.
RELATION = re.compile(
    "因|由于|受.{1,10}影响|带动|促进|导致|得益于|子公司|客户|供应商|股东|合作|合资|伙伴|主体|行业|各方"
)
BATCHES = ("alpha", "beta")
MAXIMUM = 240


def stratum(text):
    return (
        "measured"
        if MEASURED.search(text)
        else ("dated" if re.search(r"\d", text) else "narrative")
    )


def earlier():
    codes, names, history, seen, old = confirm_inputs.previous()
    raw = confirm_inputs.HOME / "test.json"
    if sha(raw.read_bytes()) != load(confirm_inputs.SAMPLE)["input"]:
        raise ValueError("changed prior")
    previous = confirm_pdf.archive()
    for _, _, h, _, _, code, _, text in load(raw):
        path = next(k for k, v in previous.items() if v == h)
        info, choices = confirm_pdf.pdf_options(path, h)
        if info[0] != code or not any(v == text for _, v in choices):
            raise ValueError("previous citation mismatch")
        codes.add(code)
        names.add(info[1])
        old.append(norm(text))
    seen.update(previous.values())
    return codes, names, history, seen, old


def preference(row, category, stamp):
    text = row[1]
    descriptive = stratum(text) == "narrative"
    edge = bool(RELATION.search(text))
    hit = (descriptive, edge, descriptive, not edge)[category]
    return (not hit, key(stamp + "/" + text))


def partition(pool):
    buckets = defaultdict(list)
    for row in sorted(pool, key=lambda r: key("keep/" + r[0]))[:MAXIMUM]:
        buckets[(row[1], row[4], bool(RELATION.search(row[-1])))].append(row)
    groups = {name: [] for name in BATCHES}
    for k in sorted(buckets):
        offset = int(len(groups["alpha"]) > len(groups["beta"]))
        for i, row in enumerate(sorted(buckets[k], key=lambda r: key("shard/" + r[5]))):
            groups[BATCHES[(i + offset) % 2]].append(row)
    for group in groups.values():
        group.sort(key=lambda r: key("order/" + r[0]))
    return groups


def sample():
    codes, names, history, seen, old = earlier()
    corpus = norm(history) + "\n" + "\n".join(old)
    neighbors = [grams(t) for t in sorted(set(old)) if t]
    used = set()
    firms = set()
    catalog = {"web": load(semantic_web.PINS), "pdf": semantic_pdf.archive()}
    if set(catalog["web"]) != set(semantic_web.source_ids()):
        raise ValueError("unregistered source")
    entries = [
        (key("sem-1/" + h + "/" + url), domain, url, h)
        for domain, files in catalog.items()
        for url, h in files.items()
    ]
    counts = {k: Counter() for k in catalog}
    pool = []
    for _, domain, url, h in sorted(entries):
        c = counts[domain]
        c["total"] += 1
        if len(h) != 64:
            c["unavailable_" + h] += 1
            continue
        if h in seen:
            c["duplicate"] += 1
            continue
        seen.add(h)
        info, choices = (semantic_pdf.pdf_options if domain == "pdf" else web_options)(url, h)
        if isinstance(info, str):
            c[info] += 1
            continue
        code, name, day = info
        if code in codes or code in history or name in names or len(name) >= 4 and name in history:
            c["previous"] += 1
            continue
        if code in used or name in firms:
            c["repeat"] += 1
            continue
        for place, text in sorted(
            choices, key=lambda r, n=c["selected"] % 4, s=h: preference(r, n, s)
        ):
            v = norm(text)
            current = grams(v)
            if len(v) < 30 or v[:26] in corpus or not current:
                continue
            if any(len(p & current) >= 0.45 * min(len(current), len(p)) for p in neighbors if p):
                continue
            if domain == "web":
                web_trace(url, text)
            neighbors.append(current)
            used.add(code)
            firms.add(name)
            c["selected"] += 1
            pool.append(
                [key(f"sem-1/{h}/{place}/{text}"), domain, h, place, stratum(text), code, day, text]
            )
            break
        else:
            c["no_new_intact_answer"] += 1
    if (
        codes & used
        or len(used) != len(pool)
        or any(sum(c.values()) != 2 * c["total"] for c in counts.values())
    ):
        raise ValueError("cohort overlap")
    groups = partition(pool)
    ledger = {
        "counts": counts,
        "previous_issuers": len(codes),
        "reserve": max(0, len(pool) - MAXIMUM),
        "archive": {k: sha(canonical(v)) for k, v in catalog.items()},
        "batches": {},
    }
    for name, rows in groups.items():
        body = canonical(rows)
        path = HOME / (name + ".json")
        if path.exists() and path.read_bytes() != body:
            raise ValueError("preserve prior input")
        path.write_bytes(body)
        ledger["batches"][name] = {
            "n": len(rows),
            "input": sha(body),
            "years": Counter(r[6][:4] for r in rows),
            "sources": Counter(r[1] for r in rows),
            "strata": Counter(r[4] for r in rows),
            "links": sum(bool(RELATION.search(r[-1])) for r in rows),
        }
    if SAMPLE.exists() and load(SAMPLE) != ledger:
        raise ValueError("preserve sample")
    SAMPLE.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    print(ledger)


if __name__ == "__main__":
    sample()
