"""Registered promotion criteria. The two baselines must pass independently."""

from scripts.public_eval.anchor_regression import ARMS, PANELS
from scripts.public_eval.clause_gate import compare, few_enough
from scripts.public_eval.enterprise_verify import require

BASES = ("old", "previous")
FIXED = ("balanced", "strict", "uniform", "uniform_high")
METHODS = (*BASES, *ARMS, *FIXED, "new_strict")


def decide(scores, yields, overlap, fees, regressions):
    require(set(METHODS) == set(fees) == set(scores) == set(yields), "missing strategy")
    require(set(regressions) == set(ARMS), "missing historical replay")

    def focus(stats):
        return sum(stats["types"][k][0] for k in ("主体", "暗因"))

    results = {}
    for candidate in ARMS:
        candidate_history = regressions[candidate]
        require(
            set(candidate_history) == set(PANELS)
            and all(
                set(group)
                == {
                    "budget_previous",
                    "budget_long",
                    "no_extra_misses",
                    "no_extra_exposed",
                    "usable",
                }
                for group in candidate_history.values()
            ),
            "missing historical constraints",
        )
        cost = fees[candidate]
        checks = {
            base: compare(
                scores[candidate],
                scores[base],
                yields[candidate],
                yields[base],
                overlap[candidate],
                overlap[base],
            )
            | {"actor_and_implied": focus(scores[candidate]) < focus(scores[base])}
            for base in BASES
        }
        checks.update(
            history={k: all(v.values()) for k, v in candidate_history.items()},
            costs={
                "once": cost["calls"] == yields[candidate]["requests"],
                "no_extra": cost["additional"] == cost["inferences"] == 0,
            },
        )
        results[candidate] = checks
    choice = next((k for k in ARMS if few_enough(results[k])), "previous")
    return results, choice
