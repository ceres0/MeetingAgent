"""Final external replication, preferring operating quantities before other uninterrupted answers."""

import json
from collections import Counter

from scripts.public_eval import confirm_pdf, transfer_inputs, transfer_pdf
from scripts.public_eval.route_inputs import (
    PUBLIC,
    canonical,
    grams,
    key,
    layer,
    load,
    norm,
    sha,
    web_options,
)

HOME = confirm_pdf.HOME
SAMPLE = PUBLIC / "confirm-sample.json"


def previous():
    codes, names, history, seen, links, earlier = transfer_inputs.excluded()
    prior = transfer_inputs.HOME / "test.json"
    if sha(prior.read_bytes()) != load(transfer_inputs.SAMPLE)["input"]:
        raise ValueError("different prior")
    manifests = {"web": load(transfer_inputs.WEB_PINS), "pdf": transfer_pdf.archive()}
    for _, kind, h, _, _, code, _, text in load(prior):
        ident = next(k for k, v in manifests[kind].items() if v == h)
        info, choices = (transfer_pdf.pdf_options if kind == "pdf" else web_options)(ident, h)
        if info[0] != code or not any(s == text for _, s in choices):
            raise ValueError("earlier evidence mismatch")
        codes.add(code)
        names.add(info[1])
        earlier.append(norm(text))
    for m in manifests.values():
        seen.update(m.values())
    return codes, names, history, seen, earlier


def order(stamp, answer):
    return ("number", "scope", "ordinary").index(layer(answer)), key(stamp + answer)


def main():
    old, names, history, seen, earlier = previous()
    pool = []
    used = set()
    new = set()
    neighbors = [grams(x) for x in sorted(set(earlier)) if x]
    corpus = norm(history) + "\n" + "\n".join(earlier)
    counts = Counter()
    documents = confirm_pdf.archive()
    for ident, stamp in sorted(documents.items(), key=lambda item: key("external-151" + item[0])):
        counts["total"] += 1
        if len(stamp) != 64:
            counts["unavailable_" + stamp] += 1
            continue
        if stamp in seen:
            counts["duplicate_file"] += 1
            continue
        seen.add(stamp)
        info, choices = confirm_pdf.pdf_options(ident, stamp)
        if isinstance(info, str):
            counts[info] += 1
            continue
        code, name, day = info
        if code in old or code in history or name in names or len(name) >= 4 and name in history:
            counts["previous_issuer"] += 1
            continue
        if code in used or name in new:
            counts["repeat_issuer"] += 1
            continue
        for page, text in sorted(choices, key=lambda q, h=stamp: order(h, q[1])):
            clear = norm(text)
            g = grams(clear)
            if (
                len(clear) < 30
                or clear[:26] in corpus
                or not g
                or any(len(g & v) >= 0.45 * min(len(g), len(v)) for v in neighbors if v)
            ):
                continue
            used.add(code)
            new.add(name)
            neighbors.append(g)
            pool.append(
                [
                    key(f"external/{stamp}/{page}/{text}"),
                    "pdf",
                    stamp,
                    page,
                    layer(text),
                    code,
                    day,
                    text,
                ]
            )
            counts["selected"] += 1
            break
        else:
            counts["no_new_intact_answer"] += 1
    if len(used) != len(pool) or used & old or sum(counts.values()) != 2 * len(documents):
        raise ValueError("unexplained populations")
    pool.sort(key=lambda row: key("confirm-sort" + row[0]))
    binary = canonical(pool)
    manifest = {
        "input": sha(binary),
        "n": len(pool),
        "sources": {"pdf": len(pool)},
        "strata": Counter(r[4] for r in pool),
        "years": Counter(r[6][:4] for r in pool),
        "counts": {"pdf": counts},
        "archive": {"pdf": sha(canonical(documents))},
    }
    f = HOME / "test.json"
    if f.exists() and f.read_bytes() != binary or SAMPLE.exists() and load(SAMPLE) != manifest:
        raise ValueError("preserve original sample")
    f.write_bytes(binary)
    SAMPLE.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
    print(manifest)


if __name__ == "__main__":
    main()
