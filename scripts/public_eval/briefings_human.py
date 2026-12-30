"""Create two blinded forms and a third independent adjudication packet for study eighteen."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import (
    briefings_boundaries,
    briefings_gate,
    briefings_ledger,
    briefings_report,
    briefings_wire,
)
from scripts.public_eval import clause_human as prior
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = briefings_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = briefings_wire.restore()[: len(unique)]
    with briefings_wire.study():
        cards = prior.make_packets(raw, load(briefings_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["compared"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(briefings_report.OUT)["selected"], briefings_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(
        forms, anchor_wire=briefings_wire, anchor_gate=briefings_gate, prepare=prepare
    ):
        forms.main()
