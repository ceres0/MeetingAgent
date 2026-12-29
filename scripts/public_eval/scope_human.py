"""Create two blinded forms and a third independent adjudication packet for study nine."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    scope_boundaries,
    scope_gate,
    scope_ledger,
    scope_report,
    scope_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = scope_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = scope_wire.restore()[: len(unique)]
    with scope_wire.study():
        cards = prior.make_packets(raw, load(scope_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["contextual"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(scope_report.OUT)["selected"], scope_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(forms, anchor_wire=scope_wire, anchor_gate=scope_gate, prepare=prepare):
        forms.main()
