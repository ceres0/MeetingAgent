"""Create two blinded forms and a third independent adjudication packet for study seventeen."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    roundtables_boundaries,
    roundtables_gate,
    roundtables_ledger,
    roundtables_report,
    roundtables_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = roundtables_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = roundtables_wire.restore()[: len(unique)]
    with roundtables_wire.study():
        cards = prior.make_packets(raw, load(roundtables_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["traced"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(roundtables_report.OUT)["selected"], roundtables_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(
        forms, anchor_wire=roundtables_wire, anchor_gate=roundtables_gate, prepare=prepare
    ):
        forms.main()
