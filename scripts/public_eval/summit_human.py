"""Create two blinded forms and a third independent adjudication packet for study fourteen."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    summit_boundaries,
    summit_gate,
    summit_ledger,
    summit_report,
    summit_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = summit_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = summit_wire.restore()[: len(unique)]
    with summit_wire.study():
        cards = prior.make_packets(raw, load(summit_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["investigate"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(summit_report.OUT)["selected"], summit_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(forms, anchor_wire=summit_wire, anchor_gate=summit_gate, prepare=prepare):
        forms.main()
