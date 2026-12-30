"""Create two blinded forms and a third independent adjudication packet for study eleven."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    turns_boundaries,
    turns_gate,
    turns_ledger,
    turns_report,
    turns_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = turns_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = turns_wire.restore()[: len(unique)]
    with turns_wire.study():
        cards = prior.make_packets(raw, load(turns_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["linked"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(turns_report.OUT)["selected"], turns_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(forms, anchor_wire=turns_wire, anchor_gate=turns_gate, prepare=prepare):
        forms.main()
