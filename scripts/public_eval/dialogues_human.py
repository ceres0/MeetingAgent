"""Create two blinded forms and a third independent adjudication packet for study sixteen."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    dialogues_boundaries,
    dialogues_gate,
    dialogues_ledger,
    dialogues_report,
    dialogues_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = dialogues_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = dialogues_wire.restore()[: len(unique)]
    with dialogues_wire.study():
        cards = prior.make_packets(raw, load(dialogues_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["grounded"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(dialogues_report.OUT)["selected"], dialogues_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(
        forms, anchor_wire=dialogues_wire, anchor_gate=dialogues_gate, prepare=prepare
    ):
        forms.main()
