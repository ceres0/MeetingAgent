"""Remove full response blocks at independent, exact PDF character offsets."""

import argparse
import re
from collections import Counter

from meeting_agent.studio.pdf_import import convert_pdf
from scripts.public_eval.field_archive import HOME, OUT, pinned
from scripts.public_eval.pdf_questions import import_doc, reference
from scripts.public_eval.pdf_study import letters
from scripts.public_eval.score import fingerprint, minutes
from scripts.public_eval.sources import digest
from scripts.public_eval.summarize import load, write


def sample(path):
    pages = load(HOME / "pdfium-fed" / (path.stem + ".json"))["pages"]
    stream, items = reference("fed", pages)
    doc = import_doc(convert_pdf(path.read_bytes())["pages"], False)
    words = [letters(t["quote"]) for t in doc["turns"]]
    if stream != "".join(words):
        return None
    positions = [0]
    for text in words:
        positions.append(positions[-1] + len(text))
    proposals = []
    for question, _, start, end in items:
        if start in positions and end in positions:
            a = positions.index(start)
            b = positions.index(end)
            if b > a:
                proposals.append((question, a, b))
    return doc, sorted(proposals, key=lambda x: digest(x[0]))[:4]


def assess(split):
    totals = Counter()
    checks = []
    skips = []
    for _, p in pinned("fed", split):
        result = sample(p)
        if not result or not result[1]:
            skips.append(p.stem)
            continue
        doc, items = result
        totals["files"] += 1
        for q, a, b in items:
            checks.append([p.stem, digest(q), a, b])
            reduced = {**doc, "turns": doc["turns"][:a] + doc["turns"][b:]}
            reply = minutes.answer(reduced, q, minutes.local_minutes(reduced))
            totals.update(
                n=1,
                abstained=int(reply["insufficient"]),
                role_fallback=int(any(i.get("turn_order") for i in reply["items"])),
            )
    return {
        "code": fingerprint(),
        "signature": digest(str(checks)),
        "counts": dict(totals),
        "skipped": skips,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--frozen", required=True)
    p.add_argument("--split", nargs="+", choices=["dev", "test"], default=["dev", "test"])
    opts = p.parse_args()
    if not re.fullmatch(r"[\w-]{1,50}", opts.run) or fingerprint() != opts.frozen:
        p.error("pin the implementation")
    directory = OUT / opts.run
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for split in opts.split:
        r = assess(split)
        if r["code"] != opts.frozen:
            raise ValueError("candidate changed")
        write(directory / f"omitted-{split}.json", r)
        print(split, r["counts"], r["skipped"], flush=True)
