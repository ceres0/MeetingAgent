"""Create two blinded forms and a third independent adjudication packet for study fifteen."""

from unittest.mock import patch

from scripts.public_eval import anchor_human as forms
from scripts.public_eval import clause_human as prior
from scripts.public_eval import (
    industry_boundaries,
    industry_gate,
    industry_ledger,
    industry_report,
    industry_wire,
)
from scripts.public_eval.enterprise_archive import load


def prepare(audit):
    answers, unique, _, _ = industry_ledger.load_results()
    rows = [r for q in answers for r in q["statements"]]
    raw = industry_wire.restore()[: len(unique)]
    with industry_wire.study():
        cards = prior.make_packets(raw, load(industry_wire.inputs.DATA), rows)
    if audit:
        panel = [r | {"aligned": r["targeted"]} for r in rows]
        cards = forms.choose(
            cards, panel, load(industry_report.OUT)["selected"], industry_boundaries.verify()
        )
    return cards, rows


if __name__ == "__main__":
    with patch.multiple(
        forms, anchor_wire=industry_wire, anchor_gate=industry_gate, prepare=prepare
    ):
        forms.main()
