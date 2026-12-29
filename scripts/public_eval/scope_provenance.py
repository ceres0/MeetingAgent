"""Post-stratify copied and reworded claims without redefining the evaluation."""

import argparse
from unittest.mock import patch

from scripts.public_eval import anchor_provenance as forms
from scripts.public_eval import anchor_report as base
from scripts.public_eval import (
    scope_boundaries,
    scope_gate,
    scope_ledger,
    scope_report,
    scope_wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

TAGS = PUBLIC / "scope-provenance.json"
OUT = PUBLIC / "scope-sensitivity.json"


def comparison(capture):
    replies, items, _, _ = scope_ledger.load_results()
    with (
        patch.multiple(
            forms, TAGS=TAGS, anchor_wire=scope_wire, anchor_boundaries=scope_boundaries
        ),
        patch.multiple(base, gate=scope_gate, OUT=scope_report.OUT),
    ):
        if capture:
            save(TAGS, forms.capture())
        return forms.summarize(load(TAGS), replies, items)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    a = p.parse_args()
    data = comparison(a.capture)
    if a.capture:
        save(OUT, data)
    require(load(OUT) == data, "different copy evidence")
    print("filtered", data["omitted"], data["reasons"])
