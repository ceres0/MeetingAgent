from collections import Counter

from scripts.public_eval import industry_intervals as stats


def item(label, other, after, before):
    return dict(label=label, other=other, new=after, old=before)


def test_cluster_includes_every_position_and_empty_meetings():
    r = item("R", "R", "stop", "pass")
    a = item("A", "R", "stop", "pass")
    u = item("U", "A", "stop", "pass")
    responses = [
        dict(record=dict(cluster=k), statements=z)
        for k, z in [(3, [r]), (2, []), (3, [a]), (1, [u])]
    ]
    groups = stats.clusters(responses)
    assert groups == [[u], [], [r, a]]
    draws = [[0, 1, 1], [0, 1, 2], [2, 2, 2]]
    first = stats.paired(groups, draws, "new", "old", False)
    assert first["total"] == [1, 1, -1, 1] and first["eligible"] == 2
    assert first["miss_pp"] == [-100.0, -100.0, -100.0] and first["false_pp"] == [
        100.0,
        100.0,
        100.0,
    ]
    assert first["within_budget"] == first["joint"] == 0
    both = stats.paired(groups, draws, "new", "old", True)
    assert not both["eligible"] and both["false_pp"] is None and both["total"] == [1, 0, -1, 0]


def test_paired_ratios_are_pooled_instead_of_averaging_groups():
    matrix = [
        [item("R", "R", "stop", "pass"), item("A", "A", "stop", "pass")],
        [item("R", "R", "pass", "pass")] * 3 + [item("A", "A", "pass", "pass")] * 49,
    ]
    obs = stats.paired(matrix, [[0, 1], [1, 1], [0, 0]], "new", "old", True)
    assert obs["miss_pp"] == [-100.0, -25.0, 0.0]
    assert obs["false_pp"] == [0.0, 2.0, 100.0]
    assert obs["joint"] == 1 and obs["contributing"] == 1
    assert Counter(map(tuple, stats.repeated(3, 9))) == Counter(map(tuple, stats.repeated(3, 9)))
