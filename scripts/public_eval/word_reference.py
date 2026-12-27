"""Pinned reference reader for verified evaluation files. Never processes uploads."""

import io
import json
import sys

import docx
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph


def read(blob):
    if docx.__version__ != "1.2.0":
        raise RuntimeError("reference version mismatch")
    doc = docx.Document(io.BytesIO(blob))
    paragraphs, tables = 0, 0
    blocks = []
    for entry in doc.iter_inner_content():
        if isinstance(entry, Paragraph):
            paragraphs += 1
            blocks.append({"paragraph": paragraphs, "text": entry.text})
        elif isinstance(entry, Table):
            tables += 1
            for number, row in enumerate(entry.rows, 1):
                # The public row.cells grid repeats spanned cells. Compare each
                # physical cell once, using the pinned library's table objects.
                values = [_Cell(tc, entry).text for tc in row._tr.tc_lst]
                blocks.append({"table": tables, "row": number, "cells": values})
        else:
            raise RuntimeError("unexpected top-level type")
    # Keep the main reference unchanged. Separately inspect body-level content
    # controls that iter_inner_content omits, using the reference library.
    controls = doc._element.body.xpath("./w:sdt/w:sdtContent/w:p")
    return {
        "blocks": blocks,
        "plain": [p.text for p in doc.paragraphs],
        "controls": [Paragraph(p, doc).text for p in controls],
    }


def main():
    if sys.stdout.isatty():
        raise SystemExit("only run with word_archive in a local pipe")
    sys.stdout.buffer.write(json.dumps(read(sys.stdin.buffer.read(8000001))).encode())


if __name__ == "__main__":
    main()
