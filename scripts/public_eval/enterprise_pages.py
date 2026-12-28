"""An independent, non-rendering check of the public corporate PDFs, never crossing a page."""

import argparse
import json
from importlib.metadata import version

from scripts.public_eval.enterprise_archive import LONG_MANIFEST, MANIFEST, WORK, load, sha
from scripts.public_eval.field_archive import path_for


def main(long=False):
    import pypdfium2 as pdf

    if version("pypdfium2") != "5.15.2":
        raise ValueError("use pypdfium2==5.15.2")
    source = LONG_MANIFEST if long else MANIFEST
    filename = "long-pdf-files.json" if long else "pdf-files.json"
    inputs = load(source)["pdf"] if source.exists() else load(WORK / filename)
    root = WORK / "reference"
    root.mkdir(exist_ok=True, mode=0o700)
    for i, (url, stamp) in enumerate(inputs.items()):
        if len(stamp) != 64:
            continue
        raw = path_for("ir", url).read_bytes()
        if len(raw) > 8000000 or sha(raw) != stamp:
            raise ValueError("changed document")
        target = root / (stamp + ".json")
        if target.exists():
            continue
        try:
            with pdf.PdfDocument(raw) as doc:
                pages = []
                for n in range(min(len(doc), 18)):
                    page = doc[n]
                    text = page.get_textpage()
                    try:
                        pages.append(text.get_text_bounded(errors="replace"))
                    finally:
                        text.close()
                        page.close()
        except pdf.PdfiumError:
            pages = []
        with target.open("x") as out:
            json.dump(pages, out, ensure_ascii=False)
        if i % 50 == 0:
            print("processed", i, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--long", action="store_true")
    main(p.parse_args().long)
