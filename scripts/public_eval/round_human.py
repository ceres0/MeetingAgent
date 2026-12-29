"""Create two blinded forms and a third independent adjudication packet for study ten."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    round_boundaries,
    round_gate,
    round_ledger,
    round_report,
    round_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = round_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = round_wire.restore()[: len(unique)]
    with round_wire.study():
        cards = prior.make_packets(raw, load(round_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["responsive"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(round_report.OUT)["selected"], round_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(forms, anchor_wire=round_wire, anchor_gate=round_gate, prepare=prepare):
        forms.main()
