"""Extract independent text from pinned PDF inputs with an optional PDFium reader.

Run with Python and pypdfium2==5.13.0. No app imports, model, URL requests or rendering.
"""

import argparse
import hashlib
import json
import re
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "data/local/studio-next-20261226"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", choices=["dev", "test"], required=True)
    args = p.parse_args()
    import pypdfium2 as pdf

    if version("pypdfium2") != "5.13.0":
        p.error("pin pypdfium2==5.13.0 for this measurement")
    for source in ["ir", "fed"]:
        entries = json.loads(
            (ROOT / f"docs/studio/field-validation/{source}.json").read_text(encoding="utf-8")
        )
        folder = HOME / f"pdfium-{source}"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        files = 0
        for row in entries["files"]:
            if row["split"] != args.split:
                continue
            name = row["url"].split("/")[-1]
            if not re.fullmatch(r"(?:FOMCpresconf)?\d{8,10}[.]pdf", name, re.I):
                raise ValueError("not a pinned PDF filename")
            raw = (HOME / "sources" / source / name).read_bytes()
            if len(raw) > 8_000_000 or hashlib.sha256(raw).hexdigest() != row["sha256"]:
                raise ValueError("input mismatch")
            with pdf.PdfDocument(raw) as document:
                pages = []
                for index in range(len(document)):
                    page = document[index]
                    text = page.get_textpage()
                    pages.append(text.get_text_bounded(errors="replace"))
                    text.close()
                    page.close()
            target = folder / (Path(name).stem + ".json")
            if not target.exists():
                with target.open("x", encoding="utf-8") as out:
                    json.dump({"pages": pages}, out, ensure_ascii=False)
            elif json.loads(target.read_text(encoding="utf-8"))["pages"] != pages:
                raise ValueError("reference drift")
            files += 1
        print(source, files, flush=True)


if __name__ == "__main__":
    main()
