"""Create two blinded forms and a third independent adjudication packet for study eight."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import (
    balance_boundaries,
    balance_gate,
    balance_ledger,
    balance_report,
    balance_wire,
)
from scripts.public_eval import clause_human as prior
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = balance_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = balance_wire.restore()[: len(unique)]
    with balance_wire.study():
        cards = prior.make_packets(raw, load(balance_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["adaptive"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(balance_report.OUT)["selected"], balance_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(forms, anchor_wire=balance_wire, anchor_gate=balance_gate, prepare=prepare):
        forms.main()
