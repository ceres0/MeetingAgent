"""Create two blinded forms and a third independent adjudication packet for study thirteen."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    executive_boundaries,
    executive_gate,
    executive_ledger,
    executive_report,
    executive_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = executive_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = executive_wire.restore()[: len(unique)]
    with executive_wire.study():
        cards = prior.make_packets(raw, load(executive_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["attributed"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(executive_report.OUT)["selected"], executive_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(
        forms, anchor_wire=executive_wire, anchor_gate=executive_gate, prepare=prepare
    ):
        forms.main()
