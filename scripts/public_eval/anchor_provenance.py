"""Post-hoc boundary and copy diagnostics. These strata must never change a release choice."""

import argparse
import re
from collections import Counter

from scripts.public_eval import anchor_boundaries, anchor_ledger, anchor_report, anchor_wire
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

TAGS = PUBLIC / "anchor-provenance.json"
OUT = PUBLIC / "anchor-sensitivity.json"
AUDIENCE = re.compile(
    r"(?:现场|現場|台下|观众|觀眾|听众|聽眾|记者|記者|网友|網友|Audience)\s*(?:提问|提問|发言|發言|Q)?\s*[\d一二三四五六七八九十]*\s*[：:]",
    re.I,
)
COMMERCIAL = re.compile(
    r"发言人[A-Z](?:做|成为|作为|是|担任|选为)[^。！？；]{0,10}(?:供应商|提供商|代理商|经销商|制造商|合作企业)"
)
PUNCTUATION = re.compile(r"[\s。，！？；、!?;‘’“”「」『』]|(?<!\d)[.,：:]|[.,：:](?!\d)")
HEADER = re.compile(r"^(?:发言人[A-Z]|提问方|答复方)说[：:]\s*[「“]")
PARTS = ("cited", "elsewhere", "reworded")


def flag(text):
    if AUDIENCE.search(text):
        return "embedded"
    if COMMERCIAL.search(text):
        return "inspect_alias"
    return ""


def copy_status(text, turns, refs):
    # Keep modality, subject, negation, percent signs and arithmetic operators.
    # A literally reproduced question can be attributed to the wrong party.
    claim = PUNCTUATION.sub("", HEADER.sub("", text))
    places = [j for j, (_, t) in enumerate(turns, 1) if claim and claim in PUNCTUATION.sub("", t)]
    if set(places).intersection(refs):
        return "cited"
    return "elsewhere" if places else "reworded"


def capture():
    data = load(anchor_wire.inputs.DATA)
    grade = load(anchor_wire.GRADE)
    rows = anchor_wire.restore()[: len(grade["entries"])]
    flags = [
        [i, j, mark]
        for i, x in enumerate(data, 1)
        for j, (_, speech) in enumerate(x[-1], 1)
        if (mark := flag(speech))
    ]
    return dict(
        readings=sha(anchor_wire.GRADE.read_bytes()),
        sample=sha(anchor_wire.inputs.SAMPLE.read_bytes()),
        flags=flags,
        copies=[copy_status(r["claim"], r["turns"], r["refs"]) for r in rows],
    )


def summarize(tags, answers, slots):
    flags = tags["flags"]
    require(
        tags["readings"] == sha(anchor_wire.GRADE.read_bytes())
        and tags["sample"] == sha(anchor_wire.inputs.SAMPLE.read_bytes())
        and len(tags["copies"]) == len(slots)
        and set(tags["copies"]) <= set(PARTS),
        "unbound strata",
    )
    positions = set()
    for i, j, reason in flags:
        require(
            type(i) is int
            and 1 <= i <= len(answers) // 2
            and type(j) is int
            and 1 <= j <= answers[(i - 1) * 2]["record"]["turns"]
            and (i, j) not in positions
            and reason in ("embedded", "inspect_alias"),
            "invalid source flag",
        )
        positions.add((i, j))
    exclude = {i - 1 for i, _ in positions} | anchor_boundaries.verify()
    keep = [q for q in answers if q["record"]["key"] not in exclude]
    all_rows = [r for q in answers for r in q["statements"]]

    def groups(subset):
        return {
            p: anchor_report.columns([r for r in subset if tags["copies"][r["slot"] - 1] == p])
            for p in PARTS
        }

    clean = [r for q in keep for r in q["statements"]]
    nearby = [r for r in all_rows if any((r["key"] + 1, j) in positions for j in r["refs"])]
    return dict(
        input=sha(TAGS.read_bytes()),
        evidence=sha(anchor_report.OUT.read_bytes()),
        reasons=dict(Counter(reason for _, _, reason in flags)),
        cited_affected=anchor_report.columns(nearby),
        omitted=sorted(i + 1 for i in exclude),
        remaining=anchor_report.columns(clean),
        usable=anchor_report.indicators(keep),
        by_copy=groups(all_rows),
        clean_copy=groups(clean),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    generate = parser.parse_args().capture
    if generate:
        save(TAGS, capture())
    records, slots, _, _ = anchor_ledger.load_results()
    report = summarize(load(TAGS), records, slots)
    if generate:
        save(OUT, report)
    require(report == load(OUT), "changed sensitivity results")
    print("diagnostic exclusions", report["omitted"], report["reasons"])
