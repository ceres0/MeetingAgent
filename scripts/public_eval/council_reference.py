"""Independent PDFMiner extraction for each selected UN page. Requires pdfplumber 0.11.9."""

import argparse
import hashlib
import json
import re
from importlib.metadata import version
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
WORK = BASE / "data/local/untouched-zh-v1"
PUBLIC = BASE / "docs/studio/field-validation"


def read_page(filename, number):
    import pdfplumber

    with pdfplumber.open(filename, pages=[number]) as pdf:
        page = pdf.pages[0]
        middle = sum(
            1
            for ch in page.chars
            if 301 < (ch["x0"] + ch["x1"]) / 2 < 311 and 75 < ch["top"] < 705 and ch["text"].strip()
        )
        if middle >= 5:
            splits = [(28, 584)]
        elif not middle:
            splits = [(28, 306), (306, 584)]
        else:
            raise ValueError("uncertain gutter")
        return [re.sub(r"\s+", "", page.crop((a, 65, b, 722)).extract_text()) for a, b in splits]


def main(extra):
    if version("pdfplumber") != "0.11.9":
        raise ValueError("pin the independent reader")
    manifest = json.loads((PUBLIC / "council-archive.json").read_text())
    roster = (WORK / "council-raw.json").read_bytes()
    if (
        hashlib.sha256(roster).hexdigest()
        != json.loads((PUBLIC / "council-sample.json").read_text())["input"]
    ):
        raise ValueError("changed selection")
    ids = {stamp: k for k, stamp in manifest["files"].items()}
    other = dict(json.loads(extra.read_text())) if extra else {}
    for i, (_, _, _, stamp, (page, _), _) in enumerate(json.loads(roster), 1):
        code = ids[stamp]
        if not re.fullmatch(r"\d{4,5}", code):
            raise ValueError("wrong record")
        filename = WORK / "un-documents" / (code + ".pdf")
        if hashlib.sha256(filename.read_bytes()).hexdigest() != stamp:
            raise ValueError("record changed")
        folder = WORK / "un-reference"
        folder.mkdir(mode=0o700, exist_ok=True)
        for pg in [page, *other.get(code, [])]:
            if not isinstance(pg, int) or not 2 <= pg <= 21:
                raise ValueError("unexpected page")
            dest = folder / (f"{code}-{pg}.json")
            if not dest.exists():
                data = read_page(filename, pg)
                with dest.open("x") as f:
                    json.dump(data, f, ensure_ascii=False)
        if i % 16 == 0:
            print("independent page text", i, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--extra", type=Path)
    main(p.parse_args().extra)
