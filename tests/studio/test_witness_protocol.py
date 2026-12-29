"""Small exact checks, independent of model checkpoints and publisher sites."""

from copy import deepcopy

import pytest

from scripts.public_eval import (
    exchange_human,
)
from scripts.public_eval import (
    witness_assisted as assisted,
)
from scripts.public_eval import (
    witness_gate as gate,
)
from scripts.public_eval import (
    witness_ledger as ledger,
)
from scripts.public_eval import witness_reliability as stress


def score(fp, miss, n=100, t=5, c=5, implicit=3, subject=3):
    return {
        "A": n,
        "R": 30,
        "n": n + 30,
        "miss": miss,
        "false": fp,
        "errors": fp + miss,
        "types": {"暗因": [implicit, 5], "主体": [subject, 5]},
        "by_kind": {"T": [t, 10], "C": [c, 10]},
    }


def checks():
    data = {
        "base": score(1, 20),
        "current": score(2, 15),
        "safe": score(2, 15),
        "candidate": score(3, 13, t=4, subject=2),
    }
    subset = {k: score(1, 10, 50) for k in data}
    subset["candidate"] = score(2, 10, 50)
    requests = {k: dict(requests=100, only_supported_and_useful=70) for k in data}
    requests["candidate"]["only_supported_and_useful"] = 68
    costs = {k: dict(requests=100, nli=0, extra_generation=0) for k in data}
    history = {k: deepcopy(data) for k in gate.HISTORICAL}
    history["fourth_single"] = {
        "base": score(7, 57, 98),
        "current": score(9, 48, 98),
        "candidate": score(8, 44, 98),
        "safe": score(8, 48, 98),
    }
    return data, subset, requests, costs, history


def select(args):
    return gate.select({k: gate.checks(k, *args) for k in ("candidate", "safe")})


def test_exact_two_points_and_no_credit_for_rounding_or_a_historical_overrun():
    args = checks()
    assert select(args) == "candidate"
    stats = args[-1]["fourth_single"]
    stats["candidate"] = score(9, 42, 98)
    assert select(args) == "safe"
    stats["safe"] = score(9, 48, 98)
    assert select(args) == "current"
    del args[-1]["fourth_single"]
    with pytest.raises(ValueError):
        select(args)


@pytest.mark.parametrize(
    "factor",
    [
        "extra_generation",
        "nli",
        "omitted",
        "actor",
        "causal",
        "implicit",
        "support",
        "usable",
        "no_gain",
    ],
)
def test_every_constraint_is_binding(factor):
    x = checks()
    current = x[0]["candidate"]
    if factor in ("extra_generation", "nli"):
        x[3]["candidate"][factor] = 1
    if factor == "omitted":
        x[3]["candidate"]["requests"] = 99
    if factor == "actor":
        current["types"]["主体"][0] = 4
    if factor == "causal":
        current["by_kind"]["C"][0] = 6
    if factor == "implicit":
        current["types"]["暗因"][0] = 4
    if factor == "support":
        x[1]["candidate"]["false"] = 3
    if factor == "usable":
        x[2]["candidate"]["only_supported_and_useful"] = 67
    if factor == "no_gain":
        x[0]["candidate"] = score(1, 15, t=4)
    assert select(x) == "safe"


def test_no_match_does_not_get_to_flip_or_retarget_a_vote():
    card = {
        "entries": [["T", "D", "12", "主体"], ["A", "A", "4", ""]],
        "requests": [["multiple", [[1, [1, 2]], [2, [4]]]], ["ok", [[1, [1, 2]]]]],
        "groups": [[4, False, False]],
    }
    gen = {
        "large": dict(requests=1, state={"multiple": 1}, input=10, output=3),
        "small": dict(requests=1, state={"ok": 1}, input=10, output=3),
    }
    totals = dict(n=1, groups=1, without_digits=0, turns={"4": 1})

    def read():
        return ledger.create(
            card, ["RRRR", "AAAA"] + ["AAAA"] * (6 * ledger.wire.CHECKS), totals, gen
        )

    requests, unique = read()
    assert len(unique) == 2 and requests[1]["record"]["model"] == "small"
    card["requests"][1][1][0][1] = [1]
    with pytest.raises(ValueError):
        read()
    card["requests"][1][1][0][1] = [1, 2]
    card["entries"][1][2] = "3"
    with pytest.raises(ValueError):
        read()


def test_assisted_review_only_counts_extra_signals_on_visible_rows():
    def item(label, action, flag=False):
        return dict(
            grade="C" if label == "R" else "A",
            label=label,
            other=label,
            release=action,
            release_notice=flag,
            detail="暗因" if label == "R" else "",
        )

    held = item("R", "stop")
    r = item("R", "pass")
    a = item("A", "pass")
    warned = item("R", "pass", True)
    rows = [{"statements": q} for q in ([held, r], [r, a, held], [warned, a], [held])]
    data = assisted.tally(rows, ["", "cn", "cu", ""])
    assert data["totals"]["checked"] == 4
    assert data["cuts"]["暗因"] == dict(
        checked=2, visible=3, already_flagged=1, new=1, no_signal=1, expanded=2
    )
    assert data["cuts"]["A"]["new"] == 1
    with pytest.raises(ValueError):
        assisted.tally(rows, ["u", "cn", "cu", ""])


def test_missing_reference_and_permutation_reliability():
    with pytest.raises(ValueError):
        ledger.read_entry(4, [2], ["A", "A", "4", ""])
    with pytest.raises(ValueError):
        ledger.read_entry(4, [1, 1], ["T", "D", "1", "主体"])
    with pytest.raises(ValueError):
        ledger.read_entry(4, [1], ["T", "I", "1", "条件"])
    with pytest.raises(ValueError):
        ledger.second({}, "RAAR")
    with pytest.raises(ValueError):
        stress.controls({"base": {"input": "x", "actions": [["voice", 0, 1]]}})


def test_combined_packets_only_contain_blind_material():
    r = {
        "claim": "由项目组负责",
        "refs": [2],
        "turns": [["甲", "何时？"], ["乙", "由项目组负责。"]],
        "question": "谁负责？",
        "rows": [2, 3],
        "label": "A",
        "model": "large",
        "candidate": "stop",
    }
    sheet = exchange_human.pack([r], True)
    assert set(sheet["entries"][0]) == {"turns", "refs", "claim", "question"}
