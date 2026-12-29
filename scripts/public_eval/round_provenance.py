"""Post-stratify copied and reworded claims without redefining the evaluation."""

import argparse
from unittest.mock import patch

from scripts.public_eval import anchor_provenance as forms
from scripts.public_eval import anchor_report as base
from scripts.public_eval import (
    round_boundaries,
    round_gate,
    round_ledger,
    round_report,
    round_wire,
)
from scripts.public_eval.enterprise_archive import PUBLIC, load
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.semantic_runner import save

TAGS = PUBLIC / "round-provenance.json"
OUT = PUBLIC / "round-sensitivity.json"


def comparison(capture):
    replies, items, _, _ = round_ledger.load_results()
    with (
        patch.multiple(
            forms, TAGS=TAGS, anchor_wire=round_wire, anchor_boundaries=round_boundaries
        ),
        patch.multiple(base, gate=round_gate, OUT=round_report.OUT),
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
