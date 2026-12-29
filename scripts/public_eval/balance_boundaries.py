"""Exhaustive boundary checks on the eighth input manifest; never replace a sampled turn."""

import argparse
from collections import Counter

from scripts.public_eval import balance_inputs as inputs
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "balance-boundaries.json"


def collect():
    info = load(inputs.SAMPLE)
    require(
        info["material"] == sha(inputs.DATA.read_bytes())
        and info["provenance"] == sha(inputs.LOCAL.read_bytes()),
        "changed material",
    )
    material = load(inputs.DATA)
    where = load(inputs.LOCAL)
    pages = []
    seen = set()
    for n, (row, origin, tag) in enumerate(
        zip(material, where, info["source_tags"], strict=True), 1
    ):
        require(row[0] not in seen, "duplicate window")
        seen.add(row[0])
        p = row[3][0]
        if row[1] == "company":
            a, b = [
                load(inputs.pdf.REFERENCE / (origin["id"] + f)) for f in (".json", "-pypdf.json")
            ]
            for page in (a, b):
                content = inputs.basic.scrub(page[p - 1])
                for _, t in row[-1]:
                    require(content.count(t) == 1, "ambiguous or missing period")
                    content = content.split(t, 1)[-1]
                require(inputs.signed_end(page, p, row[-1][-1][1]) == tag, "ambiguous page end")
            require(
                (row[3], [tuple(v) for v in row[-1]]) in list(inputs.cross_inputs.questions(a, b)),
                "nonconsecutive dialogue",
            )
            pages.append([n, p, tag])
        else:
            require(row[1] == "panel" and origin["family"] == tag, "unexpected source")
            raw = inputs.pages.read(origin["id"])
            parts = inputs.speakers.paragraphs(inputs.speakers.decode(raw))
            require(
                (row[3], row[-1]) in list(inputs.filtered_windows(parts)),
                "unverified speaker or origin",
            )
    return dict(
        sample=sha(inputs.SAMPLE.read_bytes()),
        pages=pages,
        verified=len(material),
        sources=dict(Counter(info["source_tags"])),
        visual=[i for i, _, tag in pages if tag.startswith("page_")],
    )


def verify():
    data = load(OUT)
    sample = load(inputs.SAMPLE)
    require(
        data["sample"] == sha(inputs.SAMPLE.read_bytes())
        and data["verified"] == sample["n"]
        and data["sources"] == dict(Counter(sample["source_tags"]))
        and [(n, t) for n, _, t in data["pages"]]
        == [
            (n, t)
            for n, t in enumerate(sample["source_tags"], 1)
            if sample["schedule"][n - 1][0] == "company"
        ]
        and all(type(p) is int and 1 <= p <= 18 for _, p, _ in data["pages"])
        and data["visual"] == [n for n, _, t in data["pages"] if t.startswith("page_")],
        "changed source selection",
    )
    # Conservative robustness check: remove *all* recordings for which
    # identifying the answer boundary required the next page.
    return {n - 1 for n in data["visual"]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        save(OUT, collect())
    print("requiring two pages", sorted(i + 1 for i in verify()))
