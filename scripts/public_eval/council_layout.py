"""Keep valid inputs exactly. Repair only objectively broken, single-column sources."""

import json
import re
from collections import Counter
from importlib.metadata import version

from scripts.public_eval import council_sample
from scripts.public_eval.blind_sample import RISK, key, norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.council_archive import MANIFEST, ROOT

LEDGER = PUBLIC / "council-layout.json"
ROSTER = WORK / "council-traced.json"
ORIGINAL = "07290d29f7b9cb8601ae617fca7ecba55165ae382fb3cb3e88a9ead363caf9f8"


def pages(doc, code, pg):
    page = doc[pg - 1]
    try:
        text = page.get_textpage()

        def column(a, b):
            return re.sub(
                r"\s+",
                "",
                text.get_text_bounded(left=a, right=b, top=714, bottom=85, errors="replace"),
            )

        try:
            wide = column(36, 576)
            center = len(column(300, 312))
            left = len(column(41, 88))
            right = len(column(522, 571))
        finally:
            text.close()
    finally:
        page.close()
    ref = WORK / "un-reference" / f"{code}-{pg}.json"
    if not ref.exists():
        return None
    independent = load(ref)
    if center >= 5 and not (left or right) and len(independent) == 1:
        return wide, independent
    if center == 0 and (left or right) and len(independent) == 2:
        return wide, independent
    raise ValueError("unresolved layout")


def choose(wide, columns, stamp, wanted, previous, vectors):
    pool = sorted(
        council_sample.parts(wide), key=lambda t: (bool(RISK.search(t)) != wanted, key(stamp + t))
    )
    for txt in pool:
        clean = norm(txt)
        vector = council_sample.grams(clean)
        if (
            not any(txt in col for col in columns)
            or clean[:24] in previous
            or any(len(vector & p) >= 0.45 * min(len(vector), len(p)) for p in vectors if p)
        ):
            continue
        return txt
    return ""


def freeze():
    import pypdfium2 as pdf

    if version("pypdfium2") != "5.15.2":
        raise ValueError("unexpected PDFium")
    original = council_sample.ROSTER
    if sha(original.read_bytes()) != load(council_sample.LEDGER)["input"]:
        raise ValueError("changed initial corpus")
    codes = {d: k for k, d in load(MANIFEST)["files"].items()}
    known = [
        norm(r[-1])
        for f in ("pilot", "transfer", "sealed", "business", "rewrite", "council-raw")
        for r in load(WORK / (f + ".json"))
    ]
    previous = "\n".join(known)
    vectors = [council_sample.grams(m) for m in known]
    output = []
    missing = []
    repaired = []
    counts = Counter()
    for i, entry in enumerate(load(original), 1):
        _, year, model, stamp, (pg, side), initial = entry
        code = codes[stamp]
        raw = (ROOT / (code + ".pdf")).read_bytes()
        if sha(raw) != stamp:
            raise ValueError("different PDF")
        with pdf.PdfDocument(raw) as doc:
            full, verify = pages(doc, code, pg)
            if len(verify) == 2 and initial in full and initial in verify[side]:
                counts["unchanged"] += 1
                output.append(entry)
            elif len(verify) == 1 and initial not in full and initial not in verify[0]:
                possible = [p for p in range(2, min(21, len(doc)) + 1) if p != pg]
                for n in [pg, *possible]:
                    checks = pages(doc, code, n)
                    if not checks:
                        continue
                    wide, columns = checks
                    if len(columns) != 1:
                        continue
                    new = choose(
                        wide, columns, stamp, bool(RISK.search(initial)), previous, vectors
                    )
                    if new:
                        output.append(
                            [key(f"whole:{stamp}:{n}:{new}"), year, model, stamp, [n, "full"], new]
                        )
                        previous += "\n" + norm(new)
                        vectors.append(council_sample.grams(norm(new)))
                        repaired.append(i)
                        counts["repaired"] += 1
                        counts["different_page"] += int(n != pg)
                        break
                else:
                    missing.append([code, possible])
                    continue
            else:
                raise ValueError("contradictory page readings")
            counts[model] += 1
            counts[year] += 1
            counts["cue"] += int(bool(RISK.search(output[-1][-1])))
    if missing:
        (WORK / "un-extra.json").write_text(json.dumps(missing))
        raise ValueError(f"look for another complete sentence within {len(missing)} documents")
    raw = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
    result = {
        "n": len(output),
        "initial": sha(original.read_bytes()),
        "initial_generations": ORIGINAL,
        "input": key(raw),
        "counts": dict(counts),
        "repaired_positions": repaired,
    }
    if ROSTER.exists() and ROSTER.read_text() != raw or LEDGER.exists() and load(LEDGER) != result:
        raise ValueError("do not overwrite the checked inputs")
    ROSTER.write_text(raw)
    LEDGER.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(counts)


if __name__ == "__main__":
    freeze()
