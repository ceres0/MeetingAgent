"""Create two blinded forms and a third independent adjudication packet for study nineteen."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    operators_boundaries,
    operators_gate,
    operators_ledger,
    operators_report,
    operators_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = operators_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = operators_wire.restore()[: len(unique)]
    with operators_wire.study():
        cards = prior.make_packets(raw, load(operators_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["reconciled"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(operators_report.OUT)["selected"], operators_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(
        forms, anchor_wire=operators_wire, anchor_gate=operators_gate, prepare=prepare
    ):
        forms.main()
