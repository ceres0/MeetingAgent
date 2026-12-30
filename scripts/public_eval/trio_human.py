"""Create two blinded forms and a third independent adjudication packet for study twelve."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    trio_boundaries,
    trio_gate,
    trio_ledger,
    trio_report,
    trio_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = trio_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = trio_wire.restore()[: len(unique)]
    with trio_wire.study():
        cards = prior.make_packets(raw, load(trio_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["confirming"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(trio_report.OUT)["selected"], trio_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(forms, anchor_wire=trio_wire, anchor_gate=trio_gate, prepare=prepare):
        forms.main()
