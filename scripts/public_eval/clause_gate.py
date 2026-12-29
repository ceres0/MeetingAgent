"""Decide only from preregistered paired criteria, with a fallback fixed in advance."""

from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import within

CANDIDATES = ("ranked", "evidence", "rank_only")
PREVIOUS = ("old", "previous")
PRIMARY = PREVIOUS + CANDIDATES
ALL = PRIMARY + ("isolate", "balanced", "strict", "new_strict")


def few_enough(data):
    return all(all(criteria.values()) for criteria in data.values())


def compare(new, baseline, yield_new, yield_base, both, prior):
    n = yield_base["requests"]
    require(
        (new["n"], new["A"], new["R"]) == (baseline["n"], baseline["A"], baseline["R"])
        and n > 0
        and n == yield_new["requests"],
        "not the same sample",
    )

    def count(r, k):
        return r["by_kind"][k][0]

    return {
        "fewer_missed": new["miss"] < baseline["miss"],
        "fewer_errors": new["errors"] < baseline["errors"],
        "budget": within(new, baseline),
        "reader_budget": within(both, prior),
        "roles": count(new, "T") <= count(baseline, "T"),
        "actor": new["types"]["主体"][0] <= baseline["types"]["主体"][0],
        "implied": new["types"]["暗因"][0] <= baseline["types"]["暗因"][0],
        "relation": count(new, "C") <= count(baseline, "C"),
        "focus": count(new, "T") + count(new, "C") < count(baseline, "T") + count(baseline, "C"),
        "exposed": yield_new["risk_visible"] <= yield_base["risk_visible"],
        "useful": 100
        * (yield_base["only_supported_and_useful"] - yield_new["only_supported_and_useful"])
        <= 2 * n,
    }


def decide(scores, requests, shared, costs, regression):
    require(set(CANDIDATES) <= set(regression), "missing history")
    record = {}
    for choice in CANDIDATES:
        old = regression[choice]
        require(
            set(old)
            == {"first", "second", "third", "fourth", "fifth", "fourth_single", "fifth_single"}
            and all(
                set(x) == {"budget", "recall", "risk_requests", "yield_ok"} for x in old.values()
            ),
            "missing constraints",
        )
        by_version = {
            m: compare(
                scores[choice], scores[m], requests[choice], requests[m], shared[choice], shared[m]
            )
            for m in PREVIOUS
        }
        by_version["regression"] = {k: all(checks.values()) for k, checks in old.items()}
        by_version["cost"] = {
            "no_extra": costs[choice]["calls"] == requests[choice]["requests"]
            and costs[choice]["additional"] == costs[choice]["inferences"] == 0
        }
        record[choice] = by_version
    # If ranked and direct thresholds have the same overall safety outcome,
    # prefer the simpler statement-level explanation, provided it too passes.
    accepted = [a for a in CANDIDATES if few_enough(record[a])]
    choice = accepted[0] if accepted else "previous"
    if (
        choice == "ranked"
        and "evidence" in accepted
        and all(scores["ranked"][k] == scores["evidence"][k] for k in ("false", "miss"))
        and all(
            requests["ranked"][k] == requests["evidence"][k]
            for k in ("risk_visible", "only_supported_and_useful")
        )
    ):
        choice = "evidence"
    return record, choice
