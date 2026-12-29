"""Audit the source boundary independently of generation and policy outcomes."""

import argparse
import re
from collections import Counter

from scripts.public_eval import anchor_inputs as inputs
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

OUT = PUBLIC / "anchor-boundaries.json"
# Additional page-edge inspection of all ambiguous continuations. These were
# identified before seeing answers and cannot be used to update the sample.
VISUAL_CHECKS = {4: 2, 38: 3, 101: 3, 142: 4, 178: 2, 201: 2, 9: 2, 62: 3, 209: 3}
NUMBER = re.compile(
    r"^(?:[（(]?[0-9一二三四五六七八九十]{1,4}[）)．.、：:]|问题|提问|问[：:]|Q[：:]|附件清单|日期[：:])",
    re.I,
)
PAGE_HEADER = re.compile(r"^(?:\d{1,2}/\d{1,2}|.{1,32}投资者关系活动记录表\d{0,2})")


def boundary(pages, number, end):
    page = inputs.basic.scrub(pages[number - 1])
    require(page.count(end) == 1, "nonunique end of response")
    tail = page.split(end, 1)[1]
    if tail:
        return "same-page" if NUMBER.search(tail) else "inspect"
    if number == len(pages):
        return "end"
    following = PAGE_HEADER.sub("", inputs.basic.scrub(pages[number]), count=1)
    return "new-question" if NUMBER.search(following) else "continuation"


def collect():
    sample = load(inputs.SAMPLE)
    require(
        sha(inputs.DATA.read_bytes()) == sample["material"]
        and sha(inputs.LOCAL.read_bytes()) == sample["provenance"],
        "different input snapshot",
    )
    data = load(inputs.DATA)
    marks = []
    groups = Counter()
    for i, (record, origin) in enumerate(zip(data, load(inputs.LOCAL), strict=True), 1):
        if record[1] == "company":
            number = record[3][0]
            if i in VISUAL_CHECKS:
                require(number == VISUAL_CHECKS[i], "visual page moved")
            left, right = [
                load(inputs.pdf.REFERENCE / (origin["id"] + ext))
                for ext in (".json", "-pypdf.json")
            ]
            for pages in (left, right):
                scan = inputs.basic.scrub(pages[number - 1])
                for _, word in record[-1]:
                    require(word in scan, "missing turn")
                    scan = scan.split(word, 1)[1]
            marks.append([i, boundary(left, number, record[-1][-1][1])])
        elif record[1] == "panel":
            page = inputs.pages.read(origin["id"])
            parts = inputs.speakers.paragraphs(inputs.speakers.decode(page))
            options = list(inputs.speakers.windows(parts))
            require((record[3], record[-1]) in options, "speaker or turn changed")
            groups[origin["family"]] += 1
        else:
            require(record[1] == "visit" and origin["dataset"] == "git", "unexpected group")
    return {
        "pages": marks,
        "visual": sorted(VISUAL_CHECKS),
        "sources": dict(groups),
        "sample": sha(inputs.SAMPLE.read_bytes()),
    }


# Visual cross-check against the original page images. This adjudicates
# extraction boundaries only. It must not change a generation or a vote.
CHECKED = {
    9: "continuation",
    54: "question",
    113: "question",
    143: "question",
    154: "footer",
    209: "continuation",
}


def verify():
    sample = load(inputs.SAMPLE)
    data = load(OUT)
    require(
        data["sample"] == sha(inputs.SAMPLE.read_bytes())
        and [p[0] for p in data["pages"]]
        == [i for i, r in enumerate(sample["schedule"], 1) if r[0] == "company"]
        and data["visual"] == sorted(VISUAL_CHECKS)
        and sum(data["sources"].values()) == sample["sources"]["panel"]["n"],
        "boundary roster mismatch",
    )
    flagged = {i for i, v in data["pages"] if v in ("inspect", "continuation")}
    require(flagged == set(CHECKED), "unexamined boundary")
    return {i - 1 for i, v in CHECKED.items() if v == "continuation"}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    if p.parse_args().capture:
        result = collect()
        save(OUT, result)
    print(
        "windows requiring sensitivity",
        sorted(i + 1 for i in verify()),
        Counter(v for _, v in load(OUT)["pages"]),
    )
