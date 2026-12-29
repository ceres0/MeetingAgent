"""Compare compiled rate intervals to brute force on small independent examples."""

from fractions import Fraction
from itertools import product
from random import Random

import pytest

from scripts.public_eval import scope_uncertainty as bounds


def test_fractional_sensitivity_includes_zero_and_whole_duplicate_groups():
    rng = Random(771)
    for n in range(9):
        for _ in range(10):
            a, b = rng.randint(-4, 4), rng.randint(5, 12)
            data = []
            for _ in range(n):
                m = rng.randint(1, 3)
                data.append((rng.randint(-m, m), m))
            fractions = [
                Fraction(
                    a + sum(v * e for (v, _), e in zip(data, t, strict=True)),
                    b + sum(m * e for (_, m), e in zip(data, t, strict=True)),
                )
                for t in product((0, 1), repeat=n)
            ]
            assert bounds.endpoints((a, b), data) == (min(fractions), max(fractions))
    with pytest.raises(ValueError):
        bounds.endpoints((0, 0), [(0, 1)])


def test_a_shared_label_cannot_be_changed_for_only_one_generator():
    row = dict(label="A", other="A", current="pass", next="pass", slot=1)
    disputed = dict(row, slot=2, other="R")
    examples = [row, disputed | {"next": "stop"}, disputed | {"current": "stop"}]
    assert bounds.bounds(examples, "next", "current", "A")["extremes"] == [[0, 1], [0, 1]]
    with pytest.raises(ValueError):
        bounds.bounds(examples + [disputed | {"label": "R"}], "next", "current", "A")
