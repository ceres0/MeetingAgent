"""Synthetic negative controls for the blinded handoff, thresholds and release decision."""

import copy

import pytest

from scripts.public_eval import cross_wire, exchange_human
from scripts.public_eval.cross_metrics import gate
from scripts.public_eval.cross_report import integrity, set_mode, validate_reading
from scripts.public_eval.exchange_wire import instruction


def metric(miss, a=100, fp=0, t=4, c=4):
    return {
        "n": 240,
        "A": a,
        "R": 90,
        "U": 24,
        "X": 126 - a,
        "miss": miss,
        "false": fp,
        "errors": miss + fp,
        "usable": a - fp,
        "miss_by_type": {"T": t, "C": c},
        "risk_by_type": {"T": 15, "C": 13, "O": 62},
    }


def test_two_point_limit_is_applied_to_unrounded_paired_counts():
    for size, passes in [(99, False), (100, True), (101, True)]:
        reasons = gate(metric(40, size, fp=4, t=3), metric(50, size, fp=2))
        assert reasons["false_budget"] is passes
        assert reasons["separate"] and reasons["combined"]
    old = metric(51)
    assert not gate(metric(48, c=5, t=1), old)["separate"]
    assert not gate(metric(48), old)["combined"]
    assert not gate(metric(50, fp=1, t=2), old)["cost"]
    with pytest.raises(ValueError):
        gate(metric(49, a=96), old)


def test_every_supported_answer_including_a_partial_requires_quoted_turns():
    entry = {"state": "ok", "turns": 4, "refs": [2, 4]}
    for grade in ("P", "A"):
        item = entry.copy()
        validate_reading(item, [grade, "A", "24"])
        assert item["grade"] == grade and item["label"] == "A"
        with pytest.raises(ValueError):
            validate_reading(item, [grade, "A", "23"])
    for mark in (["C", "A", "2"], ["X", "", ""], ["U", "U", ""], ["T", "D", "5"], ["O", "I", "44"]):
        with pytest.raises(ValueError):
            validate_reading(entry, mark)
    for code in (False, -1, 3, 1.0):
        with pytest.raises(ValueError):
            set_mode(entry, "base", code)
    set_mode(entry, "base", 2)
    assert entry["base"] == "pass" and entry["base_notice"]


def test_blind_packets_do_not_reveal_system_actions_or_non_review_fields():
    row = {
        "turns": [["甲", "能否确认？"], ["乙", "还在评估。"]],
        "refs": [2],
        "claim": "还在评估。",
        "question": "讨论达成了什么决定？",
        "model": "hidden",
        "score": "hidden",
        "id": "hidden",
    }
    anon = exchange_human.pack([row])
    assert set(anon["entries"][0]) == {"turns", "question", "refs", "claim"}
    left = {"fingerprint": anon["fingerprint"], "marks": [{"code": "P", "refs": [2], "basis": "A"}]}
    vote = exchange_human.votes(anon, left)
    right = copy.deepcopy(left)
    right["marks"][0]["code"] = "A"
    second = exchange_human.votes(anon, right)
    assert exchange_human.agreement_record(vote, second)["same"] == 1
    assert exchange_human.disputed(vote, second) == [0]
    right["marks"][0]["refs"] = [1, 2]
    with pytest.raises(ValueError):
        exchange_human.votes(anon, right)
    with pytest.raises(ValueError):
        cross_wire.validate(["C", "I", "2", ""], row["turns"], row["refs"])


def test_different_studies_do_not_mutate_each_others_protocol():
    import scripts.public_eval.exchange_wire as wire

    before = (wire.HOME, wire.source, wire.ARMS)
    with cross_wire.isolated() as mod:
        assert mod.ARMS == ("prior",) and mod.HOME != before[0]
        assert mod.instruction("prior") == instruction("prior")
    assert (wire.HOME, wire.source, wire.ARMS) == before
    assert integrity()["n"] == 143


def test_two_files_then_unlabelled_dispute_and_separate_adjudication(tmp_path, monkeypatch, capsys):
    import json
    import sys

    human = exchange_human
    data = {
        "turns": [["甲", "订单较多。"], ["乙", "增加了人手。"]],
        "refs": [1, 2],
        "claim": "订单带来了人员增长。",
        "rows": [0],
    }
    other = data | {"claim": "订单较多。", "rows": [1]}
    monkeypatch.setattr(human, "HOME", tmp_path)
    monkeypatch.setattr(human, "prepared", lambda _: [data, other])
    output = []
    monkeypatch.setattr(human, "results", lambda p, v, c: output.append([m["code"] for m in v]))

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["judge", *map(str, args)])
        human.main()

    run()
    packet = human.load(tmp_path / "independent.json")

    def mark(file, p, labels):
        path = tmp_path / file
        path.write_text(json.dumps({"fingerprint": p["fingerprint"], "marks": labels}))
        return path

    a = {"code": "A", "basis": "A", "refs": [1]}
    c = {"code": "C", "basis": "D", "refs": [1, 2]}
    left = mark("a.json", packet, [a, a])
    right = mark("b.json", packet, [c, a])
    with pytest.raises(ValueError):
        run("--ratings", left, left)
    run("--ratings", left, right)
    assert not output
    item = human.load(next(tmp_path.glob("disputed-*.json")))
    assert len(item["entries"]) == 1 and not any(
        x in item["entries"][0] for x in ("marks", "label", "code", "reviewers")
    )
    with pytest.raises(ValueError):
        run("--ratings", left, right, "--adjudication", left)
    ruling = mark("c.json", item, [c])
    run("--ratings", left, right, "--adjudication", ruling)
    assert output == [["C", "A"]]
    assert data["claim"] not in capsys.readouterr().out


def test_change_of_label_changes_the_false_stop_denominator_as_well():
    from itertools import combinations

    from scripts.public_eval.cross_confidence import tipping

    agree = {"label": "A", "other": "A", "base": "pass", "candidate": "pass"}
    controversial = [
        agree | {"label": "R", "candidate": "stop"},
        agree | {"other": "R", "base": "stop"},
        agree | {"other": "R", "candidate": "stop"},
        agree | {"other": "R"},
    ]
    for n in range(44, 105):
        rows = controversial + [agree] * n

        def over(ids, rows=rows):
            positives = [
                r for i, r in enumerate(rows) if r["other" if i in ids else "label"] == "A"
            ]
            a, b = [sum(r[k] == "stop" for r in positives) for k in ("base", "candidate")]
            return 100 * (b - a) > 2 * len(positives)

        actual = next(
            (
                count
                for count in range(5)
                if any(over(set(indices)) for indices in combinations(range(4), count))
            ),
            None,
        )
        assert tipping(rows)["over_after"] == actual


def test_recreated_replays_may_change_only_clocks_and_their_receipts(tmp_path):
    from scripts.public_eval.cross_report import record_decisions
    from scripts.public_eval.restore_exchanges import compare

    p = tmp_path / "decisions.json"
    first = {"rows": [1, 2], "timing": {"n": 2, "total": 420}, "replay": "first"}
    record_decisions(p, first)
    before = p.read_bytes()
    record_decisions(p, first | {"timing": {"n": 2, "total": 132}, "replay": "second"})
    assert before == p.read_bytes()
    with pytest.raises(ValueError):
        record_decisions(p, first | {"rows": [1, 1]})
    with pytest.raises(ValueError):
        record_decisions(p, first | {"timing": {"n": 1}})
    compare(
        {"s": {"digest": "first", "output": 20, "ms": 17}},
        {"s": {"digest": "first", "output": 20, "ms": 21}},
    )
    with pytest.raises(ValueError):
        compare({"s": {"digest": "first"}}, {"s": {"digest": "other"}})


def test_build_checks_transitive_imports_and_refuses_a_missing_asset(tmp_path):
    from scripts.check_studio_release import reachable_files

    web = tmp_path / "studio"
    web.mkdir()
    (web / "index.html").write_text('<script type="module" src="/web/studio/main.js"></script>')
    (web / "main.js").write_text('import { tap } from "./actions.js";')
    with pytest.raises(ValueError, match="actions.js"):
        reachable_files(web)
    (web / "actions.js").write_text('import "./main.js";')
    assert reachable_files(web) == {"main.js", "index.html", "actions.js"}
    (web / "actions.js").write_text('import "../other.js";')
    (tmp_path / "other.js").write_text("outside")
    with pytest.raises(ValueError):
        reachable_files(web)


def test_equal_withdrawal_budget_does_not_drop_uncertain_cases():
    from scripts.public_eval.cross_capacity import analysis

    pool = {"source": "team", "size": "large", "new_strict": "stop", "base": "pass"}
    records = [
        pool | {"candidate": outcome, "refs": refs, "label": label}
        for label, outcome, refs in [
            ("A", "pass", [1]),
            ("U", "stop", [1, 2]),
            ("R", "stop", [1, 3, 4]),
        ]
    ]
    counts = analysis(records)
    assert counts["quota"] == 2 and counts["pool"] == 3
    assert counts["flexible"] == 1 and counts["range"] == [0, 1]
    assert counts["fewest_first"] == {"A": 1, "U": 1}
    assert counts["candidate"] == {"R": 1, "U": 1}
    assert counts["random"] == dict.fromkeys("ARU", 0.667)
    with pytest.raises(ValueError):
        analysis([records[-1] | {"new_strict": "pass"}])
