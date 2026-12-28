"""One previously unused issuer per document. Sampling has no access to a model response."""

import json
import re
from collections import Counter
from html import unescape
from pathlib import Path

from scripts.public_eval import route_pdf, route_web
from scripts.public_eval.blind_sample import key, norm
from scripts.public_eval.council_sample import grams
from scripts.public_eval.enterprise_archive import (
    LONG_MANIFEST,
    MANIFEST,
    PUBLIC,
    WORK,
    canonical,
    load,
    sha,
    web_content,
)
from scripts.public_eval.enterprise_inputs import (
    CUE,
    FIRM,
    LONG_SAMPLE,
    MEASURED,
    SAMPLE,
    known,
    scrub,
    web_options,
)
from scripts.public_eval.route_web import HOME

SAMPLE_FILE = PUBLIC / "route-sample.json"
GROUPS = ("number", "scope", "ordinary")
LIMIT = 240


def prior_issuers():
    history, seen, links, earlier = known()
    previous = set()
    names = set()
    for batch in ("bridge", "sealed", "long"):
        src = WORK / f"{batch}.json"
        old = batch == "long"
        if sha(src.read_bytes()) != load(LONG_SAMPLE if old else SAMPLE)["batches"][batch]["input"]:
            raise ValueError("older batch does not match")
        pages = load(LONG_MANIFEST if old else MANIFEST)
        for _, kind, h, _, _, code, _, text in load(src):
            ident = next(k for k, v in pages[kind].items() if v == h)
            if kind == "pdf":
                name = FIRM.search(scrub(load(WORK / "reference" / (h + ".json"))[0])[:1450])[0][
                    -12:
                ]
            else:
                name = web_content((WORK / "pages" / (ident + ".html")).read_bytes())["name"]
            previous.add(code)
            names.add(name)
            earlier.append(norm(text))
        for kind in ("web", "pdf"):
            seen.update(pages[kind].values())
    return previous, names, history, seen, links, earlier


def layer(text):
    if MEASURED.search(text):
        return "number"
    return "scope" if CUE.search(text) else "ordinary"


def web_trace(ident, text):
    html = unescape((WORK / "pages" / (ident + ".html")).read_text("utf-8-sig"))
    if not any(
        scrub(text) in scrub(m[0])
        for m in re.finditer(r"ans_icon[.]png[^>]*>.*?</div>", html, re.S)
    ):
        raise ValueError("not a literal company answer")


def collect():
    previous, old_names, history, seen, links, earlier = prior_issuers()
    corpus = norm(history) + "\n" + "\n".join(earlier)
    neighbors = [grams(x) for x in sorted(set(earlier)) if x]
    used = set()
    names = set()
    counters = {}
    records = []
    manifest = {k: load(v) for k, v in [("web", route_web.PINS), ("pdf", route_pdf.PINS)]}
    for kind, keys in [("web", route_web.source_ids()), ("pdf", route_pdf.urls())]:
        if set(keys) != set(manifest[kind]):
            raise ValueError("incorrect archive")
    items = [
        (key("route-1/" + h + "/" + k), kind, k, h)
        for kind, files in manifest.items()
        for k, h in files.items()
    ]
    for _, kind, ident, stamp in sorted(items):
        c = counters.setdefault(kind, Counter())
        c["total"] += 1
        if len(stamp) != 64:
            c["unavailable_" + stamp] += 1
            continue
        if stamp in seen or (kind == "pdf" and Path(ident).stem in links):
            c["duplicate_file"] += 1
            continue
        seen.add(stamp)
        info, options = (web_options if kind == "web" else route_pdf.pdf_options)(ident, stamp)
        if isinstance(info, str):
            c[info] += 1
            continue
        code, name, day = info
        if (
            code in previous
            or code in history
            or name in old_names
            or len(name) >= 4
            and name in history
        ):
            c["previous_issuer"] += 1
            continue
        if code in used or name in names:
            c["repeat_issuer"] += 1
            continue
        want = GROUPS[c["selected"] % len(GROUPS)]
        ordered = sorted(
            options, key=lambda pair, t=want, h=stamp: (layer(pair[1]) != t, key(h + pair[1]))
        )
        for pos, excerpt in ordered:
            clean = norm(excerpt)
            if len(clean) < 30 or clean[:26] in corpus:
                continue
            v = grams(clean)
            if not v or any(len(v & u) >= 0.45 * min(len(v), len(u)) for u in neighbors if u):
                continue
            if kind == "web":
                web_trace(ident, excerpt)
            neighbors.append(v)
            names.add(name)
            used.add(code)
            c["selected"] += 1
            identity = key(f"route-1/{stamp}/{pos}/{excerpt}")
            records.append([identity, kind, stamp, pos, layer(excerpt), code, day, excerpt])
            break
        else:
            c["no_new_intact_answer"] += 1
    if any(sum(c.values()) != c["total"] * 2 for c in counters.values()):
        raise ValueError("unexplained exclusion")
    rows = sorted(records, key=lambda row: key("test-order/" + row[0]))[:LIMIT]
    if len({r[5] for r in rows}) != len(rows) or {r[5] for r in rows} & previous:
        raise ValueError("issuer overlap")
    blob = canonical(rows)
    result = {
        "input": sha(blob),
        "n": len(rows),
        "counts": counters,
        "reserve": len(records) - len(rows),
        "sources": Counter(r[1] for r in rows),
        "strata": Counter(r[4] for r in rows),
        "years": Counter(r[6][:4] for r in rows),
        "archive": {k: sha(canonical(data)) for k, data in manifest.items()},
    }
    raw = HOME / "test.json"
    if raw.exists() and raw.read_bytes() != blob:
        raise ValueError("input drift")
    if SAMPLE_FILE.exists() and load(SAMPLE_FILE) != result:
        raise ValueError("sample drift")
    raw.write_bytes(blob)
    SAMPLE_FILE.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    collect()
