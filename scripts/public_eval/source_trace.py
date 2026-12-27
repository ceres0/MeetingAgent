"""Independent evidence checks for every included excerpt. Never export the text itself."""

import argparse
import json
import re
from collections import Counter
from importlib.metadata import version

from scripts.public_eval.blind_sample import key, norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, docs, load, sha
from scripts.public_eval.council_archive import MANIFEST
from scripts.public_eval.field_archive import path_for

OUT = PUBLIC / "source-trace.json"
GROUPS = (
    "pilot",
    "transfer",
    "sealed",
    "business",
    "rewrite",
    "council-traced",
    "support",
    "retest",
)


def rendered(path, page_index):
    import pypdfium2 as pdf

    with pdf.PdfDocument(path) as document:
        page = document[page_index - 1]
        text = page.get_textpage()
        try:
            return text.get_text_bounded(errors="replace")
        finally:
            text.close()
            page.close()


def build():
    if version("pypdfium2") != "5.15.2":
        raise ValueError("unexpected PDF reader")
    meetings = {key(norm(body)): body for _, _, body in docs()}
    pairs = load(PUBLIC / "pair-sources.json")["files"]
    external = load(PUBLIC / "support-archive.json")
    retest = load(PUBLIC / "retest-archive.json")
    companies = load(PUBLIC / "blind-business-files.json")["files"]
    issuers = {
        d: u
        for x in (companies, pairs["issuers"], external["issuer"], retest["issuer"])
        for u, d in x.items()
        if len(d) == 64
    }
    older = {
        d: k
        for x in (pairs["committee"], external["committee"], retest["committee"])
        for k, d in x.items()
        if len(d) == 64
    }
    un = {d: k for k, d in load(MANIFEST)["files"].items()}
    seen = set()
    utterances = set()
    result = {}
    for stage in GROUPS:
        data = (WORK / (stage + ".json")).read_bytes()
        c = Counter()
        for row in json.loads(data):
            quote = row[-1]
            stamp, place = row[3:5] if stage in {"rewrite", "council-traced"} else row[2:4]
            if stamp in seen or norm(quote) in utterances:
                raise ValueError("unexpected duplicate")
            seen.add(stamp)
            utterances.add(norm(quote))
            c["total"] += 1
            if stamp in issuers:
                path = path_for("ir", issuers[stamp])
                if sha(path.read_bytes()) != stamp:
                    raise ValueError("different issuer file")
                ref = rendered(path, place)
                c["enterprise_pages"] += 1
            elif stamp in un:
                page, side = place
                parts = load(WORK / "un-reference" / f"{un[stamp]}-{page}.json")
                ref = parts[0 if side == "full" else side]
                c["un_pages"] += 1
            else:
                if stamp in meetings:
                    body = meetings[stamp]
                else:
                    doc = (WORK / "meetings" / (older[stamp] + ".txt")).read_bytes()
                    if sha(doc) != stamp:
                        raise ValueError("different meeting")
                    body = doc.decode("utf-8-sig")
                ref = body.splitlines()[place - 1]
                c["text_lines"] += 1
            if re.sub(r"\s+", "", quote) in re.sub(r"\s+", "", ref):
                c["exact_ignoring_space"] += 1
            elif norm(quote) in norm(ref):
                c["punctuation_or_compatibility"] += 1
            else:
                c["unmatched"] += 1
        result[stage] = {"input": sha(data), "counts": dict(c)}
        print(stage, dict(c), flush=True)
    return result


def verify(data):
    samples = load(PUBLIC / "blind-sample.json")["batches"]
    for k, f in {
        "business": "blind-business-files",
        "rewrite": "pair-sources",
        "council-traced": "council-layout",
        "support": "support-sample",
        "retest": "retest-sample",
    }.items():
        samples[k] = load(PUBLIC / (f + ".json"))
    assert set(GROUPS) == set(samples) == set(data)
    for k, record in data.items():
        assert record["input"] == samples[k]["input"]
        c = record["counts"]
        assert (
            c["total"]
            == samples[k]["n"]
            == sum(c.get(name, 0) for name in ("text_lines", "enterprise_pages", "un_pages"))
        )
        assert c["total"] == sum(
            c.get(name, 0)
            for name in ("exact_ignoring_space", "punctuation_or_compatibility", "unmatched")
        )
        assert not c.get("unmatched")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    summary = build() if args.write else load(OUT)
    verify(summary)
    if args.write:
        OUT.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("All selected excerpts located at their recorded page or line.")
